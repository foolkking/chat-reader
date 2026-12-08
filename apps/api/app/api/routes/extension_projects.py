"""Opt-in device project management. Never accepts a cookie as device authority."""
from datetime import datetime, timezone
import hashlib
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.auth import AuthPrincipal
from app.models.project import Project
from app.models.reader_extension import ExtensionDevice
from app.models.user import User
from app.services import extension_access as access
from app.services.navigation_order_lock import lock_navigation_order
from app.services.ownership import get_owned, ownership_scope_from_request
from app.services.projects.project_service import create_project, list_projects, project_counts_many, update_project, ProjectServiceError

api = APIRouter(prefix="/api/extension/v1/project-management")
web = APIRouter(prefix="/api/extension-devices")
DB = Depends(get_db)
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\x7f]+$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Permission(Strict):
    expected_user_id: UUID
    allowed: bool


class Create(Strict):
    id: UUID  # Retried POST uses the same identity; a name alone is not a receipt.
    name: Name


class Update(Strict):
    version: str = Field(pattern="^[a-f0-9]{64}$")
    name: Name | None = None
    archived: bool | None = None

    @model_validator(mode="after")
    def one_change(self):
        if (self.name is None) == (self.archived is None):
            raise ValueError("Choose one project change.")
        return self


def device(db, auth, *, mutate=False, require_permission=True):
    # Same user -> principal -> device order as credential changes and Web consent.
    # Keep locks through mutation so a completed revocation cannot be bypassed by
    # a request that passed middleware earlier.
    if mutate:
        db.scalar(select(User).where(User.id == auth.user_id).with_for_update().execution_options(populate_existing=True))
        db.scalar(select(AuthPrincipal).where(AuthPrincipal.user_id == auth.user_id).with_for_update().execution_options(populate_existing=True))
    q = select(ExtensionDevice).where(ExtensionDevice.id == auth.session_id, ExtensionDevice.user_id == auth.user_id)
    g = db.scalar(q.with_for_update().execution_options(populate_existing=True) if mutate else q)
    access.principal_for(db, g)
    now = datetime.now(timezone.utc)
    if not access.alive(g.expires_at, now) or not access.alive(g.access_until, now):
        raise HTTPException(401, "Reconnect the extension.")
    if mutate and require_permission and not g.project_management:
        raise HTTPException(403, "Project management permission required.")
    return g


@web.put("/{device_id}/project-access")
def consent(device_id: UUID, body: Permission, request: Request, db: Session = DB):
    auth = getattr(request.state, "auth", None)
    if not auth or auth.principal_id == "extension" or auth.user_id != body.expected_user_id:
        raise HTTPException(403)
    principal = access.lock_authorizing_session(db, auth)
    g = db.scalar(select(ExtensionDevice).where(ExtensionDevice.id == device_id,
        ExtensionDevice.user_id == auth.user_id).with_for_update().execution_options(populate_existing=True))
    if not g or not g.refresh_hash or g.credential_version != principal.credential_version or not access.alive(g.expires_at, datetime.now(timezone.utc)):
        raise HTTPException(403, "Reconnect the extension.")
    access.check_client(g.client)
    g.project_management = body.allowed
    result = {"client": g.client, "device": str(g.id), "allowed": g.project_management}
    db.commit()
    return result


def version(p):
    # Optimistic concurrency on metadata, not the unrelated UI sort revision.
    return hashlib.sha256(json.dumps([str(p.id), p.name, p.is_archived, str(p.updated_at)], ensure_ascii=False).encode()).hexdigest()


def row(p, count=0):
    return {"id": p.id, "name": p.name, "default": p.is_default, "archived": p.is_archived,
            "version": version(p), "conversations": count}


@api.get("")
def catalog(request: Request, db: Session = DB):
    g = device(db, request.state.auth)
    scope = ownership_scope_from_request(request)
    items = list_projects(db, True, sort="title", direction="asc", ownership_scope=scope)
    counts = project_counts_many(db, [p.id for p in items], scope)
    return {"allowed": bool(g.project_management), "items": [row(p, counts[p.id].conversation_count) for p in items]}


@api.delete("/access", status_code=204)
def relinquish(request: Request, db: Session = DB):
    # Device can only reduce its authority. Repeated revoke is harmless.
    g = device(db, request.state.auth, mutate=True, require_permission=False)
    g.project_management = False
    db.commit()


@api.post("/projects")
def create(body: Create, request: Request, db: Session = DB):
    device(db, request.state.auth, mutate=True)
    scope = ownership_scope_from_request(request)
    lock_navigation_order(db.connection(), scope.owner_user_id, nowait=True)
    existing = db.get(Project, body.id)
    if existing:
        if existing.owner_user_id != scope.owner_user_id:
            raise HTTPException(404)
        if existing.name != body.name or existing.is_default or existing.is_archived:
            raise HTTPException(409, "Project changed. Refresh projects.")
        return row(existing)
    try:
        p = create_project(db, name=body.name, description=None, color=None, icon=None, ownership_scope=scope, project_id=body.id)
        db.commit()
    except ProjectServiceError as exc:
        db.rollback()
        raise HTTPException(409, "Project name already exists.") from exc
    return row(p)


@api.patch("/projects/{project_id}")
def update(project_id: UUID, body: Update, request: Request, db: Session = DB):
    device(db, request.state.auth, mutate=True)
    scope = ownership_scope_from_request(request)
    lock_navigation_order(db.connection(), scope.owner_user_id, nowait=True)
    p = get_owned(db, Project, project_id, scope)
    if p is None:
        raise HTTPException(404)
    db.refresh(p, with_for_update=True)
    if p.is_default:
        raise HTTPException(403, "The default project cannot be changed here.")
    if body.version != version(p):
        raise HTTPException(409, "Project changed. Refresh before saving.")
    try:
        update_project(db, p, {"name": body.name} if body.name is not None else {"is_archived": body.archived})
        db.commit()
    except ProjectServiceError as exc:
        db.rollback()
        raise HTTPException(409, "Project name already exists.") from exc
    return row(p)
