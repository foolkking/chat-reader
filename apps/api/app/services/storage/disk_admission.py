"""Bounded disk admission shared by upload writers within one process."""
import errno
import os
import shutil
import threading
from contextlib import contextmanager

from app.services.uploads import UploadLimitError

RESERVE_BYTES = 32 * 1024 * 1024
_lock = threading.Lock()
_inflight = {}


def is_storage_full(error):
    if not isinstance(error, OSError):
        return False
    return (error.errno == errno.ENOSPC
            or (error.errno is not None and error.errno == getattr(errno, "EDQUOT", None))
            or getattr(error, "winerror", None) in (39, 112, 1295))


def _device(directory):
    return os.stat(directory).st_dev


def storage_full():
    return UploadLimitError("IMPORT_STORAGE_FULL", "Insufficient space for this upload.", status_code=507)


def _admit(directory, device, incoming):
    if incoming < 0:
        raise ValueError("Invalid upload size.")
    if shutil.disk_usage(directory).free < incoming + _inflight.get(device, 0) + RESERVE_BYTES:
        raise storage_full()


def require_upload_space(directory, incoming):
    with _lock:
        _admit(directory, _device(directory), incoming)


@contextmanager
def reserve_upload_space(directory, incoming):
    """Charge only the current write, never a client's entire future transfer.

    Never hold the lock during IO. Other processes can still fill the volume,
    so the caller must handle late write, sync and publication errors as well.
    """
    device = _device(directory)
    with _lock:
        _admit(directory, device, incoming)
        _inflight[device] = _inflight.get(device, 0) + incoming
    try:
        yield
    finally:
        with _lock:
            _inflight[device] -= incoming
            if not _inflight[device]:
                del _inflight[device]


def write_checked(target, data):
    if target.write(data) != len(data):
        raise UploadLimitError("UPLOAD_WRITE_INCOMPLETE", "The upload could not be written completely.",
                               status_code=503)
