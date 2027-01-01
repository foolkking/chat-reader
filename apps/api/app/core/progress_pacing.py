"""Space out repeated queued reads during a burst, without retaining results."""
from collections import OrderedDict
import re
import time

from anyio import sleep
from anyio.lowlevel import RunVar


_routes = re.compile(r"/api/(?:(?:tasks|append-imports|extension/v1/imports)/[0-9a-fA-F-]{36}"
                     r"|imports/[0-9a-fA-F-]{36}/status)")
_active = RunVar("queued_progress_polls", default=None)


class Polls:
    """Only the event loop reads these timestamps. No sessions, grants or payloads."""
    def __init__(self):
        self.recent = OrderedDict()

    def remember(self, key, now):
        self.recent[key] = now
        self.recent.move_to_end(key)
        if len(self.recent) > 2048:
            self.recent.popitem(last=False)

    def delay(self, key, now):
        while self.recent and next(iter(self.recent.values())) <= now - 8:
            self.recent.popitem(last=False)
        previous = self.recent.get(key)
        if previous is None or len(self.recent) < 16:
            return 0
        interval = min(4, (len(self.recent) - 12) * 0.065)
        return max(0, previous + interval - now)


async def pace(request):
    path = request.scope["path"]
    if request.method != "GET" or not _routes.fullmatch(path):
        return None
    credential = request.headers.get("authorization" if path.startswith("/api/extension/") else "cookie")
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


def observed(ticket, queued):
    polls, key = ticket
    if queued:
        polls.remember(key, time.monotonic())
    else:
        polls.recent.pop(key, None)
