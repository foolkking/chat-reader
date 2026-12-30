"""Read an owned conversation as a paged append source without exporting it."""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from itertools import islice
from struct import Struct
from tempfile import SpooledTemporaryFile

from sqlalchemy import func, select

from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.services.adaptive_import import append_choices as choices
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.reader_preview import dialogue_preview


class ReviewedSelection:
    """A single transaction's ordered fresh items. No bodies, previews or files."""

    _row = Struct("!16s32s?32s")

    def __init__(self):
        self.file = SpooledTemporaryFile(max_size=64 * 1024)
        self._digest = hashlib.sha256()

    def close(self):
        self.file.close()

    def add(self, item):
        question = item["question"]
        data = self._row.pack(
            uuid.UUID(item["native"]).bytes, bytes.fromhex(item["signature"]),
            question is not None, bytes.fromhex(question) if question is not None else b"",
        )
        self._digest.update(data)
        self.file.write(data)

    def __iter__(self):
        # Verify on consumption, before the enclosing transaction can commit.
        # The writer independently rechecks live versions and attachment rows.
        self.file.seek(0)
        digest = hashlib.sha256()
        while data := self.file.read(self._row.size):
            if len(data) != self._row.size:
                choices.invalid()
            digest.update(data)
            mid, signature, has_question, question = self._row.unpack(data)
            native = str(uuid.UUID(bytes=mid))
            yield dict(native=native, signature=signature.hex(), item=choices.digest(["id", native]),
                       question=question.hex() if has_question else None)
        if digest.digest() != self._digest.digest():
            choices.invalid()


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


def occurrence_summaries(db, source_id, messages, *, bind=None):
    """Hash the historical sorted JSON contract without collecting a message's files.

    UUID and unique occurrence key are the first two descriptor fields. Binary
    collation makes their SQL order match Python even for mixed-case/CJK keys.
    A reader only needs the digest and two counts per message. A writer can
    stage the same occurrences while the parent rows are locked.
    """
    from app.services.adaptive_import.bounded_io import checkpoint

    def encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()

    states = {}
    for message in messages:
        vid = message.current_version_id
        header = encode([str(message.id), str(vid), message.content_hash])
        states[vid] = [hashlib.sha256(header[:-1] + b",["), 0, 0]
    link = MessageVersionAttachment
    collation = "C" if db.get_bind().dialect.name == "postgresql" else "BINARY"
    query = (select(link, Attachment, AssetObject)
             .join(Attachment, Attachment.id == link.attachment_id)
             .outerjoin(AssetObject, AssetObject.id == Attachment.asset_object_id)
             .where(link.message_version_id.in_(states))
             .order_by(link.message_version_id, link.attachment_id, link.occurrence_key.collate(collation))
             .execution_options(yield_per=64, populate_existing=True))
    previous = None
    with db.execute(query) as rows:
        for index, (occurrence, attachment, asset) in enumerate(rows):
            if index % 64 == 0:
                checkpoint()
            if attachment.conversation_id != source_id:
                choices.invalid()
            vid = occurrence.message_version_id
            key = vid, attachment.id
            state = states[vid]
            if state[1]:
                state[0].update(b",")
            if key != previous:
                state[1] += 1
                state[2] += int(not attachment_usable(attachment, asset))
                previous = key
            descriptor = encode(attachment_descriptor(occurrence, attachment, asset))
            state[0].update(descriptor)
            if bind:
                bind(occurrence, attachment, asset, len(descriptor))
    result = {}
    for vid, (digest, count, missing) in states.items():
        digest.update(b"]]")
        result[vid] = digest.hexdigest(), count, missing
    return result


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


def link_targets(db, target_id, source_id, attachments, assets):
    """Reuse or create each binding once. Both conversations are already locked."""
    from app.services.adaptive_import.bounded_io import checkpoint
    from app.services.database.bulk_insert import insert_rows
    from app.models.import_record import utc_now

    source_type = "native_conversation_append"
    targets = {}
    pending = iter(attachments)
    while batch := list(islice(pending, 200)):
        checkpoint()
        plans = {}
        for item in batch:
            if item.conversation_id != source_id:
                raise AdaptiveImportError("APPEND_SOURCE_CHANGED", "Review the source again.", layer="commit")
            asset = assets.get(item.asset_object_id)
            obj = asset.id if attachment_usable(item, asset) else None
            metadata = {k: v for k, v in (item.metadata_ or {}).items()
                        if k not in ("archive_artifact_id", "archive_member_id", "archive_path")}
            # Keep the digest used by already committed excerpts.
            key = choices.digest([
                str(item.id), str(obj) if obj else None, item.status, item.scan_status,
                item.resolution_status, item.original_filename, item.display_name,
                item.declared_mime_type, item.detected_mime_type, metadata,
            ])
            plans[key] = item, obj, metadata
        existing = db.execute(select(
            Attachment.source_attachment_id, Attachment.id, Attachment.asset_object_id,
        ).where(
            Attachment.conversation_id == target_id, Attachment.source_type == source_type,
            Attachment.source_attachment_id.in_(list(plans)), Attachment.import_id.is_(None),
            Attachment.deleted_at.is_(None),
        ).order_by(Attachment.id).with_for_update(of=Attachment))
        for key, identity, asset_id in existing:
            plan = plans[key]
            if plan[1] is None and asset_id is not None:
                # A user repaired an earlier placeholder. Neither repurpose
                # that binding nor disclose it as part of this missing file.
                continue
            if asset_id != plan[1] or plan[0].id in targets:
                raise AdaptiveImportError(
                    "APPEND_SOURCE_CHANGED", "A reused attachment changed. Review it again.", layer="commit",
                )
            targets[plan[0].id] = identity
        rows = []
        for key, (item, obj, metadata) in plans.items():
            if item.id in targets:
                continue
            targets[item.id] = uuid.uuid4()
            rows.append(dict(
                id=targets[item.id], conversation_id=target_id, asset_object_id=obj, import_id=None,
                original_filename=item.original_filename or "attachment.bin", display_name=item.display_name or "Attachment",
                declared_mime_type=item.declared_mime_type, detected_mime_type=item.detected_mime_type,
                status="available" if obj else "missing", scan_status=item.scan_status if obj else "not_available",
                source_type=source_type, source_attachment_id=key, metadata_=metadata,
                resolution_status="resolved" if obj else "missing", created_at=utc_now(), deleted_at=None,
            ))
        insert_rows(db, Attachment, rows)
    return targets


@dataclass
class SelectionCursor:
    """Private to one traversal of a verified book, never sent by the client."""
    next_page: int = 0
    after: str | None = None
    question: str | None = None


def read_page(db, owner_id, book: dict, page: int, *, cursor: SelectionCursor | None = None, span=1) -> list[dict]:
    verify_book(db, owner_id, book)
    if page < 0 or page * choices.PAGE >= book["count"]:
        return []
    source_id = uuid.UUID(book["native_conversation"])
    # (conversation_id, order_key) is unique. Seek past already-read rows
    # and skip only the gap, before joining versions or decoding previews.
    window = select(
        Message.id, Message.role, Message.order_key, Message.turn_index,
        Message.current_version_id, Message.content_hash,
    ).where(Message.conversation_id == source_id, Message.is_deleted.is_(False))
    if cursor is None or page < cursor.next_page:
        cursor = SelectionCursor()
    if cursor.after is not None:
        window = window.where(Message.order_key > cursor.after)
    gap = page - cursor.next_page
    if gap:
        window = window.offset(gap * choices.PAGE)
    batch = window.order_by(Message.order_key).limit(span * choices.PAGE).subquery()
    messages = db.execute(
        select(batch, func.substr(MessageVersion.plain_text, 1, 1024).label("plain_preview"))
        .join(MessageVersion, (MessageVersion.id == batch.c.current_version_id)
              & (MessageVersion.message_id == batch.c.id))
        .order_by(batch.c.order_key)
    ).all()
    if len(messages) != min(span * choices.PAGE, book["count"] - page * choices.PAGE):
        raise AdaptiveImportError("APPEND_SOURCE_CHANGED", "Review the source conversation again.", layer="validation")

    by_version = occurrence_summaries(db, source_id, messages)

    prior_question = cursor.question
    if gap and messages[0].role != "user":
        prior_id = db.scalar(
            select(Message.id)
            .where(
                Message.conversation_id == source_id,
                Message.is_deleted.is_(False),
                Message.role == "user",
                Message.order_key < messages[0].order_key,
            )
            .order_by(Message.order_key.desc())
            .limit(1)
        )
        prior_question = choices.digest(["id", str(prior_id)]) if prior_id is not None else None

    rows: list[dict] = []
    for index, message in enumerate(messages, start=page * choices.PAGE):
        signature, count, missing = by_version[message.current_version_id]
        item = choices.digest(["id", str(message.id)])
        if message.role == "user":
            prior_question = item
        rows.append({
            "index": index,
            "role": message.role,
            "text": dialogue_preview(message.plain_preview or "", message.role, empty=""),
            "assets": count,
            "turn": message.turn_index,
            "missing": missing,
            "item": item,
            "question": prior_question,
            "signature": signature,
            "native": str(message.id),
            "fingerprint": signature,
        })
    verify_book(db, owner_id, book)
    cursor.next_page = page + span
    cursor.after = messages[-1].order_key
    cursor.question = prior_question
    return rows
