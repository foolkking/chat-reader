"""Run only after the old executor has exited or while owning its execution lease."""
from datetime import datetime, timezone
from time import sleep
from app.models.background_job import BackgroundJob
from app.models.import_record import ImportRecord
from app.models.task_execution_control import TaskExecutionControl
from app.services.worker_maintenance import bound_worker_transaction


def finish_under_lease(kind, task_id, token, factory):
    """Finalize only the current identity. A busy control row is not a failed import.

    A supervisor heartbeat may own the row when the child has just committed.
    Keep SKIP LOCKED and use a fresh, bounded transaction for each attempt.
    Do not repeat parsing/writes or release the execution lease between attempts.
    """
    for delay in (0, .04, .10):
        if delay:
            sleep(delay)
        if reconcile(kind, task_id, token, factory):
            return True
    return False  # durable identity remains available for supervisor recovery


def reconcile(kind, task_id, token, factory):
    with factory() as db:
        bound_worker_transaction(db)
        control = db.query(TaskExecutionControl).filter_by(token=token, task_id=task_id, task_kind=kind).with_for_update(skip_locked=True).one_or_none()
        if control is None:
            return False
        if control.finished_at:
            return True
        model = ImportRecord if kind == "import" else BackgroundJob
        row = db.query(model).filter_by(id=task_id).with_for_update(skip_locked=True).one_or_none()
        if row is None:
            # Do not confuse a locked existing row with a deleted one.
            if db.get(model, task_id) is not None:
                return False
        elif row.attempt_count == control.attempt and row.status in {"processing", "cancelling"}:
            now = datetime.now(timezone.utc)
            # An administrator interrupts an executor, not the owner's intent.
            # Keep failed work in its existing explicit retry flow; do not turn
            # deletion/restore into a terminal cancellation with no recovery.
            cancelled = control.stop_reason == "user" or row.status == "cancelling"
            if kind == "job" and not cancelled and control.stop_reason == "parallel_resource":
                from app.services.background_parallel import can_defer
                if can_defer(row):
                    # The old executor has released its fenced transaction.
                    # Retry serially, without converting memory pressure into
                    # a user error or repeatedly admitting the same pair.
                    from app.services.adaptive_import.resource_wait import defer_parallel_job
                    defer_parallel_job(row, now=now, progress_at=(
                        control.progress_at if control.progress_at > control.started_at else None))
                    control.finished_at = now
                    db.commit()
                    return True
            row.status = row.phase = "cancelled" if cancelled else "failed"
            row.completed_at = row.heartbeat_at = now
            row.error_message = None if cancelled else ("TASK_STALLED" if control.stop_reason == "stalled" else "TASK_EXECUTION_INTERRUPTED")
            if not cancelled and control.progress_at > control.started_at:
                progress = control.progress_at
                if progress.tzinfo is None:
                    progress = progress.replace(tzinfo=timezone.utc)
                field = "analysis_summary" if kind == "import" else "result"
                setattr(row, field, {**(getattr(row, field) or {}), "progress_updated_at": progress.isoformat()})
            if kind == "import":
                row.session_state = "READY" if cancelled else "FAILED"
                if (cancelled and control.stop_reason == "user" and control.source_disposition == "retain"
                        and row.committed_at is None
                        and row.conversation_id is None and not (row.analysis_summary or {}).get("_source_cleanup")):
                    # The in-flight transaction is gone. Bind the original draft
                    # just as for a stop before claim, without renewing its TTL.
                    from app.services.adaptive_import.reentry import ordinary_preview, retain_stopped_commit
                    if row.source_profile == "adaptive_json_markdown" or ordinary_preview(row):
                        retain_stopped_commit(row)
            else:
                from app.services.background_jobs import _sync_adaptive_import_record_after_job
                if row.job_type == "support_notification":
                    from app.services.support_notifications import recover_notification
                    recover_notification(db, row)
                else:
                    if row.job_type == "user_account_delete":
                        from app.services.user_deletion import mark_user_deletion_failed
                        mark_user_deletion_failed(db, row.id)
                    row.payload = {**(row.payload or {}), "source_disposition": control.source_disposition or "retain"}
                    _sync_adaptive_import_record_after_job(db, row, status=row.status, now=now)
                    from app.services.exporting.archive_task_status import SYSTEM_JOB_TYPES, sync_system_archive_record
                    if row.job_type in SYSTEM_JOB_TYPES:
                        sync_system_archive_record(db, row, status="CANCELLED" if cancelled else "FAILED")
        # A canonical terminal result (including a resource deferral) wins over
        # a late stop request. Never overwrite it or repeat its business work.
        control.finished_at = datetime.now(timezone.utc)
        db.commit()
        return True
