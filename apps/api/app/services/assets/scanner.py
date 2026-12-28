from __future__ import annotations

import codecs
import mimetypes
import os
import socket
import struct
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

from app.core.config import get_settings

if TYPE_CHECKING:
    from app.services.assets.asset_store import StagedAsset


_MAGIC_DETECTION_LOCK = Lock()


def _bounded_source(source):
    from app.services.adaptive_import.memory_budget import streaming_budget
    if streaming_budget():
        from app.services.adaptive_import.bounded_io import CacheBoundedReader
        return CacheBoundedReader(source)
    return source


class AssetScanError(RuntimeError):
    pass


@dataclass(frozen=True)
class ScanResult:
    status: str
    provider: str
    allowed_by_policy: bool
    detail: str | None = None


class AttachmentScanner(ABC):
    provider: str

    @abstractmethod
    def scan(self, path: Path) -> ScanResult:
        raise NotImplementedError


class DisabledScanner(AttachmentScanner):
    provider = "disabled"

    def scan(self, path: Path) -> ScanResult:
        del path
        allowed = get_settings().allow_unscanned_attachments
        return ScanResult(
            status="scanner_disabled",
            provider=self.provider,
            allowed_by_policy=allowed,
            detail="scan_skipped_by_deployment_policy",
        )


class ClamAVScanner(AttachmentScanner):
    provider = "clamav"

    def scan(self, path: Path) -> ScanResult:
        settings = get_settings()
        try:
            with socket.create_connection(
                (settings.clamav_host, settings.clamav_port),
                timeout=settings.clamav_timeout_seconds,
            ) as connection:
                connection.sendall(b"zINSTREAM\0")
                with path.open("rb") as source:
                    source = _bounded_source(source)
                    while chunk := source.read(1024 * 1024):
                        connection.sendall(struct.pack("!I", len(chunk)))
                        connection.sendall(chunk)
                connection.sendall(struct.pack("!I", 0))
                response = bytearray()
                while len(response) < 8192:
                    chunk = connection.recv(4096)
                    if not chunk:
                        break
                    response.extend(chunk)
                    if b"\0" in chunk:
                        break
        except OSError as exc:
            raise AssetScanError("Attachment scanner is unavailable.") from exc
        result = bytes(response).rstrip(b"\0\r\n").decode("utf-8", errors="replace")
        if result.endswith(" OK"):
            return ScanResult(status="clean", provider=self.provider, allowed_by_policy=True)
        if result.endswith(" FOUND"):
            return ScanResult(status="infected", provider=self.provider, allowed_by_policy=False)
        raise AssetScanError("Attachment scanner returned an invalid response.")


class RemoteScanner(AttachmentScanner):
    provider = "remote"

    def scan(self, path: Path) -> ScanResult:
        settings = get_settings()
        if not settings.remote_scanner_url:
            raise AssetScanError("Remote scanner URL is not configured.")
        # Catalog/policy reads do not select the remote scanner.
        import httpx

        headers = {}
        if settings.remote_scanner_token:
            headers["Authorization"] = f"Bearer {settings.remote_scanner_token}"
        try:
            with path.open("rb") as source:
                response = httpx.post(
                    settings.remote_scanner_url,
                    files={"file": ("attachment.bin", _bounded_source(source), "application/octet-stream")},
                    headers=headers,
                    timeout=settings.remote_scanner_timeout_seconds,
                )
            response.raise_for_status()
            payload = response.json()
        except (OSError, httpx.HTTPError, ValueError) as exc:
            from app.services.uploads import UploadLimitError
            if isinstance(exc, UploadLimitError):
                raise
            raise AssetScanError("Remote attachment scanner is unavailable.") from exc
        status = str(payload.get("status") or "").casefold()
        if status not in {"clean", "infected"}:
            raise AssetScanError("Remote attachment scanner returned an invalid response.")
        return ScanResult(
            status=status,
            provider=self.provider,
            allowed_by_policy=status == "clean",
            detail=str(payload.get("detail")) if payload.get("detail") else None,
        )


def configured_scanner_name() -> str:
    settings = get_settings()
    configured = settings.attachment_scanner.strip().casefold()
    if configured == "auto":
        return "clamav" if settings.asset_scan_required else "disabled"
    if configured not in {"disabled", "clamav", "remote"}:
        raise AssetScanError(f"Unsupported attachment scanner provider: {configured}")
    return configured


def get_attachment_scanner() -> AttachmentScanner:
    provider = configured_scanner_name()
    if provider == "disabled":
        return DisabledScanner()
    if provider == "remote":
        return RemoteScanner()
    return ClamAVScanner()


def scan_attachment(path: Path) -> ScanResult:
    return get_attachment_scanner().scan(path)


def scan_status_allows_use(status: str) -> bool:
    if status == "clean":
        return True
    return status in {"unscanned", "scanner_disabled", "scan_skipped_by_deployment_policy"} and (
        get_settings().allow_unscanned_attachments
    )


def allowed_scan_statuses() -> tuple[str, ...]:
    if get_settings().allow_unscanned_attachments:
        return ("clean", "unscanned", "scanner_disabled", "scan_skipped_by_deployment_policy")
    return ("clean",)


def scan_with_clamav(path: Path) -> str:
    """Compatibility wrapper for older import paths.

    Disabled scanning intentionally returns ``scanner_disabled`` rather than
    claiming that an unscanned object is clean.
    """

    return scan_attachment(path).status


class MimeDetector:
    """Only cache an unavailable native library within this import, never a file result."""
    def __init__(self) -> None:
        self._unavailable = False

    def detect_staged(self, staged: StagedAsset, filename: str) -> tuple[str, str | None]:
        """Let libmagic inspect the full file, then retire its private staging pages."""
        try:
            return self.detect(staged.path, filename)
        finally:
            # libmagic opens the path independently after the staging writer
            # has synced and evicted it. Its reads bypass CacheBoundedReader.
            # Do not reopen tiny files or evict shared, published objects.
            if staged.byte_size >= 1024 * 1024 and hasattr(os, "posix_fadvise"):
                from app.services.adaptive_import.memory_budget import streaming_budget
                if streaming_budget():
                    from app.services.adaptive_import.bounded_io import release_file_cache
                    try:
                        with staged.path.open("rb") as source:
                            release_file_cache(source)
                    except OSError:
                        pass  # Advisory only. Scanner and publication still validate the file.

    def detect(self, path: Path, filename: str | None = None) -> tuple[str, str | None]:
        detected = None
        # Serialize python-magic initialization and use. A failed library load
        # is costly per file; a file-specific error must not affect later files.
        with _MAGIC_DETECTION_LOCK:
            if not self._unavailable:
                try:
                    import magic  # type: ignore[import-not-found]
                except (ImportError, OSError):
                    self._unavailable = True
                else:
                    try:
                        detected = str(magic.from_file(str(path), mime=True) or "application/octet-stream")
                    except (ImportError, OSError):
                        pass
        if detected is None:
            name = filename or path.name
            detected = _signature_mime(path) or mimetypes.guess_type(name)[0] or "application/octet-stream"
            if detected == "application/vnd.ms-excel" and name.lower().endswith(".csv"):
                # Windows can register all .csv files as Excel workbooks.
                # Do not let a filename overrule a signature or binary bytes.
                with path.open("rb") as source:
                    prefix = source.read(4097)
                if csv_text_bytes(prefix[:4096], truncated=len(prefix) > 4096):
                    return "text/csv", ".csv"
        extension = mimetypes.guess_extension(detected, strict=False)
        return detected.lower(), extension.lower() if extension else None


def detect_mime_type(path: Path, filename: str | None = None) -> tuple[str, str | None]:
    return MimeDetector().detect(path, filename)


def csv_text_bytes(data: bytes, *, truncated: bool) -> bool:
    if b"\0" in data or data.startswith((b"PK\x03\x04", b"%PDF-", b"\xd0\xcf\x11\xe0")):
        return False
    try:
        codecs.utf_8_decode(data, "strict", not truncated)
    except UnicodeDecodeError:
        return False
    return True


def _signature_mime(path: Path) -> str | None:
    with path.open("rb") as source:
        header = source.read(16)
    signatures = (
        (b"%PDF-", "application/pdf"),
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"\xff\xd8\xff", "image/jpeg"),
        (b"GIF87a", "image/gif"),
        (b"GIF89a", "image/gif"),
        (b"PK\x03\x04", "application/zip"),
        (b"OggS", "audio/ogg"),
    )
    return next((mime for signature, mime in signatures if header.startswith(signature)), None)
