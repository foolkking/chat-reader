"""Space out repeated queued reads during a burst, without retaining results."""
from collections import OrderedDict
import re
import time

from anyio import sleep
from anyio.lowlevel import RunVar
from starlette.requests import Request

from app.services.auth import SESSION_COOKIE_NAME


_routes = re.compile(r"/api/(?:(?:tasks|append-imports|extension/v1/imports)/[0-9a-fA-F-]{36}"
                     r"|imports/[0-9a-fA-F-]{36}/status)")
_active = RunVar("queued_progress_polls", default=None)
_MAX_INTERVAL = 4.0
_BURST_SIZE = 16
_MAX_KEYS = 2048


class Polls:
    """Only the event loop reads these timestamps. No sessions, grants or payloads."""

    def __init__(self):
        self.recent: OrderedDict[int, float] = OrderedDict()
        self.burst_until = 0.0

    def remember(self, key: int, now: float) -> None:
        self.recent[key] = now
        self.recent.move_to_end(key)
        if len(self.recent) > _MAX_KEYS:
            self.recent.popitem(last=False)

    def delay(self, key: int, now: float) -> float:
        # Age out abandoned polls after two intervals. Count distinct queued
        # reads only, so one chatty client cannot slow itself down indefinitely.
        while self.recent and next(iter(self.recent.values())) <= now - 2 * _MAX_INTERVAL:
            self.recent.popitem(last=False)
        previous = self.recent.get(key)
        if previous is None:
            return 0
        waiting = len(self.recent)
        if waiting >= _BURST_SIZE:
            self.burst_until = now + 2 * _MAX_INTERVAL
        elif waiting < _BURST_SIZE // 2 or now >= self.burst_until:
            return 0
        # Let the burst tail drain gradually. Otherwise dropping below the
        # threshold makes the last few clients poll faster than the full queue.
        interval = min(_MAX_INTERVAL, waiting * 0.1)
        return max(0, previous + interval - now)


async def pace(request: Request) -> tuple[Polls, int] | None:
    path = request.scope["path"]
    if request.method != "GET" or not _routes.fullmatch(path):
        return None
    credential = (request.headers.get("authorization") if path.startswith("/api/extension/")
                  else request.cookies.get(SESSION_COOKIE_NAME))
    if not credential:
        return None
    # A collision can only affect timing. Always authenticate after the wait
    # and read the live record under the normal owner and device predicates.
    key = hash((path, credential))
    polls = _active.get()
    if polls is None:
        polls = Polls()
        _active.set(polls)
    delay = polls.delay(key, time.monotonic())
    if delay:
        await sleep(delay)
    return polls, key


def observed(ticket: tuple[Polls, int], queued: bool) -> None:
    polls, key = ticket
    if queued:
        polls.remember(key, time.monotonic())
    else:
        polls.recent.pop(key, None)
