"""Passive timings for the disposable 1 GiB synthetic workload only."""
import asyncio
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
    loop, task = asyncio.get_running_loop(), asyncio.current_task()
    handle = None
    previous = None

    def observe_queue():
        nonlocal previous, handle
        limits = request_slots._slots.get()
        if limits is not None:
            if task in limits["request"].statistics().borrowers:
                state = 3
            elif "route" in scope:
                state = 2
            elif task in limits["lookup"].statistics().borrowers:
                state = 1
            else:
                state = 8
            if previous != state:
                emit(index, state)
                previous = state
        handle = loop.call_later(0.05, observe_queue)

    async def timed_send(message):
        if message["type"] == "http.response.start":
            emit(index, 9)
        await send(message)

    try:
        observe_queue()
        await application(scope, receive, timed_send)
    finally:
        if handle is not None:
            handle.cancel()
        emit(index, 10)
        current.reset(token)
