"""Filesystem helpers for the disposable updater program-acceptance fixture."""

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
