"""Durable, retryable cleanup for import originals and parser-derived storage."""
import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.observability import structured_event
from app.models.import_record import ImportRecord
from app.services.worker_maintenance import bound_worker_transaction

KEY = "_source_cleanup"
SOURCE_RETENTION_KEY = "_source_retention"
APPEND_DECISION_DIGEST_KEY = "_append_decision_digest"
UNFINISHED = ("pending", "running", "failed", "blocked")
SOURCE_RETENTION = timedelta(hours=24)
_CLEANUP_BATCH = 20
logger = logging.getLogger(__name__)


class SourceCleanupBlocked(ValueError):
    """The configured target cannot be proven to be the discarded directory."""


def root_digest(root: Path) -> str:
    return hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()


def eligible(record: ImportRecord, receipt: dict | None = None) -> bool:
    receipt = receipt or {}
    reason = receipt.get("reason", "abandoned")
    if reason == "committed":
        return record.status == "committed" and record.committed_at is not None
    if reason == "expired":
        return (
            record.status not in {"queued", "processing", "committed", "canceled", "cancelled"}
            and record.committed_at is None
        )
    return (
        record.status in {"canceled", "cancelled"}
        and record.session_state == "CANCELED"
        and record.committed_at is None
        and record.conversation_id is None
    )


def public_receipt(record: ImportRecord) -> dict | None:
    receipt = (record.analysis_summary or {}).get(KEY)
    if not isinstance(receipt, dict) or receipt.get("version") != 1 or not eligible(record, receipt):
        return None
    if receipt.get("state") not in {*UNFINISHED, "completed"}:
        return None
    try:
        revision = str(uuid.UUID(receipt["revision"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return {
        "state": receipt["state"],
        "revision": revision,
        "retryable": receipt["state"] in UNFINISHED,
    }


def schedule_receipt(record: ImportRecord, root: Path, *, reason: str = "abandoned") -> str:
    if reason not in {"abandoned", "committed", "expired"}:
        raise ValueError("Unsupported import source cleanup reason.")
    previous = (record.analysis_summary or {}).get(KEY)
    digest = (previous.get("root_digest") if isinstance(previous, dict) and previous.get("version") == 1 else None)
    revision = str(uuid.uuid4())
    receipt = {
        "version": 1,
        "state": "pending",
        "revision": revision,
        "root_digest": digest or root_digest(root),
        "reason": reason,
        "requested_at": datetime.now(timezone.utc).isoformat(),
    }
    if reason == "committed":
        operation = committed_operation_receipt(record)
        if operation is not None:
            receipt["committed_operation"] = operation
    record.analysis_summary = {
        **(record.analysis_summary or {}),
        KEY: receipt,
    }
    return revision


def committed_operation_receipt(record: ImportRecord) -> dict | None:
    """Retain the small result needed to recover a completed selective append.

    Source files, drafts, message indexes and the submitted selection are
    retired. The fixed-size selection digest still makes a repeated confirm
    idempotent without preserving the selection payload.
    """
    summary = record.analysis_summary or {}
    mode = summary.get("append_only")
    result = summary.get("append_result")
    if not isinstance(mode, dict) or not isinstance(result, dict):
        return None
    target = result.get("target")
    if not isinstance(target, str):
        return None
    safe_result = {"target": target}
    for key in ("added", "skipped"):
        value = result.get(key)
        if type(value) is int and value >= 0:
            safe_result[key] = value
    for key in ("partial", "created"):
        value = result.get(key)
        if type(value) is bool:
            safe_result[key] = value
    safe_mode = {"target": target}
    device = mode.get("device")
    if isinstance(device, str):
        safe_mode["device"] = device
    from app.services.selective_append import decision_digest, submitted_decision
    decision = submitted_decision(summary)
    return {
        "append_only": safe_mode,
        "append_result": safe_result,
        APPEND_DECISION_DIGEST_KEY: decision_digest(decision) if decision else None,
    }


def preserve_first_upload_timestamp(record: ImportRecord) -> dict | None:
    """Keep the original upload deadline when a user removes an older source.

    The source-artifact rows are the normal timestamp authority. An explicit
    exclusion deletes a row, though, so persist its earliest timestamp before
    deleting it rather than silently extending the session's 24-hour window.
    """
    summary = dict(record.analysis_summary or {})
    existing = (summary.get(SOURCE_RETENTION_KEY) or {}).get("first_uploaded_at_ms")
    if isinstance(existing, int) and existing > 0:
        return dict(summary[SOURCE_RETENTION_KEY])
    timestamps = [
        _utc(artifact.created_at)
        for artifact in record.artifacts
        if artifact.created_at is not None
    ]
    if not timestamps:
        return None
    retention = {
        "version": 1,
        "first_uploaded_at_ms": _epoch_millis(min(timestamps)),
    }
    summary[SOURCE_RETENTION_KEY] = retention
    record.analysis_summary = summary
    return retention


def finish_receipt(bind, import_id: uuid.UUID, root: Path, revision: str, remove_files) -> None:
    """Delete a terminal import's owned files, then retire derived DB metadata.

    The short first transaction fences retries and concurrent cleanup. File
    deletion happens outside a database lock; a crash leaves a durable
    ``running`` receipt that maintenance can retry. Missing directories are
    accepted by the remover only when its storage root is still provable.
    """
    receipt: dict = {}
    try:
        with Session(bind=bind) as db:
            bound_worker_transaction(db)
            record = db.query(ImportRecord).filter_by(id=import_id).with_for_update().one_or_none()
            if record is None:
                return
            receipt = dict((record.analysis_summary or {}).get(KEY) or {})
            if (
                receipt.get("version") != 1
                or receipt.get("revision") != revision
                or not eligible(record, receipt)
                or receipt.get("state") not in {*UNFINISHED, "completed"}
            ):
                return
            has_source_files = record.source_profile != "native_conversation_append_v1"
            operation = receipt.get("committed_operation") if receipt.get("reason") == "committed" else None
            record.analysis_summary = {
                **(operation if isinstance(operation, dict) else {}),
                KEY: {**receipt, "state": "running", "checked_at": datetime.now(timezone.utc).isoformat()},
            }
            db.commit()
        if receipt.get("root_digest") != root_digest(root):
            raise SourceCleanupBlocked()
        # Native conversation append sources are paged from canonical database
        # rows and never create an import directory. Do not mistake the absent
        # imports mount for an unprovable cleanup target.
        if has_source_files:
            remove_files(import_id, storage_root=root)
        with Session(bind=bind) as db:
            bound_worker_transaction(db)
            record = db.query(ImportRecord).filter_by(id=import_id).with_for_update().one_or_none()
            if record is None:
                return
            current = dict((record.analysis_summary or {}).get(KEY) or {})
            if current.get("version") != 1 or current.get("revision") != revision:
                return
            if not eligible(record, current):
                return
            from app.services.assets.lifecycle import delete_asset_files, release_import_assets
            if current.get("reason") == "committed":
                # A successfully imported Attachment is canonical even when it
                # is not currently linked from a message version. Only release
                # the operational import lease; do not reclaim its asset.
                storage_keys = []
            else:
                storage_keys = release_import_assets(db, record.id)
            _retire_import_metadata(db, record, current)
            record.analysis_summary = {
                **(record.analysis_summary or {}),
                KEY: {**current, "state": "completed", "completed_at": datetime.now(timezone.utc).isoformat()}
            }
            db.commit()
        delete_asset_files(storage_keys)
    except Exception as exc:
        # An unknown receipt write or file operation never restarts the import.
        # Keep enough state to retry without retaining source contents.
        try:
            with Session(bind=bind) as db:
                bound_worker_transaction(db)
                record = db.query(ImportRecord).filter_by(id=import_id).with_for_update().one_or_none()
                current = dict((record.analysis_summary or {}).get(KEY) or {}) if record else {}
                if record and current.get("version") == 1 and current.get("revision") == revision:
                    state = "blocked" if isinstance(exc, SourceCleanupBlocked) else "failed"
                    operation = current.get("committed_operation") if current.get("reason") == "committed" else None
                    record.analysis_summary = {
                        **(operation if isinstance(operation, dict) else {}),
                        KEY: {**current, "state": state, "checked_at": datetime.now(timezone.utc).isoformat()}
                    }
                    db.commit()
        except Exception:
            pass
        structured_event(logger, logging.WARNING, "adaptive_import_cleanup_receipt_failed",
                         error_class=type(exc).__name__)


def _retire_import_metadata(db: Session, record: ImportRecord, receipt: dict) -> None:
    from app.models.import_profile import ImportInputGroup, ImportStructureFamily
    from app.models.source_artifact import SourceArtifact
    from app.models.attachment import Attachment, AssetObjectLease

    db.query(ImportInputGroup).filter(ImportInputGroup.import_id == record.id).delete(synchronize_session=False)
    db.query(ImportStructureFamily).filter(ImportStructureFamily.import_id == record.id).delete(synchronize_session=False)
    db.query(SourceArtifact).filter(SourceArtifact.import_id == record.id).delete(synchronize_session=False)
    # Import provenance is operational state, not canonical attachment truth.
    # A committed attachment must remain backupable without an imports FK.
    if receipt.get("reason") == "committed":
        db.query(Attachment).filter(Attachment.import_id == record.id).update(
            {Attachment.import_id: None}, synchronize_session=False,
        )
    db.query(AssetObjectLease).filter(
        AssetObjectLease.holder_type == "import", AssetObjectLease.holder_id == str(record.id),
    ).delete(synchronize_session=False)
    record.draft_storage_uri = None
    record.draft_sha256 = None
    record.draft_summary = {}
    record.draft_expires_at = None
    operation = receipt.get("committed_operation") if receipt.get("reason") == "committed" else None
    record.analysis_summary = dict(operation) if isinstance(operation, dict) else {}
    record.warnings = []
    if receipt.get("reason") != "committed":
        record.source_profile = "discarded-cleanup"
        record.source_fingerprint = ""
        record.json_filename = None
        record.md_filename = None
        record.csv_filename = None
        record.detected_title = None
        record.file_count = 0
        record.total_bytes = 0
        record.total_messages = 0
        record.processed_messages = 0
        if receipt.get("reason") == "expired":
            record.phase = "source_expired"
            record.status = "failed"
            record.session_state = "FAILED"
            record.error_message = "IMPORT_SOURCE_EXPIRED"


def transfer_discarded_receipts(db: Session, previous_owner: uuid.UUID, cleanup_owner: uuid.UUID) -> None:
    """Keep only minimal disposal receipts when the approved account is deleted."""
    from app.models.import_profile import ImportInputGroup, ImportStructureFamily
    from app.models.source_artifact import SourceArtifact

    while True:
        rows = db.query(ImportRecord).filter(
            ImportRecord.owner_user_id == previous_owner,
            ImportRecord.status.in_(("canceled", "cancelled")), ImportRecord.session_state == "CANCELED",
            ImportRecord.committed_at.is_(None), ImportRecord.conversation_id.is_(None),
            ImportRecord.analysis_summary[KEY]["version"].as_integer() == 1,
            ImportRecord.analysis_summary[KEY]["state"].as_string().in_(UNFINISHED),
        ).order_by(ImportRecord.id).limit(50).with_for_update().all()
        if not rows:
            return
        ids = [row.id for row in rows]
        for model in (ImportInputGroup, ImportStructureFamily, SourceArtifact):
            db.query(model).filter(model.import_id.in_(ids)).delete(synchronize_session=False)
        for row in rows:
            receipt = row.analysis_summary[KEY]
            row.owner_user_id = cleanup_owner
            row.analysis_summary = {KEY: receipt}
            row.source_profile, row.source_fingerprint = "discarded-cleanup", ""
            row.json_filename = row.md_filename = row.csv_filename = row.detected_title = None
            row.draft_storage_uri = row.draft_sha256 = row.error_message = None
            row.warnings, row.draft_summary = [], {}
            row.file_count = row.total_bytes = row.total_messages = row.processed_messages = row.progress = 0
        db.flush()


def cleanup_terminal_import_sources(session_factory, root: Path, *, now: datetime | None = None,
                                   limit: int = _CLEANUP_BATCH, should_continue=lambda: True,
                                   remove_files=None) -> dict[str, int]:
    """Expire abandoned sources/drafts and retry durable cleanup receipts.

    Only terminal records are candidates. Queued or running imports are never
    reclaimed, and ``SKIP LOCKED`` keeps concurrent workers from sharing a
    cleanup obligation.
    """
    from sqlalchemy import case, func, or_, select
    from app.models.import_profile import ImportInputGroup, ImportStructureFamily  # noqa: F401
    from app.models.source_artifact import SourceArtifact

    timestamp = now or datetime.now(timezone.utc)
    root = Path(root).resolve()
    active_job = db_job_active_subquery()
    first_upload_at = select(func.min(SourceArtifact.created_at)).where(
        SourceArtifact.import_id == ImportRecord.id,
    ).scalar_subquery()
    stored_first_upload_ms = ImportRecord.analysis_summary[SOURCE_RETENTION_KEY][
        "first_uploaded_at_ms"
    ].as_integer()
    retention_cutoff = timestamp - SOURCE_RETENTION
    retention_cutoff_ms = _epoch_millis(retention_cutoff)
    has_upload_timestamp = or_(stored_first_upload_ms.is_not(None), first_upload_at.is_not(None))
    upload_deadline_reached = case(
        (stored_first_upload_ms.is_not(None), stored_first_upload_ms <= retention_cutoff_ms),
        else_=first_upload_at <= retention_cutoff,
    )
    with session_factory() as db:
        bound_worker_transaction(db)
        due_receipt = ImportRecord.analysis_summary[KEY]["state"].as_string().in_(UNFINISHED)
        due_expired_source = (
            ImportRecord.status.notin_(("queued", "processing", "committed", "canceled", "cancelled"))
            & has_upload_timestamp
            & upload_deadline_reached
        )
        due_abandoned = (
            ImportRecord.status.in_(("cancelled", "canceled"))
            & (ImportRecord.session_state == "CANCELED")
            & ImportRecord.committed_at.is_(None)
            & ImportRecord.conversation_id.is_(None)
            & has_upload_timestamp
            & upload_deadline_reached
        )
        due_draft = (
            ImportRecord.status.notin_(("queued", "processing", "committed", "canceled", "cancelled"))
            & ImportRecord.draft_expires_at.is_not(None)
            & (ImportRecord.draft_expires_at <= timestamp)
        )
        missing_success_cleanup = (
            (ImportRecord.status == "committed")
            & ImportRecord.committed_at.is_not(None)
            & db.query(SourceArtifact.id).filter(SourceArtifact.import_id == ImportRecord.id).exists()
        )
        candidates = db.query(ImportRecord).filter(
            ~active_job,
            or_(due_receipt, due_expired_source, due_abandoned, due_draft, missing_success_cleanup),
        ).order_by(ImportRecord.created_at, ImportRecord.id).limit(max(1, min(limit, 100))).with_for_update(
            skip_locked=True,
        ).all()
        selected = []
        for record in candidates:
            receipt = dict((record.analysis_summary or {}).get(KEY) or {})
            if receipt.get("version") == 1 and receipt.get("state") in UNFINISHED:
                selected.append((record.id, str(receipt.get("revision") or "")))
                continue
            if record.status == "committed" and record.committed_at is not None:
                reason = "committed"
            elif record.status in {"cancelled", "canceled"} and record.session_state == "CANCELED":
                reason = "abandoned"
            elif record.draft_expires_at is not None and _utc(record.draft_expires_at) <= timestamp:
                reason = "expired"
            else:
                reason = "expired"
            revision = schedule_receipt(record, root, reason=reason)
            selected.append((record.id, revision))
        if selected:
            db.commit()
        else:
            db.rollback()

    result = {"completed": 0, "failed": 0, "deferred": 0}
    if remove_files is None:
        from app.services.adaptive_import.service import remove_session_files
        remove_files = remove_session_files
    for import_id, revision in selected:
        if not should_continue():
            result["deferred"] += 1
            break
        bind = getattr(session_factory, "kw", {}).get("bind", session_factory)
        finish_receipt(bind, import_id, root, revision, remove_files)
        with session_factory() as db:
            row = db.get(ImportRecord, import_id)
            value = public_receipt(row) if row is not None else None
            state = value["state"] if value else "completed"
        if state == "completed":
            result["completed"] += 1
        elif state in {"failed", "blocked"}:
            result["failed"] += 1
        else:
            result["deferred"] += 1
    return result


def db_job_active_subquery():
    from sqlalchemy import String, cast, exists, func, select
    from app.models.background_job import BackgroundJob

    return exists(select(BackgroundJob.id).where(
        BackgroundJob.job_type == "adaptive_import_analysis",
        func.replace(BackgroundJob.payload["import_id"].as_string(), "-", "")
        == func.replace(cast(ImportRecord.id, String), "-", ""),
        BackgroundJob.status.in_(("queued", "processing", "cancelling")),
    ))


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _epoch_millis(value: datetime) -> int:
    delta = _utc(value) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return delta.days * 86_400_000 + delta.seconds * 1_000 + delta.microseconds // 1_000
