"""The web session reviews the destination; device grants may only stage an explicitly selected excerpt."""
import uuid
from uuid import UUID
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator
from app.services.processing_quotas import processing_quota, quota_length, processing_values
from app.api.processing_policy import short_request_db
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.conversation import Conversation
from app.models.import_record import ImportRecord
from app.services.adaptive_import import append_choices as choices
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.import_queue import queue_import
from app.services.extension_results import public_failure
from app.services.ownership import ownership_scope_from_request
from app.services import selective_append as service

class SelectionRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        if self.endpoint.__name__ not in {"preview", "confirm"}:
            return handler

        async def bounded(request):
            # Bound actual bytes, including chunked/incorrect Content-Length.
            # Upload staging retains its existing independent upload admission.
            from app.services.feature_policies import scoped_policy
            from app.services.uploads import UploadLimitError, require_analysis_memory_headroom
            user = owner(request)
            limits = getattr(request.state, "content_quotas", None)
            if limits is None:
                def policy():
                    with short_request_db(request) as db:
                        return scoped_policy(db, user, initialize=False)
                limits = await run_in_threadpool(policy)
            maximum = limits["append_decision_kib"] * 1024
            parts, size = [], 0
            async for part in request.stream():
                size += len(part)
                if maximum > 0 and size > maximum:
                    raise HTTPException(413, {"code": "APPEND_SELECTION_TOO_LARGE"})
                if size >= 4 * 1024**2:
                    try:
                        await run_in_threadpool(require_analysis_memory_headroom, size)
                    except UploadLimitError as exc:
                        raise HTTPException(exc.status_code, {"code": exc.code}) from exc
                parts.append(part)
            request._body = b"".join(parts)
            parts.clear()
            with processing_values(limits):
                return await handler(request)
        return bounded


router = APIRouter(tags=["Selective append"], route_class=SelectionRoute)
DB = Depends(get_db)


def owner(request):
    user = getattr(getattr(request.state, "auth", None), "user_id", None)
    if not user:
        raise HTTPException(401)
    return user


def source(db, request, iid, *, lock=False, allow_committed_result=False):
    q = select(ImportRecord).where(ImportRecord.id == iid, ImportRecord.owner_user_id == owner(request))
    rec = db.scalar((q.with_for_update() if lock else q).execution_options(populate_existing=True))
    if not rec:
        raise HTTPException(404)
    summary = rec.analysis_summary or {}
    if (
        allow_committed_result
        and rec.status == "committed"
        and isinstance(summary.get("append_result"), dict)
    ):
        # A completed append is a small authenticated result receipt; its
        # temporary source/device authorization must not outlive source cleanup.
        return rec
    if rec.status == "committed":
        raise HTTPException(404)
    if not summary.get("append_only"):
        raise HTTPException(404)
    service.authorize(db, rec)
    if rec.status == "cancelled" and request.method == "GET":
        from app.services.adaptive_import.reentry import retained_review_available
        if not retained_review_available(rec):
            raise HTTPException(409, {"code": "APPEND_SOURCE_CHANGED"})
    return rec


@router.post("/api/conversations/{cid}/append-imports", status_code=201)
async def stage(cid: UUID, request: Request, key: UUID = Header(alias="Idempotency-Key"), db: Session = DB):
    from app.api.routes.adaptive_imports import stage_import_session
    from app.services.feature_policies import scoped_policy
    from app.services.feature_policies import get_feature_policy
    from app.services.fixed_append_upload import append_files

    def authorize_target():
        if not db.scalar(select(Conversation.id).where(Conversation.id == cid, Conversation.owner_user_id == owner(request),
                        Conversation.status == "active", Conversation.deleted_at.is_(None))):
            raise HTTPException(404)
        if not get_feature_policy(db).allow_user_import:
            raise HTTPException(403, {"code": "IMPORT_DISABLED"})

        return scoped_policy(db, owner(request))

    limits = await run_in_threadpool(authorize_target)
    # Return the DB connection while the client is still transmitting.
    await run_in_threadpool(db.rollback)
    async with append_files(request, limits["import_files"], file_limit=limits["append_size_mb"] * 1024**2 or None) as files:
        await run_in_threadpool(authorize_target)
        result = await run_in_threadpool(stage_import_session, files, None, None, key, db,
                                         ownership_scope_from_request(request), append_only={"target": str(cid)})
    return {"id": result["import_id"]}


def metadata(r):
    s = r.analysis_summary or {}
    failure = public_failure(r)
    decision = service.submitted_decision(s)
    mode = s.get("append_only") or {}
    result = s.get("append_result")
    sources = [{k: b[k] for k in ("ordinal", "title", "count")}
               for b in (r.draft_summary or {}).get("append_choices", [])]
    # Existing pickers compare lengths directly with the advertised values.
    # No valid selection can have more indexes or intervals than source rows.
    source_bound = max((b["count"] for b in sources), default=0)
    # Only the authenticated owner reads this projection. A reopened tab needs
    # the exact staged coordinates, not yesterday's consent to modify the tail.
    submitted = {k: decision[k] for k in ("edition", "target", "new_project_id", "volume", "indexes", "ranges", "selected_count") if k in decision} if (
        decision and not s.get("append_result") and decision.get("edition") == r.draft_sha256) else None
    return {"id": str(r.id), "recovery_mode": "selective_append",
            "target": mode.get("target") or (result or {}).get("target"),
            "excerpt": bool(mode.get("device")),
            "edition": r.draft_sha256, "state": r.session_state, "status": r.status, "phase": r.phase,
            "progress": r.progress, "error": failure["code"] if failure else None, "failure": failure,
            "result": result, "pending_receipt": decision.get("receipt"), "submitted_selection": submitted,
            "can_create": service.can_create(mode),
            "selection_capabilities": {"ranges": True, "max_ranges": processing_quota("append_ranges") or source_bound,
                                       "legacy_max_indexes": processing_quota("append_legacy_indexes") or source_bound},
            "sources": sources}


class ExistingSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: UUID
    # Older web builds still send the Context-export artifact. It is accepted
    # for request compatibility but is no longer read or copied.
    artifact: UUID | None = None


@router.post("/api/conversations/{cid}/append-imports/from-conversation", status_code=201)
def stage_conversation(cid: UUID, body: ExistingSource, request: Request,
                       key: UUID = Header(alias="Idempotency-Key"), db: Session = DB):
    """Create a small native-source selection session; never export/copy bodies."""
    from datetime import datetime, timezone
    from app.services.adaptive_import.native_append_source import create_book
    from app.services.adaptive_import.upload_receipts import (
        find_upload_request, lock_upload_request, request_import,
    )
    from app.services.feature_policies import get_feature_policy

    # All later steps require a signed-in user. Do not create a staging
    # record that a sessionless client cannot subsequently read or discard.
    owner(request)
    scope = ownership_scope_from_request(request)
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(403, {"code": "IMPORT_DISABLED"})
    if cid == body.source:
        raise HTTPException(409, {"code": "APPEND_SELF_SOURCE"})
    try:
        lock_upload_request(db, scope, key)
    except AdaptiveImportError as exc:
        raise HTTPException(409, {"code": exc.code}) from exc

    # Existing upload receipts are honored during rollout for older web tabs.
    previous = find_upload_request(db, scope, key)
    if previous is not None:
        record = request_import(db, scope, previous)
        old_mode = (record.analysis_summary or {}).get("append_only") or {}
        if old_mode.get("target") != str(cid) or old_mode.get("source") != str(body.source):
            raise HTTPException(409, {"code": "IMPORT_UPLOAD_REQUEST_CONFLICT"})
        service.authorize(db, record)
        return {"id": str(record.id)}

    request_fingerprint = choices.digest(["native-append-request-v1", str(scope.owner_user_id), str(key)])
    existing = db.scalar(select(ImportRecord).where(
        ImportRecord.owner_user_id == scope.owner_user_id,
        ImportRecord.source_profile == "native_conversation_append_v1",
        ImportRecord.source_fingerprint == request_fingerprint,
    ).execution_options(populate_existing=True))
    if existing is not None:
        old_mode = (existing.analysis_summary or {}).get("append_only") or {}
        if old_mode.get("target") != str(cid) or old_mode.get("source") != str(body.source):
            raise HTTPException(409, {"code": "IMPORT_UPLOAD_REQUEST_CONFLICT"})
        service.authorize(db, existing)
        return {"id": str(existing.id)}

    target_exists = db.scalar(select(Conversation.id).where(
        Conversation.id == cid,
        Conversation.owner_user_id == scope.owner_user_id,
        Conversation.deleted_at.is_(None),
        Conversation.status == "active",
    ))
    if target_exists is None:
        raise HTTPException(404)
    source_query = select(Conversation).where(
        Conversation.id == body.source,
        Conversation.owner_user_id == scope.owner_user_id,
        Conversation.deleted_at.is_(None),
        Conversation.status == "active",
    )
    source_conversation = db.scalar(source_query.with_for_update().execution_options(populate_existing=True))
    if source_conversation is None:
        raise HTTPException(404)
    book = create_book(db, source_conversation)
    if book["count"] == 0:
        raise HTTPException(409, {"code": "APPEND_SOURCE_EMPTY"})

    import_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    edition = choices.digest(["native-append-edition-v1", str(import_id), book["native_revision"]])
    record = ImportRecord(
        id=import_id,
        owner_user_id=scope.owner_user_id,
        source_profile="native_conversation_append_v1",
        source_fingerprint=request_fingerprint,
        status="previewed",
        phase="previewed",
        progress=100,
        total_messages=book["count"],
        alignment_status="ready",
        file_count=0,
        total_bytes=0,
        draft_sha256=edition,
        draft_summary={
            "format_version": 1,
            "conversation_count": 1,
            "message_count": book["count"],
            "append_choices": [book],
        },
        session_state="READY",
        analysis_summary={
            "append_only": {
                "target": str(cid),
                "source": str(body.source),
                "native_source": True,
                "source_revision": book["native_revision"],
            },
        },
        created_at=now,
        updated_at=now,
        completed_at=now,
    )
    db.add(record)
    db.commit()
    return {"id": str(record.id)}


@router.get("/api/append-imports/{iid}")
def status(iid: UUID, request: Request, response: Response, db: Session = DB):
    response.headers["Cache-Control"] = "private, no-store"
    record = source(db, request, iid, allow_committed_result=True)
    request.state.queued_poll = record.phase == "queued" and record.status == "queued"
    return metadata(record)


@router.get("/api/append-imports/{iid}/targets")
def targets(iid: UUID, request: Request, response: Response, q: str = Query(default="", max_length=200),
            page: int = Query(default=0, ge=0, le=choices.MAX_ORDINAL // 20), db: Session = DB):
    """Only a device excerpt needs a destination. Fixed imports never offer a target switch."""
    from app.models.project import Project
    from app.models.project_conversation import ProjectConversation
    response.headers["Cache-Control"] = "private, no-store"
    r = source(db, request, iid)
    if r.analysis_summary["append_only"].get("target"):
        raise HTTPException(409, {"code": "APPEND_TARGET_FIXED"})
    query = select(Conversation.id, Conversation.display_title, Project.name, Project.is_default).outerjoin(
        ProjectConversation, ProjectConversation.conversation_id == Conversation.id).outerjoin(
        Project, (Project.id == ProjectConversation.project_id) & (Project.owner_user_id == r.owner_user_id)
    ).where(Conversation.owner_user_id == r.owner_user_id, Conversation.status == "active", Conversation.deleted_at.is_(None))
    if q.strip():
        query = query.where(Conversation.display_title.icontains(q.strip(), autoescape=True))
    found = db.execute(query.order_by(Conversation.updated_at.desc(), Conversation.id).offset(page * 20).limit(21)).all()
    return {"items": [{"id": str(cid), "title": title, "project": None if default else project}
                      for cid, title, project, default in found[:20]], "more": len(found) > 20}

def check_edition(record, edition):
    native = (record.analysis_summary or {}).get("append_only", {}).get("native_source")
    if record.draft_sha256 != edition or (not native and not record.draft_storage_uri):
        raise HTTPException(409, {"code": "APPEND_SOURCE_CHANGED"})


@router.get("/api/append-imports/{iid}/choices")
def page(iid: UUID, request: Request, response: Response, edition: str = Query(pattern=r"^[a-f0-9]{64}$"),
         volume: int = Query(ge=0), page: int = Query(ge=0), db: Session = DB):
    response.headers["Cache-Control"] = "private, no-store"
    r = source(db, request, iid)
    check_edition(r, edition)
    try:
        book = choices.book(r, volume)
        rows = choices.read_page(r, book, page, db=db)
    except AdaptiveImportError as exc:
        raise HTTPException(409, {"code": exc.code}) from exc
    return {"items": [{k: row[k] for k in ("index", "role", "text", "assets", "turn", "missing")} for row in rows],
            "page_size": choices.PAGE}


RangeIndex = Annotated[int, Field(strict=True, ge=0, le=choices.MAX_ORDINAL)]


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Validate the project first so target can report a missing destination
    # even when other fields (e.g. edition or volume) are also missing.
    new_project_id: UUID | None = None
    target: UUID | None = Field(default=None, validate_default=True)
    edition: str = Field(pattern=r"^[a-f0-9]{64}$")
    volume: int = Field(ge=0)
    indexes: Annotated[list[RangeIndex] | None, AfterValidator(quota_length("append_legacy_indexes"))] = Field(default=None, min_length=1)
    ranges: Annotated[list[tuple[RangeIndex, RangeIndex]] | None, AfterValidator(quota_length("append_ranges"))] = Field(default=None, min_length=1)
    selected_count: RangeIndex | None = None

    @field_validator("target")
    @classmethod
    def destination(cls, target: UUID | None, info: ValidationInfo) -> UUID | None:
        if (target is None) == (info.data.get("new_project_id") is None):
            raise ValueError("Choose an existing conversation or a project for a new conversation.")
        return target

    @model_validator(mode="after")
    def selection_encoding(self):
        if self.ranges is None:
            if self.indexes is None or self.selected_count is not None:
                raise ValueError("Provide indexes or ranges with selected_count.")
        else:
            if self.indexes is not None:
                raise ValueError("Use only one selection encoding.")
            try:
                self.ranges = [tuple(pair) for pair in choices.selection_ranges(
                    ranges=self.ranges, selected_count=self.selected_count)]
            except AdaptiveImportError:
                raise ValueError("Ranges must be ordered, non-overlapping and match selected_count.") from None
        return self

    def coordinates(self):
        return {"indexes": self.indexes} if self.ranges is None else {"ranges": self.ranges, "selected_count": self.selected_count}


class Confirm(Selection):
    receipt: str = Field(pattern=r"^[a-f0-9]{64}$")
    allow_share: bool = False
    allow_partial: bool = False
    allow_changed: bool = False


def reviewed(db, r, body, *, lock=False):
    check_edition(r, body.edition)
    if r.status == "cancelled" and service.submitted_decision(r.analysis_summary):
        from app.services.adaptive_import.reentry import verify_retained_commit
        verify_retained_commit(db, r)
    elif r.status not in {"previewed", "failed"} or r.status == "failed" and not service.submitted_decision(r.analysis_summary):
        raise HTTPException(409, {"code": "APPEND_NOT_READY"})
    failure = public_failure(r)
    if failure and failure["code"] in {
        "READER_PACKAGE_INVALID", "CONTEXT_PACKAGE_INVALID", "SOURCE_CHANGED", "SOURCE_PATH_INVALID", "ZIP_SOURCE_CHANGED",
        "ZIP_CRC_INVALID", "ZIP_INVALID", "ZIP_MANIFEST_INVALID",
    }:
        # An intact choice spool is not proof that its durable draft/ZIP is
        # intact. Reconfirming the same failed bytes cannot repair integrity.
        raise HTTPException(409, {"code": "APPEND_SOURCE_CHANGED"})
    try:
        options = body.coordinates()
        if body.new_project_id is not None:
            options["new_project_id"] = body.new_project_id
        return service.review(db, r, body.target, body.volume, **options, lock=lock)[0]
    except AdaptiveImportError as exc:
        raise HTTPException(409, {"code": exc.code}) from exc


@router.post("/api/append-imports/{iid}/review")
def preview(iid: UUID, body: Selection, request: Request, db: Session = DB):
    return reviewed(db, source(db, request, iid), body)


@router.post("/api/append-imports/{iid}/confirm", status_code=202)
def confirm(iid: UUID, body: Confirm, request: Request, response: Response, db: Session = DB):
    r = source(db, request, iid, lock=True, allow_committed_result=True)
    decision = body.model_dump(mode="json", exclude_none=True)
    if "indexes" in decision:
        decision["indexes"] = sorted(decision["indexes"])
    if r.status == "committed":
        expected = (r.analysis_summary or {}).get("_append_decision_digest")
        submitted = service.submitted_decision(r.analysis_summary)
        matches = (
            service.matches_decision_digest(expected, decision)
            if expected
            else submitted == decision
        )
        if not matches:
            raise HTTPException(409, {"code": "APPEND_ALREADY_SUBMITTED"})
        response.status_code = 200
        return metadata(r)
    if r.status in {"queued", "processing"}:
        if service.submitted_decision(r.analysis_summary) != decision:
            raise HTTPException(409, {"code": "APPEND_ALREADY_SUBMITTED"})
        response.status_code = 202
        return metadata(r)
    current = reviewed(db, r, body, lock=True)
    if not service.consent(current, decision):
        raise HTTPException(409, {"code": "APPEND_REVIEW_CHANGED", "review": current})
    r.analysis_summary = service.with_submitted_decision(r.analysis_summary, decision)
    queue_import(r, db)
    db.commit()
    return metadata(r)
