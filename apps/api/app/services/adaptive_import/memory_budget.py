"""Bounded parser policies, never a general materialization-memory bypass.

Each ordinary source and ZIP must have an indexed or streaming reader before
the batch can share a live-headroom budget. A whole v1 JSONL draft reader
never inherits this budget merely because its source was small.
"""
from __future__ import annotations

import hashlib
import json
import logging
import struct
import threading
import time
import uuid
import zipfile
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from app.services.processing_quotas import get_settings, processing_quota
from app.core.compact import COMPACT_FLOOR, COMPACT_RESERVE, current_workspace
from app.core.memory import ClosedObjectCache, effective_total_memory_bytes, process_anonymous_memory_bytes, process_resident_memory_bytes
from app.core.memory import release_idle_heap as _release_idle_heap
from app.services import uploads

MIB = 1024 * 1024
RESERVE_BYTES = 128 * MIB
WORKSPACE_BYTES = 64 * MIB
WRITEBACK_PROBES = 32
MAX_ARCHIVE_BYTES = 32 * MIB
MAX_DIRECTORY_BYTES = 256 * 1024
MAX_TEXT_BYTES = 256 * 1024
MAX_DRAFT_BYTES = MIB
MAX_ENTRIES = 256
MAX_ATTACHMENTS = 128
MAX_ATTACHMENT_BYTES = 16 * MIB
MAX_MESSAGES = 256
MAX_BLOCKS = 2048
MAX_REFERENCES = 1024
_local_lane = threading.Lock()
_active: ContextVar[SmallImportBudget | None] = ContextVar("small_import_budget", default=None)
_sequential_record: ContextVar[str | None] = ContextVar("sequential_analysis_record", default=None)
_normal_admission: ContextVar[tuple | None] = ContextVar("normal_import_admission", default=None)


@dataclass
class SmallImportBudget:
    baseline_rss: int
    stage: str
    streaming: bool = False
    reserve_bytes: int = RESERVE_BYTES
    scratch_directory: Path | None = None
    admitted_anon: int | None = None
    compact: bool = False
    _batch_probes_left: int | None = field(default=None, init=False, repr=False)
    object_cache: ClosedObjectCache | None = field(default=None, repr=False)

    @property
    def floor(self):
        return COMPACT_FLOOR if self.compact else self.reserve_bytes - WORKSPACE_BYTES

    def has_room(self, available: int | None) -> bool:
        if available is None:
            return False
        if available >= self.reserve_bytes:
            return True
        if (not self.streaming or self.admitted_anon is None
                or available < self.floor):
            return False
        # Admission already saw the entire reserve free. A serial v2 worker
        # can spend up to one workspace of it on its own anonymous pages.
        # Other processes, dirty cache and kernel allocations never qualify.
        current = process_anonymous_memory_bytes()
        return current is not None and current - self.admitted_anon >= self.reserve_bytes - available

    def _serial_available(self) -> int | None:
        from app.core.memory import available_memory_bytes
        if self.object_cache is not None and self.object_cache.published:
            return available_memory_bytes(streaming=True, object_cache=self.object_cache)
        return available_memory_bytes(streaming=True)

    def _wait_for_writeback(self, available: int | None, *, finishing: bool) -> int | None:
        """Recheck actual room after writes. Never count pending bytes as free."""
        from app.core.memory import pending_file_write_bytes
        from app.services.execution_control import execution_checkpoint

        # Mid-commit stalls share a single allowance across all batches. Preserve
        # the separate final check after the last unit has stopped decoding.
        probes = WRITEBACK_PROBES if finishing else (self._batch_probes_left or 0)
        for remaining in range(probes, 0, -1):
            if available is None or available < self.floor:
                break
            current = process_anonymous_memory_bytes()
            if current is None or self.admitted_anon is None:
                break
            deficit = self.reserve_bytes - available - max(0, current - self.admitted_anon)
            if deficit <= 0:
                return self._serial_available()
            if pending_file_write_bytes() < deficit:
                break
            if not finishing:
                self._batch_probes_left = remaining - 1
            time.sleep(1)
            execution_checkpoint()
            control = _control_checkpoint.get()
            if control is not None:
                control()
            # Never count a pending write as free. Re-read all limits and
            # the actual process footprint before allowing publication.
            available = self._serial_available()
            if self.has_room(available):
                break
        return available

    def checkpoint(self, *, finishing: bool = False) -> None:
        if self.object_cache is not None and self.object_cache.published:
            available = self._serial_available()
        else:
            available = uploads.available_memory_bytes(streaming=True) if self.compact else uploads.available_memory_bytes()
        room = self.has_room(available)
        serial = self.streaming and self.admitted_anon is not None
        if serial and available is not None and not room:
            available = self._serial_available()
            room = self.has_room(available)
        if self.streaming and available is not None and not room:
            # Release completed units retained by cycles before giving up the slot.
            if self.compact:
                _release_idle_heap()
            else:
                import gc
                gc.collect()
            if serial:
                from app.services.execution_control import execution_checkpoint
                # Let transient writeback drain before rolling back an entire
                # import. A missing probe, sustained pressure or stop still wins.
                for delay in (0, 0.05, 0.15, 0.35, 0.65, 1):
                    if delay:
                        time.sleep(delay)
                    execution_checkpoint()
                    available = self._serial_available()
                    room = self.has_room(available)
                    if available is None or room:
                        break
                if not room and self.stage == "commit" and (finishing or self._batch_probes_left):
                    available = self._wait_for_writeback(available, finishing=finishing)
                    room = self.has_room(available)
            else:
                available = uploads.available_memory_bytes(streaming=True) if self.compact else uploads.available_memory_bytes()
                room = self.has_room(available)
        resident = None if self.streaming else process_resident_memory_bytes()
        if not room or (not self.streaming and resident is None):
            if serial and self.stage in ("analysis", "commit"):
                from app.core.memory import pending_file_write_bytes
                # Only numeric counters and fixed phase names. No request,
                # user, path, record or exception text enters diagnostics.
                logging.getLogger(__name__).warning(
                    "bounded_import_pressure phase=%s point=%s available=%s admitted=%s anon=%s pending=%s",
                    self.stage, "final" if finishing else "unit", available,
                    self.admitted_anon, process_anonymous_memory_bytes(), pending_file_write_bytes(),
                )
            error = uploads._memory_pressure_error(
                unavailable=available is None or available <= 0 or (not self.streaming and resident is None),
            )
            error.stage = self.stage
            raise error
        # Only the legacy small-ZIP lane materializes whole bodies. Bounded
        # streaming decisions depend on live headroom, not cumulative RSS.
        if resident is not None and resident - self.baseline_rss > WORKSPACE_BYTES:
            raise limit_error()


def current_budget() -> SmallImportBudget | None:
    return _active.get()


def record_stream_write(*, published_objects: int = 0) -> None:
    """Only a supervised serial commit that flushed a batch can wait mid-stream."""
    budget = current_budget()
    if (budget is not None and budget.streaming and budget.stage == "commit"
            and budget.admitted_anon is not None):
        if budget._batch_probes_left is None:
            budget._batch_probes_left = WRITEBACK_PROBES
        if budget.object_cache is not None and published_objects > 0:
            budget.object_cache.published += published_objects


def _workspace_baseline(reserve: int) -> int | None:
    from app.services.execution_control import exclusive_parser_execution, executor_initial_anon
    if reserve == RESERVE_BYTES and exclusive_parser_execution():
        current = process_anonymous_memory_bytes()
        initial = executor_initial_anon()
        return min(current, initial) if current is not None and initial is not None else current
    return None


_control_checkpoint: ContextVar = ContextVar("adaptive_import_control_checkpoint", default=None)
_unit_progress: ContextVar = ContextVar("adaptive_import_unit_progress", default=None)


@contextmanager
def unit_progress_reporting(callback):
    token = _unit_progress.set(callback)
    try:
        yield
    finally:
        _unit_progress.reset(token)


@contextmanager
def processing_unit(stage, index, total):
    callback = _unit_progress.get()
    checkpoint()
    if callback:
        callback(stage, index, total, False)
    yield
    checkpoint()
    if callback:
        callback(stage, index, total, True)


@contextmanager
def control_checkpoints(callback):
    """Observe worker control at the existing bounded IO/parser checkpoints."""
    token = _control_checkpoint.set(callback)
    try:
        callback()
        yield
        callback()
    finally:
        _control_checkpoint.reset(token)


def checkpoint(*, finishing: bool = False) -> None:
    from app.services.execution_control import execution_checkpoint
    execution_checkpoint()
    control = _control_checkpoint.get()
    if control is not None:
        control()
    budget = current_budget()
    if budget is not None:
        budget.checkpoint(finishing=finishing)


def limit_error() -> uploads.UploadLimitError:
    error = uploads.UploadLimitError(
        "SMALL_IMPORT_BUDGET_EXCEEDED",
        "This import exceeds the bounded small-ZIP budget. Source files are retained. "
        "Retry with more memory available or use a smaller archive.",
        status_code=429,
    )
    if current_budget() is not None:
        error.stage = current_budget().stage
    return error


def enforce_limit(value: int, maximum: int) -> None:
    if current_budget() is not None and not streaming_budget() and value > maximum:
        raise limit_error()


def streaming_budget() -> bool:
    budget = current_budget()
    return budget is not None and budget.streaming


def bounded_zip_session(record) -> bool:
    if not get_settings().import_bounded_zip_enabled:
        return False
    originals = [item for item in record.artifacts if item.source_type != "adaptive_archive_document"]
    from app.services.adaptive_import.context_archive import materialized_size
    return bool(originals) and all(item.source_type == "adaptive_archive"
                                  and materialized_size(record, item) is None for item in originals)


def bounded_context_session(record) -> bool:
    """Select the bounded lane only for positively identified Context ZIPs.

    Context CanJSON now has a disk-backed message parser. Filename candidates
    still require archive inspection and full manifest/checksum validation
    before a canonical draft can be published.
    """
    if not get_settings().import_bounded_zip_enabled:
        return False
    originals = [item for item in record.artifacts if item.source_type != "adaptive_archive_document"]
    if not originals or any(item.source_type != "adaptive_archive" for item in originals):
        return False
    from app.services.adaptive_import.context_archive import materialized_size
    sizes = [materialized_size(record, item) for item in originals]
    return all(isinstance(size, int) and size > 0 for size in sizes)


def bounded_streaming_archive_session(record) -> bool:
    return bounded_zip_session(record) or bounded_context_session(record)


def bounded_markdown_session(record) -> bool:
    """Only standalone Markdown uses the existing message-level text parser.

    JSON and mixed mappings qualify separately through streaming_source_session.
    This selects a parser, not permission to trust filenames as valid content.
    """
    originals = list(record.artifacts)
    return bool(originals) and all(
        item.source_type == "adaptive_source"
        and (getattr(item, "file_extension", None) or "").casefold() in {".md", ".markdown", ".txt", ".html", ".htm"}
        for item in originals
    )


def streaming_document(item) -> bool:
    return item.source_type in {
        "adaptive_source",
        "chatgpt_exporter_json",
        "chatgpt_exporter_markdown",
        "chat_reader_canjson_v1",
        "chat_reader_canjson_v2",
    } and (getattr(item, "file_extension", None) or "").casefold() in {
        ".json", ".jsonl", ".gz", ".md", ".markdown", ".txt", ".html", ".htm",
    }


def streaming_source_session(record) -> bool:
    """Ordinary files and paired source groups have indexed, message-wise parsers."""
    originals = [a for a in record.artifacts if a.source_type != "adaptive_archive_document"]
    return bool(originals) and all(map(streaming_document, originals))


def _mixed_streaming_session(record) -> bool:
    """A ZIP alongside ordinary files must not force every parser to read bytes."""
    if not get_settings().import_bounded_zip_enabled:
        return False
    originals = [a for a in record.artifacts if a.source_type != "adaptive_archive_document"]
    archives = [a for a in originals if a.source_type == "adaptive_archive"]
    if not archives or len(originals) < 2 or not all(
        a.source_type == "adaptive_archive" or streaming_document(a) for a in originals
    ):
        return False
    from app.services.adaptive_import.context_archive import materialized_size
    # A zero probe is a rejected directory. Do not grant it streaming
    # admission or hide a deterministic format error behind a resource wait.
    kinds = {materialized_size(record, a) for a in archives}
    return 0 not in kinds and (
        len(archives) != len(originals) or (None in kinds and len(kinds) > 1)
    )


def prefer_bounded_markdown(record) -> bool:
    if not bounded_markdown_session(record):
        return False
    available = uploads.available_memory_bytes()
    required = uploads._required_analysis_memory_bytes(
        [max((int(item.byte_size or 0) for item in record.artifacts), default=0)], get_settings(),
    )
    return available is not None and available < required


@contextmanager
def _stream_workspace(*, preview, legacy_workspace):
    from app.services.execution_control import compact_serial_execution

    guard = current_workspace.get() if preview else None
    serial = compact_serial_execution()
    if legacy_workspace or (guard is None and not serial):
        yield False
        return
    capacity = effective_total_memory_bytes()
    if capacity is None or not 0 < capacity <= 256 * MIB:
        yield False
        return
    if serial:
        # The parent holds the shared guard until this executor exits.
        yield True
        return
    if guard.owns_preview():
        # The HTTP dependency queued before the policy query. Its turn is
        # request-owned, so the endpoint thread must not take it a second time.
        yield True
        return
    # Synchronous standard preview lives in the API. Acquire before the
    # parser semaphore and transaction lock, never while waiting on either.
    if guard.web_drain is not None:
        guard.web_drain.set()
    if not guard.acquire(timeout=5):
        raise uploads._lane_busy()
    try:
        yield True
    finally:
        guard.release()


@contextmanager
def bounded_unit_admission(db, record, *, stage, legacy_workspace=False, preview=False, sizes=None,
                           small_handoff=False):
    """For callers that actually enforce bounded message records and disk IO.

    Use the adaptive live reserve and database serialization. Only the old
    single-line v1 scanner needs its established additional workspace at entry.
    Never apply this context around a materializing parser.
    """
    if current_budget() is not None:
        checkpoint()
        yield
        return
    with _stream_workspace(preview=preview, legacy_workspace=legacy_workspace) as compact:
        with _admit_stream(db, record, stage, legacy_workspace, preview, sizes, compact, small_handoff):
            yield


@contextmanager
def _admit_stream(db, record, stage, legacy_workspace, preview, sizes, compact, small_handoff):
    reserve = COMPACT_RESERVE if compact else adaptive_reserve_bytes()
    if compact:
        available = uploads.available_memory_bytes(streaming=True)
        if available is None:
            raise uploads._memory_pressure_error(unavailable=True)
        if available < reserve + 8 * MIB:
            _release_idle_heap()
            if not preview and 0 < available < reserve:
                from app.services.execution_control import execution_checkpoint
                logging.getLogger(__name__).warning("lab_pressure start %d", available)
                for delay in (0, 0.05, 0.15, 0.35, 0.65):
                    if delay:
                        time.sleep(delay)
                    execution_checkpoint()
                    headroom = uploads.available_memory_bytes(streaming=True)
                    logging.getLogger(__name__).warning("lab_pressure sample %d", headroom or 0)
                    if headroom is None or headroom <= 0:
                        raise uploads._memory_pressure_error(unavailable=True)
                    if headroom >= reserve:
                        break
        if preview:
            uploads.reserve_analysis_before_writes(db)
    elif preview and not legacy_workspace and stage == "analysis":
        # A just-committed job is visible before its interpreter has exited.
        # Sample marginal headroom before taking either parser lock. Never
        # count a future release, replay analysis or wait on a missing probe.
        for delay in (0.04, 0.10, 0.20, 0.40):
            available = uploads.available_memory_bytes()
            if available is None or available < reserve - WORKSPACE_BYTES or available >= reserve + 8 * MIB:
                break
            time.sleep(delay)
        uploads.reserve_analysis_before_writes(db)
    elif stage == "commit" and reserve == RESERVE_BYTES and not legacy_workspace:
        from app.services.execution_control import exclusive_parser_execution
        if exclusive_parser_execution() and (getattr(record, "draft_summary", None) or {}).get("format_version") == 2:
            available = uploads.available_memory_bytes()
            if available is not None and reserve - WORKSPACE_BYTES <= available < reserve:
                _release_idle_heap()
    baseline = process_resident_memory_bytes() or 0
    with uploads.bounded_analysis_admission_sync(
        sizes or [0], force_memory_check=True, db=db, wait_for_slot=False,
        required_memory_bytes=reserve + (WORKSPACE_BYTES if legacy_workspace else 0),
        **({"serial_streaming": True} if compact else {}),
    ):
        admitted = None if legacy_workspace else _workspace_baseline(reserve)
        if compact:
            # The API heap includes unrelated callers. Never attribute their
            # growth to a preview or let them spend the executor's allowance.
            from app.services.execution_control import executor_initial_anon
            measured = process_anonymous_memory_bytes()
            if measured is None:
                raise uploads._memory_pressure_error(unavailable=True)
            if not preview:
                initial = executor_initial_anon()
                admitted = min(measured, initial) if initial is not None else measured
        token = _active.set(SmallImportBudget(
            baseline, stage, streaming=True, reserve_bytes=reserve, compact=compact,
            admitted_anon=admitted,
            object_cache=ClosedObjectCache.start() if compact and not preview and stage == "commit" else None,
            scratch_directory=Path(get_settings().import_storage_dir).resolve() / str(record.id),
        ))
        try:
            checkpoint()
            yield
            checkpoint(finishing=True)
        finally:
            _active.reset(token)
    if preview and not legacy_workspace and stage == "analysis" and reserve == RESERVE_BYTES:
        # A long-lived API may retain staging and prior download buffers.
        # Hand them back before starting the separate commit interpreter.
        available = uploads.available_memory_bytes()
        if available is not None and available < reserve + 2 * WORKSPACE_BYTES:
            # A full collection stops unrelated requests. Between consecutive
            # tiny previews return allocator pages without rescanning the live
            # heap if one whole workspace remains free beyond the reserve.
            if small_handoff and available >= reserve + WORKSPACE_BYTES:
                _release_idle_heap(young_only=True)
                remaining = uploads.available_memory_bytes()
                if remaining is not None and remaining >= reserve + WORKSPACE_BYTES:
                    return
            _release_idle_heap()


@contextmanager
def sequential_analysis_admission(db, record, *, archive_changes=None):
    """Hold one parser lane; admit only bytes of the unit actually being read.

    Bounded ZIPs retain their session-wide live workspace budget. Unknown
    sources retain conservative admission for each independently opened unit.
    """
    if prefer_bounded_markdown(record):
        with bounded_unit_admission(db, record, stage="analysis"):
            yield
        return
    if streaming_source_session(record) or _mixed_streaming_session(record):
        with bounded_unit_admission(db, record, stage="analysis"):
            yield
        return
    originals = [item for item in record.artifacts if item.source_type != "adaptive_archive_document"]
    bounded_archive = bounded_streaming_archive_session(record)
    if not bounded_archive and get_settings().import_bounded_zip_enabled:
        # The format probe deliberately treats a rejected directory as unknown.
        # Report deterministic policy errors before a conservative whole-ZIP
        # memory estimate can turn them into an indefinite resource wait.
        from app.services.adaptive_import.archive_sources import _artifact_path
        from app.services.adaptive_import.contracts import AdaptiveImportError
        for item in originals:
            if item.source_type != "adaptive_archive":
                continue
            with _artifact_path(record, item).open("rb") as source:
                try:
                    preflight_directory(source)
                except AdaptiveImportError as exc:
                    # As in bind_parts, leave damaged independent sources to
                    # their per-file inspection and repair flow.
                    if exc.code != "ZIP_INVALID":
                        raise
    if bounded_archive or (
        len(originals) == 1 and originals[0].source_type == "adaptive_archive"
    ):
        with import_analysis_admission(
            db, record, stage="analysis", force_memory_check=True, archive_changes=archive_changes,
        ):
            yield
        return
    with uploads.bounded_analysis_admission_sync([0], force_memory_check=True, wait_for_slot=False, db=db):
        token = _sequential_record.set(str(record.id))
        try:
            checkpoint()
            yield
            checkpoint()
        finally:
            _sequential_record.reset(token)


@contextmanager
def analysis_unit(record, artifacts):
    """Call before reading a unit, and keep its objects inside this scope."""
    checkpoint()
    if _sequential_record.get() is not None and _sequential_record.get() == str(record.id):
        uploads.require_analysis_memory_headroom(sum(
            _source_memory_size(record, item) for item in artifacts
        ))
    yield
    checkpoint()


def adaptive_reserve_bytes() -> int:
    total = effective_total_memory_bytes()
    if total is None:
        raise uploads._memory_pressure_error(unavailable=True)
    return min(512 * MIB, max(128 * MIB, total // 8))


def preflight_directory(source: BinaryIO) -> None:
    """Check allocation size before ZipFile reads the directory, not afterwards."""
    from app.services.adaptive_import.contracts import AdaptiveImportError
    position = source.tell()
    try:
        source.seek(0, 2)
        size = source.tell()
        source.seek(max(0, size - 65557))
        tail = source.read(65557)
        offset = tail.rfind(b"PK\x05\x06")
        if offset < 0 or offset + 22 > len(tail):
            raise ValueError()
        _, disk, directory_disk, disk_count, count, length, start, comment = struct.unpack_from("<4s4H2LH", tail, offset)
        end = size - len(tail) + offset
        if disk or directory_disk:
            raise AdaptiveImportError("ZIP_MEMBER_UNSUPPORTED", "Split archives are unsupported.", layer="archive")
        if end >= 20:
            source.seek(end - 20)
            signature, volume, position64, volumes = struct.unpack("<4sLQL", source.read(20))
            if signature == b"PK\x06\x07":
                if volume or volumes != 1:
                    raise AdaptiveImportError("ZIP_MEMBER_UNSUPPORTED", "Split archives are unsupported.", layer="archive")
                # Python's reader supports the fixed, single-volume ZIP64 end record.
                # A writer can emit it before the 32-bit fields saturate.
                if position64 + 56 + 20 != end:
                    raise ValueError()
                source.seek(position64)
                sig, n, _, _, disk, directory_disk, here, total, extent, base = struct.unpack(
                    "<4sQ2H2L4Q", source.read(56))
                if (sig != b"PK\x06\x06" or n != 44 or disk or directory_disk or here != total
                        or disk_count not in (here, 0xffff) or count not in (total, 0xffff)
                        or length not in (extent, 0xffffffff) or start not in (base, 0xffffffff)):
                    raise ValueError()
                count, disk_count, length, start, end = total, here, extent, base, position64
        if (offset + 22 + comment != len(tail) or start + length != end
                or disk_count != count or 46 * count > length):
            raise ValueError()
        if count > get_settings().bundle_max_entries:
            raise AdaptiveImportError("ZIP_ENTRY_LIMIT", "The ZIP exceeds the configured entry count.", layer="archive")
        if length > processing_quota("archive_catalog_mb") * MIB:
            raise AdaptiveImportError("ZIP_ENTRY_LIMIT", "The ZIP directory exceeds the metadata limit.", layer="archive")
        # The EOCD count is untrusted. Walk variable-length records without allocating
        # the entire declared directory, before passing it to the standard reader.
        source.seek(start)
        for _ in range(count):
            header = source.read(46)
            if len(header) != 46 or header[:4] != b"PK\x01\x02":
                raise ValueError()
            name, extra, note, volume = struct.unpack_from("<4H", header, 28)
            if volume or source.seek(name + extra + note, 1) > end:
                raise ValueError()
        if source.tell() != end:
            raise ValueError()
    except AdaptiveImportError:
        raise
    except (ValueError, struct.error) as exc:
        raise AdaptiveImportError("ZIP_INVALID", "The ZIP directory is invalid.", layer="archive") from exc
    finally:
        source.seek(position)


def validate_catalog_budget(catalog: dict) -> None:
    if current_budget() is None:
        return
    if streaming_budget():
        checkpoint()
        return
    members = [item for item in catalog.get("members", []) if isinstance(item, dict)]
    documents = [item for item in members if item.get("use") == "conversation"]
    attachments = [item for item in members if item.get("use") == "attachment"]
    enforce_limit(len(documents), 1)
    enforce_limit(len(attachments), MAX_ATTACHMENTS)
    for document in documents:
        enforce_limit(int(document.get("byte_size") or 0), MAX_TEXT_BYTES)
    for attachment in attachments:
        enforce_limit(int(attachment.get("byte_size") or 0), MAX_ATTACHMENT_BYTES)
    checkpoint()


class BudgetedArchiveStream:
    """Only used by bounded imports; asset-store reads remain streaming."""

    def __init__(self, source, archive_file=None):
        self.source = source
        self.archive_file = archive_file
        self.bytes_read = 0

    def read(self, size=-1):
        if size < 0:
            raise limit_error()
        checkpoint()
        result = self.source.read(min(size, 64 * 1024))
        self.bytes_read += len(result)
        if self.archive_file is not None and self.bytes_read >= 1024 * 1024:
            from app.services.adaptive_import.bounded_io import release_file_cache
            release_file_cache(self.archive_file)
            self.bytes_read = 0
        checkpoint()
        return result

    def close(self):
        self.source.close()
        if self.archive_file is not None:
            from app.services.adaptive_import.bounded_io import release_file_cache
            release_file_cache(self.archive_file)


def _bounded_directory(source: BinaryIO) -> bool:
    """Read at most a ZIP comment plus EOCD; reject ZIP64/multi-volume here."""
    source.seek(0, 2)
    size = source.tell()
    if not 22 <= size <= MAX_ARCHIVE_BYTES:
        return False
    source.seek(max(0, size - 65557))
    tail = source.read(65557)
    offset = tail.rfind(b"PK\x05\x06")
    if offset < 0 or offset + 22 > len(tail):
        return False
    _, disk, directory_disk, disk_count, count, length, start, comment = struct.unpack_from("<4s4H2LH", tail, offset)
    end = size - len(tail) + offset
    return (
        disk == directory_disk == 0 and disk_count == count
        and 0 < count <= MAX_ENTRIES and 0 < length <= MAX_DIRECTORY_BYTES
        and offset + 22 + comment == len(tail)
        and start + length == end
        and b"PK\x06\x07" not in tail[max(0, offset - 20):offset]
    )


def _qualifies(source: BinaryIO) -> bool:
    from app.services.adaptive_import.archive_sources import (
        _conversation_document_paths, _effective_path, _is_exporter_manifest, _read_member_bytes, _validated_members,
    )

    position = source.tell()
    try:
        if not _bounded_directory(source):
            return False
        source.seek(0)
        with zipfile.ZipFile(source) as archive:
            infos, wrapper = _validated_members(archive)
            if len(infos) > MAX_ENTRIES or sum(info.file_size for info in infos) > MAX_ARCHIVE_BYTES:
                return False
            paths = {_effective_path(info.filename, wrapper): info for info in infos}
            from app.services.adaptive_import.context_archive import candidate, declares_context
            if candidate(paths) or declares_context(archive, paths):
                return False
            lower = {path.casefold(): path for path in paths}
            main, manifest_path = lower.get("conversation.md"), lower.get("manifest.json")
            manifest = None
            if main and manifest_path:
                info = paths[manifest_path]
                if info.file_size > MAX_TEXT_BYTES:
                    return False
                manifest = json.loads(_read_member_bytes(archive, info, MAX_TEXT_BYTES))
            dedicated = bool(main and _is_exporter_manifest(manifest))
            documents = [paths[main]] if dedicated else [
                paths[path] for path in _conversation_document_paths(paths)
            ]
            if len(documents) != 1 or documents[0].file_size > MAX_TEXT_BYTES:
                return False
            return len(infos) <= MAX_ENTRIES
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, NotImplementedError):
        # Qualification is not format validation. The normal guarded path
        # remains responsible for precise archive/encoding/policy diagnostics.
        return False
    finally:
        source.seek(position)


def _owned_archive(record, *, replacement=None) -> tuple[Path | None, BinaryIO | None]:
    originals = [
        item for item in record.artifacts
        if getattr(item, "source_type", None) != "adaptive_archive_document"
        and (replacement is None or item.id != replacement[0])
    ]
    if replacement is not None:
        _, upload = replacement
        if originals or Path(upload.filename or "").suffix.casefold() != ".zip":
            return None, None
        return None, upload.file
    if len(originals) != 1 or getattr(originals[0], "source_type", None) != "adaptive_archive":
        return None, None
    from app.services.adaptive_import.archive_sources import _artifact_path
    return _artifact_path(record, originals[0]), None


def _catalog_selection_qualifies(record, archive_changes=None) -> bool:
    """Do not apply an initial one-document proof to a broader explicit review."""
    from app.services.adaptive_import.archive_sources import CATALOG_VERSION, archive_catalog_view
    from app.services.adaptive_import.contracts import AdaptiveImportError

    originals = [item for item in record.artifacts if item.source_type != "adaptive_archive_document"]
    if len(originals) != 1 or originals[0].source_type != "adaptive_archive":
        return False
    artifact = originals[0]
    summary = getattr(artifact, "parsed_summary", None) or {}
    if not summary.get("archive_catalog_version"):
        return archive_changes is None
    if summary["archive_catalog_version"] != CATALOG_VERSION:
        return False
    try:
        catalog = archive_catalog_view(record, artifact.id)
        selection = {
            member["member_id"]: {"use": member["use"], "byte_size": member.get("byte_size")}
            for member in catalog["members"]
        }
        if archive_changes is not None:
            if (str(artifact.id) != archive_changes.get("artifact_id")
                    or catalog["classification_version"] != archive_changes.get("expected_version")):
                return False
            for change in archive_changes.get("changes") or []:
                member = selection.get(str(change.get("member_id")))
                if member is None or change.get("use") not in {"conversation", "attachment", "excluded"}:
                    return False
                # A newly enabled body and its references have not been
                # bounded yet. Admit that first inspection with normal RAM.
                if change["use"] == "conversation" and member["use"] != "conversation":
                    return False
                member["use"] = change["use"]
            for change in archive_changes.get("reference_changes") or []:
                target_id = change.get("target_member_id")
                if target_id is not None:
                    target = selection.get(str(target_id))
                    if target is None or target["use"] == "conversation":
                        return False
                    target["use"] = "attachment"
        documents = [member for member in selection.values() if member["use"] == "conversation"]
        attachments = [member for member in selection.values() if member["use"] == "attachment"]
        return (
            len(documents) == 1 and int(documents[0]["byte_size"] or 0) <= MAX_TEXT_BYTES
            and len(attachments) <= MAX_ATTACHMENTS
            and all(int(member["byte_size"] or 0) <= MAX_ATTACHMENT_BYTES for member in attachments)
        )
    except (AdaptiveImportError, OSError, ValueError, TypeError, KeyError):
        return False


@contextmanager
def import_analysis_admission(
    db, record, *, stage="analysis", force_memory_check=False,
    sizes=None, replacement=None, archive_changes=None,
):
    """Share the normal semaphore and a DB-wide lightweight lane.

    PostgreSQL's transaction lock remains held through commit/rollback. It is
    non-blocking so a synchronous request cannot deadlock the worker's record
    locks. SQLite's process lane is only a local-test substitute.
    """
    if current_budget() is not None:
        checkpoint()
        yield
        return
    if (replacement is None and bounded_markdown_session(record)
            and ((stage != "commit" and prefer_bounded_markdown(record))
                 or (stage == "commit" and (record.draft_summary or {}).get("format_version") == 2))):
        with bounded_unit_admission(db, record, stage=stage):
            yield
        return
    if (replacement is None and (streaming_source_session(record) or _mixed_streaming_session(record))
            and (stage != "commit" or (record.draft_summary or {}).get("format_version") == 2)):
        with bounded_unit_admission(db, record, stage=stage):
            yield
        return
    # A legacy v1 JSONL line contains an entire conversation. Merely enabling
    # the new parser must not grant that reader the new low-memory admission.
    if replacement is None and (
        stage != "commit" or (getattr(record, "draft_summary", None) or {}).get("format_version") == 2
    ):
        context = bounded_context_session(record)
        if context or bounded_zip_session(record):
            with bounded_unit_admission(db, record, stage=stage, sizes=None if context else sizes):
                from app.services.adaptive_import.archive_sources import _artifact_path
                originals = [item for item in record.artifacts if item.source_type == "adaptive_archive"]
                if context or stage != "analysis" or len(originals) == 1:
                    for artifact in originals:
                        with _artifact_path(record, artifact).open("rb") as source:
                            preflight_directory(source)
                yield
            return
    # Context ZIPs materialize CanJSON, not Markdown. Charge expanded source
    # bytes even when the caller supplied compressed upload sizes.
    source_sizes = [materialized_input_bytes(record, sizes)]
    # ZIP inspection is always parsing, even below the legacy heavy-upload
    # size threshold. A failed qualification must not turn into a tiny-file
    # bypass (including ZIP -> text replacement of an existing archive).
    force_memory_check = force_memory_check or any(
        getattr(item, "source_type", None) == "adaptive_archive" for item in record.artifacts
    ) or (
        replacement is not None
        and Path(replacement[1].filename or "").suffix.casefold() == ".zip"
    )
    baseline = process_resident_memory_bytes()
    profile = None
    available = uploads.available_memory_bytes()
    if (get_settings().import_small_zip_enabled and baseline is not None
            and available is not None and available >= RESERVE_BYTES + WORKSPACE_BYTES):
        path, stream = _owned_archive(record, replacement=replacement)
        if path is not None:
            with path.open("rb") as source:
                qualifies = _qualifies(source)
        elif stream is not None:
            qualifies = _qualifies(stream)
        else:
            qualifies = False
        if qualifies and (replacement is not None or _catalog_selection_qualifies(record, archive_changes)):
            if stage != "commit":
                profile = {"kind": "bounded_analysis"}
            else:
                profile = _profile_for(record, stage=stage)
    if profile is None:
        identity = (id(db), record.id, stage)
        if owns_materializing_lane(db, record, stage=stage):
            # Selective append owns the normal slot through its final index
            # rebuild. A v1 draft iterator must check its (possibly larger)
            # materialization requirement, NOT wait for that same slot again.
            if not uploads._memory_is_available(uploads._required_analysis_memory_bytes(source_sizes, get_settings())):
                raise uploads._memory_pressure_error()
            yield
            return
        with uploads.bounded_analysis_admission_sync(
            source_sizes, force_memory_check=force_memory_check, db=db,
        ):
            threshold = get_settings().upload_heavy_threshold_mb * MIB
            owns_slot = force_memory_check or max(source_sizes, default=0) > threshold or sum(source_sizes) > threshold
            token = _normal_admission.set(identity if owns_slot else None)
            try:
                yield
            finally:
                _normal_admission.reset(token)
        return
    if db.get_bind().dialect.name != "postgresql":
        if not _local_lane.acquire(blocking=False):
            raise uploads.UploadLimitError("UPLOAD_QUEUE_FULL", "Another bounded import is running. Retry shortly.", status_code=429)
        lane = _local_lane
    else:
        lane = None
    try:
        with uploads.bounded_analysis_admission_sync(
            source_sizes, force_memory_check=True,
            db=db,
            required_memory_bytes=RESERVE_BYTES + WORKSPACE_BYTES,
        ):
            token = _active.set(SmallImportBudget(baseline_rss=baseline, stage=stage))
            try:
                checkpoint()
                yield
                checkpoint()
            finally:
                _active.reset(token)
    finally:
        if lane is not None:
            lane.release()


def materialized_input_bytes(record, sizes):
    """Charge the larger of the requested working input and the stored sources."""
    return max(sum(sizes or ()), sum(_source_memory_size(record, item) for item in record.artifacts))


def owns_materializing_lane(db, record, *, stage):
    return _normal_admission.get() == (id(db), record.id, stage)


def _source_memory_size(record, artifact):
    size = max(0, int(getattr(artifact, "byte_size", 0) or 0))
    if artifact.source_type == "adaptive_archive":
        from app.services.adaptive_import.context_archive import materialized_size
        materialized = materialized_size(record, artifact)
        # A positively identified Context package is parsed from its small
        # materialized CanJSON member; compressed asset bodies are streamed
        # separately and must not be charged as resident parser input. A zero
        # or failed probe remains conservative and uses the retained ZIP size.
        return materialized if isinstance(materialized, int) and materialized > 0 else size
    return size


def small_zip_receipt(record) -> dict | None:
    """Return a content-free receipt only for a completed bounded import plan."""
    profile = _profile_for(record, stage="analysis")
    if profile is None or getattr(record, "session_state", None) != "READY":
        return None
    from app.services.adaptive_import.archive_sources import archive_catalog_view

    archive_id = profile["archive_artifact_id"]
    try:
        catalog = archive_catalog_view(record, uuid.UUID(archive_id))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        return None
    if catalog.get("archive_kind") not in {"conversation_export", "markdown_zip"} or any(
        isinstance(issue, dict) and str(issue.get("severity") or "").casefold() == "error"
        for issue in catalog.get("issues", [])
    ):
        return None
    documents = [
        item for item in catalog.get("members", [])
        if isinstance(item, dict) and item.get("use") == "conversation"
    ]
    assets = [
        item for item in catalog.get("members", [])
        if isinstance(item, dict) and item.get("use") == "attachment"
    ]
    if len(documents) != 1 or len(assets) > MAX_ATTACHMENTS:
        return None
    if int(documents[0].get("byte_size") or 0) > MAX_TEXT_BYTES:
        return None
    refs = sum(max(0, int(item.get("reference_count") or 0)) for item in assets)
    if refs > MAX_REFERENCES:
        return None
    derived = [
        item for item in record.artifacts
        if getattr(item, "source_type", None) == "adaptive_archive_document"
        and str((item.parsed_summary or {}).get("archive_artifact_id")) == archive_id
    ]
    if len(derived) != 1 or (derived[0].parsed_summary or {}).get("archive_member_id") != documents[0]["member_id"]:
        return None
    root = Path(get_settings().import_storage_dir).resolve()
    draft = Path(record.draft_storage_uri or "")
    draft = draft.resolve() if draft.is_absolute() else (root / draft).resolve()
    if not draft.is_relative_to(root) or not draft.is_file() or draft.stat().st_size > MAX_DRAFT_BYTES:
        return None
    messages = int((record.draft_summary or {}).get("message_count") or 0)
    if (int((record.draft_summary or {}).get("conversation_count") or 0) != 1
            or not 0 < messages <= MAX_MESSAGES):
        return None
    try:
        payload = json.loads(draft.read_bytes())
        draft_messages = payload.get("messages")
        if not isinstance(draft_messages, list) or len(draft_messages) != messages:
            return None
        from app.services.canonical.block_builder import build_basic_render_blocks
        blocks = 0
        for item in draft_messages:
            blocks += len(build_basic_render_blocks(str(item.get("display_text") or "")))
            if blocks > MAX_BLOCKS:
                return None
        attachments = payload.get("attachments")
        if not isinstance(attachments, list):
            return None
        attachment_count = sum(item.get("record_type") == "attachment" for item in attachments)
        reference_count = sum(item.get("record_type") == "attachment_ref" for item in attachments)
        if attachment_count != len(assets) or reference_count > MAX_REFERENCES:
            return None
    except uploads.UploadLimitError:
        raise
    except (OSError, ValueError, TypeError):
        return None
    return {
        **profile,
        "classification_version": int(catalog.get("classification_version") or 0),
        "document_sha256": derived[0].sha256,
        "source_fingerprint": getattr(record, "source_fingerprint", ""),
        "draft_sha256": record.draft_sha256,
        "draft_bytes": draft.stat().st_size,
        "conversation_count": 1,
        "message_count": messages,
        "block_count": blocks,
        "attachment_count": attachment_count,
        "reference_count": reference_count,
    }


def _profile_for(record, *, stage: str) -> dict | None:
    from app.services.adaptive_import.archive_sources import _artifact_path, archive_catalog_view

    originals = [
        item for item in record.artifacts
        if getattr(item, "source_type", None) != "adaptive_archive_document"
    ]
    if len(originals) != 1:
        return None
    archive = originals[0]
    if getattr(archive, "source_type", None) != "adaptive_archive":
        return None
    if stage == "commit":
        receipt = (record.analysis_summary or {}).get("small_zip_profile")
        if not isinstance(receipt, dict) or receipt.get("kind") != "small_conversation_zip_v1":
            return None
        try:
            catalog = archive_catalog_view(record, archive.id)
            current_fingerprint = ",".join(sorted(
                item.sha256 for item in record.artifacts
                if item.source_type != "adaptive_archive_document"
            ))
            derived = [
                item for item in record.artifacts
                if item.source_type == "adaptive_archive_document"
                and str((item.parsed_summary or {}).get("archive_artifact_id")) == str(archive.id)
            ]
            root = Path(get_settings().import_storage_dir).resolve()
            draft = Path(record.draft_storage_uri or "")
            draft = draft.resolve() if draft.is_absolute() else (root / draft).resolve()
            if (
                len(derived) != 1 or not draft.is_relative_to(root) or not draft.is_file()
                or draft.stat().st_size > MAX_DRAFT_BYTES
                or record.draft_sha256 != receipt.get("draft_sha256")
                or archive.sha256 != receipt.get("archive_sha256")
                or derived[0].sha256 != receipt.get("document_sha256")
                or int(catalog.get("classification_version") or 0) != receipt.get("classification_version")
                or current_fingerprint != receipt.get("source_fingerprint")
                or (record.draft_summary or {}).get("conversation_count") != 1
                or (record.draft_summary or {}).get("message_count") != receipt.get("message_count")
                or draft.stat().st_size != receipt.get("draft_bytes")
                or _file_hash(draft) != record.draft_sha256
                or _file_hash(_artifact_path(record, archive)) != archive.sha256
                or _file_hash(_artifact_path(record, derived[0])) != derived[0].sha256
                or not 0 < int(receipt.get("block_count") or 0) <= MAX_BLOCKS
                or int(receipt.get("attachment_count") or 0) > MAX_ATTACHMENTS
                or int(receipt.get("reference_count") or 0) > MAX_REFERENCES
                or any(
                    isinstance(issue, dict) and str(issue.get("severity") or "").casefold() == "error"
                    for issue in catalog.get("issues", [])
                )
            ):
                return None
            return receipt
        except (OSError, ValueError, TypeError, KeyError):
            return None
    try:
        path = _artifact_path(record, archive)
        with path.open("rb") as source:
            if not _qualifies(source):
                return None
        return {
            "kind": "small_conversation_zip_v1",
            "archive_artifact_id": str(archive.id),
            "archive_sha256": archive.sha256,
            "archive_bytes": int(archive.byte_size or 0),
        }
    except (OSError, ValueError):
        return None


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(64 * 1024):
            digest.update(chunk)
    return digest.hexdigest()
