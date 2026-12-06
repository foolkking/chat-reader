"""Disk admission for multipart staging of an authenticated fixed-target append."""
import errno
import shutil
import tempfile
import threading
from contextlib import asynccontextmanager

from fastapi import HTTPException
from python_multipart.exceptions import MultipartParseError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.services.uploads import UploadLimitError


_RESERVE = 32 * 1024 * 1024
_CHECK_INTERVAL = 4 * 1024 * 1024
_receivers = threading.BoundedSemaphore(2)


class AppendMultipartParser(MultiPartParser):
    finished = False

    def __init__(self, *args, file_limit=None, total_limit=None, **kwargs):
        super().__init__(*args, **kwargs)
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
        super().on_part_data(data, start, end)

    def on_end(self):
        super().on_end()
        self.finished = True


def require_upload_space(directory, incoming):
    if shutil.disk_usage(directory).free < incoming + _RESERVE:
        raise UploadLimitError("APPEND_STORAGE_FULL", "Insufficient space for this upload.", status_code=507)


@asynccontextmanager
async def upload_form(request, max_files, *, max_fields=0, file_limit=None, total_limit=None):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
        raise HTTPException(415, {"code": "APPEND_MULTIPART_REQUIRED"})
    if not _receivers.acquire(blocking=False):
        raise HTTPException(429, {"code": "UPLOAD_STAGING_BUSY"}, headers={"Retry-After": "15"})

    async def body():
        until_check = 0
        async for chunk in request.stream():
            if len(chunk) >= until_check:
                await run_in_threadpool(require_upload_space, tempfile.gettempdir(), max(_CHECK_INTERVAL, len(chunk)))
                until_check = _CHECK_INTERVAL
            until_check -= len(chunk)
            yield chunk

    parser = AppendMultipartParser(request.headers, body(), max_files=max_files or float("inf"), max_fields=max_fields,
                                 file_limit=file_limit, total_limit=total_limit)
    try:
        form = await parser.parse()
        if not parser.finished:
            raise HTTPException(422, {"code": "APPEND_INCOMPLETE_MULTIPART"})
        yield form
    except UploadLimitError as exc:
        raise HTTPException(exc.status_code, {"code": exc.code}) from exc
    except (MultiPartException, MultipartParseError) as exc:
        raise HTTPException(422, {"code": "APPEND_INVALID_MULTIPART"}) from exc
    except OSError as exc:
        if exc.errno not in {errno.ENOSPC, errno.EDQUOT}:
            raise
        raise HTTPException(507, {"code": "APPEND_STORAGE_FULL"}) from exc
    finally:
        # Starlette closes these for multipart errors but not for disconnect,
        # cancellation, disk failure or an exception in the consumer.
        try:
            for handle in parser._files_to_close_on_error:
                handle.close()
        finally:
            _receivers.release()


@asynccontextmanager
async def append_files(request, max_files, *, file_limit=None):
    async with upload_form(request, max_files, file_limit=file_limit) as form:
        entries = form.multi_items()
        if not entries or any(name != "files" or not isinstance(part, UploadFile) for name, part in entries):
            raise HTTPException(422, {"code": "FILES_REQUIRED"})
        yield [part for _, part in entries]
