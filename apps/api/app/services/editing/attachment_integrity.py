"""Read-only attachment reference integrity auditing.

The audit deliberately returns identities and issue codes only.  It never
rewrites message content or guesses an attachment from filenames/order.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import groupby
from operator import attrgetter
import uuid

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models.attachment import Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.services.editing.attachment_reference_rewriter import (
    attachment_block_ids, attachment_markdown_ids, markdown_reference_context,
)


@dataclass(frozen=True)
class AttachmentIntegrityIssue:
    code: str
    conversation_id: uuid.UUID
    message_id: uuid.UUID | None = None
    message_version_id: uuid.UUID | None = None
    attachment_id: uuid.UUID | None = None
    occurrence_id: uuid.UUID | None = None
    block_index: int | None = None


def audit_conversation_attachment_integrity(
    db: Session,
    conversation_id: uuid.UUID,
) -> list[AttachmentIntegrityIssue]:
    """Materialize only the issues for callers that require a list."""
    return list(iter_conversation_attachment_issues(db, conversation_id))


_BATCH = 128


def iter_conversation_attachment_issues(
    db: Session, conversation_id: uuid.UUID,
) -> Iterator[AttachmentIntegrityIssue]:
    """Read current and historical versions in order, including deep histories."""
    revision = select(Conversation.offline_revision).where(Conversation.id == conversation_id)
    initial = db.scalar(revision)
    if initial is None:
        return
    scope = (Message.conversation_id == conversation_id, Message.is_deleted.is_(False), Message.deleted_at.is_(None))
    order = (Message.order_key, Message.id, MessageVersion.version_number)
    # Never fetch or print a version belonging to another message, even when
    # that version's UUID has been written into this message's current pointer.
    broken = select(Message.id).outerjoin(MessageVersion, and_(
        MessageVersion.id == Message.current_version_id, MessageVersion.message_id == Message.id,
    )).where(*scope, MessageVersion.id.is_(None)).order_by(
        Message.order_key, Message.id,
    )
    with db.execute(broken.execution_options(yield_per=_BATCH)) as invalid:
        for mid in invalid.scalars():
            yield AttachmentIntegrityIssue("INVALID_CURRENT_VERSION", conversation_id, mid)

    # Keep only the local UUIDs, never the object metadata, paths or bodies.
    attachment_ids = set(db.scalars(select(Attachment.id).where(
        Attachment.conversation_id == conversation_id, Attachment.deleted_at.is_(None),
    ).execution_options(yield_per=_BATCH)))
    versions = select(
        MessageVersion.id, MessageVersion.message_id, MessageVersion.display_text,
        MessageVersion.blocks, Message.current_version_id,
    ).join(Message, Message.id == MessageVersion.message_id).where(*scope).order_by(*order)
    blocks = select(
        RenderBlock.message_version_id, RenderBlock.block_index, RenderBlock.block_type,
        RenderBlock.data, RenderBlock.plain_text, RenderBlock.sanitized_html,
    ).join(MessageVersion, MessageVersion.id == RenderBlock.message_version_id).join(
        Message, Message.id == MessageVersion.message_id,
    ).where(*scope).order_by(*order, RenderBlock.block_index)
    links = select(
        MessageVersionAttachment.id, MessageVersionAttachment.message_version_id,
        MessageVersionAttachment.attachment_id, MessageVersionAttachment.block_index,
    ).join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id).join(
        Message, Message.id == MessageVersion.message_id,
    ).where(*scope).order_by(*order, MessageVersionAttachment.display_order, MessageVersionAttachment.id)

    # Three cursors share the same unique version order. A single join would
    # repeat the body for every block × occurrence; IN pages add two queries
    # per page even for a history with no references.
    changed = "Conversation changed during the attachment audit. Run it again."
    with (
        db.execute(versions.execution_options(yield_per=_BATCH)) as rows,
        db.execute(blocks.execution_options(yield_per=_BATCH)) as block_rows,
        db.execute(links.execution_options(yield_per=_BATCH)) as link_rows,
    ):
        by_version = attrgetter("message_version_id")
        block_groups = groupby(block_rows, by_version)
        link_groups = groupby(link_rows, by_version)
        block_group, link_group = next(block_groups, None), next(link_groups, None)
        for version in rows:
            version_blocks = version_links = ()
            if block_group and block_group[0] == version.id:
                version_blocks = list(block_group[1])
                block_group = next(block_groups, None)
            if link_group and link_group[0] == version.id:
                version_links = list(link_group[1])
                link_group = next(link_groups, None)
            yield from _version_issues(conversation_id, version, attachment_ids, version_blocks, version_links)
        if block_group or link_group:
            raise RuntimeError(changed)
    if db.scalar(revision) != initial:
        raise RuntimeError(changed)


def _version_issues(conversation_id, version, conversation_attachments, version_blocks, version_links):
    block_ids = set()
    context = markdown_reference_context(version.display_text, blocks=version.blocks or [
        {"block_index": block.block_index, "block_type": block.block_type,
         "data": block.data, "plain_text": block.plain_text}
        for block in version_blocks
    ])
    for block in version_blocks:
        block_ids.update(attachment_block_ids({
            "block_index": block.block_index,
            "block_type": block.block_type, "data": block.data,
            "plain_text": block.plain_text, "sanitized_html": block.sanitized_html,
        }, context))
    text_ids = attachment_markdown_ids(version.display_text)
    all_text_ids = text_ids | block_ids
    linked_ids = {link.attachment_id for link in version_links}
    for attachment_id in sorted(all_text_ids - conversation_attachments, key=str):
        yield AttachmentIntegrityIssue(
            "TEXT_REFERENCE_WITHOUT_ATTACHMENT",
            conversation_id,
            version.message_id,
            version.id,
            attachment_id=attachment_id,
        )
    if version.current_version_id == version.id:
        for attachment_id in sorted(all_text_ids - linked_ids, key=str):
            yield AttachmentIntegrityIssue(
                "ATTACHMENT_WITHOUT_CURRENT_OCCURRENCE",
                conversation_id,
                version.message_id,
                version.id,
                attachment_id=attachment_id,
            )
    block_indexes = {block.block_index for block in version_blocks}
    for link in version_links:
        if link.block_index is not None and link.block_index not in block_indexes:
            yield AttachmentIntegrityIssue(
                "OCCURRENCE_WITHOUT_BLOCK",
                conversation_id,
                version.message_id,
                version.id,
                attachment_id=link.attachment_id,
                occurrence_id=link.id,
                block_index=link.block_index,
            )
        if version.current_version_id != version.id:
            # Historical declarations remain valid history, but they
            # must not be used as live locator occurrences.
            yield AttachmentIntegrityIssue(
                "OCCURRENCE_ON_STALE_VERSION",
                conversation_id,
                version.message_id,
                version.id,
                attachment_id=link.attachment_id,
                occurrence_id=link.id,
                block_index=link.block_index,
            )
