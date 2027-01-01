"""Keep database waiters out of the synchronous request thread pool."""
from collections import deque
from contextlib import asynccontextmanager, nullcontext
from contextvars import ContextVar
import secrets
import time

from anyio import CapacityLimiter, fail_after
from anyio.lowlevel import RunVar
from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.core.compact import current_workspace
from app.core.database import engine
from app.core.memory import effective_total_memory_bytes
from app.core.observability import login_metrics, login_timer
from app.services.auth import PasswordBusy, login_deadline


_slots = RunVar("reader_database_slots", default=None)
_admission = RunVar("reader_login_admission", default=None)
_previews = RunVar("reader_previews", default=None)
# Only the middle of a small-stack preview burst may use lighter cleanup.
# Copy a boolean into the endpoint thread, never the loop's mutable queue.
preview_handoff = ContextVar("reader_preview_handoff", default=False)
# Reserve time for verification, the final transaction and delivery within
# the Web client's ten-second request deadline. Never start a second wait.
PASSWORD_WAIT_SECONDS = 8.0


class LoginAdmission:
    """Pace cooperating clients before they send a password.

    An anonymous place in this process has no authority. It never claims a
    password slot, and the login endpoint neither requires nor accepts it.
    Only the ASGI loop accesses this state, with no await inside poll().
    """
    MAX_PENDING = 2048
    WINDOW = 12

    def __init__(self):
        self.pending: dict[str, float] = {}
        self.issued: deque[float] = deque()
        self.departures: deque[float] = deque(maxlen=25)
        self.next_expiry = float("inf")
        self.capacity_checked_until = 0.0

    def cancel(self, place: str) -> None:
        # A cancellation is not a handoff. It must neither inflate the
        # observed verification rate nor release an already issued allowance.
        self.pending.pop(place, None)
        if not self.pending:
            self.next_expiry = float("inf")
            self.departures.clear()

    def poll(self, place: str | None, active: int, now: float):
        # Keep a short allowance for the trip from ready response to POST.
        # Including the actual queue protects slower hosts and direct clients.
        while self.issued and self.issued[0] <= now:
            self.issued.popleft()
        # Renewals and departures may leave an earlier alarm, never a later
        # one. A burst of new requests need not rescan every pending place.
        if now >= self.next_expiry:
            for key in [key for key, expiry in self.pending.items() if expiry <= now]:
                del self.pending[key]
            self.next_expiry = min(self.pending.values(), default=float("inf"))
            if not self.pending:
                self.departures.clear()
        if place is not None and place not in self.pending:
            raise PasswordBusy("admission_expired")
        if place is None:
            if len(self.pending) >= self.MAX_PENDING:
                raise PasswordBusy("admission_full")
            ahead = len(self.pending)
        else:
            # Even the shortest estimate saturates at 20 seconds by here.
            # Avoid walking thousands of positions for each far-back poll.
            ahead = next(i for i, key in enumerate(self.pending)
                         if key == place or i >= self.WINDOW + 167)
        backlog = ahead + active + len(self.issued)
        if backlog < self.WINDOW:
            if place is not None:
                del self.pending[place]
                self.departures.append(now)
                if not self.pending:
                    self.departures.clear()
            self.issued.append(now + 1.25)
            return {"ready": True}
        # Preserve insertion order across polls. Clients far back sleep
        # locally. A closed tab drops out shortly after its next check is due.
        # Estimate checks from the same backlog used to admit. Ignoring the
        # in-flight clients made the front of a busy queue poll every 400 ms.
        interval = 120
        if (ahead > 8 and len(self.departures) == self.departures.maxlen
                and now - self.departures[-1] < 2):
            # Only steady, slower queues need a longer delay. Wake a little
            # before the observed pace and keep the front responsive to exits.
            elapsed = self.departures[-1] - self.departures[0]
            if elapsed >= 4:
                interval = min(280, int(900 * elapsed / (len(self.departures) - 1)))
        delay = min(20_000, max(400, (backlog - self.WINDOW + 1) * interval))
        if place is None:
            place = secrets.token_urlsafe(24)
        self.pending[place] = now + delay / 1000 + 6
        self.next_expiry = min(self.next_expiry, self.pending[place])
        return {"ready": False, "place": place, "wait_ms": delay}


def login_admission_enabled() -> bool:
    capacity = effective_total_memory_bytes()
    return engine.dialect.name == "postgresql" and capacity is not None and capacity <= 1024**3


def cancel_login_admission(place: str) -> None:
    queue = _admission.get()
    if queue is not None:
        queue.cancel(place)


def poll_login_admission(place: str | None):
    now = time.monotonic()
    queue = _admission.get()
    # Coalesce /proc and cgroup capacity reads only while a queue exists.
    # This hint controls anonymous pacing, never the password slot or the
    # live memory check immediately before hashing.
    if queue is None or not queue.pending or now >= queue.capacity_checked_until:
        if not login_admission_enabled():
            return {"ready": True}
        if queue is None:
            queue = LoginAdmission()
            _admission.set(queue)
        queue.capacity_checked_until = now + 0.1
    current = _limits()["password"].statistics()
    return queue.poll(place, current.borrowed_tokens + current.tasks_waiting, time.monotonic())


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
        sliced = int(size == 5 and capacity == 1024**3)
        limits = {
            "lookup": CapacityLimiter(size-sliced),
            "request": CapacityLimiter(size-sliced),
            "progress_auth": CapacityLimiter(1) if sliced else None,
            "progress_read": CapacityLimiter(1) if sliced else None,
            "preview": CapacityLimiter(1),
            "stream": CapacityLimiter(streams + extra),
            "file": CapacityLimiter(streams),
            "password": CapacityLimiter(1),
        }
        _slots.set(limits)
    return limits


async def short_query(function, *args, progress=False):
    """An authentication or policy lookup returns its connection before exit."""
    if engine.dialect.name != "postgresql":
        return await run_in_threadpool(function, *args)
    limits = _limits()
    selected = limits["progress_auth"] if progress else None
    async with selected or limits["lookup"]:
        _mark(1)
        return await run_in_threadpool(function, *args)


class _PreviewRequests:
    """One HTTP slot for a burst of exclusive previews, with no shared DB session."""

    def __init__(self, *, small_stack=False):
        self.pending = 0
        self.reserved = False
        self.small_stack = small_stack
        self.restore_size = None

    @asynccontextmanager
    async def admit(self, limits, timeout):
        # Rejoining the back of the general queue after *each* preview costs
        # a full round trip through all active pollers. Hand on just the slot,
        # after get_db has closed. All state belongs to one ASGI event loop.
        requests, turn = limits["request"], limits["preview"]
        self.pending += 1
        # On the measured small stack leave three slots for other work
        # alongside the parser. Do not resize a custom pool or evict borrowers.
        if self.pending == 2 and self.small_stack and requests.total_tokens == 5:
            self.restore_size = requests.total_tokens
            requests.total_tokens = 4
        acquired = False
        try:
            try:
                with fail_after(timeout):
                    await turn.acquire()
                    _mark(5)
                    acquired = True
                    middle = self.small_stack and self.reserved and self.pending > 1
                    if not self.reserved:
                        await requests.acquire_on_behalf_of(self)
                        self.reserved = True
            except TimeoutError as exc:
                raise HTTPException(429, detail={"code": "UPLOAD_QUEUE_TIMEOUT"},
                                    headers={"Retry-After": "2"}) from exc
            token = preview_handoff.set(middle)
            try:
                yield
            finally:
                preview_handoff.reset(token)
        finally:
            self.pending -= 1
            # A cancelled final waiter can be the last owner of the reservation.
            # A pool of one must always give queued non-preview work a turn.
            if self.reserved and (not self.pending or (acquired and requests.total_tokens == 1)):
                requests.release_on_behalf_of(self)
                self.reserved = False
            if acquired:
                turn.release()
            if not self.pending and self.restore_size is not None:
                requests.total_tokens = self.restore_size
                self.restore_size = None


async def request_slot(request: Request):
    # FastAPI reads the body before dependencies. A slow upload therefore
    # cannot occupy an endpoint slot. Register before get_db so its finalizer
    # releases the connection before we wake the next waiter.
    path = request.url.path
    if engine.dialect.name != "postgresql" or path in (
        "/health", "/api/health", "/api/app-info", "/api/auth/login/admission",
    ):
        yield
        return
    limits = _limits()
    if getattr(request.state, "progress_ticket", False) and limits["progress_read"] is not None:
        async with limits["progress_read"]:
            yield
        return
    workspace = current_workspace.get()
    if path == "/api/imports/preview" and request.method == "POST":
        from app.core.config import get_settings

        settings = get_settings()
        capacity = effective_total_memory_bytes() if workspace is not None else None
        if workspace is not None and capacity is not None and 0 < capacity <= 256 << 20:
            async with workspace.preview_turn(
                timeout=settings.upload_queue_wait_seconds, queue_size=settings.upload_queue_max_size,
            ) as error:
                if error:
                    raise HTTPException(429, detail={"code": error}, headers={"Retry-After": "2"})
                async with limits["request"]:
                    yield
            return
        # Ordinary previews all need the same exclusive transaction lock.
        # Serialize these HTTP requests before they can consume database slots,
        # pool threads or analysis queue entries racing each other. The parser
        # still checks cross-process exclusion, staging and live capacity.
        previews = _previews.get()
        if previews is None:
            capacity = effective_total_memory_bytes()
            previews = _PreviewRequests(small_stack=capacity is not None and 0 < capacity <= 512 << 20)
            _previews.set(previews)
        _mark(3)
        async with previews.admit(limits, settings.upload_queue_wait_seconds):
            _mark(4)
            yield
        return
    if path == "/api/auth/login" or (
        workspace is not None
        and path in ("/api/auth/register", "/api/auth/password-reset", "/api/auth/password")
    ):
        capacity = effective_total_memory_bytes()
        if capacity is not None and capacity <= 1024**3:
            slot = limits["password"]
            deadline = time.monotonic() + PASSWORD_WAIT_SECONDS
            if (metrics := login_metrics.get()) is not None:
                metrics.queue_depth = slot.statistics().tasks_waiting
            with workspace.credential_request() if workspace else nullcontext():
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

# Synthetic lab only. Emit elapsed microseconds and statement counts. No identifiers or SQL.
from sqlalchemy import event as _event
_probe = ContextVar('probe', default=None)

def _mark(index):
    state = _probe.get()
    if state is not None:
        state[index] = (time.monotonic_ns() - state[0]) // 1000
        if index == 6:
            state[19] = time.thread_time_ns()
        if index == 14:
            state[19] = (time.thread_time_ns() - state[19]) // 1000

@_event.listens_for(engine, 'before_cursor_execute')
def _before(*args):
    if (state := _probe.get()) is not None:
        state[16] += 1
        state[20] = time.monotonic_ns()

@_event.listens_for(engine, 'after_cursor_execute')
def _after(*args):
    if (state := _probe.get()) is not None:
        state[17] += (time.monotonic_ns() - state[20]) // 1000

@_event.listens_for(engine, 'connect')
def _connect(*args):
    if (state := _probe.get()) is not None:
        state[18] += 1
