"""A fresh interpreter: no ORM connections, parser contents or File objects copied."""
import os
import sys
import uuid

READY = "chat-reader-executor-ready-v1\n"


def _uses_streaming_models(record):
    if record is None:
        return False
    originals = [item for item in record.artifacts if item.source_type != "adaptive_archive_document"]
    if not originals:
        return False
    if all(item.source_type == "adaptive_archive" for item in originals):
        return True
    # A v2 ordinary draft goes through the same message-at-a-time canonical
    # writer as an indexed archive. Do not load unrelated models before its
    # memory check. Keep legacy drafts and selective append on the full graph.
    if (record.draft_summary or {}).get("format_version") != 2 or (record.analysis_summary or {}).get("append_only"):
        return False
    from app.services.adaptive_import.memory_budget import streaming_document
    return all(map(streaming_document, originals))


def _select_model_registration(kind, task_id):
    """Read-only selection before any business work or heartbeat thread."""
    from app import models
    from app.core.database import SessionLocal

    if kind == "maintenance":
        models._register_maintenance_models()
    elif kind == "recovery" or "--reconcile" in sys.argv:
        models._register_all_models()
    elif kind == "job":
        from app.models.background_job import BackgroundJob
        with SessionLocal() as db:
            job = db.get(BackgroundJob, task_id)
            if job is None or job.job_type != "adaptive_import_analysis":
                models._register_all_models()
    else:
        from app.models.import_record import ImportRecord
        with SessionLocal() as db:
            record = db.get(ImportRecord, task_id)
            if not _uses_streaming_models(record):
                models._register_all_models()


def main():
    # Docker/Linux: losing the supervisor must not orphan a second executor.
    # Set this before importing parsers; verify the parent after prctl's race.
    if sys.platform == "linux":
        import ctypes
        import signal
        if ctypes.CDLL(None).prctl(1, signal.SIGKILL) != 0:
            return 3
        if os.getppid() != int(os.environ["CHAT_READER_EXECUTION_PARENT"]):
            return 3
    kind, task_id, token = sys.argv[1:4]
    task_id, token = uuid.UUID(task_id), uuid.UUID(token)
    from app.core.database import SessionLocal, engine
    from app.services.execution_control import EXECUTION_LOCK, ExecutionStopped, monitor_execution, session_lease
    from app.services.execution_reconciliation import finish_under_lease
    if kind == "standby":
        # This independent interpreter holds no database connection or lease,
        # parser contents or user File object while idle. It accepts one fenced
        # identity only, then exits exactly like the original execution child.
        from sqlalchemy.orm import configure_mappers
        configure_mappers()
        # This is a byte protocol, including on Windows text streams which
        # otherwise translate LF to CRLF and invalidate genuine readiness.
        sys.stdout.buffer.write(READY.encode("ascii"))
        sys.stdout.buffer.flush()
        identity = sys.stdin.readline(256)
        if not identity:
            return 0
        fields = identity.rstrip("\n").split("\t")
        if not identity.endswith("\n") or len(fields) != 3 or fields[0] not in {"import", "job"}:
            return 3
        kind = fields[0]
        try:
            task_id, token = uuid.UUID(fields[1]), uuid.UUID(fields[2])
        except ValueError:
            return 3
    if kind not in {"import", "job", "maintenance", "recovery"}:
        return 3
    lock, bounded = EXECUTION_LOCK, False
    if kind in {"import", "job"}:
        from app.models.task_execution_control import TaskExecutionControl
        from app.services.execution_control import lock_for
        from app.services.extension_parallel import signature
        from app.models.import_record import ImportRecord
        from app.models.background_job import BackgroundJob
        with SessionLocal() as db:
            control = db.query(TaskExecutionControl).filter_by(token=token, task_id=task_id, task_kind=kind, finished_at=None).one_or_none()
            if control is None:
                return 3
            lock = lock_for(control.slot)
            row = db.get(ImportRecord if kind == "import" else BackgroundJob, task_id)
            bounded = row is not None and signature(db, kind, row) is not None
    with session_lease(engine, lock) as lease:
        if lease is None:
            return 3
        _select_model_registration(kind, task_id)
        if kind == "maintenance":
            from pathlib import Path
            from app.core.config import get_settings
            from app.services.worker_maintenance import run_worker_maintenance
            run_worker_maintenance(SessionLocal, Path(get_settings().export_storage_dir), should_continue=lambda: True,
                                   start_lane=task_id.int)
            return 0
        if kind == "recovery":
            from app.core.config import get_settings
            from app.services.background_jobs import recover_stale_jobs
            from app.services.import_queue import recover_stale_imports
            from app.services.worker_maintenance import bound_worker_transaction
            with SessionLocal() as db:
                bound_worker_transaction(db)
                recover_stale_imports(db, get_settings().import_stale_after_seconds)
                recover_stale_jobs(db, get_settings().import_stale_after_seconds)
                db.commit()
            return 0
        if "--reconcile" not in sys.argv:
            try:
                with monitor_execution(token, SessionLocal, lease, bounded_plugin=bounded):
                    if kind == "import":
                        from app.services.import_queue import process_import
                        process_import(task_id)
                    else:
                        from app.models.background_job import BackgroundJob
                        from app.services.background_jobs import process_background_job
                        with SessionLocal() as db:
                            row = db.get(BackgroundJob, task_id)
                            if row is None or (row.payload or {}).get("execution_token") != token.hex:
                                raise ExecutionStopped()
                            execution = (row.attempt_count, row.started_at, token.hex)
                        process_background_job(task_id, expected_execution=execution)
            except ExecutionStopped:
                pass
        return 0 if finish_under_lease(kind, task_id, token, SessionLocal) else 2


if __name__ == "__main__":
    raise SystemExit(main())
