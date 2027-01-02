"""Linux worker bursts. Only a pristine, single-threaded interpreter forks.

The supervisor keeps its normal election and claims one job at a time. The
template reads a one-byte start command, forks *before* any task is delivered,
and waits for physical exit. Each child must still acquire the execution lease,
validate its token and reconcile normally. No connection or task state returns
to the parent. Distinguish unfinished reconciliation from other exit failures.
"""
import gc
import os
import select
import subprocess
import sys
import time
import uuid


def _clean(engine):
    if len(os.listdir("/proc/self/task")) != 1 or engine.pool.checkedout() or engine.pool.checkedin():
        return False
    for fd in os.listdir("/proc/self/fd"):
        if int(fd) <= 2:
            continue
        try:
            os.readlink(f"/proc/self/fd/{fd}")
        except FileNotFoundError:  # listdir's own, already closed, directory
            continue
        return False
    return True


def prepare_process(engine, bind_to_parent, *, offline_only):
    if sys.platform != "linux":
        raise RuntimeError("Worker process templates require Linux")
    from sqlalchemy.orm import configure_mappers

    from app import models
    models._register_offline_models()
    from app.services import background_jobs, offline_download, offline_packages  # noqa: F401
    from app.services import extension_parallel, feature_policies  # noqa: F401
    if not offline_only:
        # Only module definitions and mappers. No statement, task identity,
        # source or scanner is opened by the fork parent.
        from app.services import (  # noqa: F401
            cleanup_learning, content_cleanup, derived_rebuild, import_queue, selective_append,
        )
        # Reuse definitions shared by the cleanup, analysis, import and
        # append paths. Never evaluate policy, open a source or start a
        # cleanup here. Offline-only parents keep their smaller import graph.
        from app.services import export_retention  # noqa: F401
        from app.services.adaptive_import import (  # noqa: F401
            context_archive, reentry, service, source_cleanup,
        )
        from app.services.assets import lifecycle  # noqa: F401
        from app.services.import_pipeline import stream_draft  # noqa: F401
        from app.services.search import projection_check  # noqa: F401

    configure_mappers()
    gc.collect()
    gc.freeze()
    parent = os.getpid()
    while command := os.read(0, 1):
        if command != b"S" and (offline_only or command != b"M"):
            raise RuntimeError("Invalid preparation command")
        if not _clean(engine):
            raise RuntimeError("Unsafe worker template state")
        pid = os.fork()
        if pid == 0:
            if not bind_to_parent(parent):
                os._exit(3)
            if command == b"S":
                os.write(1, b"R")
            os.dup2(2, 1)  # only the template can report completion
            return command
        _, status = os.waitpid(pid, 0)
        if status != 0:
            os.write(1, b"F" if os.waitstatus_to_exitcode(status) == 2 else b"E")
            break
        os.write(1, b"D")
    return None


class WorkerTemplate:
    """A single-use execution handle whose clean parent can prepare another."""

    offline_only = False

    def __init__(self, process):
        self.process = process
        self.state = "idle"
        self.returncode = None

    def _response(self, timeout):
        source = self.process.stdout
        if not select.select([source], [], [], timeout)[0]:
            return None
        return os.read(source.fileno(), 1)

    def prepare(self, shutdown):
        if self.state != "idle":
            raise RuntimeError("Worker child still assigned")
        self.state = "starting"
        self.returncode = None
        self.process.stdin.write(b"S")
        self.process.stdin.flush()
        deadline = time.monotonic() + 5
        while not shutdown.requested and time.monotonic() < deadline:
            reply = self._response(.05)
            if reply is not None:
                if reply != b"R":
                    break
                self.state = "ready"
                return True
        else:
            # Only the deadline of a still-live process is transient. A bad
            # reply, EOF or shutdown must not authorize another preparation.
            if not shutdown.requested and self.process.poll() is None:
                self.state = "timed_out"
        return False

    def ready_for_claim(self, shutdown):
        if self.state == "idle":
            return self.prepare(shutdown)
        # A child prepared at startup can die while the queue is empty.
        # An unsolicited exit byte or EOF invalidates that READY.
        return (self.state == "ready" and self.process.poll() is None
                and self._response(0) is None)

    def activate(self, kind, task_id, token):
        if self.state != "ready" or kind not in {"job", "import"} or (self.offline_only and kind != "job"):
            raise RuntimeError("Invalid worker handoff")
        task_id, token = uuid.UUID(str(task_id)), uuid.UUID(str(token))
        self.state = "running"
        # A broken pipe is an uncertain handoff. The supervisor closes the
        # template and reconciles the original token before another claim.
        self.process.stdin.write(f"{kind}\t{task_id}\t{token}\n".encode("ascii"))
        self.process.stdin.flush()
        return self

    def start_maintenance(self, lane):
        """Use one fresh child, with no task identity or claim in the pipe."""
        from app.services.worker_maintenance import MAINTENANCE_LANE_COUNT

        if self.offline_only or self.state != "idle" or type(lane) is not int or not 0 <= lane < MAINTENANCE_LANE_COUNT:
            raise RuntimeError("Invalid maintenance handoff")
        self.state = "running"
        self.returncode = None
        # The parent consumes only M and waits. Its child consumes exactly
        # one lane byte. The caller's existing five-second limit covers both.
        self.process.stdin.write(b"M" + bytes([lane]))
        self.process.stdin.flush()
        return self

    def poll(self, timeout=0):
        if self.state == "running":
            reply = self._response(timeout)
            if reply is not None:
                self.returncode = {b"D": 0, b"F": 2}.get(reply, 3)
                self.state = "idle" if self.returncode == 0 else "failed"
        return self.returncode

    def wait(self, timeout):
        if self.poll(timeout) is None:
            raise subprocess.TimeoutExpired("worker child", timeout)
        return self.returncode

    def terminate(self):
        self.process.terminate()

    def kill(self):
        self.process.kill()

    def close(self):
        self.state = "closed"
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        finally:
            self.process.stdout.close()


class OfflineTemplate(WorkerTemplate):
    offline_only = True
