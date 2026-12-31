"""Server-side ownership scoping for private account resources.

The nullable branch exists only for the legacy-owner migration window. New
multi-account principals never inherit unowned rows, and request payloads are
never consulted when selecting an owner.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from sqlalchemy import false, or_
from sqlalchemy.orm import Query, Session

if TYPE_CHECKING:
    from app.services.request_ownership import Request, ownership_scope_from_request, subject_key_from_request


OwnedModel = TypeVar("OwnedModel")
LEGACY_OWNER_USER_ID = uuid.UUID("2dfb6c9e-4b25-4f67-9f5e-4b87f1d8ad01")


@dataclass(frozen=True)
class OwnershipScope:
    owner_user_id: uuid.UUID | None
    include_legacy_unowned: bool = False

    @classmethod
    def legacy(cls) -> "OwnershipScope":
        # AUTH_ENABLED=false is a development/test compatibility mode, not an
        # unowned tenant. New rows use the same stable administrator identity
        # created by migration 0030 while reads still include pre-account rows.
        return cls(owner_user_id=LEGACY_OWNER_USER_ID, include_legacy_unowned=True)

    def predicate(self, model: Any):
        owner_column = model.owner_user_id
        if self.owner_user_id is None:
            return owner_column.is_(None) if self.include_legacy_unowned else false()
        if self.include_legacy_unowned:
            return or_(owner_column == self.owner_user_id, owner_column.is_(None))
        return owner_column == self.owner_user_id


LEGACY_OWNERSHIP_SCOPE = OwnershipScope.legacy()
LEGACY_SUBJECT_KEY = str(LEGACY_OWNER_USER_ID)


def __getattr__(name: str) -> Any:
    # Workers need the predicates, never the HTTP stack. Re-export the actual
    # functions so FastAPI resolves Request and dependency overrides as before.
    if name in {"Request", "ownership_scope_from_request", "subject_key_from_request"}:
        from app.services import request_ownership

        globals()[name] = value = getattr(request_ownership, name)
        return value
    raise AttributeError(name)


def owned_query(db: Session, model: type[OwnedModel], scope: OwnershipScope) -> Query:
    return db.query(model).filter(scope.predicate(model))


def get_owned(
    db: Session,
    model: type[OwnedModel],
    resource_id: object,
    scope: OwnershipScope,
) -> OwnedModel | None:
    return owned_query(db, model, scope).filter(model.id == resource_id).one_or_none()


def assign_owner(resource: Any, scope: OwnershipScope) -> None:
    """Assign a create-time owner without accepting any client owner field."""
    resource.owner_user_id = scope.owner_user_id
