import logging
import hashlib
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session, object_session, sessionmaker
from sqlalchemy.exc import SQLAlchemyError
from app.services.worker_maintenance import bound_worker_transaction
from app.services.execution_control import business_progress

from app.core.database import SessionLocal
from app.core.config import get_settings
from app.models.background_job import BackgroundJob
from app.models.attachment import Attachment
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.project import Project
from app.services.editing.errors import MessageEditError
from app.services.exporting.archive_task_status import PERSONAL_JOB_TYPES, SYSTEM_JOB_TYPES, sync_system_archive_record
from app.services.artifact_lifecycle import cleanup_committed_artifacts
from app.services.retry_policy import MAX_AUTOMATIC_ATTEMPTS
from app.core.observability import structured_event
from app.services.ownership import LEGACY_OWNERSHIP_SCOPE, OwnershipScope, get_owned

logger = logging.getLogger(__name__)

ACTIVE_JOB_STATUSES = ("queued", "processing", "cancelling")
CANCELLABLE_JOB_TYPES = {"adaptive_import_analysis", "content_noise_scan", "context_return", "context_validation", "conversation_merge", "conversation_split", "conversation_batch_delete", "conversation_batch_export", *PERSONAL_JOB_TYPES, *SYSTEM_JOB_TYPES}
DOWNLOAD_JOB_TYPES = {"conversation_export", "attachment_batch_download", "offline_package"}
SPLIT_RESELECT_ERRORS = {"SPLIT_SOURCE_CHANGED", "SPLIT_DESTINATION_CHANGED", "SPLIT_SOURCE_UNAVAILABLE"}
ProgressCallback = Callable[[str, int, int, int], None]


def __getattr__(name: str):
    if name == "ContentCleanupScan":
        from app.models.content_cleanup import ContentCleanupScan
        globals()[name] = ContentCleanupScan
        return ContentCleanupScan
    if name == "effective_limits":
        from app.services.feature_policies import effective_limits
        globals()[name] = effective_limits
        return effective_limits
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class BackgroundJobCancelled(RuntimeError):
    pass


# Keep the existing worker instrumentation seams without importing every
# handler into each fresh execution/recovery process.
def process_scan_chunk(*args, **kwargs):
    from app.services.content_cleanup import process_scan_chunk as process
    return process(*args, **kwargs)


def rebuild_conversation_derived_data(*args, **kwargs):
    from app.services.derived_rebuild import rebuild_conversation_derived_data as rebuild
    return rebuild(*args, **kwargs)


def delete_conversation_record(*args, **kwargs):
    from app.services.conversations.conversation_deletion import delete_conversation_record as delete
    return delete(*args, **kwargs)


def execute_user_account_delete(*args, **kwargs):
    from app.services.user_deletion import execute_user_account_delete as execute
    return execute(*args, **kwargs)


def cleanup_deleted_account_assets(*args, **kwargs):
    from app.services.user_deletion import cleanup_deleted_account_assets as cleanup
    return cleanup(*args, **kwargs)


def find_conversation_merge_request(
    db: Session, idempotency_key: str, ownership_scope: OwnershipScope,
) -> BackgroundJob | None:
    return (
        db.query(BackgroundJob)
        .filter(
            BackgroundJob.job_type == "conversation_merge",
            ownership_scope.predicate(BackgroundJob),
            BackgroundJob.idempotency_key == idempotency_key,
        )
        .order_by(BackgroundJob.created_at.asc(), BackgroundJob.id.asc())
        .first()
    )


def _merge_source_count(db: Session, ids: list[uuid.UUID], scope: OwnershipScope) -> int:
    """Check every source without loading its content or exceeding driver bind limits."""
    total = 0
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        matched = db.query(Conversation.id).filter(
            Conversation.id.in_(batch), scope.predicate(Conversation),
            Conversation.deleted_at.is_(None), Conversation.status == "active",
        ).count()
        if matched != len(batch):
            raise MessageEditError("One or more conversations were not found.")
        total += db.query(func.count(Message.id)).filter(
            Message.conversation_id.in_(batch), Message.is_deleted.is_(False),
        ).scalar() or 0
    return total


def queue_conversation_merge(
    db: Session,
    *,
    conversation_ids: list[uuid.UUID],
    title: str | None,
    project_id: uuid.UUID | None,
    idempotency_key: str | None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> BackgroundJob:
    if len(conversation_ids) < 2:
        raise MessageEditError("At least two conversations are required for merge.")
    if len(set(conversation_ids)) != len(conversation_ids):
        raise MessageEditError("Duplicate conversation ids are not allowed.")
    request_payload = {
        "conversation_ids": [str(item) for item in conversation_ids],
        "title": title,
        "project_id": str(project_id) if project_id else None,
    }
    if idempotency_key:
        if len(idempotency_key) > 200:
            raise MessageEditError("Idempotency key is too long.", 422)
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            lock = int.from_bytes(hashlib.sha256(
                f"conversation-merge:{ownership_scope.owner_user_id}:{idempotency_key}".encode()
            ).digest()[:8], "big", signed=True)
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
        # Receipt replay precedes mutable source/limit checks. Cancelled/failed
        # work is still the same admission; execution retry is a separate action.
        existing = find_conversation_merge_request(db, idempotency_key, ownership_scope)
        if existing is not None:
            if any((existing.payload or {}).get(key) != value for key, value in request_payload.items()):
                raise MessageEditError(
                    "This request key was already used for different merge options.",
                    409, code="MERGE_REQUEST_CONFLICT",
                )
            return existing
    total_items = _merge_source_count(db, conversation_ids, ownership_scope)
    if project_id is not None:
        project = get_owned(db, Project, project_id, ownership_scope)
        if project is None or project.is_archived:
            raise MessageEditError("Project not found.")

    from app.services.feature_policies import check_merge_count

    maximum_message_count = check_merge_count(db, ownership_scope.owner_user_id, total_items)
    job = BackgroundJob(
        id=uuid.uuid4(),
        owner_user_id=ownership_scope.owner_user_id,
        job_type="conversation_merge",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=total_items,
        payload={
            **request_payload,
            "accepted_message_limit": maximum_message_count or None,
            "include_legacy_unowned": ownership_scope.include_legacy_unowned,
        },
        result={},
        idempotency_key=idempotency_key,
    )
    db.add(job)
    db.flush()
    return job


def queue_conversation_export(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    idempotency_key: str | None,
    include_description: bool = False,
    include_annotations: bool = False,
    include_notebook: bool = False,
    include_metadata: bool = True,
    include_source_refs: bool = True,
    export_format: str = "context_package",
    context_scope: str = "full_conversation",
    context_attachment_policy: str = "include",
    continuation_policy: str = "auto",
    context_split: bool = False,
    context_excluded_attachment_ids: list[str] | None = None,
    start_message_id: uuid.UUID | None = None,
    plain_options: dict | None = None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> BackgroundJob:
    if export_format not in {"markdown_v2", "canjson_v2", "markdown_bundle", "canjson_bundle", "context_package"}:
        raise MessageEditError("Single-conversation .cr archives are no longer supported.", 422)
    conversation = get_owned(db, Conversation, conversation_id, ownership_scope)
    if conversation is None or conversation.deleted_at is not None:
        raise MessageEditError("Conversation not found.", 404)
    selected_ids = None
    if export_format in {"markdown_v2", "canjson_v2"}:
        from app.schemas.export import ExportRequest
        from app.services.exporting.plain_export import _require_source
        _require_source(db, conversation_id, ownership_scope)
        if not idempotency_key or plain_options is None:
            raise MessageEditError("A request key and original export options are required.", 422)
        parsed = ExportRequest.model_validate(plain_options)
        selected_ids = parsed.message_ids
        if parsed.format != export_format:
            raise MessageEditError("Export options do not match the requested format.", 422)
        plain_options = parsed.model_dump(mode="json")
        include_description, include_annotations = parsed.include_description, parsed.annotation_scope == "all"
        include_notebook, include_metadata = parsed.notebook_scope == "current", parsed.include_metadata
        include_source_refs = parsed.include_source_refs
    elif plain_options is not None:
        raise MessageEditError("Plain export options require a plain format.", 422)
    intent = {
        "conversation_id": str(conversation.id),
        "include_description": include_description,
        "include_annotations": include_annotations,
        "include_notebook": include_notebook,
        "include_metadata": include_metadata,
        "include_source_refs": include_source_refs,
        "export_format": export_format,
        "context_scope": context_scope,
        "context_attachment_policy": context_attachment_policy,
        "continuation_policy": continuation_policy,
        "context_split": context_split,
        "context_excluded_attachment_ids": sorted(context_excluded_attachment_ids or []),
        "start_message_id": str(start_message_id) if start_message_id else None,
        **({"plain_options": plain_options} if plain_options is not None else {}),
    }
    if idempotency_key:
        from app.services.exporting.archive_jobs import _existing
        existing = _existing(db, ownership_scope.owner_user_id, "conversation_export", idempotency_key)
        if existing is not None:
            defaults = {"export_format": "context_package", "include_metadata": True, "include_source_refs": True,
                        "include_description": False, "include_annotations": False, "include_notebook": False,
                        "context_scope": "full_conversation", "context_attachment_policy": "include",
                        "continuation_policy": "auto", "context_split": False, "context_excluded_attachment_ids": []}
            if any(existing.payload.get(key, defaults.get(key)) != value for key, value in intent.items()):
                raise MessageEditError("This request key was already used for different export options.", 409)
            return existing
    if selected_ids:
        # Replays above return their original receipt even after an edit.
        # A new selection must be complete both now and in the worker snapshot.
        from app.services.exporting.export_service import _validate_message_ids
        _validate_message_ids(db, conversation.id, selected_ids, quota_owner_id=ownership_scope.owner_user_id)
    job = BackgroundJob(
        id=uuid.uuid4(),
        owner_user_id=ownership_scope.owner_user_id,
        job_type="conversation_export",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=len(selected_ids) if selected_ids else conversation.message_count,
        payload={
            **intent,
            "title": conversation.display_title,
            **({"include_legacy_unowned": True}
               if ownership_scope.include_legacy_unowned and conversation.owner_user_id is None else {}),
        },
        result={},
        idempotency_key=idempotency_key,
    )
    db.add(job)
    db.flush()
    return job


def queue_system_archive_export(
    db: Session,
    *,
    include_archived: bool,
    idempotency_key: str | None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> BackgroundJob:
    if idempotency_key:
        from app.services.exporting.archive_jobs import _existing
        from app.services.exporting.system_archive import SystemArchiveError
        existing = _existing(db, ownership_scope.owner_user_id, "system_archive_export", idempotency_key)
        if existing is not None:
            if existing.payload.get("include_archived", True) != include_archived:
                raise SystemArchiveError("This request key was already used for different backup options.", 409)
            return existing
    conversation_query = db.query(Conversation).filter(Conversation.deleted_at.is_(None))
    if not include_archived:
        conversation_query = conversation_query.filter(Conversation.status == "active")
    total = conversation_query.count()
    job = BackgroundJob(
        id=uuid.uuid4(),
        owner_user_id=ownership_scope.owner_user_id,
        job_type="system_archive_export",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=total,
        payload={"include_archived": include_archived},
        result={},
        idempotency_key=idempotency_key,
    )
    db.add(job)
    db.flush()
    return job


def queue_attachment_download(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    attachment_ids: list[uuid.UUID],
    idempotency_key: str,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> BackgroundJob:
    conversation = get_owned(db, Conversation, conversation_id, ownership_scope)
    if conversation is None or conversation.deleted_at is not None:
        raise MessageEditError("Conversation not found.", 404)
    from app.services.exporting.attachment_download import validate_attachment_download
    validate_attachment_download(db, conversation_id=conversation_id, attachment_ids=attachment_ids)
    # Validation rejects duplicate IDs. Only retries compare membership.
    # The first request determines ZIP order and which file keeps its name.
    ordered_ids = [str(value) for value in attachment_ids]
    if db.get_bind().dialect.name == "postgresql":
        raw = f"attachment-download:{ownership_scope.owner_user_id}:{idempotency_key}"
        key = int.from_bytes(hashlib.sha256(raw.encode()).digest()[:8], "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
    existing = (
        db.query(BackgroundJob)
        .filter(
            ownership_scope.predicate(BackgroundJob),
            BackgroundJob.job_type == "attachment_batch_download",
            BackgroundJob.idempotency_key == idempotency_key,
        )
        .order_by(BackgroundJob.created_at.desc())
        .first()
    )
    if existing is not None:
        if (existing.payload.get("conversation_id") != str(conversation_id)
                or set(existing.payload.get("attachment_ids", [])) != set(ordered_ids)):
            raise MessageEditError("This download request was already used with different attachments.", 409)
        return existing
    job = BackgroundJob(
        id=uuid.uuid4(),
        owner_user_id=ownership_scope.owner_user_id,
        job_type="attachment_batch_download",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=len(attachment_ids),
        payload={"conversation_id": str(conversation_id), "attachment_ids": ordered_ids,
                 "title": conversation.display_title},
        result={},
        idempotency_key=idempotency_key,
    )
    db.add(job)
    db.flush()
    return job


def queue_conversation_auto_clean(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    idempotency_key: str | None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> BackgroundJob:
    conversation = get_owned(db, Conversation, conversation_id, ownership_scope)
    if conversation is None or conversation.deleted_at is not None or conversation.status != "active":
        raise MessageEditError("Conversation not found.", 404)
    if idempotency_key:
        existing = (
            db.query(BackgroundJob)
            .filter(
                ownership_scope.predicate(BackgroundJob),
                BackgroundJob.job_type == "conversation_auto_clean",
                BackgroundJob.idempotency_key == idempotency_key,
                BackgroundJob.status.in_((*ACTIVE_JOB_STATUSES, "committed")),
            )
            .order_by(BackgroundJob.created_at.desc())
            .first()
        )
        if existing is not None:
            return existing
    job = BackgroundJob(
        id=uuid.uuid4(),
        owner_user_id=ownership_scope.owner_user_id,
        job_type="conversation_auto_clean",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=conversation.message_count,
        payload={"conversation_id": str(conversation.id), "title": conversation.display_title},
        result={},
        idempotency_key=idempotency_key,
    )
    db.add(job)
    db.flush()
    return job


def find_conversation_batch_delete_request(
    db: Session, idempotency_key: str, ownership_scope: OwnershipScope,
) -> BackgroundJob | None:
    return (
        db.query(BackgroundJob)
        .filter(
            BackgroundJob.job_type == "conversation_batch_delete",
            ownership_scope.predicate(BackgroundJob),
            BackgroundJob.idempotency_key == idempotency_key,
        )
        .order_by(BackgroundJob.created_at.asc(), BackgroundJob.id.asc())
        .first()
    )


def queue_conversation_batch_delete(
    db: Session,
    *,
    conversation_ids: list[uuid.UUID],
    idempotency_key: str | None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> BackgroundJob:
    ordered_ids = list(dict.fromkeys(conversation_ids))
    if not ordered_ids:
        raise MessageEditError("At least one conversation is required.", 422)
    request_ids = [str(item) for item in ordered_ids]
    if idempotency_key:
        if len(idempotency_key) > 200:
            raise MessageEditError("Idempotency key is too long.", 422)
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            lock = int.from_bytes(hashlib.sha256(
                f"conversation-delete:{ownership_scope.owner_user_id}:{idempotency_key}".encode()
            ).digest()[:8], "big", signed=True)
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
        # A partial or completed deletion can remove its own source. Replay the
        # retained admission before source validation, without restarting work.
        previous = find_conversation_batch_delete_request(db, idempotency_key, ownership_scope)
        if previous is not None:
            if (previous.payload or {}).get("conversation_ids") != request_ids:
                raise MessageEditError(
                    "This request key was already used for different deletion targets.",
                    409, code="DELETE_REQUEST_CONFLICT",
                )
            return previous
    # One admission and one receipt, even when the selection exceeds the
    # driver's bind parameter limit. No deletion is queued until all match.
    for start in range(0, len(ordered_ids), 500):
        batch = ordered_ids[start:start + 500]
        matched = db.query(Conversation.id).filter(
            Conversation.id.in_(batch),
            ownership_scope.predicate(Conversation),
            Conversation.deleted_at.is_(None),
        ).count()
        if matched != len(batch):
            raise MessageEditError("One or more conversations were not found.", 404)
    job = BackgroundJob(
        id=uuid.uuid4(),
        owner_user_id=ownership_scope.owner_user_id,
        job_type="conversation_batch_delete",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=len(ordered_ids),
        payload={"conversation_ids": request_ids},
        result={},
        idempotency_key=idempotency_key,
    )
    db.add(job)
    db.flush()
    return job


def queue_conversation_derived_rebuild(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    idempotency_key: str | None,
    rebuild_versions: bool = True,
    message_ids: list[uuid.UUID] | None = None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> BackgroundJob:
    conversation = get_owned(db, Conversation, conversation_id, ownership_scope)
    if conversation is None or conversation.deleted_at is not None:
        raise MessageEditError("Conversation not found.", 404)
    # Serialize queue coalescing with another edit and with the worker claim.
    # A task already running keeps its immutable scope; later changes join a
    # follow-up, never the running task's old snapshot.
    # NO KEY UPDATE serializes writers but does not upgrade an edit's existing
    # row lock against the worker's KEY SHARE deletion fence. FOR UPDATE here
    # forms a cycle when that worker is about to update conversation statistics.
    db.query(Conversation.id).filter(Conversation.id == conversation_id).with_for_update(key_share=True).one()
    if message_ids is not None:
        message_ids = sorted(set(message_ids), key=str)
        if rebuild_versions or not message_ids:
            raise ValueError("A partial index request must name changed messages and preserve versions.")
        owned_ids = {row[0] for row in db.query(Message.id).filter(
            Message.conversation_id == conversation_id, Message.id.in_(message_ids))}
        if owned_ids != set(message_ids):
            raise MessageEditError("Message not found in conversation.", 404)
        if idempotency_key:
            # Replacing the current version or reselecting a prior version can
            # reuse its UUID. A committed task for an older revision is not a
            # receipt for this new edit.
            revision = db.query(Conversation.offline_revision).filter_by(id=conversation_id).scalar()
            idempotency_key = f"{idempotency_key}:revision:{revision}"
    if idempotency_key:
        existing = (
            db.query(BackgroundJob)
            .filter(
                BackgroundJob.job_type == "conversation_derived_rebuild",
                BackgroundJob.idempotency_key == idempotency_key,
                ownership_scope.predicate(BackgroundJob),
                BackgroundJob.status.in_((*ACTIVE_JOB_STATUSES, "committed")),
            )
            .order_by(BackgroundJob.created_at.desc())
            .first()
        )
        if existing is not None:
            return existing
    if not rebuild_versions:
        active_rebuilds = (
            db.query(BackgroundJob)
            .filter(
                BackgroundJob.job_type == "conversation_derived_rebuild",
                # A processing rebuild may already have read the previous
                # current-version state. Only merge into work that has not
                # started; later mutations share one queued follow-up job.
                BackgroundJob.status == "queued",
                BackgroundJob.payload["conversation_id"].as_string() == str(conversation_id),
                ownership_scope.predicate(BackgroundJob),
            )
            .order_by(BackgroundJob.created_at.desc())
            .with_for_update()
            .all()
        )
        existing = next(
            (
                item
                for item in active_rebuilds
                if str((item.payload or {}).get("conversation_id")) == str(conversation_id)
                and not bool((item.payload or {}).get("rebuild_versions", True))
            ),
            None,
        )
        if existing is not None:
            previous = (existing.payload or {}).get("message_ids")
            ids = sorted(set(previous) | {str(mid) for mid in message_ids}) if previous is not None and message_ids is not None else None
            existing.payload = {**existing.payload, "message_ids": ids}
            existing.total_items = len(ids) if ids is not None else conversation.message_count
            db.flush()
            return existing
    job = BackgroundJob(
        id=uuid.uuid4(),
        job_type="conversation_derived_rebuild",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=len(message_ids) if message_ids is not None else conversation.message_count,
        payload={
            "conversation_id": str(conversation.id),
            "title": conversation.display_title,
            "rebuild_versions": rebuild_versions,
            "message_ids": [str(mid) for mid in message_ids] if message_ids is not None else None,
        },
        result={},
        idempotency_key=idempotency_key,
        owner_user_id=ownership_scope.owner_user_id,
    )
    db.add(job)
    db.flush()
    return job


def queue_toc_refresh(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    refresh_dialogue_index: bool,
    refresh_section_toc: bool,
    section_scope: str,
    idempotency_key: str | None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> BackgroundJob:
    conversation = get_owned(db, Conversation, conversation_id, ownership_scope)
    if conversation is None or conversation.deleted_at is not None:
        raise MessageEditError("Conversation not found.", 404)
    if not refresh_dialogue_index and not refresh_section_toc:
        raise MessageEditError("At least one TOC target must be selected.", 422)
    if section_scope not in {"current_conversation", "all_conversations"}:
        raise MessageEditError("Unsupported section TOC scope.", 422)
    if idempotency_key:
        existing = (
            db.query(BackgroundJob)
            .filter(
                BackgroundJob.job_type == "toc_refresh",
                BackgroundJob.idempotency_key == idempotency_key,
                ownership_scope.predicate(BackgroundJob),
                BackgroundJob.status.in_((*ACTIVE_JOB_STATUSES, "committed")),
            )
            .order_by(BackgroundJob.created_at.desc())
            .first()
        )
        if existing is not None:
            return existing
    total_items = 1
    if refresh_section_toc and section_scope == "all_conversations":
        total_items = db.query(Conversation).filter(
            Conversation.deleted_at.is_(None),
            Conversation.status.in_(("active", "archived")),
            ownership_scope.predicate(Conversation),
        ).count()
    job = BackgroundJob(
        id=uuid.uuid4(),
        job_type="toc_refresh",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=total_items,
        payload={
            "conversation_id": str(conversation.id),
            "title": conversation.display_title,
            "refresh_dialogue_index": refresh_dialogue_index,
            "refresh_section_toc": refresh_section_toc,
            "section_scope": section_scope,
        },
        result={},
        idempotency_key=idempotency_key,
        owner_user_id=ownership_scope.owner_user_id,
    )
    db.add(job)
    db.flush()
    return job


def queue_attachment_derivative(
    db: Session,
    *,
    attachment_id: uuid.UUID,
    derivative_type: str,
    idempotency_key: str | None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> BackgroundJob:
    attachment = db.get(Attachment, attachment_id)
    if attachment is None or attachment.deleted_at is not None:
        raise MessageEditError("Attachment not found.", 404)
    conversation = get_owned(db, Conversation, attachment.conversation_id, ownership_scope)
    if conversation is None or conversation.deleted_at is not None:
        raise MessageEditError("Attachment not found.", 404)
    if idempotency_key:
        existing = (
            db.query(BackgroundJob)
            .filter(
                BackgroundJob.job_type == "attachment_derivative",
                BackgroundJob.idempotency_key == idempotency_key,
                ownership_scope.predicate(BackgroundJob),
                BackgroundJob.status.in_((*ACTIVE_JOB_STATUSES, "committed")),
            )
            .order_by(BackgroundJob.created_at.desc())
            .first()
        )
        if existing is not None:
            return existing
    job = BackgroundJob(
        id=uuid.uuid4(),
        job_type="attachment_derivative",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=1,
        payload={"attachment_id": str(attachment_id), "derivative_type": derivative_type},
        result={},
        idempotency_key=idempotency_key,
        owner_user_id=ownership_scope.owner_user_id,
    )
    db.add(job)
    db.flush()
    return job


def queue_offline_package(
    db: Session,
    *,
    scope: str,
    conversation_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    known_revisions: dict[uuid.UUID, int] | None,
    idempotency_key: str | None,
    include_assets: str = "all",
    change_base=None,
    subject_key: str = "local:default",
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> BackgroundJob:
    from app.services.offline_packages import OfflinePackageError, changed_conversations, select_conversations, target_revisions
    if scope != "conversation" or conversation_id is None or project_id is not None:
        raise OfflinePackageError("Server offline packages must target one conversation.", 422)
    conversations = select_conversations(
        db,
        scope=scope,
        conversation_id=conversation_id,
        project_id=project_id,
        ownership_scope=ownership_scope,
    )
    base_revisions = target_revisions(conversation_id, known_revisions)
    changes = None
    if change_base is not None:
        from app.services.offline_changes import ChangeRequest
        try:
            changes = ChangeRequest(change_base, subject_key, conversations[0], include_assets)
        except ValueError as exc:
            raise OfflinePackageError("OFFLINE_BASE_CHANGED", 409) from exc
    changed = conversations if changes else changed_conversations(conversations, base_revisions)
    if idempotency_key:
        if len(idempotency_key) > 200:
            raise OfflinePackageError("Idempotency key is too long.")
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            lock = int.from_bytes(hashlib.sha256(f"offline:{subject_key}:{idempotency_key}".encode()).digest()[:8], "big", signed=True)
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
        existing = (
            db.query(BackgroundJob)
            .filter(
                BackgroundJob.job_type == "offline_package",
                BackgroundJob.idempotency_key == idempotency_key,
                ownership_scope.predicate(BackgroundJob),
            )
            .order_by(BackgroundJob.created_at.desc())
            .first()
        )
        if existing is not None:
            expected = {"scope": scope, "conversation_id": str(conversation_id) if conversation_id else None,
                "project_id": str(project_id) if project_id else None,
                "known_revisions": {str(key): value for key, value in base_revisions.items()}, "include_assets": include_assets,
                "change_base": changes.receipt if changes else None}
            # Older receipts could include the entire device catalog. Only the
            # selected conversation's base version affects this download.
            previous = dict(existing.payload)
            previous["known_revisions"] = {
                key: value for key, value in (previous.get("known_revisions") or {}).items()
                if key == str(conversation_id)
            }
            if any(previous.get(key) != value for key, value in expected.items()):
                raise OfflinePackageError("Idempotency key was reused for a different download.", 409)
            return existing
    job = BackgroundJob(
        id=uuid.uuid4(),
        job_type="offline_package",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=len(changed),
        payload={
            "package_id": str(uuid.uuid4()),
            "scope": scope,
            "conversation_id": str(conversation_id) if conversation_id else None,
            "project_id": str(project_id) if project_id else None,
            "known_revisions": {str(key): value for key, value in base_revisions.items()},
            "include_assets": include_assets,
            **({"change_base": changes.receipt} if changes else {}),
            "subject_key": subject_key,
        },
        result={},
        idempotency_key=idempotency_key,
        owner_user_id=ownership_scope.owner_user_id,
    )
    db.add(job)
    db.flush()
    if changes:
        changes.stage(db, job)
    return job


def recover_stale_jobs(db: Session, stale_after_seconds: int) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale_after_seconds)
    jobs = (
        db.query(BackgroundJob)
        .filter(
            BackgroundJob.status.in_(("processing", "cancelling")),
            or_(BackgroundJob.heartbeat_at.is_(None), BackgroundJob.heartbeat_at < cutoff),
        )
        .order_by(BackgroundJob.heartbeat_at.asc().nullsfirst(), BackgroundJob.created_at, BackgroundJob.id)
        .limit(100)
        .with_for_update(skip_locked=True)
        .populate_existing()
        .all()
    )
    now = datetime.now(timezone.utc)
    recovered = 0
    for job in jobs:
        # A missing heartbeat is not permission to cancel a still-live writer.
        # PostgreSQL drops this transaction lease when its owning connection
        # dies; only then may a stale analysis be recovered.
        if job.job_type == "adaptive_import_analysis" and not _analysis_execution_lock(db, job.id):
            continue
        recovered += 1
        if job.job_type == "support_notification":
            from app.services.support_notifications import recover_notification
            recover_notification(db, job)
            continue
        if job.status == "cancelling":
            job.status = "cancelled"
            job.phase = "cancelled"
            job.heartbeat_at = now
            job.completed_at = now
            job.error_message = None
            _sync_adaptive_import_record_after_job(db, job, status="cancelled", now=now)
            structured_event(logger, logging.INFO, "background_job_cancelled", job_id=str(job.id), job_type=job.job_type)
            continue
        if job.attempt_count >= MAX_AUTOMATIC_ATTEMPTS:
            job.status = "failed"
            job.phase = "failed"
            job.heartbeat_at = now
            job.completed_at = now
            job.error_message = (
                f"Worker stopped before completing {MAX_AUTOMATIC_ATTEMPTS} times; "
                "automatic retries stopped."
            )
            _sync_adaptive_import_record_after_job(db, job, status="failed", now=now)
            structured_event(
                logger,
                logging.WARNING,
                "background_job_auto_retry_exhausted",
                job_id=str(job.id),
                job_type=job.job_type,
                attempt=job.attempt_count,
            )
            continue
        job.status = "queued"
        job.phase = "queued"
        job.queued_at = now
        job.started_at = None
        job.heartbeat_at = None
        job.error_message = "Previous worker stopped before completing; task requeued."
        structured_event(
            logger,
            logging.WARNING,
            "background_job_stale_recovered",
            job_id=str(job.id),
            job_type=job.job_type,
            attempt=job.attempt_count,
        )
    db.flush()
    return recovered


def _analysis_execution_lock(db: Session, job_id: uuid.UUID) -> bool:
    if db.get_bind().dialect.name != "postgresql":
        return True
    key = int.from_bytes(hashlib.sha256(b"chat-reader:analysis:" + job_id.bytes).digest()[:8], "big", signed=True)
    return bool(db.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key}).scalar())


def _version_checkpoint_payload(state=None):
    """Change only this worker's cursor, preserving concurrent control fields."""
    from sqlalchemy import JSON, literal
    from sqlalchemy.dialects.postgresql import JSONB

    current = BackgroundJob.payload.cast(JSONB)
    if state is None:
        return current.op("-")("version_checkpoint").cast(JSON)
    return current.op("||")(literal({"version_checkpoint": state}, type_=JSONB)).cast(JSON)


def _save_version_batch(db, job_id, execution, state, total, progress, check_turn):
    """Move a complete batch and its cursor together, under the original claim."""
    from sqlalchemy import select
    from app.models.import_record import ImportRecord
    from app.services.adaptive_import.resource_wait import eligible, scan_yields

    now = datetime.now(timezone.utc)
    business_progress(("rebuilding_versions", state["done"], total))
    other_due = False
    if check_turn:
        pending = select(BackgroundJob.id).where(
            BackgroundJob.status == "queued", eligible(BackgroundJob, now), BackgroundJob.id != job_id,
            or_(BackgroundJob.job_type != "content_noise_scan", ~scan_yields(BackgroundJob, now)),
        )
        imports = select(ImportRecord.id).where(ImportRecord.status == "queued", eligible(ImportRecord, now))
        other_due = db.scalar(select(or_(pending.exists(), imports.exists())))
    values = dict(
        payload=_version_checkpoint_payload(state), phase="rebuilding_versions",
        processed_items=state["done"], total_items=total, progress=progress,
        heartbeat_at=now, result={"progress_updated_at": now.isoformat()},
    )
    if other_due:
        # A voluntary turn is not a failed attempt. Preserve prior real failures.
        values.update(status="queued", queued_at=now, started_at=None, attempt_count=max(0, execution[0] - 1))
    db.execute(text("SET LOCAL lock_timeout = '1500ms'"))
    updated = db.query(BackgroundJob).filter(
        BackgroundJob.id == job_id, BackgroundJob.status == "processing",
        BackgroundJob.attempt_count == execution[0], BackgroundJob.started_at == execution[1],
        BackgroundJob.payload["execution_token"].as_string() == execution[2],
    ).update(values, synchronize_session=False)
    if updated != 1:
        raise BackgroundJobCancelled("Rebuild execution changed before checkpoint.")
    return other_due


def claim_next_job(
    db: Session,
    *,
    job_type: str | None = None,
    exclude_job_types: tuple[str, ...] = ("content_noise_scan",),
) -> uuid.UUID | None:
    from app.services.adaptive_import.resource_wait import eligible, finish_wait
    query = db.query(BackgroundJob).filter(BackgroundJob.status == "queued", eligible(BackgroundJob))
    if job_type is not None:
        query = query.filter(BackgroundJob.job_type == job_type)
    if exclude_job_types:
        query = query.filter(BackgroundJob.job_type.notin_(exclude_job_types))
    job = (
        query
        .order_by(BackgroundJob.queued_at.asc(), BackgroundJob.created_at.asc())
        .with_for_update(skip_locked=True)
        .first()
    )
    if job is None:
        return None
    now = datetime.now(timezone.utc)
    finish_wait(job, "result")
    job.status = "processing"
    job.phase = "validating"
    job.progress = max(job.progress, 1)
    job.started_at = now
    job.heartbeat_at = now
    job.error_message = None
    job.attempt_count += 1
    if job.job_type == "adaptive_import_analysis":
        job.payload = {**(job.payload or {}), "execution_token": uuid.uuid4().hex}
    db.flush()
    if job.job_type in SYSTEM_JOB_TYPES:
        sync_system_archive_record(db, job, status="RUNNING")
    # Capture the claim before COMMIT. A later read by the heartbeat/processor
    # must not accidentally adopt an intervening execution of the same job.
    db.info["claimed_background_execution"] = (
        job.attempt_count, job.started_at, (job.payload or {}).get("execution_token"),
    )
    structured_event(
        logger,
        logging.INFO,
        "background_job_started",
        job_id=str(job.id),
        job_type=job.job_type,
        attempt=job.attempt_count,
    )
    return job.id


def process_background_job(
    job_id: uuid.UUID,
    session_factory: sessionmaker = SessionLocal,
    *,
    expected_execution: tuple | None = None,
) -> None:
    execution = None

    def owns_execution(job) -> bool:
        return execution is not None and execution == (
            job.attempt_count, job.started_at, (job.payload or {}).get("execution_token"),
        )

    def progress_result(job, phase, progress, processed, total, result):
        meaningful = (job.phase, job.progress, job.processed_items, job.total_items) != (phase, progress, processed, total)
        if result and "indexed_documents" in result:
            meaningful |= result["indexed_documents"] != (job.result or {}).get("indexed_documents")
        value = dict(result if result is not None else job.result or {})
        if job.job_type == "adaptive_import_analysis" and result is not None:
            # Unit progress replaces the UI snapshot, but only a claim or a
            # deferral may update the durable retry count and wait duration.
            # The terminal write below publishes a fresh result without it.
            value.pop("resource_wait", None)
            if "resource_wait" in (job.result or {}):
                value["resource_wait"] = job.result["resource_wait"]
        if meaningful:
            value["progress_updated_at"] = datetime.now(timezone.utc).isoformat()
        elif (job.result or {}).get("progress_updated_at"):
            value["progress_updated_at"] = job.result["progress_updated_at"]
        return value

    def persist_report(
        phase: str,
        progress: int,
        processed: int,
        total: int,
        result: dict[str, object] | None = None,
    ) -> None:
        with session_factory() as progress_db:
            bound_worker_transaction(progress_db)
            job = progress_db.query(BackgroundJob).filter_by(id=job_id).with_for_update(skip_locked=True).one_or_none()
            if job is None:
                return
            if not owns_execution(job):
                raise BackgroundJobCancelled("Background execution was superseded.")
            if job.status in {"cancelling", "cancelled"}:
                raise BackgroundJobCancelled("Background job cancellation requested.")
            if job.status != "processing":
                raise RuntimeError(f"Background job is no longer processing ({job.status}).")
            updated = progress_db.query(BackgroundJob).filter(
                BackgroundJob.id == job_id, BackgroundJob.status == "processing",
                BackgroundJob.attempt_count == execution[0], BackgroundJob.started_at == execution[1],
                BackgroundJob.payload["execution_token"].as_string() == execution[2],
            ).update({
                BackgroundJob.result: progress_result(job, phase, progress, processed, total, result),
                BackgroundJob.phase: phase, BackgroundJob.progress: max(0, min(progress, 99)),
                BackgroundJob.processed_items: processed, BackgroundJob.total_items: total,
                BackgroundJob.heartbeat_at: datetime.now(timezone.utc),
            }, synchronize_session=False)
            if updated != 1:
                raise BackgroundJobCancelled("Background execution changed before progress publication.")
            progress_db.commit()

    try:
        from app.services.processing_quotas import job_processing_policy
        with session_factory() as db, job_processing_policy(db, BackgroundJob, job_id):
            job = db.get(BackgroundJob, job_id)
            if job is None:
                return
            execution = (job.attempt_count, job.started_at, (job.payload or {}).get("execution_token"))
            if expected_execution is not None and execution != expected_execution:
                return
            if job.job_type == "adaptive_import_analysis" and not _analysis_execution_lock(db, job.id):
                return
            if job.status in {"cancelling", "cancelled"}:
                if job.status == "cancelling":
                    now = datetime.now(timezone.utc)
                    job.status = "cancelled"
                    job.phase = "cancelled"
                    job.heartbeat_at = now
                    job.completed_at = now
                    job.error_message = None
                    if job.job_type in SYSTEM_JOB_TYPES:
                        sync_system_archive_record(db, job, status="CANCELLED")
                    _sync_adaptive_import_record_after_job(db, job, status="cancelled", now=now)
                    db.commit()
                if job.status == "cancelled":
                    _cleanup_terminal_replacement(db, job)
                return
            if job.status != "processing":
                return
            payload = job.payload or {}
            job_scope = OwnershipScope(
                job.owner_user_id,
                include_legacy_unowned=job.owner_user_id is None or (
                    job.job_type in {"conversation_export", "conversation_batch_export"}
                    and payload.get("include_legacy_unowned") is True
                ),
            )
            is_sqlite = db.get_bind().dialect.name == "sqlite"
            attachment_bundle_job = (
                job.job_type == "conversation_export"
                and payload.get("export_format") in {"markdown_bundle", "canjson_bundle"}
            )
            archive_restore = job.job_type in {"personal_archive_restore", "system_archive_restore"}
            coalesce_package_progress = (
                db.get_bind().dialect.name == "postgresql"
                and (job.job_type in {"offline_package", "attachment_batch_download", "conversation_merge", "conversation_split"}
                     or attachment_bundle_job or archive_restore)
                and expected_execution is not None
            )
            package_progress_published_at: float | None = None
            merge_progress_published_at: float | None = None
            offline_phase_started_at: float | None = None
            offline_phase_name: str | None = None
            offline_phase_durations: dict[str, float] = {}
            account_asset_cleanup_keys: list[str] = []

            def track_offline_phase(phase: str) -> None:
                nonlocal offline_phase_started_at, offline_phase_name
                if job.job_type != "offline_package":
                    return
                now = time.perf_counter()
                if offline_phase_name is not None and offline_phase_started_at is not None and phase != offline_phase_name:
                    offline_phase_durations[offline_phase_name] = offline_phase_durations.get(offline_phase_name, 0.0) + max(0.0, now - offline_phase_started_at)
                if phase != offline_phase_name:
                    offline_phase_name = phase
                    offline_phase_started_at = now

            def finish_offline_phase() -> None:
                nonlocal offline_phase_started_at, offline_phase_name
                if job.job_type != "offline_package" or offline_phase_name is None or offline_phase_started_at is None:
                    return
                elapsed = max(0.0, time.perf_counter() - offline_phase_started_at)
                offline_phase_durations[offline_phase_name] = offline_phase_durations.get(offline_phase_name, 0.0) + elapsed
                offline_phase_started_at = None
                offline_phase_name = None

            def report(
                phase: str,
                progress: int,
                processed: int,
                total: int,
                result: dict[str, object] | None = None,
            ) -> None:
                nonlocal package_progress_published_at, merge_progress_published_at
                track_offline_phase(phase)
                signature = (phase, progress, processed, total)
                indexing = phase == "search" and result is not None and "indexed_documents" in result
                business_progress((*signature, result["indexed_documents"]) if indexing else signature)
                if not is_sqlite:
                    if indexing and expected_execution is not None:
                        now = time.monotonic()
                        if merge_progress_published_at is not None and now - merge_progress_published_at < 1:
                            return
                        merge_progress_published_at = now
                    if coalesce_package_progress:
                        if attachment_bundle_job and phase == "publishing" and progress == 98:
                            # The staged archive is complete. Even when its
                            # progress snapshot is sampled out, check current
                            # ownership before publishing the file. The final
                            # transaction still fences the canonical result.
                            db.refresh(job)
                            if job.status != "processing" or not owns_execution(job):
                                raise BackgroundJobCancelled("Attachment export claim changed.")
                        now = time.monotonic()
                        if (
                            result is None
                            and package_progress_published_at is not None
                            and now - package_progress_published_at < 1.0
                        ):
                            # A short ZIP can finish before the next sampled
                            # progress write. Check the claim before the writer
                            # publishes its staged file even in that window.
                            if job.job_type == "attachment_batch_download" and phase == "assets" and processed == total:
                                db.refresh(job)
                                if job.status != "processing" or not owns_execution(job):
                                    raise BackgroundJobCancelled("Attachment download claim changed.")
                            return
                        # Only the optional UI snapshot is sampled. Every
                        # checkpoint/stop check above and the final commit fence
                        # remain. Failed/skipped attempts also bound SQL load;
                        # phase changes do not extend the sampling window.
                        package_progress_published_at = now
                    try:
                        persist_report(phase, progress, processed, total, result)
                    except SQLAlchemyError:
                        # Optional publication is not the canonical outcome.
                        logger.warning("background_progress_unavailable")
                    return
                if job.status in {"cancelling", "cancelled"}:
                    raise BackgroundJobCancelled("Background job cancellation requested.")
                if job.status != "processing":
                    raise RuntimeError(f"Background job is no longer processing ({job.status}).")
                job.result = progress_result(job, phase, progress, processed, total, result)
                job.phase = phase
                job.progress = max(0, min(progress, 99))
                job.processed_items = processed
                job.total_items = total
                job.heartbeat_at = datetime.now(timezone.utc)

            report("validating", 5, 0, job.total_items)
            if job.job_type == "conversation_merge":
                from app.services.editing.message_edit_service import merge_conversations
                conversation_ids = [uuid.UUID(value) for value in payload.get("conversation_ids", [])]
                project_value = payload.get("project_id")
                project_id = uuid.UUID(project_value) if project_value else None
                accepted_limit = payload.get("accepted_message_limit")
                merge_scope = job_scope
                if payload.get("include_legacy_unowned") is True:
                    merge_scope = OwnershipScope(job.owner_user_id, include_legacy_unowned=True)
                if accepted_limit is not None:
                    current_count = _merge_source_count(db, conversation_ids, merge_scope)
                    if current_count > accepted_limit:
                        raise MessageEditError("Merge sources grew beyond the limit accepted at submission; submit again.", 422)
                # Counts are search documents, not more messages copied. Publish
                # only after a real bounded write; never heartbeat a blocked SQL.
                copied_at_search = job.total_items

                def index_progress(count):
                    report("search", 88, copied_at_search, copied_at_search, {"indexed_documents": count})

                def merge_report(phase, percent, processed, total):
                    nonlocal copied_at_search
                    if phase == "search":
                        copied_at_search = total
                    report(phase, percent, processed, total)

                result = merge_conversations(
                    db=db,
                    conversation_ids=conversation_ids,
                    title=payload.get("title"),
                    project_id=project_id,
                    progress_callback=merge_report,
                    index_progress=index_progress,
                    ownership_scope=merge_scope,
                )
                if accepted_limit is not None and result.message_count > accepted_limit:
                    raise MessageEditError("Merge sources grew beyond the accepted limit; submit again.", 422)
                job_result = {
                    "conversation_ids": [str(result.conversation.id)],
                    "conversation_id": str(result.conversation.id),
                    "source_conversation_ids": [str(value) for value in conversation_ids],
                    "title": result.conversation.display_title,
                    "message_count": result.message_count,
                    "attachment_recovery": result.attachment_recovery,
                }
                processed_items = result.message_count
                report("publishing", 99, processed_items, processed_items)
            elif job.job_type == "conversation_split":
                from app.services.editing.split_jobs import process_split

                job_result = process_split(db, job, job_scope, report)
                processed_items = job_result["message_count"]
                report("publishing", 99, processed_items, processed_items)
            elif job.job_type in PERSONAL_JOB_TYPES:
                from app.services.exporting.archive_jobs import process_personal_archive_job
                job_result = process_personal_archive_job(db, job, report)
                processed_items = int((job_result.get("counts") or {}).get("conversations", job.total_items))
                report("publishing", 99, processed_items, processed_items)
            elif job.job_type in {"system_archive_preflight", "system_archive_restore"}:
                from app.services.exporting.system_archive_jobs import process_system_archive_job
                job_result = process_system_archive_job(db, job, report)
                processed_items = int((job_result.get("counts") or {}).get("conversations", 0))
                report("publishing", 99, processed_items, processed_items)
            elif job.job_type == "system_archive_export":
                from app.services.exporting.system_archive import create_system_archive
                artifact = create_system_archive(
                    db,
                    job_id=job.id,
                    include_archived=bool(payload.get("include_archived", True)),
                    progress_callback=report,
                )
                job_result = {
                    "artifact_id": str(artifact.id),
                    "filename": artifact.filename,
                    "byte_size": artifact.byte_size,
                    "download_url": f"/api/exports/{artifact.id}/download",
                    "expires_at": artifact.expires_at.isoformat(),
                    **artifact.archive_summary,
                }
                processed_items = job.total_items
            elif job.job_type == "conversation_batch_export":
                from app.services.exporting.conversation_batch import create_conversation_batch_export
                artifact = create_conversation_batch_export(db, job=job, ownership_scope=job_scope, progress_callback=report)
                job_result = {"artifact_id": str(artifact.id), "filename": artifact.filename,
                    "byte_size": artifact.byte_size, "download_url": f"/api/exports/{artifact.id}/download",
                    "expires_at": artifact.expires_at.isoformat(), "conversation_count": len(payload["conversation_ids"])}
                processed_items = len(payload["conversation_ids"])
            elif job.job_type == "conversation_export":
                conversation_id = uuid.UUID(payload["conversation_id"])
                if payload.get("export_format") in {"markdown_v2", "canjson_v2"}:
                    from app.services.exporting.plain_export import create_plain_export
                    artifact = create_plain_export(db, job=job, ownership_scope=job_scope, progress_callback=report)
                elif payload.get("export_format") == "context_package":
                    from app.services.exporting.context_package import create_context_package
                    artifact = create_context_package(
                        db,
                        ownership_scope=job_scope,
                        conversation_id=conversation_id,
                        job_id=job.id,
                        scope_kind=str(payload.get("context_scope") or "full_conversation"),
                        include_attachments=payload.get("context_attachment_policy", "include") == "include",
                        include_continuation=payload.get("continuation_policy", "auto") == "auto",
                        split=bool(payload.get("context_split")),
                        excluded_attachment_ids=payload.get("context_excluded_attachment_ids", []),
                        start_message_id=(
                            uuid.UUID(str(payload["start_message_id"]))
                            if payload.get("start_message_id")
                            else None
                        ),
                        progress_callback=report,
                        subject_key=str(payload.get("subject_key") or (str(job.owner_user_id) if job.owner_user_id else "local:default")),
                    )
                elif payload.get("export_format") in {"markdown_bundle", "canjson_bundle"}:
                    from app.schemas.export import ExportOptions
                    from app.services.exporting.attachment_bundle import create_attachment_bundle, MARKDOWN_BUNDLE_FORMAT, CANJSON_BUNDLE_FORMAT
                    export_format = str(payload.get("export_format"))
                    artifact = create_attachment_bundle(
                        db,
                        conversation_id=conversation_id,
                        job_id=job.id,
                        ownership_scope=job_scope,
                        bundle_format=(
                            MARKDOWN_BUNDLE_FORMAT
                            if export_format == "markdown_bundle"
                            else CANJSON_BUNDLE_FORMAT
                        ),
                        options=ExportOptions(
                            format="markdown_v2" if export_format == "markdown_bundle" else "canjson_v2",
                            message_ids=[],
                            include_metadata=bool(payload.get("include_metadata", True)),
                            include_description=bool(payload.get("include_description")),
                            include_annotations=bool(payload.get("include_annotations")),
                            include_notebook=bool(payload.get("include_notebook")),
                            include_source_refs=bool(payload.get("include_source_refs", True)),
                        ),
                        progress_callback=report,
                    )
                else:
                    raise MessageEditError("Unsupported conversation export format.", 422)
                job_result = {
                    "conversation_id": str(conversation_id),
                    "artifact_id": str(artifact.id),
                    "filename": artifact.filename,
                    "byte_size": artifact.byte_size,
                    "download_url": f"/api/exports/{artifact.id}/download",
                }
                if payload.get("export_format") == "context_package":
                    job_result["context_delivery"] = artifact.context_delivery
                processed_items = job.total_items
            elif job.job_type == "conversation_auto_clean":
                from app.services.editing.message_edit_service import auto_clean_conversation
                conversation_id = uuid.UUID(payload["conversation_id"])
                result = auto_clean_conversation(db, conversation_id, progress_callback=report)
                job_result = {
                    "conversation_id": str(conversation_id),
                    "conversation_ids": [str(conversation_id)],
                    "scanned_messages": result.scanned_messages,
                    "cleaned_messages": result.cleaned_messages,
                }
                processed_items = result.scanned_messages
            elif job.job_type == "conversation_batch_delete":
                conversation_ids = [uuid.UUID(value) for value in payload.get("conversation_ids", [])]
                prior_result = job.result or {}
                succeeded_ids = [str(value) for value in prior_result.get("deleted_ids", [])]
                failed = [
                    {"id": str(item.get("id")), "error": str(item.get("error"))}
                    for item in prior_result.get("failed", [])
                    if isinstance(item, dict) and item.get("id")
                ]
                total = len(conversation_ids)
                next_index = max(0, min(int(payload.get("next_index", 0)), total))
                if next_index >= total:
                    job_result = {"deleted_ids": succeeded_ids, "failed": failed}
                    processed_items = total
                else:
                    # Complete one conversation per worker turn. This keeps the
                    # single worker responsive to imports and interactive jobs,
                    # while preserving the requested top-to-bottom order.
                    index = next_index + 1
                    conversation_id = conversation_ids[next_index]
                    report(
                        "deleting",
                        int(next_index * 100 / max(total, 1)),
                        next_index,
                        total,
                        {"deleted_ids": succeeded_ids, "failed": failed},
                    )
                    last_error: Exception | None = None
                    for _attempt in range(2):
                        try:
                            job_scope = OwnershipScope(
                                job.owner_user_id,
                                include_legacy_unowned=job.owner_user_id is None,
                            )
                            if get_owned(db, Conversation, conversation_id, job_scope) is None:
                                raise LookupError("Conversation not found.")
                            # Keep the stable two-argument internal deletion
                            # seam after the ownership guard; worker tests and
                            # retry instrumentation wrap this function.
                            delete_conversation_record(db, conversation_id)
                            succeeded_ids.append(str(conversation_id))
                            last_error = None
                            break
                        except LookupError:
                            db.rollback()
                            # A concurrent delete already reached the desired
                            # terminal state, so treat it as idempotent success.
                            succeeded_ids.append(str(conversation_id))
                            last_error = None
                            break
                        except Exception as exc:
                            db.rollback()
                            last_error = exc
                    if last_error is not None:
                        structured_event(
                            logger, logging.WARNING, "conversation_delete_failed",
                            job_id=str(job_id), error_class=type(last_error).__name__,
                        )
                        failed.append({"id": str(conversation_id), "error": "CONVERSATION_DELETE_FAILED"})
                    next_index = index
                    result = {"deleted_ids": succeeded_ids, "failed": failed}
                    if next_index < total:
                        # Requeue at the item boundary. A cancellation arriving
                        # during the delete is observed here and cannot start the
                        # following item.
                        now = datetime.now(timezone.utc)
                        updated = (
                            db.query(BackgroundJob)
                            .filter(BackgroundJob.id == job.id, BackgroundJob.status == "processing")
                            .update(
                                {
                                    BackgroundJob.payload: {**payload, "next_index": next_index},
                                    BackgroundJob.result: result,
                                    BackgroundJob.status: "queued",
                                    BackgroundJob.phase: "deleting",
                                    BackgroundJob.progress: int(next_index * 100 / max(total, 1)),
                                    BackgroundJob.processed_items: next_index,
                                    BackgroundJob.total_items: total,
                                    BackgroundJob.queued_at: now,
                                    BackgroundJob.started_at: None,
                                    BackgroundJob.heartbeat_at: now,
                                    BackgroundJob.attempt_count: 0,
                                    BackgroundJob.error_message: None,
                                },
                                synchronize_session=False,
                            )
                        )
                        if updated != 1:
                            db.refresh(job)
                        if updated != 1 and job.status in {"cancelling", "cancelled"}:
                            now = datetime.now(timezone.utc)
                            job.status = "cancelled"
                            job.phase = "cancelled"
                            job.progress = int(next_index * 100 / max(total, 1))
                            job.processed_items = next_index
                            job.result = result
                            job.heartbeat_at = now
                            job.completed_at = now
                            db.commit()
                            return
                        if updated != 1:
                            raise BackgroundJobCancelled("Background job state changed before requeue.")
                        db.commit()
                        return
                    job_result = result
                    processed_items = total
            elif job.job_type == "content_noise_scan":
                from app.models.content_cleanup import ContentCleanupScan

                scan_id = uuid.UUID(str(payload["scan_id"]))
                result = process_scan_chunk(db, scan_id)
                if not bool(result.get("done")):
                    scan_payload = dict(payload)
                    scan = db.get(ContentCleanupScan, scan_id)
                    scan_payload["cursor_message_id"] = str(scan.cursor_message_id) if scan and scan.cursor_message_id else None
                    # Cancellation may arrive while this chunk is inspecting text.
                    # Publish its cursor and requeue only if this worker still owns
                    # processing. A lost race rolls the whole chunk back.
                    now = datetime.now(timezone.utc)
                    updated = db.query(BackgroundJob).filter(
                        BackgroundJob.id == job_id, BackgroundJob.status == "processing",
                        BackgroundJob.attempt_count == execution[0], BackgroundJob.started_at == execution[1],
                        BackgroundJob.payload["execution_token"].as_string() == execution[2],
                    ).update({
                        "payload": scan_payload, "status": "queued", "phase": "scanning",
                        "progress": min(99, int(result.get("processed", 0) * 100 / max(int(result.get("total", 1)), 1))),
                        "processed_items": int(result.get("processed", 0)), "total_items": int(result.get("total", 0)),
                        "queued_at": now, "started_at": None, "heartbeat_at": now, "attempt_count": 0, "error_message": None,
                    }, synchronize_session=False)
                    if updated != 1:
                        raise BackgroundJobCancelled("Noise scan cancellation won the requeue race.")
                    db.commit()
                    return
                job_result = {
                    "scan_id": str(scan_id),
                    "occurrence_count": int(result.get("occurrences", 0)),
                }
                processed_items = int(result.get("processed", 0))
            elif job.job_type == "adaptive_import_analysis":
                from app.models.import_record import ImportRecord
                from app.services.adaptive_import.service import analyze_initial_session, rebuild_session_preview

                import_id = uuid.UUID(str(payload["import_id"]))
                import_record = db.get(ImportRecord, import_id)
                if (
                    import_record is None
                    or import_record.owner_user_id != job.owner_user_id
                    or import_record.source_profile != "adaptive_json_markdown"
                    or str((import_record.analysis_summary or {}).get("analysis_task_id")) != str(job.id)
                ):
                    raise ValueError("The staged import session is no longer available.")
                if import_record.session_state == "CANCELED":
                    raise BackgroundJobCancelled("Import analysis was cancelled.")

                from app.services.uploads import reserve_analysis_before_writes
                reserve_analysis_before_writes(db)
                import_record.status = "analyzing"
                import_record.phase = "analyzing"
                import_record.session_state = "ANALYZING"
                import_record.started_at = datetime.now(timezone.utc)
                import_record.heartbeat_at = datetime.now(timezone.utc)
                db.flush()
                report("analyzing", 5, 0, max(import_record.file_count, 1))

                unit_progress_seen = False

                def report_analysis_progress(processed: int, total: int) -> None:
                    if unit_progress_seen:
                        return
                    progress = 10 + int(80 * processed / max(total, 1))
                    import_record.progress = min(progress, 95)
                    import_record.phase = "analyzing"
                    import_record.heartbeat_at = datetime.now(timezone.utc)
                    report("analyzing", progress, processed, total)

                from app.services.adaptive_import.operations import operation_admission
                from app.services.adaptive_import.memory_budget import control_checkpoints, unit_progress_reporting
                last_control_check = 0.0

                def report_unit(stage, index, total, completed):
                    nonlocal unit_progress_seen
                    unit_progress_seen = True
                    start, span = {"archives": (5, 15), "recognition": (20, 25),
                                   "validation": (45, 25), "draft": (70, 25)}[stage]
                    processed = index if completed else index - 1
                    progress = start + int(span * processed / max(1, total))
                    report("analyzing", progress, processed, total, {
                        "analysis_progress": {"stage": stage, "unit_index": index,
                                              "unit_total": total, "completed": completed},
                    })

                def check_analysis_control():
                    nonlocal last_control_check
                    now = time.monotonic()
                    if now - last_control_check < 0.25:
                        return
                    last_control_check = now
                    if is_sqlite:
                        if job.status in {"cancelling", "cancelled"}:
                            raise BackgroundJobCancelled("Import analysis stop requested.")
                        return
                    with session_factory() as control_db:
                        state = control_db.query(
                            BackgroundJob.status, BackgroundJob.attempt_count, BackgroundJob.started_at,
                            BackgroundJob.payload["execution_token"].as_string(),
                        ).filter(BackgroundJob.id == job_id).first()
                    if state is None or state[0] != "processing" or tuple(state[1:]) != execution:
                        raise BackgroundJobCancelled("Import analysis stop requested or superseded.")

                from app.services.adaptive_import.analysis_output import analysis_output
                with (analysis_output(db, import_record), control_checkpoints(check_analysis_control),
                      unit_progress_reporting(report_unit), operation_admission(db, import_record, payload)):
                    operation_result = None
                    if payload.get("operation"):
                        from app.services.adaptive_import.operations import execute_operation
                        operation_result = execute_operation(db, import_record, payload)
                    elif payload.get("resume_session"):
                        from app.services.adaptive_import.service import resume_retained_analysis
                        resume_retained_analysis(
                            db, import_record, previous_state=payload.get("previous_state", "COLLECTING"),
                            progress_callback=report_analysis_progress,
                        )
                    else:
                        analyze = rebuild_session_preview if payload.get("rebuild_preview") else analyze_initial_session
                        analyze(db, import_record, progress_callback=report_analysis_progress)
                import_record.heartbeat_at = datetime.now(timezone.utc)
                import_record.completed_at = datetime.now(timezone.utc)
                if import_record.session_state == "FAILED":
                    import_record.status = "failed"
                    import_record.phase = "analysis_failed"
                job_result = {
                    "import_id": str(import_record.id),
                    "state": import_record.session_state,
                    "file_count": import_record.file_count,
                    "group_count": len(import_record.input_groups),
                    "family_count": len(import_record.structure_families),
                    "conversation_count": int((import_record.draft_summary or {}).get("conversation_count") or 0),
                    "message_count": int((import_record.draft_summary or {}).get("message_count") or 0),
                    **({"operation_result": operation_result} if operation_result is not None else {}),
                }
                analysis_failure = (import_record.analysis_summary or {}).get("failure")
                if isinstance(analysis_failure, dict):
                    job_result["failure"] = analysis_failure
                processed_items = len(import_record.input_groups)
                report("publishing", 99, processed_items, max(processed_items, 1), job_result)
            elif job.job_type == "conversation_derived_rebuild":
                conversation_id = uuid.UUID(payload["conversation_id"])
                if get_owned(db, Conversation, conversation_id, job_scope) is None:
                    raise ValueError("Conversation not found.")
                rebuild_versions = bool(payload.get("rebuild_versions", True))

                def save_batch(state, total, progress, check_turn):
                    return _save_version_batch(db, job_id, execution, state, total, progress, check_turn)

                result = rebuild_conversation_derived_data(
                    db,
                    conversation_id,
                    progress_callback=report,
                    rebuild_versions=rebuild_versions,
                    message_ids=[uuid.UUID(value) for value in payload["message_ids"]] if payload.get("message_ids") is not None else None,
                    commit_batches=True,
                    resume=payload.get("version_checkpoint"),
                    save_batch=save_batch if rebuild_versions and db.get_bind().dialect.name == "postgresql" else None,
                )
                if result is None:
                    return  # The last committed batch durably returned the job to the queue.
                job_result = {
                    "conversation_id": str(conversation_id),
                    "conversation_ids": [str(conversation_id)],
                    "rebuilt_versions": result.rebuilt_versions,
                    "rebuilt_blocks": result.rebuilt_blocks,
                    "indexed_messages": result.indexed_messages,
                    "rebuild_scope": "messages" if payload.get("message_ids") is not None else "conversation",
                    "stage_ms": result.stage_ms,
                }
                processed_items = result.indexed_messages
            elif job.job_type == "toc_refresh":
                from app.services.toc.toc_refresh import refresh_toc_data
                conversation_id = uuid.UUID(payload["conversation_id"])
                result = refresh_toc_data(
                    db,
                    conversation_id,
                    refresh_dialogue_index=bool(payload.get("refresh_dialogue_index", True)),
                    refresh_section_toc=bool(payload.get("refresh_section_toc", True)),
                    section_scope=str(payload.get("section_scope") or "current_conversation"),
                    ownership_scope=job_scope,
                    progress_callback=report,
                )
                job_result = {
                    "conversation_id": str(conversation_id),
                    "conversation_ids": [str(conversation_id)],
                    "refresh_dialogue_index": result.refresh_dialogue_index,
                    "refresh_section_toc": result.refresh_section_toc,
                    "section_scope": result.section_scope,
                    "dialogue_message_count": result.dialogue_message_count,
                    "section_conversation_count": result.section_conversation_count,
                    "heading_count": result.heading_count,
                }
                processed_items = max(result.section_conversation_count, 1)
            elif job.job_type == "offline_package":
                from app.services.offline_packages import build_offline_package
                package = build_offline_package(
                    db,
                    job_id=job.id,
                    package_id=uuid.UUID(payload["package_id"]),
                    scope=str(payload["scope"]),
                    conversation_id=uuid.UUID(payload["conversation_id"]) if payload.get("conversation_id") else None,
                    project_id=uuid.UUID(payload["project_id"]) if payload.get("project_id") else None,
                    known_revisions={
                        uuid.UUID(key): int(value)
                        for key, value in dict(payload.get("known_revisions") or {}).items()
                    },
                    include_assets=str(payload.get("include_assets") or "all"),
                    change_base=payload.get("change_base"),
                    progress_callback=report,
                    subject_key=str(
                        payload.get("subject_key")
                        or (str(job.owner_user_id) if job.owner_user_id else "local:default")
                    ),
                    ownership_scope=job_scope,
                )
                finish_offline_phase()
                job_result = {
                    "package_id": str(package.id),
                    "filename": package.filename,
                    "byte_size": package.byte_size,
                    "offline_member_sizes": list(package._member_sizes),
                    "sha256": package.sha256,
                    "conversation_count": package.conversation_count,
                    "download_url": f"/api/offline/packages/{package.id}/download",
                    "phase_durations_ms": {
                        phase: round(duration * 1000, 1)
                        for phase, duration in offline_phase_durations.items()
                    },
                }
                processed_items = package.conversation_count
            elif job.job_type == "attachment_batch_download":
                from app.services.exporting.attachment_download import create_attachment_download
                conversation_id = uuid.UUID(payload["conversation_id"])
                attachment_ids = [uuid.UUID(value) for value in payload.get("attachment_ids", [])]
                artifact = create_attachment_download(
                    db,
                    conversation_id=conversation_id,
                    attachment_ids=attachment_ids,
                    job_id=job.id,
                    progress_callback=report,
                )
                job_result = {
                    "conversation_id": str(conversation_id),
                    "artifact_id": str(artifact.id),
                    "filename": artifact.filename,
                    "byte_size": artifact.byte_size,
                    "download_url": f"/api/exports/{artifact.id}/download",
                }
                processed_items = len(attachment_ids)
            elif job.job_type == "attachment_derivative":
                from app.services.assets.derivatives import build_asset_derivative
                derivative = build_asset_derivative(
                    db,
                    attachment_id=uuid.UUID(payload["attachment_id"]),
                    derivative_type=str(payload["derivative_type"]),
                )
                job_result = {
                    "attachment_id": payload["attachment_id"],
                    "derivative_id": str(derivative.id),
                    "derivative_type": derivative.derivative_type,
                }
                processed_items = 1
            elif job.job_type == "support_notification":
                from app.services.support_notifications import process_notification
                job_result = process_notification(db, job)
                processed_items = 1
            elif job.job_type == "context_return":
                from app.services.context_return_jobs import process_context_return
                from app.services.continuation_candidates import ContinuationError
                try:
                    job_result = process_context_return(db, job, job_scope, report)
                except (ContinuationError, BackgroundJobCancelled):
                    raise
                except Exception:
                    raise ValueError("CONTEXT_RETURN_FAILED") from None
                processed_items = 1
            elif job.job_type == "context_validation":
                # Queued jobs from the superseded workflow must not create receipts.
                raise ValueError("CONTEXT_VALIDATION_RETIRED")
            elif job.job_type == "personal_search_backfill":
                from app.services.search.personal_content_indexer import sync_personal_content
                after = uuid.UUID(payload["after_conversation_id"]) if payload.get("after_conversation_id") else None
                processed_items = int(payload.get("indexed_conversations", 0))
                candidates = db.query(Conversation.id).filter(Conversation.deleted_at.is_(None))
                if after is not None:
                    candidates = candidates.filter(Conversation.id > after)
                ids = [row[0] for row in candidates.order_by(Conversation.id).limit(100)]
                deadline = time.monotonic() + 2
                for conversation_id in ids:
                    conversation = db.query(Conversation).filter_by(id=conversation_id).with_for_update().first()
                    if conversation is not None:
                        sync_personal_content(db, conversation)
                    processed_items += 1
                    after = conversation_id
                    payload = {**payload, "after_conversation_id": str(after), "indexed_conversations": processed_items}
                    # Index and checkpoint commit together, including a retry after
                    # process death. Cursor movement is not inferred from progress.
                    job.payload = payload
                    job.processed_items = processed_items
                    db.commit()
                    if processed_items % 25 == 0:
                        report("indexing", 50, processed_items, processed_items)
                    if time.monotonic() >= deadline:
                        break
                more = after is not None and db.query(Conversation.id).filter(
                    Conversation.deleted_at.is_(None), Conversation.id > after,
                ).first() is not None
                if more:
                    # Cooperatively yield to queued user operations; retain the
                    # one-worker architecture and reset attempts for the new chunk.
                    now = datetime.now(timezone.utc)
                    updated = db.query(BackgroundJob).filter(
                        BackgroundJob.id == job.id, BackgroundJob.status == "processing",
                    ).update({
                        BackgroundJob.status: "queued", BackgroundJob.phase: "indexing",
                        BackgroundJob.progress: 50, BackgroundJob.queued_at: now,
                        BackgroundJob.started_at: None, BackgroundJob.heartbeat_at: now,
                        BackgroundJob.attempt_count: 0, BackgroundJob.error_message: None,
                    }, synchronize_session=False)
                    if updated != 1:
                        raise BackgroundJobCancelled("Background job state changed before requeue.")
                    db.commit()
                    return
                job_result = {"indexed_conversations": processed_items}
            elif job.job_type == "conversation_delete_cleanup":
                conversation_id = uuid.UUID(payload["conversation_id"])
                scope = OwnershipScope(job.owner_user_id, include_legacy_unowned=job.owner_user_id is None)
                if get_owned(db, Conversation, conversation_id, scope) is not None:
                    delete_conversation_record(db, conversation_id, scope)
                job_result = {"deleted": True}
                processed_items = 1
            elif job.job_type == "context_object_cleanup":
                from app.services.context_cleanup import cleanup_context_objects
                job_result = cleanup_context_objects(db, payload.get("keys", []), progress=report)
                processed_items = job.total_items
            elif job.job_type == "skill_object_cleanup":
                from app.services.skill_cleanup import cleanup_skill_objects
                job_result = cleanup_skill_objects(db, payload.get("keys", []), progress=report)
                processed_items = job.total_items
            elif job.job_type == "user_account_delete":
                target_user_id = uuid.UUID(str(payload["target_user_id"]))
                deletion_request_id = uuid.UUID(str(payload["deletion_request_id"]))
                report("deleting_account", 25, 0, max(job.total_items, 1))
                job_result, account_asset_cleanup_keys = execute_user_account_delete(
                    db,
                    job=job,
                    target_user_id=target_user_id,
                    deletion_request_id=deletion_request_id,
                )
                processed_items = job.total_items
            else:
                raise ValueError(f"Unsupported background job type: {job.job_type}")
            now = datetime.now(timezone.utc)
            if job.job_type == "offline_package":
                # Building/compressing the package does not consume its delivery window.
                package.created_at = now
            from app.services.export_retention import finalize_export_lifetime
            finalize_export_lifetime(db, job, job_result, now=now)
            committed_values = {
                "status": "committed",
                "phase": "completed",
                "progress": 100,
                "processed_items": processed_items,
                "result": {**job_result, **({"progress_updated_at": now.isoformat()} if job.job_type == "adaptive_import_analysis" else {})},
                "heartbeat_at": now,
                "completed_at": now,
                "error_message": None,
            }
            if job.job_type == "conversation_derived_rebuild":
                committed_values["total_items"] = processed_items
                if rebuild_versions and db.get_bind().dialect.name == "postgresql":
                    committed_values["payload"] = _version_checkpoint_payload()
            if job.job_type == "conversation_export":
                # Progress reports use a separate PostgreSQL session and may
                # count messages, assets, then one package. Do not pair a stale
                # in-memory message total with the final package total (e.g. 2/1).
                committed_values.update(processed_items=1, total_items=1)
            elif job.job_type == "personal_search_backfill" or archive_restore:
                # A restore may have last reported an asset or message count.
                # Its committed unit is conversations, even if the final
                # progress snapshot fell inside the supervisor's sample window.
                committed_values["total_items"] = processed_items
            superseded_ids = list(getattr(package, "_superseded_ids", [])) if job.job_type == "offline_package" else []
            if is_sqlite and job.job_type not in {"content_noise_scan", "adaptive_import_analysis"}:
                for key, value in committed_values.items():
                    setattr(job, key, value)
            else:
                updated = (
                    db.query(BackgroundJob)
                    .filter(
                        BackgroundJob.id == job_id, BackgroundJob.status == "processing",
                        BackgroundJob.attempt_count == execution[0], BackgroundJob.started_at == execution[1],
                        BackgroundJob.payload["execution_token"].as_string() == execution[2],
                    )
                    .update(committed_values, synchronize_session=False)
                )
                if updated != 1:
                    raise BackgroundJobCancelled("Background job cancellation won the publish race.")
            if job.job_type in SYSTEM_JOB_TYPES:
                sync_system_archive_record(db, job, result=job_result, status="COMPLETED")
            db.commit()
            if job.job_type in {"personal_archive_restore", "system_archive_restore"}:
                # The successful data restore and its durable source-release
                # intent commit together. Unlink now; bounded maintenance retries
                # if the process or filesystem prevents immediate reclamation.
                from app.services.exporting.archive_jobs import reclaim_archive_upload_now
                parent_id = (job_result or {}).get("parent_task_id") or (payload or {}).get("parent_task_id")
                if parent_id:
                    with session_factory() as cleanup_db:
                        parent = cleanup_db.get(BackgroundJob, uuid.UUID(str(parent_id)))
                        artifact_id = (parent.payload or {}).get("upload_artifact_id") if parent else None
                    if artifact_id:
                        reclaim_archive_upload_now(artifact_id, factory=session_factory)
            if job.job_type in {"system_archive_export", "personal_archive_export", "conversation_export", "conversation_batch_export", "attachment_batch_download"}:
                structured_event(logger, logging.INFO, "artifact_db_committed", category="export", job_id=str(job_id))
            elif job.job_type == "offline_package":
                structured_event(logger, logging.INFO, "artifact_db_committed", category="offline", job_id=str(job_id))
            structured_event(
                logger,
                logging.INFO,
                "background_job_committed",
                job_id=str(job_id),
                job_type=job.job_type,
                attempt=job.attempt_count,
            )
            if superseded_ids:
                from app.services.offline_download import reclaim_expired_offline_packages
                try:
                    reclaim_expired_offline_packages(
                        session_factory, Path(get_settings().offline_storage_dir),
                        superseded_ids=superseded_ids, unlinker=cleanup_committed_artifacts,
                    )
                except Exception as exc:
                    # Publication already committed. The periodic pass will retry.
                    structured_event(logger, logging.WARNING, "artifact_cleanup_failed",
                                     category="offline", error_class=type(exc).__name__)
            if account_asset_cleanup_keys:
                cleanup_deleted_account_assets(db, job_id)
    except BackgroundJobCancelled:
        structured_event(logger, logging.INFO, "background_job_cancelled", job_id=str(job_id))
        with session_factory() as db:
            bound_worker_transaction(db)
            job = db.query(BackgroundJob).filter_by(id=job_id).with_for_update(skip_locked=True).one_or_none()
            if job is not None and owns_execution(job) and job.status in {"processing", "cancelling"}:
                now = datetime.now(timezone.utc)
                job.status = "cancelled"
                job.phase = "cancelled"
                job.heartbeat_at = now
                job.completed_at = now
                job.error_message = None
                if job.job_type in SYSTEM_JOB_TYPES:
                    sync_system_archive_record(db, job, status="CANCELLED")
                _sync_adaptive_import_record_after_job(db, job, status="cancelled", now=now)
                db.commit()
                _cleanup_terminal_replacement(db, job)
    except Exception as exc:
        structured_event(
            logger,
            logging.ERROR,
            "background_job_failed",
            job_id=str(job_id),
            error_class=type(exc).__name__,
        )
        with session_factory() as db:
            bound_worker_transaction(db)
            job = db.query(BackgroundJob).filter_by(id=job_id).with_for_update(skip_locked=True).one_or_none()
            if job is not None and owns_execution(job):
                if job.status == "committed":
                    return
                if job.job_type == "adaptive_import_analysis" and job.status == "processing":
                    from app.models.import_record import ImportRecord
                    from app.services.adaptive_import.resource_wait import defer_resource
                    record = db.get(ImportRecord, uuid.UUID(str((job.payload or {})["import_id"])))
                    if record is not None and defer_resource(job, record, exc, stage="analysis"):
                        db.commit()
                        return
                if job.job_type == "support_notification":
                    from app.services.support_notifications import recover_notification
                    recover_notification(db, job)
                    db.commit()
                    return
                if job.job_type == "user_account_delete":
                    if job.status == "committed":
                        # Canonical deletion succeeded; durable cleanup remains
                        # retryable even if its subsequent checkpoint failed.
                        return
                    from app.services.user_deletion import mark_user_deletion_failed
                    mark_user_deletion_failed(db, job.id)
                now = datetime.now(timezone.utc)
                cancelled = job.status in {"cancelling", "cancelled"}
                job.status = "cancelled" if cancelled else "failed"
                job.phase = "cancelled" if cancelled else "failed"
                if job.job_type in {*PERSONAL_JOB_TYPES, *SYSTEM_JOB_TYPES}:
                    from app.services.exporting.archive_jobs import archive_job_error
                job.error_message = None if cancelled else "DELETION_FAILED" if job.job_type == "user_account_delete" else archive_job_error(exc) if job.job_type in {*PERSONAL_JOB_TYPES, *SYSTEM_JOB_TYPES} else _safe_error(exc)
                if not cancelled and job.job_type == "adaptive_import_analysis":
                    from app.services.task_errors import import_failure_from_exception
                    job.result = {
                        **(job.result or {}),
                        "failure": import_failure_from_exception(exc, stage="analysis"),
                    }
                if not cancelled and job.job_type == "offline_package":
                    from app.services.offline_continuation import OfflineDependencyError
                    if isinstance(exc, OfflineDependencyError):
                        job.result = {"offline_failure": exc.failure}
                job.heartbeat_at = now
                job.completed_at = now
                if job.job_type in SYSTEM_JOB_TYPES:
                    sync_system_archive_record(db, job, status="CANCELLED" if cancelled else "FAILED")
                _sync_adaptive_import_record_after_job(
                    db, job, status="cancelled" if cancelled else "failed", now=now,
                )
                db.commit()
                _cleanup_terminal_replacement(db, job)


def retry_background_job(job: BackgroundJob) -> BackgroundJob:
    if job.job_type == "support_notification":
        raise MessageEditError("Retry notification from its support request.", 409)
    cleanup_only = (job.job_type == "user_account_delete" and job.status in {"committed", "failed"}
                    and bool((job.payload or {}).get("account_cleanup_keys")))
    if job.status != "failed" and not cleanup_only:
        return job
    if job.job_type == "conversation_split" and job.error_message in SPLIT_RESELECT_ERRORS:
        raise MessageEditError("Review the source and destination and submit a new split.", 409, code=job.error_message)
    if job.job_type == "offline_package" and (job.payload or {}).get("change_base"):
        from app.services.offline_changes import validate_change_retry
        from app.services.offline_continuation import OfflineDependencyError
        db = object_session(job)
        if db is None:
            raise MessageEditError("OFFLINE_BASE_CHANGED", 409)
        db.refresh(job, with_for_update=True)
        if job.status != "failed":
            return job
        try:
            validate_change_retry(db, job, datetime.now(timezone.utc))
        except OfflineDependencyError as exc:
            raise MessageEditError("OFFLINE_BASE_CHANGED", 409) from exc
    if job.job_type == "context_return":
        from app.services.context_return_jobs import context_return_recovery
        db = object_session(job)
        if db is None:
            raise MessageEditError("CONTEXT_RETURN_UNAVAILABLE", 409)
        db.refresh(job, with_for_update=True)
        if job.status != "failed":
            return job
        recovery = context_return_recovery(db, job)
        if recovery["action"] != "retry":
            raise MessageEditError(recovery["reason"], 410 if recovery["reason"] == "CONTEXT_RETURN_EXPIRED" else 409)
    analysis_record = None
    if job.job_type == "adaptive_import_analysis" and (db := object_session(job)) is not None:
        from app.models.import_record import ImportRecord

        analysis_record = db.get(ImportRecord, uuid.UUID(str((job.payload or {}).get("import_id"))))
        if analysis_record is not None:
            # Re-read after acquiring the record lock: a source replacement
            # may have queued a new analysis while this old job was selected.
            db.refresh(analysis_record, with_for_update=True)
        if (
            analysis_record is None
            or analysis_record.owner_user_id != job.owner_user_id
            or analysis_record.session_state not in {"FAILED", "ANALYZING"}
            or str((analysis_record.analysis_summary or {}).get("analysis_task_id")) != str(job.id)
        ):
            raise MessageEditError("This import analysis can no longer be retried. Reopen the import session.", 409)
    now = datetime.now(timezone.utc)
    # Batch deletion commits each item's outcome together with next_index.
    # Resume that checkpoint without erasing its success/failure receipt or
    # silently forgetting an earlier failed item. Other retries start anew.
    cursor = (job.payload or {}).get("next_index")
    checkpoint = cursor if (
        job.job_type == "conversation_batch_delete"
        and isinstance(cursor, int) and not isinstance(cursor, bool)
        and 0 < cursor <= len((job.payload or {}).get("conversation_ids", []))
    ) else 0
    job.status = "queued"
    job.phase = "queued"
    job.progress = min(99, int(checkpoint * 100 / max(job.total_items, 1))) if checkpoint else 0
    job.processed_items = checkpoint
    if not cleanup_only and not checkpoint:
        job.result = {}
    job.error_message = None
    job.queued_at = now
    job.next_run_at = None
    job.started_at = None
    job.heartbeat_at = None
    job.completed_at = None
    job.attempt_count = 0
    if analysis_record is not None:
        analysis_record.status = "analyzing"
        analysis_record.phase = "queued"
        analysis_record.session_state = "ANALYZING"
        analysis_record.progress = 0
        analysis_record.started_at = None
        analysis_record.heartbeat_at = None
        analysis_record.completed_at = None
        analysis_record.error_message = None
        analysis_summary = dict(analysis_record.analysis_summary or {})
        analysis_summary.pop("failure", None)
        analysis_summary.pop("resource_wait", None)
        analysis_record.analysis_summary = analysis_summary
    if job.job_type in SYSTEM_JOB_TYPES and (db := object_session(job)) is not None:
        sync_system_archive_record(db, job, status="QUEUED")
    if job.job_type == "user_account_delete" and (db := object_session(job)) is not None:
        from app.services.user_deletion import mark_user_deletion_queued
        mark_user_deletion_queued(db, job)
    structured_event(logger, logging.INFO, "background_job_manual_retry", job_id=str(job.id), job_type=job.job_type)
    return job


def supports_job_cancellation(job: BackgroundJob, *, supervised=False) -> bool:
    # No artifact writer exists before claim. Once a download starts, only
    # its live execution control may order a stop against publication.
    return job.job_type in CANCELLABLE_JOB_TYPES or (
        job.job_type in DOWNLOAD_JOB_TYPES and (supervised or job.status in {"queued", "cancelled"})
    )


def request_background_job_cancellation(job: BackgroundJob, *, source_disposition: str | None = None) -> BackgroundJob:
    if not supports_job_cancellation(job):
        raise MessageEditError("This background task cannot be cancelled.", 409)
    now = datetime.now(timezone.utc)
    if source_disposition is not None and job.job_type != "adaptive_import_analysis":
        raise MessageEditError("Source retention applies only to import analysis.", 409)
    if job.status in {"cancelling", "cancelled"}:
        if source_disposition is not None and (job.payload or {}).get("source_disposition", "discard") != source_disposition:
            raise MessageEditError("The stop request already has a different source-retention choice. Check its result first.", 409)
        return job
    if job.status in {"queued", "processing"}:
        job.payload = {
            **(job.payload or {}),
            "cancellation_requested_at": now.isoformat(),
            **({"source_disposition": source_disposition} if source_disposition is not None else {}),
        }
    if job.status == "queued":
        job.status = "cancelled"
        job.phase = "cancelled"
        job.next_run_at = None
        job.heartbeat_at = now
        job.completed_at = now
        job.error_message = None
        if job.job_type in SYSTEM_JOB_TYPES and (db := object_session(job)) is not None:
            sync_system_archive_record(db, job, status="CANCELLED")
        return job
    if job.status == "processing":
        job.status = "cancelling"
        job.phase = "cancelling"
        job.heartbeat_at = now
        return job
    if job.status in {"cancelling", "cancelled"}:
        return job
    raise MessageEditError("This background task can no longer be cancelled.", 409)


def _safe_error(exc: Exception) -> str:
    from app.services.account_storage import StorageExceeded, StoragePolicyChanged
    from app.services.exporting.cr_archive import CrArchiveError
    from app.services.exporting.context_package import ContextPackageError
    from app.services.exporting.export_service import ExportError
    from app.services.exporting.attachment_download import AttachmentDownloadError
    from app.services.offline_packages import OfflinePackageError
    from app.services.assets.derivatives import AssetDerivativeError
    from app.services.adaptive_import.contracts import AdaptiveImportError
    from app.services.assets.scanner import AssetScanError
    from app.services.continuation_candidates import ContinuationError
    from app.services.uploads import UploadLimitError
    from app.services.offline_continuation import OfflineDependencyError

    # A merge can reach the account limit at commit, after its preflight.
    # Persist the fixed code only, never exception arguments or account totals.
    if isinstance(exc, StorageExceeded):
        return StorageExceeded.code
    if isinstance(exc, StoragePolicyChanged):
        return StoragePolicyChanged.code
    if isinstance(exc, MessageEditError) and exc.code in SPLIT_RESELECT_ERRORS:
        return exc.code

    # These domain errors are explicitly authored for user-facing validation.
    # Library, database and OS exceptions may embed SQL, content or storage paths.
    if isinstance(exc, (
        MessageEditError, OfflinePackageError, ContextPackageError, ExportError,
        CrArchiveError, AttachmentDownloadError, AssetDerivativeError, AssetScanError,
        AdaptiveImportError, UploadLimitError, ContinuationError, OfflineDependencyError,
    )):
        return (str(exc).strip() or "TASK_FAILED")[:2000]
    # Older worker branches use plain ValueError for these static conditions.
    # Do not treat arbitrary ValueError text or code-shaped strings as public.
    if type(exc) is ValueError:
        message = str(exc).strip()
        if message in {
            "CONTEXT_RETURN_FAILED", "CONTEXT_VALIDATION_RETIRED",
            "The staged import session is no longer available.",
            "Conversation not found.", "At least one TOC target must be selected.",
            "Unsupported section TOC scope.", "Noise scan not found.",
        }:
            return message
    return "TASK_FAILED"


def _sync_adaptive_import_record_after_job(
    db: Session,
    job: BackgroundJob,
    *,
    status: str,
    now: datetime,
) -> None:
    if job.job_type != "adaptive_import_analysis":
        return
    from app.models.import_record import ImportRecord

    raw_import_id = (job.payload or {}).get("import_id")
    try:
        import_id = uuid.UUID(str(raw_import_id))
    except (TypeError, ValueError):
        return
    record = db.get(ImportRecord, import_id)
    if (
        record is None
        or record.status == "committed"
        or record.owner_user_id != job.owner_user_id
        or str((record.analysis_summary or {}).get("analysis_task_id")) != str(job.id)
    ):
        return
    record.completed_at = now
    record.heartbeat_at = now
    if status == "cancelled":
        from app.services.adaptive_import.service import finish_analysis_stop

        finish_analysis_stop(record, job)
    else:
        record.status = "failed"
        record.phase = "analysis_failed"
        record.session_state = "FAILED"
        record.error_message = job.error_message
        failure = (job.result or {}).get("failure")
        if isinstance(failure, dict):
            record.analysis_summary = {
                **(record.analysis_summary or {}),
                "failure": failure,
            }


def _cleanup_terminal_replacement(db: Session, job: BackgroundJob) -> None:
    if (
        job.job_type != "adaptive_import_analysis"
        or job.status not in {"failed", "cancelled"}
        or (job.payload or {}).get("operation") != "replace"
    ):
        return
    try:
        from app.services.adaptive_import.operations import cleanup_failed_replacement

        cleanup_failed_replacement(db, job.payload or {}, owner_user_id=job.owner_user_id)
    except Exception as exc:
        structured_event(
            logger,
            logging.WARNING,
            "adaptive_import_replacement_cleanup_failed",
            job_id=str(job.id),
            error_class=type(exc).__name__,
        )
