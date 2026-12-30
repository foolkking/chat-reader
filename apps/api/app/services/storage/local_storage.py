import hashlib
import errno
import logging
import os
import re
import tempfile
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.core.config import get_settings
from app.core.observability import structured_event
from app.services.storage.disk_admission import (
    is_storage_full, require_upload_space, reserve_upload_space, storage_full, write_checked,
)


@dataclass(frozen=True)
class StoredFile:
    safe_filename: str
    raw_storage_uri: str
    byte_size: int


class ImportSpool:
    """A large multipart source can become the staged original without a second copy."""

    # Starlette schedules disk IO outside the event loop for rolled files.
    _rolled = True

    def __init__(self, prefix, directory: Path, *, publishable: bool = True):
        self._file = prefix
        self._directory = directory
        self._publishable = publishable
        self._digest = hashlib.sha256()
        self._written = 0
        self._started = self._linkable = self._sealed = False

    def __getattr__(self, name):
        return getattr(self._file, name)

    def _start(self):
        prefix = self._file
        try:
            fd = self._open_anonymous()
        except OSError as exc:
            if exc.errno not in {errno.EOPNOTSUPP, errno.EINVAL, errno.EISDIR, errno.ENOSYS, errno.EPERM}:
                raise
            self._file = tempfile.TemporaryFile(dir=self._directory)
        else:
            try:
                self._file = os.fdopen(fd, "w+b")
            except BaseException:
                os.close(fd)
                raise
            self._linkable = True
        self._started = True
        try:
            prefix.seek(0)
            while chunk := prefix.read(65536):
                self.write(chunk)
        finally:
            prefix.close()

    def _open_anonymous(self):
        if not self._publishable or not hasattr(os, "O_TMPFILE"):
            raise OSError(errno.EOPNOTSUPP, "Anonymous staging is not supported.")
        return os.open(self._directory, os.O_TMPFILE | os.O_RDWR, 0o600)

    def write(self, data):
        if self._sealed:
            raise ValueError("The staged upload has already been published.")
        if not self._started:
            self._start()
        if self._file.tell() != self._written:
            raise OSError("Incomplete multipart write.")
        with reserve_upload_space(self._directory, len(data)):
            write_checked(self._file, data)
            self._file.flush()
        self._written += len(data)
        if self._linkable:
            self._digest.update(data)
        if self._written % (4 * 1024**2) < len(data):
            from app.services.adaptive_import.bounded_io import release_file_cache
            release_file_cache(self._file, written=True)
        return len(data)

    def publish(self, destination: Path, maximum: int | None) -> tuple[int, str] | None:
        if self._sealed:
            raise ValueError("The staged upload has already been published.")
        if not self._linkable or destination.parent.parent != self._directory:
            return None
        from app.services.adaptive_import.bounded_io import release_file_cache
        release_file_cache(self._file, written=True)
        fd = self._file.fileno()
        info = os.fstat(fd)
        if info.st_nlink or info.st_size != self._written:
            raise OSError("Invalid anonymous upload.")
        if maximum is not None and self._written > maximum:
            raise ValueError("Uploaded source exceeds the configured per-file limit.")
        try:
            self._link_source(fd, destination)
        except OSError as exc:
            if exc.errno not in {errno.EOPNOTSUPP, errno.ENOENT, errno.EPERM, errno.EACCES, errno.EXDEV, errno.EINVAL}:
                raise
            self._file.seek(0)
            return None
        self._sealed = True
        return self._written, self._digest.hexdigest()

    @staticmethod
    def _link_source(fd, destination):
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            # linkat with AT_SYMLINK_FOLLOW publishes only this process's own
            # unlinked inode. Never replace a name another writer has claimed.
            os.link(f"/proc/self/fd/{fd}", destination.name, dst_dir_fd=directory, follow_symlinks=True)
        finally:
            os.close(directory)


def save_import_file(import_id: uuid.UUID, filename: str, content: bytes) -> StoredFile:
    settings = get_settings()
    storage_root = Path(settings.import_storage_dir)
    safe_filename = sanitize_filename(filename)
    import_dir = (storage_root / str(import_id)).resolve()
    storage_root_resolved = storage_root.resolve()

    if import_dir.parent != storage_root_resolved or import_dir.name != str(import_id):
        raise ValueError("Invalid import storage path.")

    import_dir.mkdir(parents=True, exist_ok=True)
    destination = _unique_destination(import_dir, safe_filename)
    destination.write_bytes(content)

    return StoredFile(
        safe_filename=destination.name,
        raw_storage_uri=f"storage/imports/{import_id}/{destination.name}",
        byte_size=len(content),
    )


def save_import_file_stream(
    import_id: uuid.UUID,
    filename: str,
    source: BinaryIO,
    *,
    max_bytes: int | None,
    chunk_size: int = 1024 * 1024,
    check_disk: bool = False,
) -> tuple[StoredFile, str]:
    """Persist an uploaded import without materializing the whole file."""
    settings = get_settings()
    storage_root = Path(settings.import_storage_dir)
    safe_filename = sanitize_filename(filename)
    import_dir = (storage_root / str(import_id)).resolve()
    storage_root_resolved = storage_root.resolve()
    if import_dir.parent != storage_root_resolved or import_dir.name != str(import_id):
        raise ValueError("Invalid import storage path.")

    temporary = import_dir / f".upload-{uuid.uuid4().hex}.part"
    digest = hashlib.sha256()
    byte_size = 0
    try:
        import_dir.mkdir(parents=True, exist_ok=True)
        destination = _unique_destination(import_dir, safe_filename)
        if isinstance(source, ImportSpool):
            published = source.publish(destination, max_bytes)
            if published is not None:
                size, checksum = published
                return StoredFile(destination.name, f"storage/imports/{import_id}/{destination.name}", size), checksum
        length = None
        if check_disk:
            source.seek(0, os.SEEK_END)
            length = source.tell()
            require_upload_space(import_dir, length)
            source.seek(0)
        from app.services.adaptive_import.bounded_io import release_file_cache
        with temporary.open("xb") as target:
            eof = False
            while not eof:
                pending = 4 * 1024**2
                if length is not None:
                    pending = min(pending, length - byte_size)
                    if not pending:
                        if source.read(1):
                            raise OSError("Upload size changed during staging.")
                        break
                with reserve_upload_space(import_dir, pending) if check_disk else nullcontext():
                    while pending:
                        chunk = source.read(min(chunk_size, pending))
                        if not chunk:
                            if length is not None:
                                raise OSError("Upload ended before the declared size.")
                            eof = True
                            break
                        if len(chunk) > pending:
                            raise OSError("Invalid upload read.")
                        pending -= len(chunk)
                        byte_size += len(chunk)
                        if max_bytes is not None and byte_size > max_bytes:
                            raise ValueError("Uploaded source exceeds the configured per-file limit.")
                        write_checked(target, chunk)
                        digest.update(chunk)
                    release_file_cache(target, written=True)
                    release_file_cache(source)
            if not byte_size:
                release_file_cache(target, written=True)
        os.replace(temporary, destination)
    except BaseException as failure:
        try:
            temporary.unlink(missing_ok=True)
        except OSError as exc:
            structured_event(logging.getLogger(__name__), logging.WARNING,
                             "import_source_temporary_cleanup_failed", error_class=type(exc).__name__)
        if check_disk and is_storage_full(failure):
            raise storage_full() from failure
        raise

    return (
        StoredFile(
            safe_filename=destination.name,
            raw_storage_uri=f"storage/imports/{import_id}/{destination.name}",
            byte_size=byte_size,
        ),
        digest.hexdigest(),
    )


def sanitize_filename(filename: str) -> str:
    name = Path(filename).name
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return name or "upload.bin"


def _unique_destination(directory: Path, safe_filename: str) -> Path:
    stem = Path(safe_filename).stem
    suffix = Path(safe_filename).suffix
    destination = directory / safe_filename
    counter = 1

    while destination.exists():
        destination = directory / f"{stem}_{counter}{suffix}"
        counter += 1

    if not destination.resolve().is_relative_to(directory.resolve()):
        raise ValueError("Invalid destination path.")

    return destination
