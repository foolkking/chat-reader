"""One authenticated, atomic neutral ZIP snapshot per trusted extension publisher."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.services.extension_template import MAX_ZIP, validate_neutral_template


@dataclass(frozen=True, slots=True)
class ExtensionRelease:
    version: str
    archive: bytes = field(repr=False)
    sha256: str
    source_sha: str
    run_id: int
    run_attempt: int
    verified_at: datetime
    archive_asset_id: int = field(repr=False)
    checksum_asset_id: int = field(repr=False)
    stale: bool = False
    stale_reason: str | None = None

    def identity(self):
        return (self.version, self.sha256, self.source_sha, self.run_id, self.run_attempt,
                self.archive_asset_id, self.checksum_asset_id)


class ReleaseStore:
    """No site-specific bytes or credentials. Changing the instance key invalidates prior snapshots."""

    def __init__(self, root: Path, source: tuple[str, int], secret: str):
        domain = f"reader-extension-cache:v1:{source[0]}:{source[1]}".encode("ascii")
        self.path = root / ".reader-extension" / (hashlib.sha256(domain).hexdigest() + ".cache")
        self._key = hmac.digest(secret.encode(), domain, "sha256")

    def read(self) -> ExtensionRelease | None:
        try:
            if self.path.parent.is_symlink() or not stat.S_ISREG(self.path.lstat().st_mode):
                return None
            with self.path.open("rb") as f:
                raw = f.read(MAX_ZIP + 1025)
            if len(raw) > MAX_ZIP + 1024 or not hmac.compare_digest(
                    raw[:32], hmac.digest(self._key, raw[32:], "sha256")):
                return None
            metadata, archive = raw[32:].split(b"\n", 1)
            version, digest, sha, run, attempt, asset, checksum, when = json.loads(metadata)
            if hashlib.sha256(archive).hexdigest() != digest:
                return None
            validate_neutral_template(archive, version)
            return ExtensionRelease(version, archive, digest, sha, run, attempt,
                                    datetime.fromisoformat(when), asset, checksum)
        except (OSError, ValueError, TypeError):
            return None

    @contextmanager
    def stage(self, release: ExtensionRelease):
        """Do the slow writes outside the feed lock. Only the deadline winner may replace."""
        root = self.path.parent
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink():
            raise OSError("Invalid extension cache root")
        metadata = json.dumps([*release.identity(), release.verified_at.isoformat()]).encode("ascii")
        payload = metadata + b"\n" + release.archive
        fd, name = tempfile.mkstemp(dir=root)
        tmp = Path(name)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(hmac.digest(self._key, payload, "sha256"))
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            # Production is single-process. Also serialize overlapping Linux
            # containers using this volume during a rolling replacement.
            if os.name == "posix":
                import fcntl
                fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    yield tmp
                finally:
                    os.close(fd)
            else:
                yield tmp
        finally:
            tmp.unlink(missing_ok=True)
