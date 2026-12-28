"""Track only fresh, uniquely named files created during one analysis attempt."""
from contextlib import contextmanager
from contextvars import ContextVar
import logging
from pathlib import Path
import re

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


def _draft_snapshot(record):
    summary = getattr(record, "draft_summary", None) or {}
    if summary.get("format_version") == 2 and record.draft_storage_uri:
        return (record.draft_storage_uri, record.draft_sha256, str(record.owner_user_id),
                record.source_fingerprint, dict(summary))
    return None


def _retire_previous_draft(db, record, root, previous):
    current = _draft_snapshot(record)
    if not previous or not current or previous[0] == current[0]:
        return
    from app.services.adaptive_import.service import _schedule_source_cleanup
    from app.services.import_pipeline.stream_draft import owned_stream_draft_paths

    def owned(snapshot):
        uri, digest, owner, fingerprint, summary = snapshot
        path = root.parent / uri
        if path.parent != root or root.is_symlink() or root.resolve() != root:
            raise ValueError("Invalid draft directory.")
        return set(owned_stream_draft_paths(
            path, expected_sha256=digest, owner=owner, source_fingerprint=fingerprint, summary=summary,
        ))

    try:
        # A normalization checkpoint may still own the source message spool.
        # Only retire generated preview files that the successor no longer uses.
        stale = owned(previous) - owned(current)
        active_sources = {item.safe_filename for item in record.artifacts}
        retired = [path for path in stale if path.name not in active_sources and re.fullmatch(
            r"canonical-draft-v2-[a-f0-9]{32}\.json|(?:conversations|enriched)-[a-f0-9]{32}"
            r"(?:\.jsonl|\.idx|-text-[a-f0-9]{64}\.utf8)", path.name,
        )]
    except (KeyError, TypeError, ValueError, OSError):
        # A damaged, superseded preview must not block rebuilding it from source.
        logging.getLogger(__name__).warning("analysis_output_cleanup_deferred")
        return
    if retired:
        _schedule_source_cleanup(db, record, retired)


@contextmanager
def analysis_output(db, record):
    root = Path(get_settings().import_storage_dir).resolve() / str(record.id)
    previous = _draft_snapshot(record)
    outputs, disposable = set(), set()
    token = _current.set((root, outputs, disposable))
    try:
        yield
        _retire_previous_draft(db, record, root, previous)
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
