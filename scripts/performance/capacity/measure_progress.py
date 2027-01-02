"""Passive timings for the disposable 1 GiB synthetic workload only."""
from anyio._backends._asyncio import CapacityLimiter
import itertools
import os
import time
from contextvars import ContextVar

from sqlalchemy import event

from app.main import app as application
from app.api import request_slots
from app.core.database import engine

if (os.environ.get("APP_ENV") != "test" or os.environ.get("MATRIX_OPERATION_BURST") != "1"
        or os.environ.get("GROUP_BYTES") != "1073741824"):
    raise RuntimeError("measurement profile required")

counter = itertools.count(1)
current = ContextVar("progress_sample", default=None)


def emit(index, stage):
    os.write(2, f"progress_clock {index} {stage} {time.monotonic_ns() // 1000}\n".encode("ascii"))


def note(stage):
    def observe(*args):
        if index := current.get():
            emit(index, stage)
    return observe


event.listen(engine, "checkout", note(4))
event.listen(engine, "before_cursor_execute", note(5))
event.listen(engine, "after_cursor_execute", note(6))
event.listen(engine, "checkin", note(7))

acquire = CapacityLimiter.acquire


async def timed_acquire(self):
    index = current.get()
    limits = request_slots._slots.get() if index else None
    phase = None
    if limits and self is limits["lookup"]:
        phase = 1
    elif limits and self is limits["request"]:
        phase = 3
    if phase is not None:
        emit(index, phase + 11)
    result = await acquire(self)
    if phase is not None:
        emit(index, phase)
    return result


CapacityLimiter.acquire = timed_acquire


async def app(scope, receive, send):
    if (scope["type"] != "http" or scope["method"] != "GET"
            or not scope["path"].startswith("/api/extension/v1/imports/")):
        return await application(scope, receive, send)
    index = next(counter)
    ordinal = dict(scope["headers"]).get(b"x-matrix-ordinal", b"")
    if len(ordinal) <= 3 and ordinal.isdigit():
        os.write(2, f"progress_clock {index} 11 {int(ordinal)}\n".encode("ascii"))
    token = current.set(index)
    emit(index, 0)

    async def timed_send(message):
        if message["type"] == "http.response.start":
            emit(index, 9)
        await send(message)

    try:
        await application(scope, receive, timed_send)
    finally:
        emit(index, 10)
        current.reset(token)
