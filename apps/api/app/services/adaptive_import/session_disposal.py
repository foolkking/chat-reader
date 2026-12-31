"""Transaction-bound cancellation and removal for imports and partial uploads."""
import shutil
import stat
import uuid
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.orm import Session, object_session

from app.core.config import get_settings
from app.models.import_record import ImportRecord
from app.services.adaptive_import.contracts import AdaptiveImportError

_CANCELED_SESSION_CLEANUP_KEY = "adaptive_import_canceled_session_cleanup"


def cancel_session(record: ImportRecord) -> None:
    if record.status == "committed" or record.committed_at is not None or record.conversation_id is not None:
        raise AdaptiveImportError("SESSION_ALREADY_COMMITTED", "A committed import session cannot be canceled.", layer="session")
    if record.status in {"queued", "processing"}:
        raise AdaptiveImportError("SESSION_STATE_INVALID", "Canonical import has already started; its source files cannot be removed.", layer="session")
    db = object_session(record)
    transaction = (db.get_nested_transaction() or db.get_transaction()) if db is not None else None
    if transaction is None:
        raise RuntimeError("Canceling an import session requires an active database transaction.")
    storage_root = Path(get_settings().import_storage_dir).resolve()
    record.session_state = "CANCELED"
    record.status = "canceled"
    record.phase = "canceled"
    record.progress = 0
    record.draft_storage_uri = None
    record.draft_sha256 = None
    record.draft_summary = {}
    from app.services.adaptive_import.source_cleanup import schedule_receipt
    revision = schedule_receipt(record, storage_root)
    db.info.setdefault(_CANCELED_SESSION_CLEANUP_KEY, {}).setdefault(transaction, {})[record.id] = (storage_root, revision)


@event.listens_for(Session, "after_commit")
def _canceled_session_commit(db: Session) -> None:
    transaction = db.get_nested_transaction() or db.get_transaction()
    pending = db.info.get(_CANCELED_SESSION_CLEANUP_KEY, {})
    sessions = pending.pop(transaction, {})
    if transaction is not None and transaction.parent is not None:
        if sessions:
            pending.setdefault(transaction.parent, {}).update(sessions)
    else:
        from app.services.adaptive_import.source_cleanup import finish_receipt
        for import_id, (storage_root, revision) in sessions.items():
            finish_receipt(db.get_bind(), import_id, storage_root, revision, remove_session_files)
    if not pending:
        db.info.pop(_CANCELED_SESSION_CLEANUP_KEY, None)


@event.listens_for(Session, "after_transaction_end")
def _canceled_session_transaction_ended(db: Session, transaction) -> None:
    # Successful savepoints transfer to their parent; rollback/close discard
    # pending deletion, preserving the sources of the unchanged database record.
    pending = db.info.get(_CANCELED_SESSION_CLEANUP_KEY, {})
    pending.pop(transaction, None)
    if not pending:
        db.info.pop(_CANCELED_SESSION_CLEANUP_KEY, None)


def remove_session_files(import_id: uuid.UUID, *, storage_root: Path | None = None) -> None:
    from app.services.adaptive_import.source_cleanup import SourceCleanupBlocked
    try:
        identity = str(uuid.UUID(str(import_id)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise SourceCleanupBlocked() from exc
    if identity != str(import_id):
        raise SourceCleanupBlocked()
    root = (storage_root or Path(get_settings().import_storage_dir)).resolve()
    if not root.is_dir():
        # Creation can fail before even staging its first source. That local
        # rollback has no durable disposal receipt to confirm.
        if storage_root is None:
            return
        raise SourceCleanupBlocked()
    target = root / identity
    try:
        metadata = target.lstat()
    except FileNotFoundError:
        return
    if (not stat.S_ISDIR(metadata.st_mode) or target.is_symlink()
            or getattr(metadata, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            or target.resolve() != target):
        raise SourceCleanupBlocked()
    # shutil.rmtree does not follow child symlinks/junctions. In particular,
    # never resolve a root symlink first and silently claim it was removed.
    shutil.rmtree(target)
