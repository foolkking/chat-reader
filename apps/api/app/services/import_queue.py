import logging
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.import_record import ImportRecord
from app.services.canonical.persistence import (
    CommitImportError, CommitImportResult, ImportExecutionBusy,
    commit_import_preview, try_import_execution_lock,
)
from app.services.import_pipeline.draft_store import ImportDraftError
# Compatibility for service callers. Read-only routes use import_results directly.
from app.services.import_results import (
    committed_import_results as committed_import_results,
    conversation_ids_for_import as conversation_ids_for_import,
    primary_filename as primary_filename,
)
from app.services.retry_policy import MAX_AUTOMATIC_ATTEMPTS
from app.services.ownership import OwnershipScope
from app.core.observability import structured_event
from app.services.task_errors import import_failure_from_exception

logger = logging.getLogger(__name__)

ACTIVE_IMPORT_STATUSES = ("queued", "processing")


def queue_import_scan(*args, **kwargs):
    # Keep the existing post-commit instrumentation seam; its rules/models
    # belong to that selected operation, not cold parser admission.
    from app.services.content_cleanup import queue_import_scan as queue
    return queue(*args, **kwargs)


def queue_import(record: ImportRecord, db: Session) -> ImportRecord:
    if record.status in ACTIVE_IMPORT_STATUSES or record.status == "committed":
        return record
    cleanup = (record.analysis_summary or {}).get("_source_cleanup")
    if record.source_profile == "discarded-cleanup" or (
        isinstance(cleanup, dict) and cleanup.get("reason") in {"abandoned", "expired"}
    ):
        raise ValueError("The retained import source has been discarded or expired.")
    now = datetime.now(timezone.utc)
    record.status = "queued"
    record.phase = "queued"
    record.session_state = "READY"
    record.progress = 0
    record.processed_messages = 0
    record.queued_at = now
    record.started_at = None
    record.heartbeat_at = None
    record.completed_at = None
    record.error_message = None
    record.next_run_at = None
    summary = dict(record.analysis_summary or {})
    summary.pop("failure", None)
    summary.pop("resource_wait", None)
    record.analysis_summary = summary
    db.flush()
    structured_event(logger, logging.INFO, "import_queued", import_id=str(record.id))
    return record


def retry_import_manually(record: ImportRecord, db: Session) -> ImportRecord:
    if record.status != "failed":
        return record
    record.attempt_count = 0
    structured_event(logger, logging.INFO, "import_manual_retry", import_id=str(record.id))
    return queue_import(record, db)


def recover_stale_imports(db: Session, stale_after_seconds: int) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale_after_seconds)
    stale = (
        db.query(ImportRecord)
        .filter(
            ImportRecord.status == "processing",
            or_(ImportRecord.heartbeat_at.is_(None), ImportRecord.heartbeat_at < cutoff),
        )
        # Recovery must neither retain the entire abandoned history nor wait
        # behind a live heartbeat/canonical writer. Re-read cached ORM rows
        # under the lock before applying the retry limit.
        .order_by(ImportRecord.heartbeat_at.asc().nullsfirst(), ImportRecord.created_at, ImportRecord.id)
        .limit(100)
        .with_for_update(skip_locked=True)
        .populate_existing()
        .all()
    )
    now = datetime.now(timezone.utc)
    requeued = 0
    for record in stale:
        if not try_import_execution_lock(db, record.id):
            continue
        if record.attempt_count >= MAX_AUTOMATIC_ATTEMPTS:
            record.status = "failed"
            record.phase = "failed"
            record.session_state = "FAILED"
            record.heartbeat_at = now
            record.completed_at = now
            record.error_message = (
                f"Automatic recovery stopped after {MAX_AUTOMATIC_ATTEMPTS} attempts. "
                "The import can be retried manually."
            )
            structured_event(
                logger,
                logging.WARNING,
                "import_auto_retry_exhausted",
                import_id=str(record.id),
                attempt=record.attempt_count,
            )
            continue
        record.status = "queued"
        record.phase = "queued"
        record.session_state = "READY"
        record.queued_at = now
        record.started_at = None
        record.heartbeat_at = None
        record.error_message = "Previous worker stopped before completing; task requeued."
        structured_event(
            logger,
            logging.WARNING,
            "import_stale_recovered",
            import_id=str(record.id),
            attempt=record.attempt_count,
        )
        requeued += 1
    db.flush()
    return requeued


def claim_next_import(db: Session) -> uuid.UUID | None:
    from app.services.adaptive_import.resource_wait import eligible, finish_wait
    record = (
        db.query(ImportRecord)
        .filter(ImportRecord.status == "queued", eligible(ImportRecord))
        .order_by(ImportRecord.queued_at.asc(), ImportRecord.created_at.asc())
        .with_for_update(skip_locked=True)
        .first()
    )
    if record is None:
        return None
    now = datetime.now(timezone.utc)
    finish_wait(record, "analysis_summary")
    record.status = "processing"
    record.phase = "parsing"
    record.session_state = "IMPORTING"
    record.progress = max(record.progress, 1)
    record.started_at = now
    record.heartbeat_at = now
    record.error_message = None
    record.attempt_count += 1
    db.flush()
    structured_event(
        logger,
        logging.INFO,
        "import_started",
        import_id=str(record.id),
        attempt=record.attempt_count,
    )
    return record.id


def process_import(
    import_id: uuid.UUID,
    session_factory: sessionmaker = SessionLocal,
) -> CommitImportResult | None:
    execution: tuple[int, datetime | None] | None = None
    progress_unavailable = False
    last_phase = None
    last_publish = 0.0

    def report(phase: str, progress: int, processed: int, total: int, units=None) -> None:
        nonlocal progress_unavailable, last_phase, last_publish
        from app.services.worker_maintenance import bound_worker_transaction
        from app.services.execution_control import business_progress
        business_progress((phase, progress, processed, total, units))
        # Keep cancellation and worker liveness at message granularity, but do
        # not open a second transaction for every message of a long transcript.
        now = time.monotonic()
        # Multi-conversation imports can alternate attachments and messages
        # thousands of times. Index batches also have processed == total.
        if now - last_publish < 0.5 and (phase == last_phase
                                        or {phase, last_phase} <= {"persisting", "saving_attachments"}):
            return
        last_phase, last_publish = phase, now
        # SQLite has a single writer. Once the atomic canonical transaction has
        # started, auxiliary commits would block behind our own write lock.
        if db.get_bind().dialect.name == "sqlite" and db.connection().connection.driver_connection.in_transaction:
            return
        try:
            with session_factory() as progress_db:
                bound_worker_transaction(progress_db)
                # Attachment inserts hold KEY SHARE on their import FK until
                # commit. Progress never changes that key. FOR UPDATE would
                # skip our own import for the entire attachment-heavy write.
                from sqlalchemy.orm import load_only
                columns = [ImportRecord.id, ImportRecord.attempt_count, ImportRecord.started_at]
                if units is not None:
                    columns.append(ImportRecord.draft_summary)
                record = (progress_db.query(ImportRecord)
                    .options(load_only(*columns))
                    .filter(ImportRecord.id == import_id, ImportRecord.status == "processing")
                    .with_for_update(key_share=True, skip_locked=True).populate_existing().one_or_none())
                # Image-fit warnings can already hold this row in the outer
                # canonical transaction. Never wait for our own writer here.
                if record is None or (record.attempt_count, record.started_at) != execution:
                    return
                record.phase = phase
                record.progress = max(0, min(progress, 99))
                record.processed_messages = processed
                record.total_messages = total
                if units is not None:
                    record.draft_summary = {**(record.draft_summary or {}), "commit_units": {
                        "attempt": record.attempt_count, "phase": phase, "done": units[0], "total": units[1],
                    }}
                record.heartbeat_at = datetime.now(timezone.utc)
                progress_db.commit()
            progress_unavailable = False
        except SQLAlchemyError as exc:
            # Auxiliary publication is not the canonical transaction. Retain
            # the last confirmed progress, with a single redacted warning.
            if not progress_unavailable:
                structured_event(logger, logging.WARNING, "import_progress_unavailable", error_class=type(exc).__name__)
            progress_unavailable = True

    try:
        from app.services.processing_quotas import job_processing_policy
        with session_factory() as db, job_processing_policy(db, ImportRecord, import_id):
            if not try_import_execution_lock(db, import_id):
                return None
            record = db.get(ImportRecord, import_id)
            if record is None:
                raise ValueError(f"Import record {import_id} not found.")
            if record.status != "processing" or record.committed_at is not None:
                return None
            execution = (record.attempt_count, record.started_at)
            if record.source_profile not in {"adaptive_json_markdown", "native_conversation_append_v1"}:
                from app.services.adaptive_import.reentry import ordinary_commit_blocker
                blocker = ordinary_commit_blocker(db, record)
                if blocker:
                    from app.services.adaptive_import.contracts import AdaptiveImportError
                    raise AdaptiveImportError(blocker, "Import admission changed.", layer="commit")
            if record.draft_storage_uri and record.source_profile != "native_conversation_append_v1":
                from app.services.uploads import reserve_analysis_before_writes
                reserve_analysis_before_writes(db)
            from app.services.import_pipeline.commit_progress import CommitProgress
            result = commit_import_preview(import_id, db, progress_callback=CommitProgress(report))
            # Noise review is deliberately best-effort: a scanner outage must
            # never turn a successful canonical import into a failed import.
            try:
                with db.begin_nested():
                    if (record.analysis_summary or {}).get("extension_outcome") != "unchanged":
                        queue_import_scan(
                            db,
                            result.conversation_ids,
                            OwnershipScope(record.owner_user_id, include_legacy_unowned=record.owner_user_id is None),
                            source_import_id=record.id,
                        )
            except Exception as exc:  # pragma: no cover - operational guard
                structured_event(logger, logging.WARNING, "post_import_noise_scan_queue_failed", import_id=str(import_id), error_class=type(exc).__name__)
            db.commit()
            structured_event(logger, logging.INFO, "import_committed", import_id=str(import_id))
            return result
    except ImportExecutionBusy:
        return None
    except Exception as exc:
        structured_event(
            logger,
            logging.ERROR,
            "import_failed",
            import_id=str(import_id),
            error_class=type(exc).__name__,
        )
        with session_factory() as db:
            from app.services.worker_maintenance import bound_worker_transaction
            bound_worker_transaction(db)
            if finish_failed_commit(db, import_id, execution, exc, worker=True):
                db.commit()
        return None


def finish_failed_commit(
    db: Session, import_id: uuid.UUID, execution: tuple[int, datetime | None] | None,
    exc: Exception, *, worker: bool,
) -> bool:
    """Only the failed attempt may change the receipt after its transaction rolled back."""
    if execution is None:
        return False
    attempt, started = execution
    record = (db.query(ImportRecord).filter(
        ImportRecord.id == import_id, ImportRecord.status == "processing",
        ImportRecord.committed_at.is_(None), ImportRecord.attempt_count == attempt,
        ImportRecord.started_at == started,
    ).with_for_update(skip_locked=worker).populate_existing().one_or_none())
    if record is None or not try_import_execution_lock(db, import_id):
        return False
    if worker:
        from app.services.adaptive_import.resource_wait import defer_resource
        if defer_resource(record, record, exc, stage="commit"):
            return True
    record.status = record.phase = "failed"
    record.session_state = "FAILED"
    record.error_message = _safe_error(exc)
    record.analysis_summary = {
        **(record.analysis_summary or {}),
        "failure": import_failure_from_exception(exc, stage="commit"),
    }
    record.heartbeat_at = record.completed_at = datetime.now(timezone.utc)
    return True


def run_worker_forever() -> None:
    settings = get_settings()
    structured_event(logger, logging.INFO, "import_worker_started", concurrency=1)
    while True:
        with SessionLocal() as db:
            recovered = recover_stale_imports(db, settings.import_stale_after_seconds)
            import_id = claim_next_import(db)
            db.commit()
        if recovered:
            structured_event(logger, logging.WARNING, "import_stale_recovery_batch", recovered_count=recovered)
        if import_id is None:
            time.sleep(settings.import_worker_poll_seconds)
            continue
        process_import(import_id)


def _safe_error(exc: Exception) -> str:
    # Durable ImportRecord errors are returned directly by Task Center and
    # import-status APIs. Keep only authored draft diagnostics; CommitImportError
    # may wrap an arbitrary persistence exception and echo its text.
    failure = import_failure_from_exception(exc, stage="commit")
    if failure["code"] != "TASK_FAILED":
        return str(failure["code"])
    if isinstance(exc, ImportDraftError):
        return (str(exc).strip() or "IMPORT_FAILED")[:2000]
    if isinstance(exc, CommitImportError):
        if isinstance(exc.__cause__, ImportDraftError):
            return (str(exc.__cause__).strip() or "IMPORT_FAILED")[:2000]
        return "IMPORT_COMMIT_FAILED"
    return "IMPORT_FAILED"
