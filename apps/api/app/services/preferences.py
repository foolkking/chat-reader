import hashlib
import json
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.archive_restore import ArchivePreferenceAdoption
from app.models.import_record import utc_now
from app.models.user_preference import PreferenceSyncReceipt, UserPreference
from app.schemas.preferences import PreferenceSyncRequest, PreferenceSyncResponse, UserPreferenceRead, UserPreferenceUpdate
from app.services.subject_account import lock_subject_account

DEFAULT_SUBJECT_KEY = "local:default"
PREFERENCE_FIELDS = tuple(UserPreferenceUpdate.model_fields)


class PreferenceSyncError(ValueError):
    pass


def _lock(db: Session, subject_key: str, *, nowait: bool = False) -> None:
    if db.get_bind().dialect.name == "postgresql":
        key = int.from_bytes(hashlib.sha256(f"user-preferences:{subject_key}".encode()).digest()[:8], "big", signed=True)
        if nowait:
            if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key}):
                from fastapi import HTTPException
                raise HTTPException(409, "Preferences are changing. Refresh before reordering.")
        else:
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def get_or_create_preferences(db: Session, subject_key: str = DEFAULT_SUBJECT_KEY, *, allow_inactive: bool = False,
                              nowait: bool = False) -> UserPreference:
    _lock(db, subject_key, nowait=nowait)
    lock_subject_account(db, subject_key, allow_inactive=allow_inactive, nowait=nowait)
    preference = db.scalar(select(UserPreference).where(UserPreference.subject_key == subject_key).execution_options(populate_existing=True))
    if preference is None:
        preference = UserPreference(subject_key=subject_key)
        db.add(preference)
        db.flush()
    return preference


def _apply(preference: UserPreference, values: dict) -> None:
    revisions = dict(preference.field_revisions or {})
    for key, value in values.items():
        if getattr(preference, key) != value:
            setattr(preference, key, value)
            revisions[key] = revisions.get(key, 1) + 1
    preference.field_revisions = revisions
    preference.updated_at = utc_now()


def update_preferences(db: Session, payload: UserPreferenceUpdate, subject_key: str = DEFAULT_SUBJECT_KEY, *, allow_inactive: bool = False) -> UserPreference:
    preference = get_or_create_preferences(db, subject_key, allow_inactive=allow_inactive)
    _apply(preference, payload.model_dump(exclude_none=True, exclude_unset=True))
    db.flush()
    return preference


def preference_read(preference: UserPreference, db: Session | None = None) -> UserPreferenceRead:
    adoptions = []
    if db is not None:
        try:
            owner_user_id = uuid.UUID(preference.subject_key)
        except (ValueError, TypeError):
            owner_user_id = None
        if owner_user_id is not None:
            adoptions = [
                {"id": row.id, "created_at": row.created_at}
                for row in db.query(ArchivePreferenceAdoption)
                .filter_by(owner_user_id=owner_user_id, status="PENDING")
                .order_by(ArchivePreferenceAdoption.created_at, ArchivePreferenceAdoption.id)
            ]
    return UserPreferenceRead(**{key: getattr(preference, key) for key in PREFERENCE_FIELDS},
        archive_preference_adoptions=adoptions,
        field_revisions={key: (preference.field_revisions or {}).get(key, 1) for key in PREFERENCE_FIELDS},
        created_at=preference.created_at, updated_at=preference.updated_at)


class ArchivePreferenceAdoptionError(ValueError):
    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


def resolve_archive_preference_adoption(
    db: Session,
    *,
    subject_key: str,
    adoption_id: uuid.UUID,
    decision: str,
) -> UserPreference:
    if decision not in {"adopt", "keep"}:
        raise ArchivePreferenceAdoptionError("Choose whether to adopt or keep the current preferences.")
    try:
        owner_user_id = uuid.UUID(subject_key)
    except (ValueError, TypeError) as error:
        raise ArchivePreferenceAdoptionError("Archive preference choice not found.", 404) from error

    _lock(db, subject_key)
    adoption = (
        db.query(ArchivePreferenceAdoption)
        .filter_by(id=adoption_id, owner_user_id=owner_user_id)
        .with_for_update()
        .one_or_none()
    )
    if adoption is None:
        raise ArchivePreferenceAdoptionError("Archive preference choice not found.", 404)

    terminal_status = "ADOPTED" if decision == "adopt" else "KEPT"
    if adoption.status != "PENDING":
        if adoption.status != terminal_status:
            raise ArchivePreferenceAdoptionError("This archive preference choice was already resolved.")
        return get_or_create_preferences(db, subject_key)

    preference = get_or_create_preferences(db, subject_key)
    if decision == "adopt":
        payload = UserPreferenceUpdate.model_validate(adoption.preference_payload)
        _apply(preference, payload.model_dump(exclude_none=True, exclude_unset=True))
    adoption.status = terminal_status
    adoption.preference_payload = {}
    adoption.resolved_at = utc_now()
    db.flush()
    return preference


def preserve_restored_manual_positions(db: Session, subject_key: str, project_ids, *, allow_inactive=False) -> None:
    """Archive ranks are saved arrangements, not an uninitialized automatic list."""
    preference = get_or_create_preferences(db, subject_key, allow_inactive=allow_inactive)
    revisions = dict(preference.field_revisions or {})
    for key in ["_manual:all:", "_manual:unclassified:", *(f"_manual:project:{value}" for value in project_ids)]:
        revisions[key] = revisions.get(key, 0) + 1
    preference.field_revisions = revisions
    db.flush()


def sync_preferences(db: Session, payload: PreferenceSyncRequest, subject_key: str) -> PreferenceSyncResponse:
    preference = get_or_create_preferences(db, subject_key)
    digest = hashlib.sha256(json.dumps(payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    receipt = db.get(PreferenceSyncReceipt, (subject_key, payload.operation_id))
    if receipt:
        if receipt.request_hash != digest:
            raise PreferenceSyncError("This sync operation was already used for different changes.")
        return PreferenceSyncResponse.model_validate(receipt.response)
    values = payload.changes.model_dump(exclude_none=True, exclude_unset=True)
    revisions = preference.field_revisions or {}
    conflicts = [key for key, value in values.items() if payload.base_revisions[key] != revisions.get(key, 1) and value != getattr(preference, key)]
    applied = {key: value for key, value in values.items() if key not in conflicts}
    _apply(preference, applied)
    db.flush()
    result = PreferenceSyncResponse(operation_id=payload.operation_id, preferences=preference_read(preference, db), applied=list(applied), conflicts=conflicts)
    db.add(PreferenceSyncReceipt(subject_key=subject_key, operation_id=payload.operation_id, request_hash=digest, response=result.model_dump(mode="json")))
    db.flush()
    return result
