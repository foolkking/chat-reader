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


_sample_kind = 0


def _select_model_registration(kind, task_id):
    """Read-only selection before any business work or heartbeat thread."""
    global _sample_kind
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
            if job:
                _sample_kind = {"adaptive_import_analysis": 1, "content_noise_scan": 2, "offline_package": 3,
                                "conversation_derived_rebuild": 4}.get(job.job_type, 0)
            payload = job.payload if job is not None and isinstance(job.payload, dict) else {}
            if job is not None and job.job_type == "offline_package":
                models._register_offline_models()
            elif job is not None and job.job_type == "content_noise_scan" and isinstance(payload.get("scan_id"), str):
                models._register_derived_models(scan=True)
            elif (job is not None and job.job_type == "conversation_derived_rebuild"
                  and payload.get("rebuild_versions") is False
                  and isinstance(payload.get("message_ids"), list) and payload["message_ids"]):
                # Never infer the smaller profile for a legacy or full rebuild.
                models._register_derived_models(scan=False)
            elif job is None or job.job_type != "adaptive_import_analysis":
                models._register_all_models()
    else:
        from app.models.import_record import ImportRecord
        with SessionLocal() as db:
            record = db.get(ImportRecord, task_id)
            _sample_kind = (5 if record and record.source_profile == "native_conversation_append_v1" else
                            6 if record and (record.analysis_summary or {}).get("extension_device") else 7)
            if not _uses_streaming_models(record):
                models._register_all_models()


def bind_to_parent(parent):
    # Docker/Linux: losing the supervisor must not orphan a second executor.
    # Set this before importing parsers; verify the parent after prctl's race.
    if sys.platform == "linux":
        import ctypes
        import signal
        if ctypes.CDLL(None).prctl(1, signal.SIGKILL) != 0:
            return False
        return os.getppid() == parent
    return True


def main():
    if not bind_to_parent(int(os.environ.get("CHAT_READER_EXECUTION_PARENT", "0"))):
        return 3
    kind, task_id, token = sys.argv[1:4]
    task_id, token = uuid.UUID(task_id), uuid.UUID(token)
    from app.core.database import engine
    compact_serial = kind == "standby" and "--compact-serial" in sys.argv
    if compact_serial:
        from app.core.database import release_surplus_connections
        from app.core.memory import effective_total_memory_bytes
        capacity = effective_total_memory_bytes()
        if sys.platform != "linux" or capacity is None or not 0 < capacity <= 256 << 20:
            return 3
        release_surplus_connections()
    # Load the common handlers before reporting readiness.
    from app.services import execution_control, execution_reconciliation  # noqa: F401
    offline_child = kind == "offline_template"
    forked = offline_child or kind == "compact_template"
    if forked:
        from app.workers.offline_template import prepare_process
        command = prepare_process(engine, bind_to_parent, offline_only=offline_child)
        if command is None:
            return 0
        # Only the fresh, parent-bound child reaches this point. The clean
        # template has never read a claim, touched a database or opened a file
        # belonging to an account.
        engine.dispose(close=False)
    elif kind == "standby":
        # This independent interpreter holds no database connection or lease,
        # parser contents or user File object while idle. It accepts one fenced
        # identity only, then exits exactly like the original execution child.
        from sqlalchemy.orm import configure_mappers
        configure_mappers()
        # This is a byte protocol, including on Windows text streams which
        # otherwise translate LF to CRLF and invalidate genuine readiness.
        sys.stdout.buffer.write(READY.encode("ascii"))
        sys.stdout.buffer.flush()
    if forked and command == b"M":
        from app.services.worker_maintenance import MAINTENANCE_LANE_COUNT
        lane = os.read(0, 1)
        sys.stdin.close()
        if offline_child or not lane or lane[0] >= MAINTENANCE_LANE_COUNT:
            return 3
        kind, task_id, token = "maintenance", uuid.UUID(int=lane[0]), uuid.UUID(int=0)
    elif forked or kind == "standby":
        identity = sys.stdin.readline(256)
        sys.stdin.close()
        if not identity:
            return 3 if forked else 0
        fields = identity.rstrip("\n").split("\t")
        if not identity.endswith("\n") or len(fields) != 3 or fields[0] not in {"import", "job"}:
            return 3
        kind = fields[0]
        if offline_child and kind != "job":
            return 3
        try:
            task_id, token = uuid.UUID(fields[1]), uuid.UUID(fields[2])
        except ValueError:
            return 3
    # Synthetic Linux diagnostic only. Only numeric category totals cross the boundary.
    import signal
    import time
    hist = [0] * 15
    logic = [0] * 12

    def sample(signum, current):
        bucket = owner = 0
        while current:
            name = current.f_globals.get("__name__", "")
            fn = current.f_code.co_name
            if name.startswith(("importlib.", "_frozen_importlib")):
                bucket = 1
            elif name.startswith("sqlalchemy"):
                if fn in ("_compiler", "_compile_w_cache", "_compile_context", "_generate_cache_key", "_gen_cache_key"):
                    if bucket not in (1, 5, 8):
                        bucket = 8 if bucket == 7 else 5 if fn == "_compiler" else 7
                elif fn in ("configure_mappers", "_configure_registries", "_do_configure_registries"):
                    bucket = 2
                elif fn in ("_connection_for_bind", "_invoke_creator", "_create_connection"):
                    bucket = 3
                elif name.startswith("sqlalchemy.sql.compiler"):
                    bucket = 5
                elif name.startswith("sqlalchemy.orm.loading"):
                    bucket = 6
                elif not bucket:
                    bucket = 4
            elif name.startswith("psycopg") and bucket == 0:
                bucket = 9
            elif name.startswith("app."):
                if not owner:
                    owner = (1 if 'execution_control' in name else 2 if 'reconciliation' in name else
                             3 if 'extension_parallel' in name or 'background_parallel' in name else
                             4 if 'execution_child' in name else 5 if 'account_storage' in name else
                             6 if 'feature_polici' in name else 7 if 'cleanup' in name else
                             8 if 'adaptive_import' in name else 9 if 'import_' in name else
                             10 if 'offline' in name else 11)
                if not bucket:
                    bucket = 10 if 'memory' in name else 11
            elif name in ('json', 'json.decoder','json.encoder') and not bucket:
                bucket = 12
            elif name.startswith(('pathlib', 'posixpath', 'os', 'shutil', 'tempfile')) and not bucket:
                bucket = 13
            elif name.startswith(('logging', 'threading')) and not bucket:
                bucket = 14
            current = current.f_back
        hist[bucket] += 1
        logic[owner] += 1

    signal.signal(signal.SIGPROF, sample)
    start = time.process_time_ns()
    signal.setitimer(signal.ITIMER_PROF, .004, .004)
    result = _execute(kind, task_id, token, offline_child, compact_serial=compact_serial)
    signal.setitimer(signal.ITIMER_PROF, 0)
    cpu = (time.process_time_ns() - start)//1000
    os.write(2, ("cpu_sample " + " ".join(map(str, [_sample_kind, cpu, *hist, *logic])) + "\n").encode())
    if forked:
        # All task context managers (including lease and heartbeat) have
        # exited. Avoid dirtying the shared interpreter heap on finalization.
        engine.dispose()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(result)
    return result


def _execute(kind, task_id, token, offline_child, *, compact_serial=False):
    from app.core.database import SessionLocal, engine
    from app.services.execution_control import EXECUTION_LOCK, ExecutionStopped, monitor_execution, session_lease
    from app.services.execution_reconciliation import finish_under_lease
    if kind not in {"import", "job", "maintenance", "recovery"}:
        return 3
    lock, bounded = EXECUTION_LOCK, False
    if kind in {"import", "job"}:
        from app.models.task_execution_control import TaskExecutionControl
        from app.services.execution_control import lock_for
        from app.models.import_record import ImportRecord
        from app.models.background_job import BackgroundJob
        with SessionLocal() as db:
            control = db.query(TaskExecutionControl).filter_by(token=token, task_id=task_id, task_kind=kind, finished_at=None).one_or_none()
            if control is None:
                return 3
            lock = lock_for(control.slot)
            if compact_serial and lock != EXECUTION_LOCK:
                return 3
            row = db.get(ImportRecord if kind == "import" else BackgroundJob, task_id)
            if offline_child and (row is None or row.job_type != "offline_package"):
                return 3
            if not compact_serial and row is not None:
                from app.services.extension_parallel import signature
                bounded = signature(db, kind, row) is not None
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
                with monitor_execution(token, SessionLocal, lease, bounded_plugin=bounded, compact_serial=compact_serial):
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
