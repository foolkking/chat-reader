"""Experimental launch for the isolated Linux lab only.

Share read-only model metadata before either server has a connection, request
or thread. The coordinator and both full services remain in the same cgroup.
Execution children still use the production single-use interpreter protocol.
"""
import gc
import os
from pathlib import Path
import runpy
import signal
import sys


def ensure_clean(pool):
    if (pool.checkedin() or pool.checkedout() or len(os.listdir("/proc/self/task")) != 1
            or any(p.is_socket() for p in Path("/proc/self/fd").iterdir())):
        raise RuntimeError("Unsafe preload boundary")


def main():
    if (sys.platform != "linux" or os.getenv("APP_ENV") != "test"
            or os.getenv("MATRIX_PRELOAD") != "1" or os.getenv("GROUP_BYTES") != str(256 << 20)):
        raise RuntimeError("Only available in the disposable small-stack laboratory")
    sys.path.insert(0, "/app")
    gc.disable()
    from sqlalchemy.orm import configure_mappers
    from app.core.database import engine
    import app.services.worker_supervisor  # noqa: F401

    configure_mappers()
    ensure_clean(engine.pool)
    gc.freeze()
    children = set()

    def stop(*_):
        for pid in children:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    for service in ("worker", "api"):
        pid = os.fork()
        if pid == 0:
            gc.enable()
            engine.dispose(close=False)
            Path("/proc/self/comm").write_text("reader-" + service, encoding="ascii")
            if service == "worker":
                runpy.run_module("app.workers.import_worker", run_name="__main__", alter_sys=True)
            else:
                import uvicorn
                uvicorn.run("app.main:app", host="127.0.0.1", port=8000, access_log=False)
            return 0
        children.add(pid)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    pid, status = os.wait()
    children.remove(pid)
    stop()
    return os.waitstatus_to_exitcode(status) or 3


if __name__ == "__main__":
    raise SystemExit(main())
