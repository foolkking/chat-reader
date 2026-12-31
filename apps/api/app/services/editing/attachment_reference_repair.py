from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import uuid

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models.attachment import AssetObject, Attachment
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.services.assets.scanner import scan_status_allows_use
from app.services.canonical.block_builder import build_basic_render_blocks
from app.services.editing.attachment_reference_rewriter import attachment_markdown_ids, rewrite_attachment_markdown
from app.services.editing.message_edit_service import create_system_message_version, refresh_conversation_stats
from app.services.exporting.selection_scope import uuid_members
from app.services.search.search_indexer import rebuild_search_and_toc_for_conversation


class AttachmentReferenceRepairError(RuntimeError):
    pass


@dataclass(frozen=True)
class AttachmentReferenceRepairPlan:
    conversation_id: uuid.UUID
    confirmation_token: str
    scanned_message_count: int
    repairable_message_count: int
    repairable_reference_count: int
    unresolved_reference_ids: tuple[uuid.UUID, ...]
    ambiguous_reference_ids: tuple[uuid.UUID, ...]

    @property
    def applicable(self) -> bool:
        return (
            self.repairable_reference_count > 0
            and not self.unresolved_reference_ids
            and not self.ambiguous_reference_ids
        )


_BATCH = 128


def _provenance(db: Session, conversation_id: uuid.UUID):
    rows = select(
        Attachment.id, Attachment.source_attachment_id, Attachment.status, Attachment.resolution_status,
        Attachment.scan_status, AssetObject.id.label("asset_id"), AssetObject.sha256,
        AssetObject.scan_status.label("asset_scan"),
    ).outerjoin(AssetObject, and_(
        Attachment.asset_object_id == AssetObject.id, AssetObject.status == "available",
        AssetObject.deleted_at.is_(None), AssetObject.storage_deleted_at.is_(None),
    )).where(Attachment.conversation_id == conversation_id, Attachment.deleted_at.is_(None))
    local_ids = set()
    provenance = {}
    for row in db.execute(rows.execution_options(yield_per=_BATCH)):
        local_ids.add(row.id)
        try:
            source_id = uuid.UUID(str(row.source_attachment_id))
        except (TypeError, ValueError):
            continue
        allowed = (row.asset_id is not None and row.status in {"available", "detached"}
                   and row.resolution_status == "resolved" and scan_status_allows_use(row.scan_status)
                   and scan_status_allows_use(row.asset_scan) and re.fullmatch(r"[0-9a-fA-F]{64}", row.sha256))
        # A blocked second candidate still makes provenance ambiguous.
        provenance.setdefault(source_id, []).append((row.id, row.asset_id, row.sha256) if allowed else None)
    return local_ids, provenance


def plan_unique_attachment_reference_repair(
    db: Session,
    conversation_id: uuid.UUID,
) -> AttachmentReferenceRepairPlan:
    return _plan(db, conversation_id)


def _plan(db: Session, conversation_id: uuid.UUID, *, changes=None) -> AttachmentReferenceRepairPlan:
    if not db.scalar(select(Conversation.id).where(
        Conversation.id == conversation_id, Conversation.deleted_at.is_(None),
    )):
        raise AttachmentReferenceRepairError("Conversation not found.")
    local_ids, provenance = _provenance(db, conversation_id)
    rows = select(Message.id, MessageVersion.id.label("version_id"), MessageVersion.display_text).outerjoin(
        MessageVersion, and_(MessageVersion.id == Message.current_version_id,
                             MessageVersion.message_id == Message.id),
    ).where(Message.conversation_id == conversation_id, Message.deleted_at.is_(None),
            Message.is_deleted.is_(False)).order_by(Message.order_key, Message.id)
    token = hashlib.sha256(b"attachment-reference-repair-v2" + conversation_id.bytes)
    unresolved: set[uuid.UUID] = set()
    ambiguous: set[uuid.UUID] = set()
    scanned = changed = pairs = 0
    with db.execute(rows.execution_options(yield_per=_BATCH)) as messages:
        for row in messages:
            if row.version_id is None:
                raise AttachmentReferenceRepairError("Invalid current version. Check message ownership before repair.")
            scanned += 1
            mapping = {}
            for source in sorted(attachment_markdown_ids(row.display_text) - local_ids, key=str):
                candidates = provenance.get(source, ())
                if len(candidates) > 1:
                    ambiguous.add(source)
                elif not candidates or candidates[0] is None:
                    unresolved.add(source)
                else:
                    target, asset_id, digest = candidates[0]
                    mapping[source] = target
                    token.update(b"R" + source.bytes + target.bytes + asset_id.bytes + digest.encode("ascii"))
            if mapping:
                # replace_current can retain the version ID while editing the body.
                token.update(b"M" + row.id.bytes + row.version_id.bytes
                             + hashlib.sha256(row.display_text.encode("utf-8")).digest())
                changed += 1
                pairs += len(mapping)
                if changes is not None:
                    changes[row.id] = (row.version_id, mapping)
    for issue, ids in ((b"U", unresolved), (b"A", ambiguous)):
        for identity in sorted(ids):
            token.update(issue + identity.bytes)
    return AttachmentReferenceRepairPlan(
        conversation_id=conversation_id, confirmation_token=token.hexdigest(), scanned_message_count=scanned,
        repairable_message_count=changed, repairable_reference_count=pairs,
        unresolved_reference_ids=tuple(sorted(unresolved)), ambiguous_reference_ids=tuple(sorted(ambiguous)),
    )


def _lock_repair_inputs(db, conversation_id):
    conversation = db.get(Conversation, conversation_id, with_for_update=True, populate_existing=True)
    if conversation is None or conversation.deleted_at is not None:
        raise AttachmentReferenceRepairError("Conversation not found.")
    attachments = (Attachment.conversation_id == conversation_id, Attachment.deleted_at.is_(None))
    sources = select(Attachment.asset_object_id).where(*attachments, Attachment.source_attachment_id.is_not(None))
    # Drain each ordered lock cursor without holding every ORM instance. The
    # transaction retains the locks through revalidation and publication.
    for statement in (
        select(Message.id).where(Message.conversation_id == conversation_id, Message.deleted_at.is_(None),
                                 Message.is_deleted.is_(False))
        .order_by(Message.id).with_for_update(),
        select(Attachment.id).where(*attachments).order_by(Attachment.id).with_for_update(),
        select(AssetObject.id).where(AssetObject.id.in_(sources)).order_by(AssetObject.id).with_for_update(read=True),
    ):
        for _ in db.execute(statement.execution_options(yield_per=_BATCH)):
            pass


def apply_unique_attachment_reference_repair(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    confirmation_token: str,
) -> int:
    _lock_repair_inputs(db, conversation_id)
    changes = {}
    plan = _plan(db, conversation_id, changes=changes)
    if confirmation_token != plan.confirmation_token:
        raise AttachmentReferenceRepairError("Repair confirmation token is stale or invalid.")
    if plan.unresolved_reference_ids or plan.ambiguous_reference_ids:
        raise AttachmentReferenceRepairError("Repair is not uniquely resolvable; no changes were applied.")
    if not plan.applicable:
        return 0

    ids = list(changes)
    for start in range(0, len(ids), _BATCH):
        page = ids[start:start + _BATCH]
        rows = db.execute(select(Message, MessageVersion).join(MessageVersion, and_(
            MessageVersion.id == Message.current_version_id, MessageVersion.message_id == Message.id,
        )).where(Message.conversation_id == conversation_id, Message.deleted_at.is_(None),
                 Message.is_deleted.is_(False), Message.id.in_(page))
            .order_by(Message.order_key, Message.id).execution_options(populate_existing=True)).all()
        if len(rows) != len(page):
            raise AttachmentReferenceRepairError("Repair confirmation token is stale or invalid.")
        for message, current in rows:
            expected, mapping = changes[message.id]
            if current.id != expected:
                raise AttachmentReferenceRepairError("Repair confirmation token is stale or invalid.")
            mapped_text = rewrite_attachment_markdown(current.display_text, mapping)
            blocks = build_basic_render_blocks(mapped_text)
            plain_text = "\n\n".join(block.plain_text or "" for block in blocks).strip()
            create_system_message_version(
                db, message=message, text=mapped_text, plain_text=plain_text,
                edit_type="attachment_reference_repair",
                edit_reason="repair uniquely mapped merged attachment references",
            )
    refresh_conversation_stats(db, conversation_id, bump_revision=False)
    scope = select(Message.id).where(Message.conversation_id == conversation_id, uuid_members(db, Message.id, ids))
    rebuild_search_and_toc_for_conversation(db, conversation_id, message_ids=scope)
    db.flush()
    return len(ids)
