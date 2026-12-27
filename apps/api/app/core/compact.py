"""One workspace for the explicitly combined Linux API, Web and supervisor."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
import threading

# A guarded disk-backed parser may spend up to 8 MiB on its own measured
# anonymous growth. The other 16 MiB must remain available at every check.
COMPACT_FLOOR = 16 << 20
COMPACT_RESERVE = COMPACT_FLOOR + (8 << 20)


class CompactWorkspace:
    """A busy supervisor must not reacquire the lock ahead of a waiting request."""

    def __init__(self, web_drain):
        self.web_drain = web_drain
        self._turn = threading.Condition()
        self._pending = deque()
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
                if self._owner is None:
                    self._turn.notify_all()

    def release(self):
        with self._turn:
            if self._owner != threading.get_ident():
                raise RuntimeError("Cannot release another thread's workspace")
            self._depth -= 1
            if not self._depth:
                self._owner = None
                self._turn.notify_all()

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
