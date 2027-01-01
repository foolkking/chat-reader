"""One elected supervisor, two independently fenced slots when proven safe."""
from contextlib import nullcontext
from datetime import datetime, timezone
import errno
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid

from sqlalchemy.exc import SQLAlchemyError, TimeoutError as PoolTimeout

from app.core.config import get_settings
from app.core.database import SessionLocal, engine
from app.core.memory import (
    available_memory_bytes, effective_total_memory_bytes, linux_host_available_bytes, worker_pressure_snapshot,
)
from app.core.observability import structured_event
from app.models.background_job import BackgroundJob
from app.models.import_record import ImportRecord
from app.models.task_execution_control import TaskExecutionControl
from app.services.adaptive_import.resource_wait import eligible, finish_wait, scan_yields
from app.services.execution_control import SLOT, SECONDARY, lock_for, SUPERVISION_LOCK, EXECUTION_LOCK, request_stop, session_lease
from app.services.worker_liveness import WorkerHeartbeatReporter
from app.services.worker_maintenance import MAINTENANCE_LANE_COUNT, bound_worker_transaction
from app.workers.shutdown import WorkerShutdown

logger = logging.getLogger(__name__)
STALL_SECONDS = 300
STOP_GRACE_SECONDS = 30
RESOURCE_RETRY_MAX_SECONDS = 30.0
HANDOFF_SECONDS = 5
RESOURCE_ERRORS = {
    errno.EAGAIN: "process_resources", errno.ENOMEM: "memory", errno.EMFILE: "file_descriptors",
    errno.ENFILE: "file_descriptors", errno.ENOSPC: "disk",
}
if hasattr(errno, "EDQUOT"):
    RESOURCE_ERRORS[errno.EDQUOT] = "disk"
BACKOFF_REASONS = {*RESOURCE_ERRORS.values(), "connection_pool", "connection_limit"}
MIB = 1024**2
INTERPRETER_BYTES = 64 * MIB
WORKSPACE_BYTES = (128 + 64) * MIB


class _StandbyUnavailable(OSError):
    """No task has been claimed. Preserve the normal scheduling poll."""

    def __init__(self, *, timed_out=False):
        super().__init__("Worker interpreter readiness is unavailable")
        self.timed_out = timed_out


def _scheduling_reason(error):
    # Never include command lines, SQL, connection strings or driver messages.
    if isinstance(error, _StandbyUnavailable):
        return "standby_timeout" if error.timed_out else "standby_unavailable"
    if isinstance(error, OSError):
        return RESOURCE_ERRORS.get(error.errno, "system_io")
    if isinstance(error, PoolTimeout):
        return "connection_pool"
    if isinstance(error, subprocess.TimeoutExpired):
        return "child_timeout"
    state = getattr(getattr(error, "orig", None), "sqlstate", None)
    if getattr(error, "connection_invalidated", False) or (isinstance(state, str) and state.startswith("08")):
        return "connection"
    return {
        "53100": "disk", "53200": "memory", "53300": "connection_limit", "55P03": "lock_unavailable",
    }.get(state, "database")


def _observe_exit(before, code, slot, reason):
    if not code and not reason:
        return
    counters = {}
    after = worker_pressure_snapshot() if before else None
    if after and before[0] == after[0]:
        for key, previous in before[1].items():
            if key in after[1] and after[1][key] >= previous:
                counters[key] = after[1][key] - previous
    # A 137 exit alone cannot distinguish an OOM kill from another SIGKILL.
    # The cgroup also includes other processes. Only report the two facts.
    level = logging.INFO if reason in {"user", "shutdown"} else logging.WARNING
    structured_event(logger, level, "worker_execution_exit", slot=slot, exit_code=code,
                     reason=reason or ("reconciliation_pending" if code == 2 else "abnormal_exit"), **counters)


def _room_for_standby(*, running):
    """A warm interpreter is optional. Admission for an actual task is separate."""
    total = effective_total_memory_bytes()
    available = available_memory_bytes()
    if total is None or available is None:
        return False
    # The supervisor and a prepared child each have about 55 MiB of private
    # pages. Leave room for the parser reserve and one workspace. Use a wider
    # restart threshold so an idle child cannot cause its own respawn loop.
    if total < 2 * INTERPRETER_BYTES + WORKSPACE_BYTES:
        return False
    floor = min(total // 2, WORKSPACE_BYTES)
    return available >= floor + (0 if running else INTERPRETER_BYTES)


def _room_for_idle_child(*, running):
    # Leave a second workspace for the API on shared hosts. Charge a fresh
    # interpreter only on entry so retiring one cannot trigger a respawn.
    available = available_memory_bytes()
    startup = 0 if running else INTERPRETER_BYTES
    if available is None or available < WORKSPACE_BYTES + startup:
        return False
    shared = 2 * WORKSPACE_BYTES + startup
    if available >= shared:
        return True
    # A standalone worker's own cgroup need not fit the sibling API. Only
    # split the reserves if the group has room for a whole workspace and
    # its existing charges fit the supervisor/child budget. Still check the
    # full shared reserve on the host and normal standby admission below.
    total = effective_total_memory_bytes()
    if total is None or not 0 <= total - available <= 2 * INTERPRETER_BYTES - startup:
        return False
    host = linux_host_available_bytes()
    return host is not None and host >= shared


def _queue_checks():
    from sqlalchemy import or_, select

    now = datetime.now(timezone.utc)
    models = (ImportRecord, BackgroundJob)
    due = or_(*(select(m.id).where(m.status == "queued", eligible(m, now)).exists() for m in models))
    active = or_(*(select(m.id).where(m.status.in_(("processing", "cancelling"))).exists() for m in models))
    return due, active


def _queue_state():
    """An unlocked hint only. Actual work must still pass the full locked claim."""
    from sqlalchemy import select

    with SessionLocal() as db:
        bound_worker_transaction(db)
        return db.execute(select(*_queue_checks())).one()


def _still_idle():
    """Only an empty snapshot can skip a poll. It can never authorize work."""
    from sqlalchemy import or_, select

    with SessionLocal() as db:
        bound_worker_transaction(db)
        unfinished = select(TaskExecutionControl.slot).where(TaskExecutionControl.finished_at.is_(None)).exists()
        return db.scalar(select(or_(unfinished, *_queue_checks()))) is False


def _standalone_backlog():
    """Look for a second eligible row without counting or loading the queue."""
    from sqlalchemy import select, union_all

    now = datetime.now(timezone.utc)
    pending = union_all(*(
        select(model.id).where(model.status == "queued", eligible(model, now))
        for model in (ImportRecord, BackgroundJob)
    )).subquery()
    with SessionLocal() as db:
        bound_worker_transaction(db)
        return db.scalar(select(select(pending.c.id).offset(1).exists()))


def parallel_backend_available(db):
    return db.get_bind().dialect.name == "postgresql"


def _previous_owner(db, current):
    # The completed slot survives restarts. Avoid loading its old payload.
    # If cleanup already removed the task, fall back to queue time.
    if current is None:
        return None
    if current.task_kind == "import":
        return db.query(ImportRecord.owner_user_id).filter(ImportRecord.id == current.task_id).first()
    automatic = ((BackgroundJob.job_type == "content_noise_scan")
                 & BackgroundJob.payload["parent_task_id"].as_string().is_not(None))
    return db.query(BackgroundJob.owner_user_id, automatic.label("automatic_scan")).filter(
        BackgroundJob.id == current.task_id,
    ).first()


def _turn_order(model, previous, primary_owner, eligible_at):
    """Use the same ordering within each queue and between their two heads."""
    from sqlalchemy import case, func

    owner = model.owner_user_id
    order = []
    if model is BackgroundJob:
        # New scan chunks yield for one minute, then join owner rotation.
        # Don't make a fully counted page wait again just to check EOF.
        # Counts only affect scheduling. The worker must still recheck
        # the source cursor and win the cancellation/publication race.
        yield_turn = scan_yields(model, eligible_at)
        if getattr(previous, "automatic_scan", False):
            # A batch of imports can age an entire backlog of automatic
            # reviews at once. Give runnable foreground work the next turn.
            # This is only a sort key: an idle queue still drains immediately.
            yield_turn |= model.payload["parent_task_id"].as_string().is_not(None)
        order.append((model.job_type == "content_noise_scan") & yield_turn)
    if primary_owner is not None:
        order.append(owner.is_not_distinct_from(primary_owner))
    if previous is not None:
        # Visit every eligible owner before wrapping. Merely preferring a
        # different owner lets two deep queues monopolize consecutive turns.
        # An unowned task has its own turn after the highest account UUID.
        cursor = previous[0]
        if cursor is None:
            order.append(owner.is_(None))
        else:
            order.append(case((owner > cursor, 0), (owner.is_(None), 1), else_=2))
        order.append(owner)
    return [*order, func.coalesce(model.queued_at, model.created_at), model.created_at, model.id]


def _priority(kind, selected):
    # Use the exact database sort key for both queue heads. Imports
    # always have normal priority, including when competing with a scan.
    return selected[1:] if kind == "job" else (False, *selected[1:])


def _without_parser(db, previous, eligible_at):
    """Find runnable work behind a busy parser without locking the whole backlog."""
    candidates = []
    for kind, model, condition in (
        ("import", ImportRecord, ImportRecord.source_profile == "native_conversation_append_v1"),
        ("job", BackgroundJob, BackgroundJob.job_type != "adaptive_import_analysis"),
    ):
        order = _turn_order(model, previous, None, eligible_at)
        row = (db.query(model, *order).filter(model.status == "queued", eligible(model, eligible_at), condition)
               .order_by(*order).with_for_update(skip_locked=True).first())
        if row:
            candidates.append((kind, row))
    return min(candidates, key=lambda item: _priority(*item), default=None)


def claim(db, *, partner=None, offline_only=False):
    db.info["legacy_recovery_needed"] = True
    bound_worker_transaction(db)
    slot = SECONDARY if partner else SLOT
    current = db.get(TaskExecutionControl, slot)
    if current is not None and current.finished_at is None:
        return None
    # Upgrade/restart can leave a legacy execution without a control record.
    # Let bounded stale recovery verify its own lease first. Never bypass it
    # simply because this new supervisor has a free control slot.
    from app.services.background_parallel import (
        Footprint, candidate_filter, has_headroom, host_allows_parallel, independent,
        owner_allows_pair, pair_possible, policy_allows, signature,
    )
    primary_signature = None
    primary_owner = None
    if partner:
        # In serial mode avoid probing every queued conversation's message
        # statistics on each poll. Keep the final locked eligibility check.
        if not parallel_backend_available(db) or not host_allows_parallel(db) or not pair_possible():
            return None
        primary = db.get(TaskExecutionControl, SLOT)
        if not primary or primary.finished_at or primary.stop_requested_at or primary.token != partner:
            return None
        row = db.get(ImportRecord if primary.task_kind == "import" else BackgroundJob, primary.task_id)
        if row is None or row.status != "processing":
            return None
        primary_signature = signature(db, primary.task_kind, row)
        if not primary_signature or not pair_possible(primary_signature):
            return None
        primary_owner = row.owner_user_id
        same_owner = owner_allows_pair(db, primary_owner)
    previous = _previous_owner(db, current)
    for kind, model in (("import", ImportRecord), ("job", BackgroundJob)):
        active = db.query(model.id).filter(model.status.in_(("processing", "cancelling")))
        if partner and primary.task_kind == kind:
            active = active.filter(model.id != primary.task_id)
        if active.first() is not None:
            return None
    candidates = []
    eligible_at = datetime.now(timezone.utc)
    for kind, model in (("import", ImportRecord), ("job", BackgroundJob)):
        if partner and kind == "import" and isinstance(primary_signature, Footprint):
            # Only bounded plugin imports can pair with another plugin import.
            continue
        order = _turn_order(model, previous, primary_owner, eligible_at)
        query = db.query(model, *order).filter(
            model.status == "queued", eligible(model, eligible_at),
        ).order_by(*order)
        if partner:
            # Unsupported jobs must not hide compatible work further down the
            # queue. Do not lock every skipped row: cancellation and other
            # queue operations must remain available during admission.
            if not same_owner:
                query = query.filter(model.owner_user_id.is_distinct_from(primary_owner))
            if kind == "job":
                query = query.filter(candidate_filter(BackgroundJob, primary_signature))
            for row, *_ in query.yield_per(8):
                candidate = signature(db, kind, row)
                if independent(primary_signature, candidate) and has_headroom(primary_signature, candidate) and policy_allows(db, primary_signature, candidate):
                    locked = (db.query(model, *order).filter(model.id == row.id,
                              model.status == 'queued', eligible(model))
                              .populate_existing().with_for_update(skip_locked=True).first())
                    if locked is not None:
                        candidate = signature(db, kind, locked[0])
                        if independent(primary_signature, candidate) and has_headroom(primary_signature, candidate) and policy_allows(db, primary_signature, candidate):
                            candidates.append((kind, locked, candidate))
                            break
        else:
            row = query.with_for_update(skip_locked=True).first()
            if row:
                candidates.append((kind, row, None))
    if not candidates:
        # Both legacy-active queries succeeded and found no recovery inputs.
        # This transaction-local proof avoids a fresh no-op recovery child;
        # unknown/control-blocked/failed reads remain conservative.
        db.info["legacy_recovery_needed"] = False
        return None
    kind, selected, proof = min(candidates, key=lambda item: _priority(item[0], item[1]))
    task = selected[0]
    if offline_only and (kind != "job" or task.job_type != "offline_package"):
        # Keep the actual winner. Closing the caller's session drops the row
        # locks without a claim, a lease change or an incremented attempt.
        db.info["needs_regular_child"] = True
        return None
    # signature() already checks the extension binding. Resolve it once for
    # the selected primary. A partner has already passed both checks above,
    # including the locked re-read, and never starts a third slot.
    if not partner and parallel_backend_available(db):
        proof = signature(db, kind, task)
    needs_parser = (kind == "job" and task.job_type == "adaptive_import_analysis"
                    or kind == "import" and task.source_profile != "native_conversation_append_v1")
    if needs_parser and parallel_backend_available(db):
        from app.services.uploads import try_analysis_lane

        # A preview in the API is invisible to the worker's local semaphore.
        # Don't spend an attempt (or start a 15s backoff) on a known conflict.
        if not try_analysis_lane(db, shared=isinstance(proof, tuple)):
            # Partners must never bypass the pair's independence/headroom proof.
            alternate = None if partner else _without_parser(db, previous, eligible_at)
            if not alternate:
                db.info["legacy_recovery_needed"] = False
                return None
            kind, selected = alternate
            task = selected[0]
            proof = signature(db, kind, task)
    db.info["bounded_plugin"] = isinstance(proof, tuple)
    db.info["parallel_candidate"] = proof is not None
    now = datetime.now(timezone.utc)
    token = uuid.uuid4()
    finish_wait(task, "analysis_summary" if kind == "import" else "result")
    task.status, task.phase = "processing", "parsing" if kind == "import" else "validating"
    task.started_at = task.heartbeat_at = now
    task.error_message = None
    task.attempt_count += 1
    task.progress = max(1, task.progress)
    if kind == "import":
        task.session_state = "IMPORTING"
    else:
        task.payload = {**(task.payload or {}), "execution_token": token.hex}
        from app.services.exporting.archive_task_status import SYSTEM_JOB_TYPES, sync_system_archive_record
        if task.job_type in SYSTEM_JOB_TYPES:
            sync_system_archive_record(db, task, status="RUNNING")
    if current is None:
        current = TaskExecutionControl(slot=slot)
        db.add(current)
    task_id = task.id
    current.token, current.task_kind, current.task_id = token, kind, task_id
    current.attempt, current.started_at, current.progress_at = task.attempt_count, now, now
    current.stop_requested_at = current.stop_reason = current.finished_at = current.source_disposition = None
    db.info["supervised_execution"] = (task.attempt_count, now, token.hex if kind == "job" else None)
    db.info["offline_package"] = kind == "job" and task.job_type == "offline_package"
    if kind == "import":
        db.info["cycle_kind"] = "append" if task.source_profile == "native_conversation_append_v1" else "import"
    elif task.job_type == "content_noise_scan":
        db.info["cycle_kind"] = "auto_scan" if (task.payload or {}).get("parent_task_id") else "scan"
    db.commit()
    # The default Session expires the entire row at commit. Hand off only
    # the identity that was just fenced, without starting a new transaction.
    return kind, task_id, token


def spawn(kind, task_id, token, *, reconcile=False, compact_serial=False):
    command = [sys.executable, "-m", "app.workers.execution_child", kind, str(task_id), str(token)]
    if reconcile:
        command.append("--reconcile")
    if compact_serial:
        command.append("--compact-serial")
    piped = kind in {"standby", "offline_template", "compact_template"}
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE} if piped else {}
    return subprocess.Popen(command, cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "CHAT_READER_EXECUTION_PARENT": str(os.getpid())},
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0, **pipes)


class PreparedExecution:
    """One independent, single-use child. No task or execution lease while idle."""
    def __init__(self, process):
        self.process = process
        self.ready = threading.Event()
        self.valid = False
        self._delivery_lock = threading.Lock()
        self._consumed = False
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        try:
            self.valid = self.process.stdout.readline(128) == b"chat-reader-executor-ready-v1\n"
            self.ready.set()
            if self.valid:
                while data := self.process.stdout.read1(65536):
                    # Preserve ordinary child stdout without a blocked pipe;
                    # stderr keeps its original inherited logging destination.
                    try:
                        remaining = memoryview(data)
                        while remaining:
                            written = os.write(sys.stdout.fileno(), remaining)
                            if written <= 0:
                                raise OSError("Child output forwarding stopped")
                            remaining = remaining[written:]
                    except (AttributeError, OSError, ValueError):
                        sys.stdout.write(data.decode("utf-8", errors="replace"))
                        sys.stdout.flush()
        except (OSError, ValueError):
            self.valid = False
        finally:
            self.ready.set()
            self.process.stdout.close()

    def activate(self, kind, task_id, token):
        if kind not in {"import", "job"}:
            raise ValueError("Unsupported prepared execution kind")
        task_id, token = uuid.UUID(str(task_id)), uuid.UUID(str(token))
        with self._delivery_lock:
            if self._consumed:
                raise RuntimeError("Prepared execution has already been consumed")
            self._consumed = True
            try:
                self.process.stdin.write(f"{kind}\t{task_id}\t{token}\n".encode("ascii"))
                self.process.stdin.flush()
            except (BrokenPipeError, OSError):
                # Delivery may have succeeded before the pipe failed. Never
                # start a second executor: reconcile this exact claimed token.
                pass
            finally:
                try:
                    self.process.stdin.close()
                except (BrokenPipeError, OSError):
                    pass
        return self.process

    def close(self):
        with self._delivery_lock:
            self._consumed = True
            try:
                self.process.stdin.close()
            except (BrokenPipeError, OSError):
                pass
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self._reader.join(timeout=2)


def prepare_execution_child(shutdown, *, compact_serial=False):
    options = {"compact_serial": True} if compact_serial else {}
    child = PreparedExecution(spawn("standby", uuid.UUID(int=0), uuid.UUID(int=0), **options))
    return _await_prepared(child, shutdown, required=True)


def _await_prepared(child, shutdown, *, required=False):
    deadline = time.monotonic() + 5
    while not child.ready.wait(timeout=0.05):
        if shutdown.requested or time.monotonic() >= deadline:
            child.close()
            # A speculative Windows handoff can expire after the active child
            # succeeded. It must not turn that completed cycle into a pause.
            if required and not shutdown.requested:
                raise _StandbyUnavailable(timed_out=True)
            return None
    if shutdown.requested or not child.valid or child.process.poll() is not None:
        child.close()
        return None
    return child


def _start_windows_handoff():
    """Overlap only module loading on Windows, which has no fork template."""
    if not _room_for_standby(running=False):
        return None
    process = None
    try:
        process = spawn("standby", uuid.UUID(int=0), uuid.UUID(int=0))
        return PreparedExecution(process)
    except (OSError, RuntimeError):
        # A failed speculative launch must never interrupt supervision of the
        # real execution. Closing the unused pipe also releases a late reader.
        if process is not None:
            process.stdin.close()
            process.stdout.close()
        logger.warning("worker_handoff_unavailable")
        return None


def _can_prepare_offline(running):
    # The burst probe measured 72 MiB of private template pages and
    # ~30 MiB extra at peak. Budget 80 + 44 and retain a password
    # workspace (68). Recheck after preparing, before committing a claim.
    if sys.platform != "linux" or (effective_total_memory_bytes() or 0) < 512 * MIB:
        return False
    needed = 68 + 44 + (0 if running else 80)
    return (available_memory_bytes() or 0) >= needed * MIB


def _offline_next(db):
    """Read only sort keys before paying for a cold template.

    Row locks or new arrivals can change the winner. A wrong prediction must
    only cost setup time. The locked claim still selects the actual task.
    """
    previous = _previous_owner(db, db.get(TaskExecutionControl, SLOT))
    now = datetime.now(timezone.utc)

    def head(model, field):
        order = _turn_order(model, previous, None, now)
        return db.query(field, *order).filter(
            model.status == "queued", eligible(model, now),
        ).order_by(*order).first()

    job = head(BackgroundJob, BackgroundJob.job_type)
    if not job or job[0] != "offline_package":
        return False
    source = head(ImportRecord, ImportRecord.id)
    return not source or _priority("job", job) < _priority("import", source)


def _offline_waiting(*, starting):
    """A hot template only needs to check whether any packages remain."""
    from sqlalchemy import or_, select
    with SessionLocal() as db:
        bound_worker_transaction(db)
        if starting:
            # Don't discard the clean mixed-work parent for a short offline
            # run between other foreground tasks. This hint never picks the
            # actual task, which is still chosen and locked by claim().
            now = datetime.now(timezone.utc)
            mixed = or_(
                select(ImportRecord.id).where(ImportRecord.status == "queued", eligible(ImportRecord, now)).exists(),
                select(BackgroundJob.id).where(
                    BackgroundJob.status == "queued", eligible(BackgroundJob, now),
                    BackgroundJob.job_type.not_in(("offline_package", "content_noise_scan")),
                ).exists(),
            )
            if db.scalar(select(mixed)):
                return False
            return _offline_next(db)
        pending = select(BackgroundJob.id).where(
            BackgroundJob.status == "queued", BackgroundJob.job_type == "offline_package", eligible(BackgroundJob),
        )
        return db.scalar(select(pending.exists()))


def _seconds(value):
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - value).total_seconds()


def supervise(child, token, reporter, shutdown, *, factory=SessionLocal,
              stall_seconds=STALL_SECONDS, grace_seconds=STOP_GRACE_SECONDS, on_tick=None, slot=SLOT):
    """Monitor one fenced identity. Optional partner admission uses an independent lease."""
    stop_started = None
    stop_reason = None
    pressure_before = worker_pressure_snapshot()
    unavailable_reported = False
    pressure_checked = 0.0
    while (exit_code := child.poll()) is None:
        try:
            with factory() as db:
                bound_worker_transaction(db)
                # A normal primary poll is read-only. Reserving the row on
                # every tick can block a commit fence or cause the worker's
                # SKIP LOCKED finalization to miss its own control record.
                query = db.query(TaskExecutionControl).filter_by(slot=slot, token=token)
                shutting_down = shutdown.requested or reporter.superseded
                locked = shutting_down or slot == SECONDARY
                if locked:
                    control = query.with_for_update(skip_locked=True).one_or_none()
                else:
                    control = query.one_or_none()
                    if (control is not None and not control.finished_at and not control.stop_requested_at
                            and _seconds(control.progress_at) >= stall_seconds):
                        # Progress may have advanced between our snapshot and
                        # the lock. Re-read this exact execution before stopping.
                        control = query.populate_existing().with_for_update(skip_locked=True).one_or_none()
                        locked = True
                if control is not None:
                    if shutting_down:
                        request_stop(db, control, "shutdown")
                    elif locked and _seconds(control.progress_at) >= stall_seconds:
                        request_stop(db, control, "stalled")
                    elif slot == SECONDARY and control.task_kind == "job" and time.monotonic() - pressure_checked >= 1:
                        from app.services.background_parallel import can_defer, under_pressure
                        pressure_checked = time.monotonic()
                        if under_pressure():
                            task = db.get(BackgroundJob, control.task_id)
                            if task and can_defer(task):
                                request_stop(db, control, "parallel_resource")
                    if control.stop_requested_at and stop_started is None:
                        stop_started = time.monotonic()
                        stop_reason = control.stop_reason if control.stop_reason in {
                            "user", "shutdown", "stalled", "parallel_resource", "supervisor_replaced",
                        } else "stop_requested"
                    if locked:
                        db.commit()
                unavailable_reported = False
        except SQLAlchemyError as exc:
            # Scheduling stays paused. A stop already observed still has its
            # finite local grace period even when PostgreSQL goes offline.
            if not unavailable_reported:
                structured_event(logger, logging.WARNING, "execution_control_unavailable", reason=_scheduling_reason(exc))
                unavailable_reported = True
        if (shutdown.requested or reporter.superseded) and stop_started is None:
            stop_started = time.monotonic()
            stop_reason = "shutdown"
        if stop_started is not None and time.monotonic() - stop_started >= grace_seconds:
            child.terminate()
            try:
                exit_code = child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                exit_code = child.wait(timeout=5)
            break
        # Keep the same control-check interval while running, but wake on OS
        # exit instead of adding an unconditional idle delay. The scheduling
        # loop must still verify reconciliation and the PostgreSQL lease.
        if on_tick and stop_started is None:
            on_tick()
        try:
            exit_code = child.wait(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            pass
    _observe_exit(pressure_before, exit_code, slot, stop_reason)


def reconcile_slot(slot, factory, retire_idle):
    with factory() as db:
        bound_worker_transaction(db)
        control = db.get(TaskExecutionControl, slot)
        if control is None or control.finished_at:
            return True
        identity = control.task_kind, control.task_id, control.token
    if retire_idle is not None:
        retire_idle()
    # A dead parent / replacement worker must verify the old database lease,
    # not just a PID or a stale heartbeat. No user job can start in this gap.
    with session_lease(engine, lock_for(slot)) as lease:
        if lease is None:
            with factory() as db:
                bound_worker_transaction(db)
                row = db.query(TaskExecutionControl).filter_by(slot=slot, token=identity[2]).with_for_update(skip_locked=True).one_or_none()
                if row:
                    request_stop(db, row, "supervisor_replaced")
                    db.commit()
            return False
    child = spawn(*identity, reconcile=True)
    try:
        child.wait(timeout=15)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)
        return False
    if child.returncode != 0:
        return False
    with factory() as db:
        bound_worker_transaction(db)
        control = db.get(TaskExecutionControl, slot)
        return bool(control and control.token == identity[2] and control.finished_at)


def reconcile_pending(factory=SessionLocal, *, retire_idle=None):
    return all(reconcile_slot(slot, factory, retire_idle) for slot in (SLOT, SECONDARY))


def supervise_pair(child, token, reporter, shutdown):
    """One election; at most one partner, and no maintenance until both exit."""
    thread = None
    reconcile_required = False
    next_probe = None
    backoff = 0

    def admit():
        nonlocal thread, reconcile_required, next_probe, backoff
        now = time.monotonic()
        if shutdown.requested or reporter.superseded or (next_probe is not None and now < next_probe):
            return
        if thread:
            if thread.is_alive():
                return
            thread.join()
            thread = None
        next_probe = now + 1
        try:
            # A failed spawn has a durable claim too. Do not issue another
            # claim while it is being fenced, even when no thread was started.
            if reconcile_required:
                if not reconcile_slot(SECONDARY, SessionLocal, None):
                    return
                reconcile_required = False
            with SessionLocal() as db:
                second = claim(db, partner=token)
            if second:
                reconcile_required = True
                # Spawn on the elected thread (Linux parent-death signal).
                other = spawn(*second)
                try:
                    monitor = threading.Thread(target=supervise, args=(other, second[2], reporter, shutdown),
                                               kwargs={"slot": SECONDARY})
                    monitor.start()
                except (RuntimeError, OSError) as exc:
                    # A child without a monitor must not keep writing. Its
                    # final outcome is still decided under the database lease.
                    other.terminate()
                    try:
                        other.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        other.kill()
                        other.wait(timeout=5)
                    raise OSError(errno.EAGAIN, "Partner monitor unavailable") from exc
                thread = monitor
            backoff = 0
        except (SQLAlchemyError, OSError) as exc:
            reason = _scheduling_reason(exc)
            backoff = min(RESOURCE_RETRY_MAX_SECONDS, max(1, backoff * 2)) if reason in BACKOFF_REASONS else 0
            next_probe = time.monotonic() + max(1, backoff)
            structured_event(logger, logging.WARNING, "partner_admission_deferred",
                             reason=reason, retry_after_seconds=max(1, backoff))
    try:
        # Begin the partner's cold start before the first monitor round trip.
        # claim() checks the primary token, cancellation and slot policy.
        if child.poll() is None:
            admit()
        supervise(child, token, reporter, shutdown, on_tick=admit)
    finally:
        if thread:
            thread.join()


def run_task_worker_forever(*, shutdown=None, prepare_child=None, execution_guard=None, compact_template=False,
                            ready=None):
    shutdown = shutdown or WorkerShutdown()
    if shutdown.requested:
        return
    # The documented launcher prepares before claiming. On a constrained
    # shared host preparation waits for eligible work instead of pinning RAM.
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    adaptive = prepare_child is None and getattr(spec, "name", None) in {
        "app.workers.import_worker", "app.workers.compact_server",
    }
    guarded = (adaptive and spec.name == "app.workers.compact_server"
               and execution_guard is not None and sys.platform == "linux")
    if adaptive:
        prepare_child = prepare_execution_child
    windows_handoff = (sys.platform == "win32" and execution_guard is None
                       and (prepare_child is None or prepare_child is prepare_execution_child))
    # A standalone supervisor on a small Linux host can also amortize
    # interpreter startup across a burst. Only the pristine helper forks.
    # The guard on the 256 MiB combined launcher must remain exclusive.
    reuse_standby = False
    if adaptive and sys.platform == "linux" and execution_guard is None:
        if compact_template:
            reuse_standby = True
        elif spec.name == "app.workers.import_worker":
            capacity = effective_total_memory_bytes()
            reuse_standby = capacity is not None and 512 * MIB <= capacity <= 1024 * MIB
    settings = get_settings()
    reporter = WorkerHeartbeatReporter(interval_seconds=settings.worker_heartbeat_interval_seconds)
    last_maintenance = time.monotonic()
    last_recovery = 0.0
    last_execution_exit_at = None
    maintenance_pass = 0
    maintenance_handoff = False
    empty_poll = False
    prepared = None
    template = None
    previous_offline = False
    template_unavailable = False
    retry_after_execution = False
    next_template_retry = 0.0
    standby_ready_at = None
    reporter_started = False
    resource_retry_seconds = 0.0
    previous_pause = None

    def record_pause(reason, delay):
        nonlocal previous_pause
        if previous_pause != (reason, delay):
            previous_pause = (reason, delay)
            level = logging.INFO if reason in {"supervision_lease", "execution_lease", "reconciliation"} else logging.WARNING
            structured_event(logger, level, "worker_scheduling_paused", reason=reason, retry_after_seconds=delay)

    def retire_idle():
        nonlocal prepared, template
        if template is not None:
            template.close()
            template = None
        if prepared is not None:
            prepared.close()
            prepared = None

    def preparation_failed():
        nonlocal template_unavailable, retry_after_execution
        retry_after_execution = getattr(template, "state", None) == "timed_out"
        template_unavailable = True
        retire_idle()
        if retry_after_execution:
            logger.warning("worker_template_ready_timeout")

    def prepare_compact(due):
        """Only the first healthy election prewarms an empty queue."""
        nonlocal template, standby_ready_at
        if not _room_for_standby(running=template is not None):
            retire_idle()
            return
        if reporter_started and not due:
            # Empty polls neither fork nor refresh the handoff window.
            if template is not None and time.monotonic() - standby_ready_at >= HANDOFF_SECONDS:
                retire_idle()
            return
        if template is None:
            from app.workers.offline_template import WorkerTemplate
            template = WorkerTemplate(spawn("compact_template", uuid.UUID(int=0), uuid.UUID(int=0)))
        if not template.ready_for_claim(shutdown):
            preparation_failed()
            if not shutdown.requested:
                logger.warning("compact_template_unavailable")
        elif not _room_for_standby(running=True):
            retire_idle()
        else:
            standby_ready_at = time.monotonic()

    try:
        if prepare_child is None:
            reporter.start()
            reporter_started = True
        while not shutdown.requested and not reporter.superseded:
            idle_poll_seconds = settings.import_worker_poll_seconds
            resource_failure = False
            try:
                # Once fully idle with no child, a read-only check can rule
                # out all work, including reconciliation. A positive result
                # must still go through election, execution locks and claim.
                # Never sleep with a connection, guard or workspace held here.
                if (empty_poll and adaptive and execution_guard is None
                        and prepared is None and template is None
                        and not maintenance_handoff and previous_pause is None
                        and time.monotonic() - last_maintenance < 30
                        and getattr(reporter, "maintenance_allowed", False) is True and _still_idle()):
                    shutdown.wait(idle_poll_seconds)
                    continue
                empty_poll = False
                with execution_guard or nullcontext(), session_lease(engine, SUPERVISION_LOCK) as guard:
                    if guard is None:
                        retire_idle()
                        record_pause("supervision_lease", settings.import_worker_poll_seconds)
                        shutdown.wait(settings.import_worker_poll_seconds)
                        continue
                    reconciled = (
                        reconcile_pending(retire_idle=retire_idle)
                        if prepared is not None or template is not None else reconcile_pending()
                    )
                    if not reconciled:
                        record_pause("reconciliation", settings.import_worker_poll_seconds)
                        shutdown.wait(settings.import_worker_poll_seconds)
                        continue
                    # A continuous user queue must not starve already-authorized
                    # staging cleanup. One bounded helper between executions,
                    # never alongside one, keeps the same resource/slot budget.
                    if not maintenance_handoff and time.monotonic() - last_maintenance >= 30:
                        # A warm general template has no database connection or
                        # task state. Its cleanup child takes the same execution
                        # lock as a standalone helper. Never prewarm for cleanup
                        # or extend the user handoff window for an empty queue.
                        if (reuse_standby and template is not None and not template.offline_only
                                and template.state == "idle" and _room_for_standby(running=True)
                                and time.monotonic() - standby_ready_at < HANDOFF_SECONDS):
                            helper = template.start_maintenance(maintenance_pass)
                        else:
                            retire_idle()
                            helper = spawn("maintenance", uuid.UUID(int=maintenance_pass), uuid.UUID(int=0))
                        maintenance_pass = (maintenance_pass + 1) % MAINTENANCE_LANE_COUNT
                        try:
                            helper.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            helper.kill()
                            helper.wait(timeout=5)
                        finally:
                            last_maintenance = time.monotonic()
                        if helper.returncode != 0:
                            retire_idle()
                            logger.warning("worker_maintenance_deferred")
                        if guarded:
                            # One process per turn in the shared workspace. An
                            # export or preview already queued gets its turn
                            # before we start another interpreter. Re-elect and
                            # reconcile after releasing both locks. Even a long
                            # foreground request must leave a user poll due.
                            maintenance_handoff = True
                            continue
                    maintenance_handoff = False
                    # OS process exit does not immediately release PostgreSQL's
                    # backend lease. This also fences a just-terminated helper.
                    with session_lease(engine, EXECUTION_LOCK) as idle_lease:
                        if idle_lease is None:
                            retire_idle()
                            record_pause("execution_lease", settings.import_worker_poll_seconds)
                            shutdown.wait(settings.import_worker_poll_seconds)
                            continue
                        defer_preparation = False
                        preparation_start = time.monotonic()
                        if windows_handoff and prepared is not None and previous_offline:
                            if (not _room_for_standby(running=True)
                                    or time.monotonic() - last_execution_exit_at >= HANDOFF_SECONDS):
                                retire_idle()
                                previous_offline = False
                        if adaptive and sys.platform == "linux" and previous_offline and not template_unavailable:
                            # A general parent has not seen the offline child's
                            # input. Switch profiles only for a predicted burst.
                            # A mixed queue still goes through prepare_compact's
                            # ordinary headroom, expiry and fresh-child checks.
                            offline_ready = template is not None and template.offline_only
                            if not _can_prepare_offline(running=offline_ready) or not _offline_waiting(
                                starting=not offline_ready,
                            ):
                                if offline_ready:
                                    retire_idle()
                                previous_offline = False
                            else:
                                from app.workers.offline_template import OfflineTemplate
                                if not offline_ready:
                                    retire_idle()
                                    template = OfflineTemplate(spawn("offline_template", uuid.UUID(int=0), uuid.UUID(int=0)))
                                if not template.prepare(shutdown):
                                    preparation_failed()
                                    logger.warning("offline_template_unavailable")
                                elif not _can_prepare_offline(running=True):
                                    retire_idle()
                                    previous_offline = False
                        # A cold standalone worker only needs one cheap queue
                        # probe per idle poll. A real completion, never a poll
                        # or maintenance pass, opens the brief warm handoff.
                        queue_hint = None
                        if (adaptive and spec.name == "app.workers.import_worker"
                                and template is None and not compact_template
                                and (last_execution_exit_at is None
                                     or preparation_start - last_execution_exit_at >= HANDOFF_SECONDS)
                                and not _room_for_idle_child(running=prepared is not None)):
                            queue_hint = _queue_state()
                            due, legacy_recovery_needed = queue_hint
                            if not due:
                                retire_idle()
                                defer_preparation = True
                        # A dedicated worker can run an isolated task directly
                        # in its prepared process. Keeping a fork parent as well
                        # adds copy-on-write pages with no startup time to save.
                        # Switch only between jobs, never discard a ready child.
                        # Don't scan both queues for a second row if we can't
                        # start a template anyway. The ordinary due-work check
                        # below still admits a single fresh executor.
                        if (not defer_preparation and reuse_standby and not template_unavailable and not previous_offline
                                and prepared is None
                                and (compact_template or template is not None
                                     or (_room_for_standby(running=False) and _standalone_backlog()))):
                            queue_hint = queue_hint if queue_hint is not None else _queue_state()
                            due, legacy_recovery_needed = queue_hint
                            prepare_compact(due)
                            defer_preparation = not due
                        if shutdown.requested or reporter.superseded:
                            break
                        if not defer_preparation and prepare_child is not None and template is None:
                            if prepared is not None and prepared.process.poll() is not None:
                                retire_idle()
                            if adaptive and queue_hint is None and not _room_for_standby(running=prepared is not None):
                                due, legacy_recovery_needed = _queue_state()
                                if not due:
                                    retire_idle()
                                    defer_preparation = True
                            if not defer_preparation and prepared is None:
                                if guarded:
                                    # Reclaim cold API plans before starting a fresh interpreter.
                                    # Active sessions retain their own statements and leases.
                                    from app.core.memory import release_idle_heap
                                    engine.clear_compiled_cache()
                                    release_idle_heap()
                                    prepared = prepare_child(shutdown, compact_serial=True)
                                else:
                                    prepared = prepare_child(shutdown)
                        if shutdown.requested or reporter.superseded:
                            break
                        if prepare_child is not None and not defer_preparation and prepared is None and template is None:
                            raise _StandbyUnavailable()
                        prepared_at = time.monotonic()
                        if not reporter_started:
                            # The elected supervisor has reconciled both slots
                            # and holds the execution lease before it reports.
                            reporter.start()
                            reporter_started = True
                        if ready is not None and not ready.is_set():
                            # start() can return after a failed initial write.
                            # Require a committed registration from this elected
                            # process, never a prior instance's heartbeat.
                            if not reporter.maintenance_allowed:
                                raise OSError("Initial worker registration unavailable")
                            ready.set()
                        # Work arriving after the hint waits one normal poll.
                        # It must never bypass preparation or the token fence.
                        identity = None
                        if not defer_preparation:
                            with SessionLocal() as db:
                                if template is not None and template.offline_only:
                                    identity = claim(db, offline_only=True)
                                else:
                                    identity = claim(db)
                                needs_regular_child = db.info.get("needs_regular_child", False)
                                bounded = db.info.get("bounded_plugin", False)
                                parallel = db.info.get("parallel_candidate", bounded)
                                execution = db.info.get("supervised_execution")
                                offline = db.info.get("offline_package", False)
                                cycle_kind = db.info.get("cycle_kind")
                                legacy_recovery_needed = db.info.get("legacy_recovery_needed", True)
                            if template is not None and not identity:
                                retire_idle()
                                previous_offline = False
                                if needs_regular_child:
                                    continue
                    previous_pause = None
                    if identity:
                        reporter.set_busy(identity[0], identity[1], execution=execution)
                        delivery_at = time.monotonic()
                        if template is not None:
                            child = template.activate(*identity)
                        elif prepared is not None:
                            child = prepared.activate(*identity)
                            prepared = None
                        else:
                            child = spawn(*identity)
                        # Only overlap after two consecutive single-slot offline
                        # jobs. A standby has no task, connection or lease and is
                        # never activated before a fresh, fully guarded claim.
                        if windows_handoff and previous_offline and offline and not parallel:
                            prepared = _start_windows_handoff()
                        (supervise_pair if parallel and not guarded else supervise)(child, identity[2], reporter, shutdown)
                        last_execution_exit_at = time.monotonic()
                        # Cold execution remains the fallback. Do not retry an
                        # identity or loop on an empty queue. A clean exit can
                        # re-enable preparation on the next fenced election.
                        if (retry_after_execution and child.returncode == 0
                                and not shutdown.requested and not reporter.superseded
                                and last_execution_exit_at >= next_template_retry):
                            template_unavailable = False
                            retry_after_execution = False
                            next_template_retry = last_execution_exit_at + 60
                            logger.warning("worker_template_retry_eligible")
                        previous_offline = offline and child.returncode == 0
                        if windows_handoff and prepared is not None:
                            if (not previous_offline or reporter.superseded or shutdown.requested
                                    or not _room_for_standby(running=True)):
                                retire_idle()
                            else:
                                prepared = _await_prepared(prepared, shutdown)
                        if offline or cycle_kind:
                            structured_event(logger, logging.INFO, "offline_worker_cycle" if offline else "data_worker_cycle",
                                category="offline" if offline else cycle_kind,
                                forked=template is not None, exited_cleanly=child.returncode == 0,
                                reconciliation_pending=child.returncode == 2,
                                prepare_ms=round(1000 * (prepared_at - preparation_start), 3),
                                claim_ms=round(1000 * (delivery_at - prepared_at), 3),
                                execution_exit_ms=round(1000 * (last_execution_exit_at - delivery_at), 3))
                        if template is not None and (child.returncode != 0 or (template.offline_only and not offline)):
                            retire_idle()
                        elif template is not None and not template.offline_only:
                            standby_ready_at = last_execution_exit_at
                        # Canonical outcome and lock release are checked on
                        # the next iteration before any further admission.
                        # Do not add an idle poll after real execution; an
                        # empty or unavailable lane still backs off below.
                        continue
                    else:
                        reporter.set_idle()
                        # Housekeeping never owns a second user slot. Isolate
                        # Recovery is only eligible without a canonical user
                        # execution. A legacy live owner still blocks admission.
                        for lane, due in (("recovery", last_recovery),):
                            if shutdown.requested or time.monotonic() - due <= 30:
                                continue
                            if lane == "recovery" and legacy_recovery_needed is False:
                                last_recovery = time.monotonic()
                                continue
                            retire_idle()
                            helper = spawn(lane, uuid.UUID(int=maintenance_pass if lane == "maintenance" else 0), uuid.UUID(int=0))
                            if lane == "maintenance":
                                maintenance_pass = (maintenance_pass + 1) % MAINTENANCE_LANE_COUNT
                            try:
                                helper.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                helper.kill()
                                helper.wait(timeout=5)
                                raise
                            if helper.returncode != 0:
                                raise OSError("Worker housekeeping is unavailable")
                            if lane == "recovery":
                                last_recovery = time.monotonic()
                            else:
                                last_maintenance = time.monotonic()
                        if (
                            legacy_recovery_needed is False
                            and last_execution_exit_at is not None
                            and 0 <= time.monotonic() - last_execution_exit_at < HANDOFF_SECONDS
                        ):
                            # A serial browser batch admits its next child only
                            # after reading/downloading the previous result.
                            # Bound that healthy post-exit handoff to 250ms for
                            # five seconds, without shortening outage/lease/
                            # unknown-state backoff or renewing it on empty reads.
                            idle_poll_seconds = min(idle_poll_seconds, 0.25)
                        elif legacy_recovery_needed is False:
                            empty_poll = True
            except (SQLAlchemyError, OSError, subprocess.TimeoutExpired) as exc:
                empty_poll = False
                # An unknown database/lease boundary must not retain an idle
                # interpreter prepared under the previous healthy guard.
                if template is not None:
                    template_unavailable = True
                retire_idle()
                idle_poll_seconds = settings.import_worker_poll_seconds
                # After a failed fork, reconciliation still owns the claimed
                # execution. Back off only on resource exhaustion. In
                # particular a lease outage keeps its ordinary poll interval.
                reason = _scheduling_reason(exc)
                resource_failure = reason in BACKOFF_REASONS
                if resource_failure:
                    resource_retry_seconds = min(
                        RESOURCE_RETRY_MAX_SECONDS,
                        max(1.0, idle_poll_seconds, resource_retry_seconds * 2),
                    )
                    idle_poll_seconds = max(idle_poll_seconds, resource_retry_seconds)
                record_pause(reason, idle_poll_seconds)
            finally:
                if not resource_failure:
                    resource_retry_seconds = 0.0
            shutdown.wait(idle_poll_seconds)
    finally:
        retire_idle()
        reporter.stop()
