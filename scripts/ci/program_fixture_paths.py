"""Filesystem helpers for the disposable updater program-acceptance fixture."""

import json
import os
from pathlib import Path


def ensure_program_scratch(lab_root):
    path = Path(lab_root) / "program-scratch"
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise ValueError("program scratch must be a real directory")
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir() or path.resolve() != path:
        raise ValueError("program scratch must be a real directory")
    path.chmod(0o700)
    return path


def ensure_program_round(lab_root, identities):
    """Create or validate the initial container-identity round without overwriting evidence."""
    scratch = ensure_program_scratch(lab_root)
    path = scratch / "round.json"
    if path.is_symlink():
        raise ValueError("program round must be a regular file")
    payload = (json.dumps(identities, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    if path.exists() and not path.is_file():
        raise ValueError("program round must be a bounded regular file")
    try:
        fd = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
    except FileExistsError:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
            raise ValueError("program round must be a bounded regular file")
        if json.loads(path.read_bytes()) != identities:
            raise ValueError("program round does not match the enrolled containers")
    else:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
        raise ValueError("program round must be a bounded regular file")
    if json.loads(path.read_bytes()) != identities:
        raise ValueError("program round does not match the enrolled containers")
    return path
