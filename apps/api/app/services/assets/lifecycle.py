from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, select, update
from sqlalchemy.orm import Session

from app.models.attachment import Attachment, AssetDerivative, AssetObject, AssetObjectLease, MessageVersionAttachment
from app.models.attachment_public_link import AttachmentPublicLink
from app.services.assets.asset_store import get_asset_store
from app.services.worker_maintenance import bound_worker_transaction


@dataclass(frozen=True)
class AssetGcResult:
    candidates: int
    marked_deleted: int
    deleted_files: int


@dataclass
class CleanupCursor:
    """Advance past unavailable files within one maintenance pass only."""
    after: uuid.UUID | None = None
    more: bool = False


def _referenced(asset_object_id, now):
    return (
        exists().where(Attachment.asset_object_id == asset_object_id)
        | exists().where(AttachmentPublicLink.source_asset_object_id == asset_object_id)
        | exists().where(
            AssetObjectLease.asset_object_id == asset_object_id,
            AssetObjectLease.expires_at > now,
        )
        | exists().where(AssetDerivative.source_asset_object_id == asset_object_id)
        | exists().where(AssetDerivative.derivative_asset_object_id == asset_object_id)
    )


def asset_object_has_live_references(db: Session, asset_object_id: uuid.UUID) -> bool:
    """Check authoritative references before an eager object deletion."""
    return bool(db.scalar(select(_referenced(asset_object_id, datetime.now(timezone.utc)))))


def _reclaimable():
    return (
        AssetObject.status == "available",
        AssetObject.storage_deleted_at.is_(None),
        AssetObject.scan_status.not_in(("infected", "quarantined")),
    )


def reclaimable_locked_ids(db: Session, asset_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Caller holds the object locks. Never retire a quarantined or leased object."""
    return set(db.scalars(select(AssetObject.id).where(
        AssetObject.id.in_(asset_ids), *_reclaimable(),
        ~_referenced(AssetObject.id, datetime.now(timezone.utc)),
    )))


def mark_unreferenced_assets(db: Session, asset_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """Record physical cleanup in the same transaction that removes the last link."""
    if not asset_ids:
        return []
    # Acquire locks in a stable order. Check references in a *new* statement
    # so PostgreSQL sees binders that committed while this transaction waited.
    locked = list(db.scalars(select(AssetObject.id).where(
        AssetObject.id.in_(asset_ids), *_reclaimable(),
    ).order_by(AssetObject.id).with_for_update()))
    if not locked:
        return []
    now = datetime.now(timezone.utc)
    return list(db.scalars(update(AssetObject).where(
        AssetObject.id.in_(locked), ~_referenced(AssetObject.id, now),
    ).values(status="deleted", deleted_at=now).returning(AssetObject.id)
        .execution_options(synchronize_session=False)))


def can_rehydrate_deleted_asset(db: Session, asset: AssetObject) -> bool:
    """Caller holds the object row lock and must supply newly verified, scanned bytes."""
    return (
        asset.status == "deleted"
        and asset.storage_deleted_at is not None
        and asset.scan_status not in {"infected", "quarantined"}
        and not asset_object_has_live_references(db, asset.id)
    )


def release_import_assets(db: Session, import_id: uuid.UUID) -> list[uuid.UUID]:
    asset_ids = {
        row[0]
        for row in db.query(AssetObjectLease.asset_object_id).filter(
            AssetObjectLease.holder_type == "import",
            AssetObjectLease.holder_id == str(import_id),
        ).all()
    }
    cursor = None
    while True:
        query = db.query(Attachment.id, Attachment.asset_object_id).filter(Attachment.import_id == import_id)
        if cursor is not None:
            query = query.filter(Attachment.id > cursor)
        batch = query.order_by(Attachment.id).limit(250).with_for_update().all()
        if not batch:
            break
        cursor = batch[-1].id
        asset_ids.update(row.asset_object_id for row in batch if row.asset_object_id is not None)
        db.query(Attachment).filter(
            Attachment.id.in_([row.id for row in batch]),
            ~exists().where(MessageVersionAttachment.attachment_id == Attachment.id),
        ).delete(synchronize_session=False)
    db.query(AssetObjectLease).filter(
        AssetObjectLease.holder_type == "import",
        AssetObjectLease.holder_id == str(import_id),
    ).delete(synchronize_session=False)
    db.flush()

    ordered = sorted(asset_ids)
    pending = []
    for start in range(0, len(ordered), 250):
        marked = mark_unreferenced_assets(db, ordered[start:start + 250])
        pending.extend(marked[:100 - len(pending)])
    return pending


def finish_local_asset_cleanup(db: Session, pending: list[uuid.UUID]) -> None:
    """A small local fast path after commit. Maintenance owns the durable backlog."""
    if not pending:
        return
    try:
        from app.core.config import get_settings
        if get_settings().asset_storage_backend.strip().lower() == "local":
            cleanup_deleted_assets(db, asset_ids=pending[:100], limit=100)
    except Exception as exc:
        db.rollback()
        logging.getLogger(__name__).warning("asset_cleanup_deferred error_class=%s", type(exc).__name__)


def garbage_collect_assets(
    db: Session,
    *,
    retention_days: int = 30,
    execute: bool = False,
    limit: int = 100,
) -> AssetGcResult:
    bound_worker_transaction(db)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max(1, retention_days))
    candidates = (
        db.query(AssetObject)
        .filter(
            *_reclaimable(),
            AssetObject.created_at < cutoff,
            ~_referenced(AssetObject.id, now),
        )
        .order_by(AssetObject.created_at.asc())
        .limit(max(1, min(limit, 100)))
    )
    if execute:
        candidates = candidates.with_for_update(skip_locked=True)
    candidates = candidates.all()
    if not execute:
        return AssetGcResult(candidates=len(candidates), marked_deleted=0, deleted_files=0)

    # Recheck once after locking, including concurrent binders.
    removable = reclaimable_locked_ids(db, [asset.id for asset in candidates])
    for asset in candidates:
        if asset.id in removable:
            asset.status = "deleted"
            asset.deleted_at = now
    db.commit()
    return AssetGcResult(
        candidates=len(candidates),
        marked_deleted=len(removable),
        deleted_files=cleanup_deleted_assets(db, limit=limit),
    )


def cleanup_deleted_assets(
    db: Session, *, limit=20, should_continue=lambda: True, asset_ids: list[uuid.UUID] | None = None,
    cursor: CleanupCursor | None = None,
) -> int:
    """Retry only an already-authorized deletion, never infer abandonment by age."""
    if cursor is not None:
        cursor.more = False
    if asset_ids == [] or not should_continue():
        return 0
    store = get_asset_store()
    bound_worker_transaction(db)
    pending = db.query(AssetObject).filter(
        AssetObject.status == "deleted", AssetObject.storage_deleted_at.is_(None),
        AssetObject.storage_backend == store.backend,
        AssetObject.scan_status.not_in(("infected", "quarantined")),
    )
    if asset_ids is not None:
        pending = pending.filter(AssetObject.id.in_(asset_ids))
    if cursor is not None and cursor.after is not None:
        pending = pending.filter(AssetObject.id > cursor.after)
    batch_size = max(1, min(limit, 100))
    batch = (pending.filter(~_referenced(AssetObject.id, datetime.now(timezone.utc)))
             .order_by(AssetObject.id).limit(batch_size)
             .with_for_update(skip_locked=True).populate_existing().all())
    if not batch:
        db.rollback()
        return 0
    # Recheck after locking, including leases and references from other owners.
    safe = set(db.scalars(select(AssetObject.id).where(
        AssetObject.id.in_([asset.id for asset in batch]),
        ~_referenced(AssetObject.id, datetime.now(timezone.utc)),
    )))
    deleted = 0
    for asset in batch:
        if not should_continue():
            break
        if cursor is not None:
            cursor.after = asset.id
        if asset.id not in safe:
            continue
        try:
            store.delete_key(asset.storage_key)
        except Exception:
            # A remote store can raise provider-specific exceptions. The row
            # stays pending and no file path or provider response is persisted.
            continue
        asset.storage_deleted_at = datetime.now(timezone.utc)
        deleted += 1
    else:
        if cursor is not None:
            cursor.more = len(batch) == batch_size
    db.commit()
    return deleted
