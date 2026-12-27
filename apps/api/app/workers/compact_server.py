"""Opt-in, single-process API and elected supervisor for a small Linux host.

Only the supervisor shares the API's model registry. The election, execution
leases, fresh interpreters and stop/reconciliation paths remain unchanged.
Run one instance behind the local gateway instead of separate API and worker
commands. A failed supervisor must take the API down with it.
"""
import signal
import sys
import time
from functools import partial
from threading import Event, Lock, Thread

from app.workers.shutdown import WorkerShutdown


def serve(server, supervise, *, web=None, worker_ready=None):
    shutdown = WorkerShutdown()
    failed = False

    def run_role(role):
        nonlocal failed
        try:
            role(shutdown=shutdown)
        finally:
            if not shutdown.requested:
                failed = True
                server.should_exit = True

    roles = [("reader-supervisor", supervise)]
    if web is not None:
        roles.append(("reader-web-listener", web))
    threads = []
    try:
        for name, role in roles:
            thread = Thread(target=run_role, args=(role,), name=name)
            thread.start()
            threads.append(thread)
        # A listening API is the gateway's readiness signal. On one CPU the
        # HTTP routes can otherwise win the race with election and prewarming.
        if worker_ready is not None:
            deadline = time.monotonic() + 45
            while not server.should_exit and not worker_ready.wait(0.1):
                if time.monotonic() >= deadline:
                    return 3
            if server.should_exit:
                return 3
        server.run()
    finally:
        shutdown.request(0, None)
        for thread in threads:
            thread.join()
    return 3 if failed or not server.started else 0


def _run(server, supervise, **kwargs):
    # Uvicorn restores and re-raises the captured signal on return. Receive it
    # here so serve() still gets to drain the supervisor and reap its children.
    def stop(_signum, _frame):
        server.should_exit = True

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        ready = Event()
        return serve(server, partial(supervise, ready=ready), worker_ready=ready, **kwargs)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main():
    if sys.platform != "linux":
        raise RuntimeError("The compact launcher requires Linux process supervision")
    import argparse
    import uvicorn
    from sqlalchemy.orm import configure_mappers
    from app.core.memory import effective_total_memory_bytes
    from app.main import app
    from app.services.auth import compact_workspace
    from app.services.worker_supervisor import run_task_worker_forever

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-entry", help="Local Next standalone server.js for hosts up to 512 MiB")
    args = parser.parse_args()
    # Complete registration in a single thread before either role starts.
    configure_mappers()
    config = uvicorn.Config(app, host="127.0.0.1", port=8000, workers=1, access_log=False)
    capacity = effective_total_memory_bytes()
    if capacity is None or capacity > 256 << 20:
        if not args.web_entry:
            return _run(uvicorn.Server(config), run_task_worker_forever)
        if capacity is None or capacity > 512 << 20:
            parser.error("--web-entry requires a measured memory limit of at most 512 MiB")
        from app.workers.compact_web import web_listener

        # At this tier only Web idles out. Holding the password workspace for
        # the lifetime of a worker job can block logins during a long restore.
        with web_listener(args.web_entry, Lock(), Event()) as web:
            supervisor = partial(run_task_worker_forever, compact_template=True)
            return _run(uvicorn.Server(config), supervisor, web=web)
    from app.core.database import release_surplus_connections
    from app.workers.compact_web import SupervisorGuard, web_listener
    release_surplus_connections()
    drain = Event()
    with compact_workspace(web_drain=drain) as guard:
        supervisor = partial(run_task_worker_forever, execution_guard=SupervisorGuard(guard, drain))
        if args.web_entry:
            with web_listener(args.web_entry, guard, drain) as web:
                return _run(uvicorn.Server(config), supervisor, web=web)
        return _run(uvicorn.Server(config), supervisor)


if __name__ == "__main__":
    raise SystemExit(main())
