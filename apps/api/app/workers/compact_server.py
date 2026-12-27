"""Opt-in, single-process API and elected supervisor for a small Linux host.

Only the supervisor shares the API's model registry. The election, execution
leases, fresh interpreters and stop/reconciliation paths remain unchanged.
Run one instance behind the local gateway instead of separate API and worker
commands. A failed supervisor must take the API down with it.
"""
import sys
from threading import Thread

from app.workers.shutdown import WorkerShutdown


def serve(server, supervise):
    shutdown = WorkerShutdown()
    failed = False

    def supervise_until_stopped():
        nonlocal failed
        try:
            supervise(shutdown=shutdown)
        finally:
            if not shutdown.requested:
                failed = True
                server.should_exit = True

    worker = Thread(target=supervise_until_stopped, name="reader-supervisor")
    worker.start()
    try:
        server.run()
    finally:
        shutdown.request(0, None)
        worker.join()
    return 3 if failed or not server.started else 0


def main():
    if sys.platform != "linux":
        raise RuntimeError("The compact launcher requires Linux process supervision")
    from functools import partial
    import uvicorn
    from sqlalchemy.orm import configure_mappers
    from app.core.memory import effective_total_memory_bytes
    from app.main import app
    from app.services.auth import compact_workspace
    from app.services.worker_supervisor import run_task_worker_forever

    # Complete registration in a single thread before either role starts.
    configure_mappers()
    config = uvicorn.Config(app, host="127.0.0.1", port=8000, workers=1, access_log=False)
    capacity = effective_total_memory_bytes()
    if capacity is None or capacity > 256 << 20:
        return serve(uvicorn.Server(config), run_task_worker_forever)
    with compact_workspace() as guard:
        return serve(uvicorn.Server(config), partial(run_task_worker_forever, execution_guard=guard))


if __name__ == "__main__":
    raise SystemExit(main())
