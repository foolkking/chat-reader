from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from time import monotonic
from typing import TYPE_CHECKING, AsyncIterator, Iterable, Iterator

from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.core.memory import available_memory_bytes

if TYPE_CHECKING:
    from fastapi import UploadFile


def __getattr__(name: str):
    # Worker admission uses no UploadFile objects. Keep its annotation-only
    # dependency out of fresh children, while explicit API type access retains
    # FastAPI's exact subclass and the original evaluated type annotations.
    if name == "UploadFile":
        from fastapi import UploadFile

        globals()["UploadFile"] = UploadFile
        return UploadFile
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _trace_lane(label, start=None):
    import os
    from app.services.execution_control import exclusive_parser_execution, shared_parser_allowed
    actor = 1 if shared_parser_allowed() else 2 if exclusive_parser_execution() else 0
    dur = max(0, int((monotonic() - start) * 1000000)) if start is not None else 0
    os.write(2, f"lane_probe {actor} {label} {dur}\n".encode())


class UploadLimitError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


_analysis_slots: threading.BoundedSemaphore | None = None
_analysis_slot_count: int | None = None
_staging_slots: threading.BoundedSemaphore | None = None
_staging_slot_count: int | None = None
_queue_lock = threading.Lock()
_slot_lock = threading.Lock()
_queued_heavy_requests = 0
_MIB = 1024 * 1024
_ANALYSIS_LOCK_KEY = int.from_bytes(
    hashlib.sha256(b"bounded-small-import:1").digest()[:8], "big", signed=True,
)


def configure_multipart_parser(settings: Settings | None = None) -> None:
    """Lower Starlette's per-file in-memory multipart spool threshold.

    Multipart parsing happens before FastAPI invokes an endpoint, so the
    endpoint-level analysis admission cannot protect against many small files
    that remain in memory as ``SpooledTemporaryFile`` instances. Starlette
    exposes this threshold as a process-wide parser setting; configure it once
    during application construction. Files above the threshold spill to the
    task's normal temporary directory instead of accumulating in API RSS.
    """
    from starlette.formparsers import MultiPartParser

    active_settings = settings or get_settings()
    MultiPartParser.spool_max_size = active_settings.multipart_spool_max_size_kb * 1024


def _semaphore() -> threading.BoundedSemaphore:
    global _analysis_slots, _analysis_slot_count
    configured = get_settings().upload_max_active_analysis
    # FastAPI sync routes may enter from several threads on the first request.
    # Publish a single gate, not a separate semaphore per racing initializer.
    with _slot_lock:
        if _analysis_slots is None or _analysis_slot_count != configured:
            _analysis_slots = threading.BoundedSemaphore(configured)
            _analysis_slot_count = configured
        return _analysis_slots


def _staging_semaphore() -> threading.BoundedSemaphore:
    """Return the independent slot used by attachment disk staging.

    Staging only copies an already-spooled upload to controlled storage. It
    must not wait behind the parser's memory-heavy analysis slot, otherwise a
    completed browser upload can sit until the reverse proxy times out.
    """
    global _staging_slots, _staging_slot_count
    configured = get_settings().upload_max_active_analysis
    with _slot_lock:
        if _staging_slots is None or _staging_slot_count != configured:
            _staging_slots = threading.BoundedSemaphore(configured)
            _staging_slot_count = configured
        return _staging_slots


def upload_size(upload: UploadFile) -> int:
    """Return the spooled upload size without materialising it in memory."""
    handle = upload.file
    current = handle.tell()
    handle.seek(0, 2)
    size = handle.tell()
    handle.seek(current)
    return size


@asynccontextmanager
async def bounded_upload_analysis(files: Iterable[UploadFile]) -> AsyncIterator[None]:
    """Serialize memory-heavy parsing while allowing small uploads through.

    The aggregate size is intentionally part of admission. A request made up
    of many individually-small files can consume more memory than one large
    file once analysis builds a batch plan.
    """
    async with bounded_analysis_admission(upload_size(upload) for upload in files):
        yield


@asynccontextmanager
async def bounded_analysis_admission(sizes: Iterable[int]) -> AsyncIterator[None]:
    """Admit an analysis using persisted upload sizes, without reading bodies."""
    settings = get_settings()
    size_values = [max(0, int(size)) for size in sizes]
    threshold = settings.upload_heavy_threshold_mb * 1024 * 1024
    is_heavy = max(size_values, default=0) > threshold or sum(size_values) > threshold
    if not is_heavy:
        yield
        return
    required_memory = _required_analysis_memory_bytes(size_values, settings)

    global _queued_heavy_requests
    with _queue_lock:
        if _queued_heavy_requests >= settings.upload_queue_max_size:
            _trace_lane(7)
            raise UploadLimitError(
                "UPLOAD_QUEUE_FULL",
                "The server is processing other large uploads. Try again shortly.",
                status_code=429,
            )
        _queued_heavy_requests += 1
    semaphore = _semaphore()
    try:
        acquire_deadline = time.monotonic() + settings.upload_queue_wait_seconds
        while not semaphore.acquire(blocking=False):
            if time.monotonic() >= acquire_deadline:
                raise UploadLimitError(
                    "UPLOAD_QUEUE_TIMEOUT",
                    "The server is still processing another large upload. Try again shortly.",
                    status_code=429,
                )
            await asyncio.sleep(0.1)
        try:
            if not _memory_is_available(required_memory):
                raise _memory_pressure_error()
            yield
        finally:
            semaphore.release()
    finally:
        with _queue_lock:
            _queued_heavy_requests = max(0, _queued_heavy_requests - 1)


@contextmanager
def bounded_upload_analysis_sync(files: Iterable[UploadFile], *, db=None) -> Iterator[None]:
    """Synchronous admission guard for FastAPI thread-pool upload routes."""
    with bounded_analysis_admission_sync((upload_size(upload) for upload in files), db=db):
        yield


@contextmanager
def bounded_analysis_admission_sync(
    sizes: Iterable[int], *, force_memory_check: bool = False,
    required_memory_bytes: int | None = None,
    serial_streaming: bool = False,
    wait_for_slot: bool = True,
    db=None,
) -> Iterator[None]:
    """Synchronous admission; persistent worker analysis also checks small batches."""
    settings = get_settings()
    size_values = [max(0, int(size)) for size in sizes]
    threshold = settings.upload_heavy_threshold_mb * 1024 * 1024
    is_heavy = max(size_values, default=0) > threshold or sum(size_values) > threshold
    if not is_heavy and not force_memory_check and required_memory_bytes is None:
        yield
        return
    required_memory = (
        _required_analysis_memory_bytes(size_values, settings)
        if required_memory_bytes is None else max(1, required_memory_bytes)
    )

    global _queued_heavy_requests
    with _queue_lock:
        if _queued_heavy_requests >= settings.upload_queue_max_size:
            _trace_lane(7)
            raise UploadLimitError(
                "UPLOAD_QUEUE_FULL",
                "The server is processing other large uploads. Try again shortly.",
                status_code=429,
            )
        _queued_heavy_requests += 1
    semaphore = _semaphore()
    try:
        acquired = semaphore.acquire(timeout=settings.upload_queue_wait_seconds) if wait_for_slot else semaphore.acquire(blocking=False)
        if not acquired:
            _trace_lane(8)
            raise UploadLimitError(
                "UPLOAD_QUEUE_TIMEOUT" if wait_for_slot else "UPLOAD_QUEUE_FULL",
                "The server is still processing another large upload. Try again shortly.",
                status_code=429,
            )
        try:
            with _database_analysis_lane(db):
                if serial_streaming:
                    available = available_memory_bytes(streaming=True)
                    if available is None or available < required_memory:
                        raise _memory_pressure_error()
                elif not _memory_is_available(required_memory):
                    raise _memory_pressure_error()
                yield
        finally:
            semaphore.release()
    finally:
        with _queue_lock:
            _queued_heavy_requests = max(0, _queued_heavy_requests - 1)


def try_analysis_lane(db, *, shared: bool) -> bool:
    """Acquire the parser lane for this transaction only, without blocking."""
    if db is None or db.get_bind().dialect.name != "postgresql":
        return True
    lock_sql = "SELECT pg_try_advisory_xact_lock_shared(:key)" if shared else "SELECT pg_try_advisory_xact_lock(:key)"
    return bool(db.scalar(text(lock_sql), {"key": _ANALYSIS_LOCK_KEY}))


def reserve_analysis_before_writes(db) -> None:
    """Bridge a short claim-to-execution race before taking any source row locks.

    A synchronous preview may have started after the supervisor committed its
    claim. No parser semaphore or writable source row is held here. The real
    admission still checks the transaction lock, slot and live memory.
    """
    from app.services.execution_control import shared_parser_allowed

    start = monotonic()
    shared = shared_parser_allowed()
    if try_analysis_lane(db, shared=shared):
        _trace_lane(1, start)
        return
    # Keep the original 1.02 s contention budget. Let a just-finishing
    # transaction release cheaply, then join PostgreSQL's actual lock queue.
    # Repeated try-locks lose their place to every new preview in a burst.
    deadline = monotonic() + 1.02
    time.sleep(0.02)
    if try_analysis_lane(db, shared=shared):
        _trace_lane(2, start)
        return

    from sqlalchemy.exc import DBAPIError

    connection = db.connection()
    lock_sql = "SELECT pg_advisory_xact_lock_shared(:key)" if shared else "SELECT pg_advisory_xact_lock(:key)"
    try:
        # Use a connection savepoint. Session.begin_nested() would flush
        # pending source rows even though we haven't secured the parser yet.
        with connection.begin_nested():
            previous = int(connection.scalar(text(
                "SELECT setting FROM pg_catalog.pg_settings WHERE name = 'lock_timeout'"
            )))
            remaining = int((deadline - monotonic()) * 1000)
            if remaining <= 0:
                _trace_lane(4, start)
                raise _lane_busy()
            shorten = previous == 0 or previous > remaining
            set_timeout = text("SELECT set_config('lock_timeout', :value, true)")
            if shorten:
                connection.execute(set_timeout, {"value": f"{remaining}ms"})
            connection.execute(text(lock_sql), {"key": _ANALYSIS_LOCK_KEY})
            if shorten:
                connection.execute(set_timeout, {"value": f"{previous}ms"})
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "55P03":
            _trace_lane(5, start)
            raise _lane_busy() from exc
        raise
    _trace_lane(3, start)


def _lane_busy() -> UploadLimitError:
    return UploadLimitError(
        "UPLOAD_QUEUE_FULL",
        "The server is processing another import. Try again shortly.",
        status_code=429,
    )


@contextmanager
def _database_analysis_lane(db) -> Iterator[None]:
    """Serialize admitted parsers without waiting while holding source locks."""
    from app.services.execution_control import shared_parser_allowed

    if not try_analysis_lane(db, shared=shared_parser_allowed()):
        _trace_lane(6)
        raise _lane_busy()
    yield


@contextmanager
def bounded_upload_staging_sync(files: Iterable[UploadFile]) -> Iterator[None]:
    """Serialize large disk staging without requiring analysis memory headroom.

    Starlette has already spooled multipart uploads before the route runs, and
    attachment staging copies that file to controlled storage in bounded
    chunks. Requiring the import parser's memory reserve here made a completed
    upload wait until the proxy timed out on small-memory deployments even
    though this path never materialises the attachment in memory.
    """
    settings = get_settings()
    threshold = settings.upload_heavy_threshold_mb * 1024 * 1024
    is_heavy = any(upload_size(upload) > threshold for upload in files)
    if not is_heavy:
        yield
        return

    global _queued_heavy_requests
    with _queue_lock:
        if _queued_heavy_requests >= settings.upload_queue_max_size:
            _trace_lane(7)
            raise UploadLimitError(
                "UPLOAD_QUEUE_FULL",
                "The server is processing other large uploads. Try again shortly.",
                status_code=429,
            )
        _queued_heavy_requests += 1
    semaphore = _staging_semaphore()
    try:
        # Do not block the request thread while an import is being parsed.
        # A retryable response is safer than holding a worker until nginx's
        # request timeout, and the parser's slot is intentionally unrelated.
        if not semaphore.acquire(blocking=False):
            raise UploadLimitError(
                "UPLOAD_STAGING_BUSY",
                "The server is staging another large attachment. Try again shortly.",
                status_code=429,
            )
        try:
            yield
        finally:
            semaphore.release()
    finally:
        with _queue_lock:
            _queued_heavy_requests = max(0, _queued_heavy_requests - 1)


def _required_analysis_memory_bytes(sizes: Iterable[int], settings: Settings) -> int:
    """Estimate input working set plus fixed headroom for one heavy analysis."""
    reserve_bytes = settings.upload_memory_reserve_mb * _MIB
    input_bytes = sum(max(0, int(size)) for size in sizes)
    factor = max(1, settings.upload_analysis_memory_factor)
    return reserve_bytes + input_bytes * factor


def require_analysis_memory_headroom(input_bytes: int) -> None:
    """Recheck a growing decoded input without taking a second parser slot.

    Compressed inputs can expand after the outer upload/worker admission.
    This is only a headroom estimate, not a reservation or a replacement for
    the caller's existing concurrency gate.
    """
    required = _required_analysis_memory_bytes([input_bytes], get_settings())
    if not _memory_is_available(required):
        raise _memory_pressure_error()


def _memory_is_available(required_bytes: int) -> bool:
    available = available_memory_bytes()
    # Heavy parsing fails closed if this host/container cannot report
    # headroom; a missing metric must not silently disable admission.
    if available is not None and available >= required_bytes:
        return True
    from app.services.execution_control import exclusive_parser_execution
    if exclusive_parser_execution():
        logging.getLogger(__name__).warning(
            "bounded_import_admission available=%s required=%s", available, required_bytes,
        )
    return False


def _memory_pressure_error() -> UploadLimitError:
    return UploadLimitError(
        "UPLOAD_MEMORY_PRESSURE",
        "There is not enough memory headroom to safely analyze this upload. Reduce the file size or split the batch, then retry.",
        status_code=429,
    )


async def read_upload_bounded(upload: UploadFile, max_bytes: int | None) -> bytes:
    """Read a spooled upload in bounded chunks with an explicit hard limit."""
    declared_size = upload_size(upload)
    if max_bytes is not None and declared_size > max_bytes:
        raise UploadLimitError(
            "FILE_TOO_LARGE",
            f"{upload.filename or 'upload'} exceeds the configured per-file limit.",
            status_code=413,
        )
    await upload.seek(0)
    content = bytearray()
    while True:
        chunk = await upload.read(min(1024 * 1024, max_bytes + 1 - len(content)) if max_bytes is not None else 1024 * 1024)
        if not chunk:
            return bytes(content)
        if len(content) + len(chunk) > get_settings().upload_heavy_threshold_mb * _MIB:
            require_analysis_memory_headroom(len(content) + len(chunk))
        content.extend(chunk)
        if max_bytes is not None and len(content) > max_bytes:
            raise UploadLimitError(
                "FILE_TOO_LARGE",
                f"{upload.filename or 'upload'} exceeds the configured per-file limit.",
                status_code=413,
            )


def read_upload_bounded_sync(upload: UploadFile, max_bytes: int | None) -> bytes:
    """Synchronous bounded reader for routes executed in FastAPI's thread pool."""
    declared_size = upload_size(upload)
    if max_bytes is not None and declared_size > max_bytes:
        raise UploadLimitError(
            "FILE_TOO_LARGE",
            f"{upload.filename or 'upload'} exceeds the configured per-file limit.",
            status_code=413,
        )
    upload.file.seek(0)
    content = bytearray()
    while True:
        chunk = upload.file.read(min(1024 * 1024, max_bytes + 1 - len(content)) if max_bytes is not None else 1024 * 1024)
        if not chunk:
            return bytes(content)
        if len(content) + len(chunk) > get_settings().upload_heavy_threshold_mb * _MIB:
            require_analysis_memory_headroom(len(content) + len(chunk))
        content.extend(chunk)
        if max_bytes is not None and len(content) > max_bytes:
            raise UploadLimitError(
                "FILE_TOO_LARGE",
                f"{upload.filename or 'upload'} exceeds the configured per-file limit.",
                status_code=413,
            )
