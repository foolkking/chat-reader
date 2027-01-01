#!/usr/bin/env python3
"""Bounded release-transfer cleanup; dry-run unless --execute is explicit."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import re
import stat
import sys
from typing import NamedTuple


IMAGE = re.compile(r"chat-reader-images-[A-Za-z0-9][A-Za-z0-9_.-]*\.tar\.gz")


class Artifact(NamedTuple):
    device: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transfer-dir", required=True, type=Path)
    parser.add_argument(
        "--keep",
        action="append",
        default=[],
        help="Exact direct child name to retain; repeat for current/rollback artifacts.",
    )
    parser.add_argument(
        "--retire", nargs=2, action="append", default=[], metavar=("NAME", "SHA256"),
        help="A completed, unreferenced image transfer and its verified release digest. Repeat per file.",
    )
    parser.add_argument("--execute", action="store_true", help="Remove only checked, explicitly retired files.")
    return parser.parse_args()


def identity(path: Path) -> Artifact:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("expected a regular file with no additional links")
    return Artifact(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def inspect_transfer(path: Path, digest: str) -> Artifact:
    before = identity(path)
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        if not os.path.samestat(os.fstat(stream.fileno()), path.lstat()):
            raise ValueError("transfer changed")
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    if identity(path) != before or sha.hexdigest() != digest:
        raise ValueError("transfer changed or does not match the release digest")
    return before


def claim(stack: ExitStack, path: Path, expected: Artifact) -> int:
    # A regular flock alone would miss readers such as docker load that do
    # not use our locks. Linux refuses a write lease on an open file.
    import fcntl

    stream = stack.enter_context(os.fdopen(os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK), "r+b"))
    fd = stream.fileno()
    if not hasattr(fcntl, "F_SETLEASE"):
        raise ValueError("file leases unavailable")
    fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)
    if not os.path.samestat(os.fstat(fd), path.lstat()) or identity(path) != expected:
        raise ValueError("transfer changed before cleanup")
    return fd


def main() -> int:
    args = parse_args()
    transfer_dir = args.transfer_dir
    if not transfer_dir.is_absolute():
        print("cleanup refused: --transfer-dir must be absolute", file=sys.stderr)
        return 2
    if transfer_dir == Path(transfer_dir.anchor or os.sep):
        print("cleanup refused: transfer directory is too broad", file=sys.stderr)
        return 2
    if not transfer_dir.is_dir() or transfer_dir.resolve() != transfer_dir:
        print(f"cleanup refused: transfer directory is missing or symlinked: {transfer_dir}", file=sys.stderr)
        return 1
    keep = set(args.keep)
    if len(keep) < 2:
        print("cleanup refused: provide at least current and rollback artifacts with --keep", file=sys.stderr)
        return 2
    if any(not name or name in {".", ".."} or Path(name).name != name for name in keep):
        print("cleanup refused: --keep values must be direct child names", file=sys.stderr)
        return 2
    retired = dict(args.retire)
    if len(retired) != len(args.retire) or any(
        not IMAGE.fullmatch(name) or name in keep or not re.fullmatch("[0-9a-f]{64}", digest)
        for name, digest in args.retire
    ):
        print("cleanup refused: expected distinct retired image names and SHA-256 digests", file=sys.stderr)
        return 2

    removed = 0
    try:
        protected = {transfer_dir / name: identity(transfer_dir / name) for name in keep}
        candidates = {transfer_dir / name: inspect_transfer(transfer_dir / name, digest)
                      for name, digest in args.retire}
        with ExitStack() as stack:
            leases = {}
            if candidates and sys.platform.startswith("linux"):
                root = transfer_dir.stat()
                if root.st_uid != os.geteuid() or root.st_mode & 0o022:
                    raise ValueError("use an operator-owned private staging directory")
                leases = {path: claim(stack, path, record) for path, record in candidates.items()}
            elif candidates and args.execute:
                raise ValueError("exclusive transfer verification requires a Linux host")
            elif candidates:
                print("exclusive_access=unverified")
            print(f"transfer_dir={transfer_dir}")
            print(f"kept={','.join(sorted(keep))}")
            print(f"candidates={len(candidates)}")
            print(f"candidate_bytes={sum(record.size for record in candidates.values())}")
            for child in candidates:
                print(f"candidate={child.name}")
            if not args.execute:
                print("dry_run=true; no files removed")
                return 0
            for path, fd in leases.items():
                import fcntl

                if (any(identity(p) != record for p, record in protected.items())
                        or identity(path) != candidates[path]
                        or fcntl.fcntl(fd, fcntl.F_GETLEASE) != fcntl.F_WRLCK):
                    raise ValueError("retained artifacts or transfer reference changed")
                path.unlink()
                removed += candidates[path].size
    except (OSError, ValueError) as exc:
        print(f"cleanup refused: {exc}; removed_bytes={removed}", file=sys.stderr)
        return 1
    print(f"removed={len(candidates)}")
    print(f"removed_bytes={removed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
