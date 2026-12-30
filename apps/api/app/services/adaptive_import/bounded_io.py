"""Task-owned sequential IO. No source body or global cache is retained."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.execution_control import business_progress
from app.services.storage.disk_admission import is_storage_full, write_checked

CHUNK_BYTES = 64 * 1024
MESSAGE_BYTES = 1024 * 1024  # IO checkpoint interval, not a content quota.

def message_limit_bytes():
    from app.services.processing_quotas import processing_quota
    return processing_quota("markdown_message_mb") * 1024 * 1024


def release_file_cache(handle, *, written: bool = False) -> None:
    """Best effort only; admission still observes the unadjusted cgroup usage."""
    if written:
        # A failed flush is a real persistence failure, not an advisory miss.
        handle.flush()
        os.fsync(handle.fileno())
    try:
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(handle.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    except (OSError, AttributeError, ValueError):
        pass


def checkpoint() -> None:
    from app.services.adaptive_import.memory_budget import checkpoint as check
    check()


def copy_stream(source, target, *, maximum: int) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    try:
        while chunk := source.read(CHUNK_BYTES):
            size += len(chunk)
            if size > maximum:
                raise AdaptiveImportError("ZIP_MEMBER_TOO_LARGE", "A ZIP member exceeds its size limit.", layer="archive")
            write_checked(target, chunk)
            business_progress(byte_count=len(chunk))
            digest.update(chunk)
            if size % (4 * MESSAGE_BYTES) < CHUNK_BYTES:
                release_file_cache(target, written=True)
                release_file_cache(source)
                checkpoint()
        release_file_cache(target, written=True)
        checkpoint()
    except OSError as exc:
        if is_storage_full(exc):
            raise AdaptiveImportError("IMPORT_STORAGE_FULL", "Import storage is full. Saved source files are retained.", layer="file") from exc
        raise
    return size, digest.hexdigest()


def file_hash(path: Path, *, on_bytes=None) -> str:
    result = hashlib.sha256()
    with path.open("rb") as source:
        since_release = 0
        while chunk := source.read(CHUNK_BYTES):
            business_progress(byte_count=len(chunk))
            result.update(chunk)
            since_release += len(chunk)
            if since_release >= MESSAGE_BYTES:
                release_file_cache(source)
                checkpoint()
                if on_bytes is not None:
                    on_bytes(since_release)
                since_release = 0
        release_file_cache(source)
        checkpoint()
        if since_release and on_bytes is not None:
            on_bytes(since_release)
    return result.hexdigest()


def text_lines(path: Path, *, preserve_newlines: bool = False):
    """Universal newlines, strict UTF-8, and a bound even without any newline."""
    from app.core.config import get_settings
    from app.services.uploads import require_analysis_memory_headroom
    maximum = message_limit_bytes()
    threshold = get_settings().upload_heavy_threshold_mb * 1024**2
    try:
        with path.open("r", encoding="utf-8-sig", newline="" if preserve_newlines else None) as source:
            since_release = size = 0
            pieces = []
            while piece := source.readline(CHUNK_BYTES):
                length = len(piece.encode("utf-8"))
                size += length
                if size > maximum:
                    raise unit_too_large()
                if size > threshold and (not pieces or size // MESSAGE_BYTES != (size - length) // MESSAGE_BYTES):
                    require_analysis_memory_headroom(size)
                pieces.append(piece)
                if piece.endswith("\n") or (preserve_newlines and piece.endswith("\r")):
                    yield "".join(pieces)
                    pieces.clear()
                    size = 0
                business_progress(byte_count=length)
                since_release += length
                if since_release >= MESSAGE_BYTES:
                    release_file_cache(source)
                    checkpoint()
                    since_release = 0
            if pieces:
                yield "".join(pieces)
            release_file_cache(source)
    except UnicodeDecodeError as exc:
        raise AdaptiveImportError("MARKDOWN_ENCODING_INVALID", "Markdown must be UTF-8.", layer="file") from exc


def unit_too_large():
    return AdaptiveImportError(
        "IMPORT_MESSAGE_TOO_LARGE",
        "One message exceeds the configured Markdown processing quota. Source files are retained; no message was truncated.",
        layer="normalization", action="inspect_source",
    )


def storage_error(exc):
    """Only translate capacity errors, never persist an OS path or errno text."""
    if is_storage_full(exc):
        return AdaptiveImportError(
            "IMPORT_STORAGE_FULL", "Import storage is full. Saved source files are retained.",
            layer="file", action="retry",
        )
    return exc


def reraise_storage_failure(exc):
    """Storage exhaustion is not an invalid mapping or replace-source action."""
    converted = storage_error(exc)
    if getattr(converted, "code", None) == "IMPORT_STORAGE_FULL":
        if converted is exc:
            raise exc
        raise converted from exc


class CacheBoundedReader:
    """File-compatible scanner input; HTTP multipart still sees fileno/seek."""
    def __init__(self, source):
        self.source = source
        self.since_release = 0

    def __getattr__(self, name):
        return getattr(self.source, name)

    def read(self, size=-1):
        if size < 0:
            raise ValueError("Unbounded scanner reads are not supported.")
        raw = self.source.read(min(size, CHUNK_BYTES))
        business_progress(byte_count=len(raw))
        self.since_release += len(raw)
        if self.since_release >= MESSAGE_BYTES or not raw:
            release_file_cache(self.source)
            checkpoint()
            self.since_release = 0
        return raw


class VerifiedPrefix:
    """Resume whole entries of a rehashed source. Never trust a bare count."""
    def __init__(self, receipt, source_digest, kind, entries):
        self.receipt = receipt
        self.start = 0
        self.prefix = hashlib.sha256(f"{kind}:{source_digest}".encode())
        if not receipt or not source_digest:
            return
        try:
            if receipt.is_symlink() or not receipt.is_file() or receipt.stat().st_size > 128:
                return
            count, proof = receipt.read_text(encoding="ascii").split(":")
            saved = int(count)
            if saved <= 0:
                return
            candidate = self.prefix.copy()
            for pos, (path, digest) in enumerate(entries, 1):
                candidate.update(path.encode() + b"\0" + bytes.fromhex(digest))
                if pos == saved:
                    if candidate.hexdigest() == proof:
                        self.prefix, self.start = candidate, saved
                    break
        except (ValueError, OSError):
            pass

    def verified(self, index, path, digest, *, size, total):
        if not self.receipt:
            return
        self.prefix.update(path.encode() + b"\0" + digest)
        if index % 128 and index != total and size < 16 * 1024**2:
            return
        import uuid
        temp = self.receipt.with_name(f".asset-progress-{uuid.uuid4().hex}.tmp")
        try:
            with temp.open("x", encoding="ascii") as file:
                file.write(f"{index}:{self.prefix.hexdigest()}")
            os.replace(temp, self.receipt)
        finally:
            temp.unlink(missing_ok=True)
