"""Keep database waiters out of the synchronous request thread pool."""
import time

from anyio import CapacityLimiter, fail_after
from anyio.lowlevel import RunVar
from fastapi import Request
from starlette.concurrency import run_in_threadpool

from app.core.database import engine
from app.core.memory import effective_total_memory_bytes
from app.core.observability import login_metrics, login_timer
from app.services.auth import PasswordBusy, login_deadline


_slots = RunVar("reader_database_slots", default=None)
# Reserve time for verification, the final transaction and delivery within
# the Web client's ten-second request deadline. Never start a second wait.
PASSWORD_WAIT_SECONDS = 8.0


def _limits():
    limits = _slots.get()
    if limits is None:
        # QueuePool normally keeps five connections and permits ten temporary
        # ones. Leave spare connections for independent snapshots and cleanup.
        size = max(1, engine.pool.size())
        streams = max(1, size // 2)
        capacity = effective_total_memory_bytes()
        # One extra prepared download on the measured 1 GiB+ configuration.
        # The default pool can still serve 5 lookups, 5 requests, 3 streams
        # and a password check with one connection left over.
        extra = int(size == 5 and capacity is not None and capacity >= 1024**3)
        limits = {
            "lookup": CapacityLimiter(size),
            "request": CapacityLimiter(size),
            "stream": CapacityLimiter(streams + extra),
            "file": CapacityLimiter(streams),
            "password": CapacityLimiter(1),
        }
        _slots.set(limits)
    return limits


async def short_query(function, *args):
    """An authentication or policy lookup returns its connection before exit."""
    if engine.dialect.name != "postgresql":
        return await run_in_threadpool(function, *args)
    async with _limits()["lookup"]:
        return await run_in_threadpool(function, *args)


async def request_slot(request: Request):
    # FastAPI reads the body before dependencies. A slow upload therefore
    # cannot occupy an endpoint slot. Register before get_db so its finalizer
    # releases the connection before we wake the next waiter.
    path = request.url.path
    if engine.dialect.name != "postgresql" or path in ("/health", "/api/health", "/api/app-info"):
        yield
        return
    limits = _limits()
    if path == "/api/auth/login":
        capacity = effective_total_memory_bytes()
        if capacity is not None and capacity <= 1024**3:
            slot = limits["password"]
            deadline = time.monotonic() + PASSWORD_WAIT_SECONDS
            if (metrics := login_metrics.get()) is not None:
                metrics.queue_depth = slot.statistics().tasks_waiting
            try:
                with login_timer("queue_ms"), fail_after(PASSWORD_WAIT_SECONDS):
                    await slot.acquire()
            except TimeoutError as exc:
                raise PasswordBusy("queue_timeout") from exc
            token = login_deadline.set(deadline)
            try:
                yield
            finally:
                login_deadline.reset(token)
                slot.release()
            return
    stream = request.method == "GET" and (
        path.endswith(("/download", "/content")) or "/exports/" in path
    )
    if stream and not (path.startswith("/api/conversations/") and
                       path.endswith(("/exports/markdown", "/exports/canjson"))):
        # Keep long-lived file transfers at their existing limit. Waiting for
        # either permit is asynchronous and happens before DB acquisition.
        async with limits["file"], limits["stream"]:
            yield
    else:
        async with limits["stream" if stream else "request"]:
            yield
