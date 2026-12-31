"""Short-lived, sorted SHA-256 inventories for a single offline update.

The request supplies no paths, message selectors or grants. Compare complete
authorized rows, including nested blocks, source references and occurrences.
Only the small receipt survives the job. Active jobs protect the input using
the same temporary-file convention as the package writer.
"""
import base64
import binascii
import hashlib
import mmap
import shutil
import stat
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import UUID

from app.core.config import get_settings
from app.schemas.offline import OfflineChangeBase
from app.services.artifact_lifecycle import change_inventory_path
from app.services.assets.asset_store import LocalAssetStore
from app.services.exporting.archive_transaction import release_staging_after_commit, track_archive_object
from app.services.offline_continuation import OfflineDependencyError


def _file(job_id: UUID, package_id: UUID) -> Path:
    root = Path(get_settings().offline_storage_dir).resolve()
    return change_inventory_path(root, job_id, package_id)


def _decode(value):
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid change inventory.") from exc
    if (len(data) % 32 or base64.b64encode(data).decode("ascii") != value
            or any(data[i-32:i] >= data[i:i+32] for i in range(32, len(data), 32))):
        raise ValueError("Invalid change inventory.")
    return data


def _signature(account, cid, mode, receipt, rows, assets):
    fields = ("reader-offline-1", str(account), str(cid), mode, str(receipt["revision"]), receipt["generation"],
              hashlib.sha256(rows).hexdigest(), hashlib.sha256(assets).hexdigest())
    return hashlib.sha256("\n".join(fields).encode("ascii")).hexdigest()


class ChangeRequest:
    def __init__(self, base: OfflineChangeBase, subject: str, conversation, mode: str):
        if (str(base.account_id) != subject or base.conversation_id != conversation.id
                or base.revision > conversation.offline_revision):
            raise ValueError("Offline base mismatch.")
        self.rows, self.assets = _decode(base.rows), _decode(base.assets)
        self.receipt = dict(revision=base.revision, generation=base.generation, rows=len(self.rows) // 32,
                            assets=len(self.assets) // 32)
        self.receipt["signature"] = _signature(subject, conversation.id, mode, self.receipt, self.rows, self.assets)

    def stage(self, db, job):
        path = _file(job.id, UUID(job.payload["package_id"]))
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            track_archive_object(db, LocalAssetStore(path.parent, initialize=False), path.name)
            output.write(self.rows)
            output.write(self.assets)


def _index(data, digest, start, end):
    """Search fixed-width packed records without a Python object per claim."""
    while start < end:
        i = (start + end) // 2
        candidate = data[32*i:32*i+32]
        if candidate == digest:
            return i
        if candidate < digest:
            start = i + 1
        else:
            end = i
    return None


class ChangeSet:
    def __init__(self, receipt, data, directory):
        self.receipt, self.data, self.directory = receipt, data, directory
        self.counts = {}
        self.kept = bytearray((receipt["rows"] + 7) // 8)

    def has_asset(self, sha256):
        start = self.receipt["rows"]
        return _index(self.data, bytes.fromhex(sha256), start, start + self.receipt["assets"]) is not None

    def write(self, output, kind, rows, encode):
        # One row at a time: nested iterators may share named database
        # cursors. Large rows spill beside the package, never into RAM as
        # a second copy of the complete JSON document.
        output.write(b"[")
        written = count = 0
        with tempfile.SpooledTemporaryFile(max_size=64 * 1024, dir=self.directory) as spool:
            for row in rows:
                count += 1
                spool.seek(0)
                spool.truncate()
                digest = hashlib.sha256((kind + "\n").encode("ascii"))
                encode(_RowWriter(spool, digest), row)
                index = _index(self.data, digest.digest(), 0, self.receipt["rows"])
                missing = kind == "attachments" and row["content_path"] and not self.has_asset(row["sha256"])
                if index is not None and not missing:
                    self.kept[index // 8] |= 1 << (index % 8)
                    continue
                if written:
                    output.write(b",")
                spool.seek(0)
                shutil.copyfileobj(spool, output, 64 * 1024)
                written += 1
        self.counts[kind] = count
        output.write(b"]")

    def manifest(self, account, conversation):
        return dict(version=1, account_id=account, conversation_id=str(conversation.id),
                    target_revision=conversation.offline_revision, base=self.receipt, counts=self.counts,
                    kept=base64.b64encode(self.kept).decode("ascii"))


class _RowWriter:
    sort_keys = True

    def __init__(self, spool, digest):
        self.spool, self.digest = spool, digest

    def write(self, chunk):
        self.digest.update(chunk)
        self.spool.write(chunk)


@contextmanager
def open_changes(job_id, package_id, receipt, account, conversation, mode):
    if receipt is None:
        yield None
        return
    path = _file(job_id, package_id)
    with ExitStack() as stack:
        try:
            size = (receipt["rows"] + receipt["assets"]) * 32
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != size
                    or conversation.offline_revision < receipt["revision"]):
                raise ValueError("Mismatched offline inventory.")
            source = stack.enter_context(path.open("rb"))
            data = stack.enter_context(mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ)) if size else b""
            cut = 32 * receipt["rows"]
            with memoryview(data) as view:
                if receipt["signature"] != _signature(account, conversation.id, mode, receipt, view[:cut], view[cut:]):
                    raise ValueError("Damaged offline inventory.")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise OfflineDependencyError("OFFLINE_BASE_CHANGED", affected_count=1) from exc
        yield ChangeSet(receipt, data, path.parent)


def release_changes(db, job_id, package_id):
    path = _file(job_id, package_id)
    release_staging_after_commit(db, LocalAssetStore(path.parent, initialize=False), path.name)


def validate_change_retry(db, job, now):
    """Check a failed job's inventory while the caller holds its retry lock."""
    from app.models.conversation import Conversation
    from app.services.offline_download import change_retry_expired

    payload = job.payload
    if not change_retry_expired(job, now):
        conversation = db.get(Conversation, UUID(payload["conversation_id"]))
        if conversation is not None and conversation.owner_user_id == job.owner_user_id:
            with open_changes(job.id, UUID(payload["package_id"]), payload["change_base"],
                              payload["subject_key"], conversation, payload["include_assets"]):
                return
    raise OfflineDependencyError("OFFLINE_BASE_CHANGED", affected_count=1)
