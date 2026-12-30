"""Check multipart spills before Starlette writes the incoming file bytes."""
import os
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import HTTPException
from python_multipart.exceptions import MultipartParseError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.services.uploads import UploadLimitError
from app.services.storage.disk_admission import is_storage_full, require_upload_space
from app.services.storage.local_storage import ImportSpool


_receivers = threading.BoundedSemaphore(2)


class AppendMultipartParser(MultiPartParser):
    finished = False

    def __init__(self, *args, file_limit=None, total_limit=None, source_dir=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.source_dir = source_dir
        self.file_limit, self.total_limit = file_limit, total_limit
        self.file_bytes = self.total_bytes = 0

    def on_part_begin(self):
        super().on_part_begin()
        self.file_bytes = 0

    def on_headers_finished(self):
        try:
            super().on_headers_finished()
        except MultiPartException as exc:
            if self._current_files > self.max_files:
                raise UploadLimitError("FILE_COUNT_LIMIT", "Too many source files.", status_code=422) from exc
            raise

    def on_part_data(self, data, start, end):
        if self._current_part.file is not None:
            self.file_bytes += end - start
            self.total_bytes += end - start
            if self.file_limit and self.file_bytes > self.file_limit:
                raise UploadLimitError("FILE_TOO_LARGE", "A source file exceeds its configured limit.", status_code=413)
            if self.total_limit and self.total_bytes > self.total_limit:
                raise UploadLimitError("SESSION_TOO_LARGE", "The combined sources exceed their configured limit.", status_code=413)
            part = self._current_part.file
            if self.file_bytes > self.spool_max_size and not isinstance(part.file, ImportSpool):
                # Install before Starlette drains the pending writes. Retain
                # ownership in its normal disconnect/error cleanup list.
                if self._files_to_close_on_error[-1] is not part.file:
                    raise RuntimeError("Multipart file ownership changed.")
                directory = self.source_dir or Path(tempfile.gettempdir())
                part.file = self._files_to_close_on_error[-1] = ImportSpool(
                    part.file, directory, publishable=self.source_dir is not None,
                )
        super().on_part_data(data, start, end)

    def on_end(self):
        super().on_end()
        self.finished = True


@asynccontextmanager
async def upload_form(request, max_files=None, *, max_fields=0, file_limit=None, total_limit=None,
                      stage_sources=True, bounded=True, fixed_target=False):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
        raise HTTPException(415, {"code": "APPEND_MULTIPART_REQUIRED"})
    source_dir = None
    if stage_sources:
        from app.core.config import get_settings
        import_dir = Path(get_settings().import_storage_dir).resolve()
        if hasattr(os, "O_TMPFILE") and os.link in os.supports_dir_fd:
            source_dir = import_dir
    if bounded and not _receivers.acquire(blocking=False):
        raise HTTPException(429, {"code": "UPLOAD_STAGING_BUSY"}, headers={"Retry-After": "15"})

    parser = None
    disk_code = "APPEND_STORAGE_FULL" if fixed_target else "IMPORT_STORAGE_FULL"
    try:
        if source_dir is not None or fixed_target:
            # At this point Content-Length includes multipart metadata. Charge
            # actual file bytes only when the spool or the destination writes.
            await run_in_threadpool(import_dir.mkdir, parents=True, exist_ok=True)
            if fixed_target:
                await run_in_threadpool(require_upload_space, import_dir, 0)
        # Legacy File endpoints keep the parser defaults. The adaptive and
        # append endpoints supply explicit effective administrator settings.
        limits = {"max_files": max_files or float("inf"), "max_fields": max_fields} if bounded else {}
        parser = AppendMultipartParser(request.headers, request.stream(), **limits,
                                      file_limit=file_limit, total_limit=total_limit, source_dir=source_dir)
        form = await parser.parse()
        if not parser.finished:
            raise HTTPException(422, {"code": "APPEND_INCOMPLETE_MULTIPART" if bounded else "UPLOAD_INCOMPLETE_MULTIPART"})
        yield form
    except UploadLimitError as exc:
        raise HTTPException(exc.status_code, {"code": disk_code if exc.status_code == 507 else exc.code}) from exc
    except (MultiPartException, MultipartParseError) as exc:
        raise HTTPException(422, {"code": "APPEND_INVALID_MULTIPART" if bounded else "UPLOAD_INVALID_MULTIPART"}) from exc
    except OSError as exc:
        if not is_storage_full(exc):
            raise
        raise HTTPException(507, {"code": disk_code}) from exc
    finally:
        # Starlette closes these for multipart errors but not for disconnect,
        # cancellation, disk failure or an exception in the consumer.
        try:
            for handle in parser._files_to_close_on_error if parser else ():
                handle.close()
        finally:
            if bounded:
                _receivers.release()


@asynccontextmanager
async def append_files(request, max_files, *, file_limit=None):
    async with upload_form(request, max_files, file_limit=file_limit, fixed_target=True) as form:
        entries = form.multi_items()
        if not entries or any(name != "files" or not isinstance(part, UploadFile) for name, part in entries):
            raise HTTPException(422, {"code": "FILES_REQUIRED"})
        yield [part for _, part in entries]
