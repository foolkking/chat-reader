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

    def on_end(self):
        super().on_end()
        self.finished = True


def require_upload_space(directory, incoming):
    if shutil.disk_usage(directory).free < incoming + _RESERVE:
        raise UploadLimitError("APPEND_STORAGE_FULL", "Insufficient space for this upload.", status_code=507)


@asynccontextmanager
async def append_files(request, max_files):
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

    parser = AppendMultipartParser(request.headers, body(), max_files=max_files, max_fields=0)
    try:
        form = await parser.parse()
        if not parser.finished:
            raise HTTPException(422, {"code": "APPEND_INCOMPLETE_MULTIPART"})
        entries = form.multi_items()
        if not entries or any(name != "files" or not isinstance(part, UploadFile) for name, part in entries):
            raise HTTPException(422, {"code": "FILES_REQUIRED"})
        yield [part for _, part in entries]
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
