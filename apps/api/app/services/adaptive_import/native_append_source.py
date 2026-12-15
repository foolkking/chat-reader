"""Read an owned conversation as a paged append source without exporting it."""
from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.services.adaptive_import import append_choices as choices
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.reader_preview import dialogue_preview


def revision_for(conversation: Conversation) -> str:
    updated_at = conversation.updated_at.isoformat() if conversation.updated_at else None
    return choices.digest([
        "native-append-source-v1",
        str(conversation.id),
        str(conversation.owner_user_id),
        conversation.offline_revision,
        updated_at,
        conversation.content_hash,
        conversation.message_count,
        conversation.turn_count,
    ])


def create_book(db, conversation: Conversation, ordinal: int = 0) -> dict:
    count = db.scalar(
        select(func.count()).select_from(Message).where(
            Message.conversation_id == conversation.id,
            Message.is_deleted.is_(False),
        )
    )
    revision = revision_for(conversation)
    return {
        "generation": choices.digest(["native-append", str(conversation.id), revision]),
        "ordinal": ordinal,
        "title": conversation.display_title or conversation.title,
        "count": int(count or 0),
        "source": choices.digest(["native-conversation", str(conversation.owner_user_id), str(conversation.id)]),
        "chat": None,
        "source_partial": False,
        "native_conversation": str(conversation.id),
        "native_revision": revision,
        "pages": [],
    }


def verify_book(db, owner_id, book: dict, *, lock: bool = False) -> Conversation:
    try:
        source_id = uuid.UUID(str(book["native_conversation"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise AdaptiveImportError("APPEND_SOURCE_CHANGED", "Review the source conversation again.", layer="validation") from exc
    query = select(Conversation).where(
        Conversation.id == source_id,
        Conversation.owner_user_id == owner_id,
        Conversation.status == "active",
        Conversation.deleted_at.is_(None),
    )
    conversation = db.scalar((query.with_for_update() if lock else query).execution_options(populate_existing=True))
    if conversation is None or revision_for(conversation) != book.get("native_revision"):
        raise AdaptiveImportError("APPEND_SOURCE_CHANGED", "The source conversation changed. Review it again.", layer="validation")
    return conversation


def attachment_descriptor(link, attachment: Attachment, asset: AssetObject | None) -> list:
    return [
        str(attachment.id),
        link.occurrence_key,
        link.placement,
        link.relation_type,
        link.display_order,
        link.block_index,
        link.display_mode,
        link.alt_text,
        link.caption,
        attachment.status,
        attachment.scan_status,
        attachment.resolution_status,
        attachment.deleted_at.isoformat() if attachment.deleted_at else None,
        str(attachment.asset_object_id) if attachment.asset_object_id else None,
        asset.sha256 if asset else None,
        asset.byte_size if asset else None,
        asset.status if asset else None,
        asset.scan_status if asset else None,
        asset.deleted_at.isoformat() if asset and asset.deleted_at else None,
        asset.storage_deleted_at.isoformat() if asset and asset.storage_deleted_at else None,
        attachment.original_filename,
        attachment.display_name,
        attachment.declared_mime_type,
        attachment.detected_mime_type,
        attachment.metadata_ or {},
    ]


def message_signature(message_id, current_version_id, content_hash, descriptors) -> str:
    return choices.digest([
        str(message_id),
        str(current_version_id),
        content_hash,
        sorted(descriptors),
    ])


def attachment_usable(attachment: Attachment, asset: AssetObject | None) -> bool:
    if (
        attachment.status != "available"
        or attachment.resolution_status != "resolved"
        or attachment.deleted_at is not None
        or attachment.asset_object_id is None
        or asset is None
        or asset.status != "available"
        or asset.deleted_at is not None
        or asset.storage_deleted_at is not None
    ):
        return False
    from app.services.assets.scanner import scan_status_allows_use
    return scan_status_allows_use(attachment.scan_status) and scan_status_allows_use(asset.scan_status)


def read_page(db, owner_id, book: dict, page: int) -> list[dict]:
    verify_book(db, owner_id, book)
    if page < 0:
        return []
    source_id = uuid.UUID(book["native_conversation"])
    messages = db.execute(
        select(
            Message.id,
            Message.role,
            Message.order_key,
            Message.turn_index,
            Message.current_version_id,
            Message.content_hash,
            func.substr(MessageVersion.plain_text, 1, 1024).label("plain_preview"),
        )
        .join(MessageVersion, MessageVersion.id == Message.current_version_id)
        .where(
            Message.conversation_id == source_id,
            Message.is_deleted.is_(False),
        )
        .order_by(Message.order_key, Message.id)
        .offset(page * choices.PAGE)
        .limit(choices.PAGE)
    ).all()
    if not messages:
        return []

    version_ids = [row.current_version_id for row in messages]
    attachment_rows = db.execute(
        select(MessageVersionAttachment, Attachment, AssetObject)
        .join(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
        .outerjoin(AssetObject, AssetObject.id == Attachment.asset_object_id)
        .where(MessageVersionAttachment.message_version_id.in_(version_ids))
        .order_by(
            MessageVersionAttachment.message_version_id,
            MessageVersionAttachment.display_order,
            MessageVersionAttachment.occurrence_key,
        )
    ).all()
    by_version: dict[uuid.UUID, list[dict]] = {}
    for link, attachment, asset in attachment_rows:
        descriptor = attachment_descriptor(link, attachment, asset)
        by_version.setdefault(link.message_version_id, []).append({
            "descriptor": descriptor,
            "attachment_id": str(attachment.id),
            "missing": not attachment_usable(attachment, asset),
        })

    prior_question = None
    first_order = messages[0].order_key
    prior_id = db.scalar(
        select(Message.id)
        .where(
            Message.conversation_id == source_id,
            Message.is_deleted.is_(False),
            Message.role == "user",
            Message.order_key < first_order,
        )
        .order_by(Message.order_key.desc(), Message.id.desc())
        .limit(1)
    )
    if prior_id is not None:
        prior_question = choices.digest(["id", str(prior_id)])

    rows: list[dict] = []
    for index, message in enumerate(messages, start=page * choices.PAGE):
        links = by_version.get(message.current_version_id, [])
        linked = {item["attachment_id"]: item for item in links}
        item = choices.digest(["id", str(message.id)])
        if message.role == "user":
            prior_question = item
        signature = message_signature(
            message.id,
            message.current_version_id,
            message.content_hash,
            [item["descriptor"] for item in links],
        )
        rows.append({
            "index": index,
            "role": message.role,
            "text": dialogue_preview(message.plain_preview or "", message.role, empty=""),
            "assets": len(linked),
            "turn": message.turn_index,
            "missing": sum(item["missing"] for item in linked.values()),
            "item": item,
            "question": prior_question,
            "signature": signature,
            "native": str(message.id),
            "fingerprint": signature,
        })
    verify_book(db, owner_id, book)
    return rows
