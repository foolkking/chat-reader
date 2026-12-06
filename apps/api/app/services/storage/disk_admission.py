"""Shared disk admission without importing the HTTP/multipart stack in workers."""
import shutil

from app.services.uploads import UploadLimitError

RESERVE_BYTES = 32 * 1024 * 1024


def require_upload_space(directory, incoming):
    if shutil.disk_usage(directory).free < incoming + RESERVE_BYTES:
        raise UploadLimitError('APPEND_STORAGE_FULL', 'Insufficient space for this upload.', status_code=507)
