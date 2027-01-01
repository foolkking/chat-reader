"""Durable global/rescan admission using the existing task receipt."""
import hashlib
import uuid

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.models.background_job import BackgroundJob
from app.models.content_cleanup import ContentCleanupScan, ContentCleanupScanTarget, ContentCleanupOccurrence
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.services.ownership import OwnershipScope


def snapshot_targets(db: Session, scope: OwnershipScope, ids: list[uuid.UUID] | None, *, automatic: bool):
    """None means a fresh all-active scan. An empty rescan must never widen its scope."""
    from app.services.exporting.selection_scope import uuid_members
    from app.services.feature_policies import scoped_policy

    maximum = 0 if automatic else scoped_policy(db, scope.owner_user_id, initialize=False)["batch_action_count"]
    query = db.query(Conversation.id, Conversation.offline_revision).filter(scope.predicate(Conversation))
    if ids is not None:
        query = query.filter(uuid_members(db, Conversation.id, ids))
    active = query.filter(Conversation.status == "active", Conversation.deleted_at.is_(None))
    if maximum:
        active = active.limit(maximum + 1)
    targets = {cid: revision for cid, revision in active.yield_per(500)}
    if maximum and len(targets) > maximum:
        raise ValueError(f"Configured batch_action_count quota exceeded ({maximum}).")
    if ids is not None and len(targets) != len(set(ids)):
        if query.count() != len(set(ids)):
            raise LookupError("Conversation not found.")
        raise ValueError("Noise scans only support active conversations.")
    if not targets:
        raise ValueError("At least one active conversation is required.")
    return targets


def same_targets(db: Session, scan_id: uuid.UUID, targets: dict[uuid.UUID, int]) -> bool:
    previous = db.query(
        ContentCleanupScanTarget.conversation_id, ContentCleanupScanTarget.base_conversation_revision,
    ).filter(ContentCleanupScanTarget.scan_id == scan_id)
    # (scan_id, conversation_id) is unique. Check both directions without
    # materializing a second dictionary for each reusable candidate.
    count = 0
    for cid, revision in previous.yield_per(500):
        if targets.get(cid) != revision:
            return False
        count += 1
    return count == len(targets)


def save_targets(db: Session, scan_id: uuid.UUID, targets: dict[uuid.UUID, int]):
    from itertools import islice
    rows = (dict(scan_id=scan_id, conversation_id=cid, base_conversation_revision=revision, status="PENDING")
            for cid, revision in targets.items())
    while batch := list(islice(rows, 500)):
        db.execute(ContentCleanupScanTarget.__table__.insert(), batch)


def _request_key(request_id: uuid.UUID, scan_id: uuid.UUID | None = None) -> str:
    return str(request_id) if scan_id is None else f"rescan:{scan_id}:{request_id}"


def find_request(db: Session, scope: OwnershipScope, request_id: uuid.UUID, scan_id: uuid.UUID | None = None) -> BackgroundJob | None:
    key = _request_key(request_id, scan_id)
    return db.query(BackgroundJob).filter(
        scope.predicate(BackgroundJob), BackgroundJob.job_type == "content_noise_scan",
        or_(BackgroundJob.idempotency_key == key, BackgroundJob.payload["cleanup_request_key"].as_string() == key),
    ).order_by(BackgroundJob.created_at).first()


def _lock_request(db: Session, scope: OwnershipScope, key: str):
    if db.bind.dialect.name == "postgresql":
        lock = int.from_bytes(hashlib.sha256(f"global-noise:{scope.owner_user_id}:{key}".encode()).digest()[:8], "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})


def _bind_request(db: Session, job: BackgroundJob, key: str):
    job.idempotency_key = key
    job.payload = {**job.payload, "cleanup_request_key": key}
    db.flush()


def queue_global_scan(db: Session, scope: OwnershipScope, request_id: uuid.UUID | None = None,
                      *, selected: list[uuid.UUID] | None = None):
    from app.services.content_cleanup import create_scan
    binding = None
    if selected is not None:
        digest = hashlib.sha256()
        for cid in sorted(set(selected)):
            digest.update(cid.bytes)
        binding = digest.hexdigest()
    if request_id is not None:
        _lock_request(db, scope, str(request_id))
        existing = find_request(db, scope, request_id)
        if existing is not None:
            if existing.payload.get("cleanup_selection") != binding:
                raise ValueError("This request belongs to a different scan scope.")
            return db.query(ContentCleanupScan).filter_by(background_job_id=existing.id).first(), existing
    # A new deliberate request re-evaluates current rules/exceptions. Retries of
    # that request always use the receipt, including after the review is closed.
    scan, job = create_scan(db, source="BATCH", scope_type="ALL_ACTIVE" if selected is None else "SELECTED_CONVERSATIONS",
        conversation_ids=selected,
        force_new=request_id is not None, ownership_scope=scope)
    if request_id is not None:
        if binding is not None:
            job.payload = {**job.payload, "cleanup_selection": binding}
        _bind_request(db, job, str(request_id))
    return scan, job


def owned_original(db: Session, scope: OwnershipScope, scan_id: uuid.UUID) -> ContentCleanupScan | None:
    return db.query(ContentCleanupScan).join(ContentCleanupScanTarget, ContentCleanupScanTarget.scan_id == ContentCleanupScan.id).join(
        Conversation, Conversation.id == ContentCleanupScanTarget.conversation_id).filter(
            ContentCleanupScan.id == scan_id, scope.predicate(ContentCleanupScan), scope.predicate(Conversation)).first()


def queue_rescan(db: Session, scope: OwnershipScope, scan_id: uuid.UUID, request_id: uuid.UUID | None = None):
    from app.services.content_cleanup import create_scan
    from app.services.cleanup_normalization import source_fingerprint
    if request_id is not None:
        _lock_request(db, scope, _request_key(request_id, scan_id))
        existing = find_request(db, scope, request_id, scan_id)
        if existing is not None:
            return db.query(ContentCleanupScan).filter_by(background_job_id=existing.id).first(), existing
    original = owned_original(db, scope, scan_id)
    if original is None:
        raise LookupError("Noise scan not found.")
    ids = [row[0] for row in db.query(Conversation.id).join(ContentCleanupScanTarget, ContentCleanupScanTarget.conversation_id == Conversation.id).filter(
        ContentCleanupScanTarget.scan_id == scan_id, scope.predicate(Conversation), Conversation.status == "active", Conversation.deleted_at.is_(None))]
    original_job = db.query(BackgroundJob).filter(BackgroundJob.id == original.background_job_id, scope.predicate(BackgroundJob)).first()
    parent = original_job.payload.get("parent_task_id") if original_job and original.source == "IMPORT" else None
    selection = {}
    if original.selection_message_id:
        message = db.get(Message, original.selection_message_id)
        version = db.get(MessageVersion, message.current_version_id) if message else None
        saved = original_job.payload if original_job else {}
        version_id, source_hash = saved.get("selection_version_id"), saved.get("selection_source_hash")
        if not version_id:
            # Legacy selection scans are recoverable only with verifiable
            # persisted provenance. Never broaden an unverifiable selection.
            row = db.query(ContentCleanupOccurrence).filter_by(scan_id=scan_id,
                message_id=original.selection_message_id).first()
            version_id = str(row.message_version_id) if row else None
            source_hash = row.source_content_hash if row else None
        if (not message or message.is_deleted or not version or message.conversation_id not in ids
                or str(version.id) != version_id or source_fingerprint(version.display_text) != source_hash):
            raise ValueError("The original selection changed. Select and confirm its range again.")
        selection = {"selection_message_id": original.selection_message_id,
            "selection_start_offset": original.selection_start_offset,
            "selection_end_offset": original.selection_end_offset}
    excluded = db.query(ContentCleanupScanTarget).filter_by(scan_id=scan_id).count() - len(ids)
    scan, job = create_scan(db, source=original.source, scope_type=original.scope_type,
        conversation_ids=ids, ownership_scope=scope, force_new=True, **selection)
    job.payload = {**job.payload, "rescan_of": str(scan_id), "rescan_excluded_count": max(0, excluded)}
    if parent:
        job.payload = {**job.payload, "parent_task_id": parent}
        job.result = {**job.result, "parent_task_id": parent}
    if request_id is not None:
        _bind_request(db, job, _request_key(request_id, scan_id))
    db.flush()
    return scan, job
