"""Track only fresh, uniquely named files created during one analysis attempt."""
from contextlib import contextmanager
from contextvars import ContextVar
import logging
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.services.processing_quotas import get_settings

_current = ContextVar("analysis_output", default=None)


def created(*paths, transient=False):
    active = _current.get()
    if active:
        root, outputs, disposable = active
        for path in paths:
            if path.parent.resolve() == root and not path.is_symlink():
                outputs.add(path)
                if transient:
                    disposable.add(path)


def _clean(root, paths):
    for path in paths:
        try:
            if not root.is_symlink() and root.resolve() == root and not path.is_symlink() and path.resolve().parent == root:
                path.unlink(missing_ok=True)
        except OSError:
            logging.getLogger(__name__).warning("analysis_output_cleanup_deferred")


@contextmanager
def analysis_output(db, record):
    root = Path(get_settings().import_storage_dir).resolve() / str(record.id)
    outputs, disposable = set(), set()
    token = _current.set((root, outputs, disposable))
    try:
        yield
    except BaseException:
        # No COMMIT has been attempted. Never sweep a directory or another
        # generation, and never remove normalization checkpoints or input.
        _clean(root, outputs)
        raise
    else:
        _clean(root, disposable)
        db.info.setdefault("analysis.outputs", []).append((root, outputs - disposable))
    finally:
        _current.reset(token)


@event.listens_for(Session, "after_rollback")
def _rollback(db):
    if not db.in_nested_transaction():
        for root, paths in db.info.pop("analysis.outputs", []):
            _clean(root, paths)


@event.listens_for(Session, "after_transaction_end")
def _end(db, transaction):
    if transaction.parent is None:
        db.info.pop("analysis.outputs", None)
