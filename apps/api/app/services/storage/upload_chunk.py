"""One verified write under the caller's owner-scoped upload lock."""
import hashlib
import logging
import os
import stat

from app.services.adaptive_import.bounded_io import release_file_cache
from app.services.storage.disk_admission import reserve_upload_space, write_checked


def write_verified_chunk(path, offset, size, source, checksum, *, invalid, missing, verify=None):
    """Keep only the acknowledged prefix on any failure before SQL publication."""
    path.parent.mkdir(exist_ok=True, parents=True)
    try:
        before = path.lstat()
    except FileNotFoundError:
        before = None
    if before and (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1):
        raise invalid
    if offset and before is None:
        raise missing
    opened = None
    try:
        with path.open("r+b" if before else "xb") as handle:
            info = os.fstat(handle.fileno())
            if (info.st_nlink != 1 or not os.path.samestat(info, path.lstat())
                    or (before and not os.path.samestat(info, before))):
                raise invalid
            end = handle.seek(0, os.SEEK_END)
            if end < offset:
                raise missing
            opened = info
            # A crash after fsync but before COMMIT can leave a full fragment.
            # Reclaim it before checking free bytes for the replacement.
            if end > offset:
                handle.truncate(offset)
                handle.seek(offset)
            with reserve_upload_space(path.parent, size):
                digest = hashlib.sha256()
                remaining = size
                while remaining:
                    data = source.read(min(65536, remaining))
                    if not data or len(data) > remaining:
                        raise invalid
                    write_checked(handle, data)
                    digest.update(data)
                    remaining -= len(data)
                if source.read(1) or digest.hexdigest() != checksum:
                    raise invalid
                release_file_cache(handle, written=True)
                if os.fstat(handle.fileno()).st_size != offset + size:
                    raise invalid
        if not os.path.samestat(opened, path.lstat()):
            raise invalid
        # The final Web fragment also verifies the complete ordered commitment.
        # Never include a database commit here: its outcome may be unknown.
        if verify is not None:
            return verify(path)
    except BaseException:
        if opened is not None:
            try:
                if os.path.samestat(opened, path.lstat()):
                    if offset:
                        os.truncate(path, offset)
                    else:
                        path.unlink(missing_ok=True)
            except OSError:
                # The receipt remains at offset. The next request trims again.
                logging.getLogger(__name__).warning("upload_suffix_cleanup_deferred")
        raise
