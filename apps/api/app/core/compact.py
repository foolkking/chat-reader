"""One workspace for the explicitly combined Linux API, Web and supervisor."""
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
import threading

# A guarded disk-backed parser may spend up to 8 MiB on its own measured
# anonymous growth. The other 16 MiB must remain available at every check.
# A bounded courtesy interval only for requests competing with cold start.
# The API and supervisor share this module only on the combined launcher.
cold_start_until = 0.0
COMPACT_FLOOR = 16 << 20
COMPACT_RESERVE = COMPACT_FLOOR + (8 << 20)
_preview_turn = ContextVar("compact_preview_turn", default=None)


class CompactWorkspace:
    """A busy supervisor must not reacquire the lock ahead of a waiting request."""

    def __init__(self, web_drain):
        self.web_drain = web_drain
        self._turn = threading.Condition()
        self._pending = deque()
        self._previews = {}
        self._owner = None
        self._depth = 0
        self._credentials = 0

    @contextmanager
    def credential_request(self):
        # The ASGI limiter admits one password operation at a time. Track
        # requests waiting there too, across the gap between lookup and hash.
        with self._turn:
            self._credentials += 1
        try:
            yield
        finally:
            with self._turn:
                self._credentials -= 1
                if not self._credentials:
                    self._turn.notify_all()

    def yield_to_credentials(self, timeout=2.0):
        # Between jobs only, with no database lease. A sustained sign-in
        # burst cannot prevent a poll beyond this one bounded handoff.
        with self._turn:
            return self._turn.wait_for(lambda: not self._credentials, timeout)

    def _wake_next(self):
        if self._owner is None and self._pending:
            preview = self._previews.get(self._pending[0])
            if preview is None:
                self._turn.notify_all()
            else:
                loop, ready = preview
                loop.call_soon_threadsafe(ready.set)

    @asynccontextmanager
    async def preview_turn(self, *, timeout, queue_size):
        """Wait in the same FIFO as the supervisor, before borrowing a DB or parser slot."""
        import asyncio

        place, ready = object(), asyncio.Event()
        with self._turn:
            queued = len(self._previews) < queue_size
            if queued:
                self._previews[place] = (asyncio.get_running_loop(), ready)
                self._pending.append(place)
                self._wake_next()
        if not queued:
            yield "UPLOAD_QUEUE_FULL"
            return
        try:
            if self.web_drain is not None:
                self.web_drain.set()
            try:
                await asyncio.wait_for(ready.wait(), timeout)
            except TimeoutError:
                yield "UPLOAD_QUEUE_TIMEOUT"
                return
            # A sync endpoint may run on any pool thread. The ASGI request
            # owns this turn until its dependencies unwind, not that thread.
            with self._turn:
                self._owner = place
                self._pending.popleft()
                del self._previews[place]
            token = _preview_turn.set(place)
            try:
                yield None
            finally:
                _preview_turn.reset(token)
        finally:
            with self._turn:
                if self._owner is place:
                    self._owner = None
                else:
                    del self._previews[place]
                    self._pending.remove(place)
                self._wake_next()

    def owns_preview(self):
        place = _preview_turn.get()
        return place is not None and self._owner is place

    def acquire(self, timeout=None):
        ident = threading.get_ident()
        with self._turn:
            if self._owner == ident:
                self._depth += 1
                return True
            place = object()
            self._pending.append(place)
            try:
                if not self._turn.wait_for(lambda: self._owner is None and self._pending[0] is place, timeout):
                    return False
                self._owner, self._depth = ident, 1
                return True
            finally:
                self._pending.remove(place)
                self._wake_next()

    def release(self):
        with self._turn:
            if self._owner != threading.get_ident():
                raise RuntimeError("Cannot release another thread's workspace")
            self._depth -= 1
            if not self._depth:
                self._owner = None
                self._wake_next()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_):
        self.release()


current_workspace: ContextVar[CompactWorkspace | None] = ContextVar("compact_workspace", default=None)


@contextmanager
def compact_workspace(*, web_drain=None):
    guard = CompactWorkspace(web_drain)
    token = current_workspace.set(guard)
    try:
        yield guard
    finally:
        current_workspace.reset(token)
