"""Linux offline bursts. Only a pristine, single-threaded interpreter forks.

The supervisor keeps its normal election and claims one job at a time. The
template reads a one-byte start command, forks *before* any task is delivered,
and waits for physical exit. Each child must still acquire the execution lease,
validate its token and reconcile normally. No connection or task state returns
to the parent. The only possible responses are ready, exited and failed.
"""
import gc
import os
import select
import subprocess
import sys
import time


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


def prepare_offline_process(engine, bind_to_parent):
    if sys.platform != "linux":
        raise RuntimeError("Offline process templates require Linux")
    from sqlalchemy.orm import configure_mappers
    from app import models

    models._register_offline_models()
    # These imports resolve the same handlers that a cold offline job loads.
    # Never run them inside the supervisor or fork its heartbeat threads.
    from app.services import background_jobs, offline_download, offline_packages  # noqa: F401
    from app.services import extension_parallel, feature_policies  # noqa: F401

    configure_mappers()
    gc.collect()
    gc.freeze()
    parent = os.getpid()
    while command := os.read(0, 1):
        if command != b"S":
            raise RuntimeError("Invalid preparation command")
        if not _clean(engine):
            raise RuntimeError("Unsafe offline template state")
        pid = os.fork()
        if pid == 0:
            if not bind_to_parent(parent):
                os._exit(3)
            os.write(1, b"R")
            os.dup2(2, 1)  # only the template can report completion
            return True
        _, status = os.waitpid(pid, 0)
        if status != 0:
            os.write(1, b"E")
            break
        os.write(1, b"D")
    return False


class OfflineTemplate:
    """A single-use execution handle whose clean parent can prepare another."""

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
            raise RuntimeError("Offline child still assigned")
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
        return False

    def activate(self, kind, task_id, token):
        if self.state != "ready" or kind != "job":
            raise RuntimeError("Invalid offline handoff")
        self.state = "running"
        # A broken pipe is an uncertain handoff. The supervisor closes the
        # template and reconciles the original token before another claim.
        self.process.stdin.write(f"job\t{task_id}\t{token}\n".encode("ascii"))
        self.process.stdin.flush()
        return self

    def poll(self, timeout=0):
        if self.state == "running":
            reply = self._response(timeout)
            if reply is not None:
                self.returncode = 0 if reply == b"D" else 3
                self.state = "idle" if self.returncode == 0 else "failed"
        return self.returncode

    def wait(self, timeout):
        if self.poll(timeout) is None:
            raise subprocess.TimeoutExpired("offline child", timeout)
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
