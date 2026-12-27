"""Keep database waiters out of the synchronous request thread pool."""
from anyio import CapacityLimiter, fail_after
from anyio.lowlevel import RunVar
from fastapi import Request
from starlette.concurrency import run_in_threadpool

from app.core.database import engine
from app.core.memory import effective_total_memory_bytes
from app.services.auth import PASSWORD_WAIT_SECONDS, PasswordBusy


_slots = RunVar("reader_database_slots", default=None)


def _limits():
    limits = _slots.get()
    if limits is None:
        # QueuePool normally keeps five connections and permits ten temporary
        # ones. Leave spare connections for independent snapshots and cleanup.
        size = max(1, engine.pool.size())
        limits = {
            "lookup": CapacityLimiter(size),
            "request": CapacityLimiter(size),
            "stream": CapacityLimiter(max(1, size // 2)),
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
            try:
                with fail_after(PASSWORD_WAIT_SECONDS):
                    await slot.acquire()
            except TimeoutError as exc:
                raise PasswordBusy() from exc
            try:
                yield
            finally:
                slot.release()
            return
    stream = request.method == "GET" and (
        path.endswith(("/download", "/content")) or "/exports/" in path
    )
    async with limits["stream" if stream else "request"]:
        yield
