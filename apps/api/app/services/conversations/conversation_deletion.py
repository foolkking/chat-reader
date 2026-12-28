"""Canonical conversation deletion shared by synchronous and queued flows."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.attachment import Attachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.services.assets.lifecycle import finish_local_asset_cleanup, mark_unreferenced_assets
from app.services.ownership import OwnershipScope, get_owned
from app.services.context_cleanup import detach_conversation_context, queue_context_cleanup
from app.models.user_feature_entry import UserFeatureEntry
from app.services.user_feature_entries import lock_feature_collection


def delete_conversation_record(
    db: Session,
    conversation_id: uuid.UUID,
    ownership_scope: OwnershipScope | None = None,
) -> None:
    """Delete one conversation as an independent durable unit."""
    conversation = (
        get_owned(db, Conversation, conversation_id, ownership_scope)
        if ownership_scope is not None
        else db.get(Conversation, conversation_id)
    )
    if conversation is None:
        raise LookupError("Conversation not found.")
    # Derived rebuilds are best-effort work scheduled after edits. Cancel
    # queued work and ask processing work to stop before removing the
    # conversation. Committing this state first lets a worker observe the
    # cancellation at its next progress/publish boundary instead of holding
    # the delete request behind a long rebuild transaction.
    now = datetime.now(timezone.utc)
    pending_rebuilds = (
        db.query(BackgroundJob)
        .filter(
            BackgroundJob.job_type == "conversation_derived_rebuild",
            BackgroundJob.status.in_(("queued", "processing", "cancelling")),
            BackgroundJob.payload["conversation_id"].as_string() == str(conversation_id),
        )
        .all()
    )
    for job in pending_rebuilds:
        if job.status == "queued":
            job.status = "cancelled"
            job.phase = "cancelled"
            job.completed_at = now
            job.heartbeat_at = now
            job.error_message = None
        elif job.status == "processing":
            job.status = "cancelling"
            job.phase = "cancelling"
            job.heartbeat_at = now
    # Publish the terminal lifecycle state before doing the potentially
    # expensive cascade.  Rebuild workers use the same row as their guard and
    # can now observe ``deleted`` at their next boundary instead of holding a
    # transaction open while the DELETE waits behind them.  The hard delete is
    # intentionally a second transaction; the endpoint remains idempotent and
    # no user-visible request waits on derived/index cleanup.
    conversation.status = "deleted"
    conversation.deleted_at = now
    # A crash after publishing the tombstone must leave resumable work in the
    # same transaction. Duplicate wakeups are harmless; one locks the row.
    cleanup_job = db.query(BackgroundJob).filter(
        BackgroundJob.job_type == "conversation_delete_cleanup",
        BackgroundJob.payload["conversation_id"].as_string() == str(conversation_id),
        BackgroundJob.status.in_(("queued", "processing")),
    ).first()
    if cleanup_job is None:
        cleanup_job = BackgroundJob(
            owner_user_id=conversation.owner_user_id,
            job_type="conversation_delete_cleanup", status="queued", phase="queued",
            total_items=1, payload={"conversation_id": str(conversation_id)}, result={},
        )
        db.add(cleanup_job)
    db.flush()
    cleanup_id = cleanup_job.id
    db.commit()

    # Start the destructive cascade from a clean transaction so stale ORM
    # state (and locks acquired while cancelling jobs) cannot lengthen the
    # user-facing delete request.
    conversation = (
        get_owned(db, Conversation, conversation_id, ownership_scope)
        if ownership_scope is not None
        else db.get(Conversation, conversation_id)
    )
    if conversation is None:
        return
    # Serialize with direct member updates before dropping their reference graph.
    subject = str(conversation.owner_user_id) if conversation.owner_user_id else "local:default"
    for collection in ("conversation-tag", "reading-list"):
        lock_feature_collection(db, subject, collection)
    db.refresh(conversation, with_for_update=True)
    entries = db.query(UserFeatureEntry).filter(
        UserFeatureEntry.subject_key == subject,
        UserFeatureEntry.collection.in_(("conversation-tag", "reading-list")),
    ).order_by(UserFeatureEntry.id).with_for_update().all()
    for entry in entries:
        value = entry.value or {}
        if entry.collection == "reading-list" and value.get("conversation_id") == str(conversation_id):
            db.delete(entry)
        elif entry.collection == "conversation-tag" and str(conversation_id) in value.get("conversation_ids", []):
            entry.value = {**value, "conversation_ids": [item for item in value["conversation_ids"] if item != str(conversation_id)]}
            entry.revision += 1
            entry.updated_at = now
    context_keys = detach_conversation_context(db, conversation.id)
    queue_context_cleanup(db, context_keys, owner_user_id=conversation.owner_user_id)
    db.flush()
    objects = db.query(Attachment.asset_object_id).filter(
        Attachment.conversation_id == conversation_id, Attachment.asset_object_id.is_not(None),
    ).distinct().order_by(Attachment.asset_object_id)
    pending = []
    if db.get_bind().dialect.name == "postgresql":
        # PostgreSQL owns the cascades. Never load message histories, render
        # blocks or attachment bodies into the application to delete them.
        while batch := objects.limit(250).all():
            ids = [row[0] for row in batch]
            db.query(Attachment).filter(
                Attachment.conversation_id == conversation_id, Attachment.asset_object_id.in_(ids),
            ).delete(synchronize_session=False)
            marked = mark_unreferenced_assets(db, ids)
            pending.extend(marked[:100 - len(pending)])
        db.query(Conversation).filter_by(id=conversation_id).delete(synchronize_session="fetch")
    else:
        # Test and local databases may run without foreign key cascades.
        ids = [row[0] for row in objects]
        db.delete(conversation)
        db.flush()
        for start in range(0, len(ids), 250):
            marked = mark_unreferenced_assets(db, ids[start:start + 250])
            pending.extend(marked[:100 - len(pending)])
    db.commit()
    if cleanup_id:
        done = db.get(BackgroundJob, cleanup_id)
        if done is not None and done.status == "queued":
            done.status = "committed"
            done.phase = "completed"
            done.progress = 100
            done.processed_items = 1
            done.completed_at = now
            db.commit()
    finish_local_asset_cleanup(db, pending)
