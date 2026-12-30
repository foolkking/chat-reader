"""Message-level canonical writes; the caller owns the atomic outer transaction."""
import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from sqlalchemy import case, func, insert, select

from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.models.source_message_ref import SourceMessageRef
from app.services.adaptive_import.bounded_io import checkpoint
from app.services.canonical.block_builder import iter_basic_render_blocks
from app.services.canonical.turns import TurnCounter
from app.services.database.bulk_insert import insert_rows
from app.services.import_pipeline.canonical_draft import (
    BLOCK_BUILDER_VERSION, MARKDOWN_PARSER_VERSION, NORMALIZER_VERSION, SEARCH_DOCUMENT_VERSION,
)


def conversation_hash(messages):
    """Equivalent to content_hash('\\n'.join(plain_text)), without that join."""
    digest = hashlib.sha256(f"{NORMALIZER_VERSION}\n\n".encode())
    started = False
    pending_newlines = 0
    first_message = True
    for message in messages:
        if not first_message:
            pending_newlines += 1
        first_message = False
        for index, line in enumerate(message.plain_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")):
            if index:
                pending_newlines += 1
            line = line.rstrip()
            if not started:
                line = line.lstrip()
            if not line:
                continue
            if started:
                while pending_newlines:
                    amount = min(pending_newlines, 65536)
                    digest.update(b"\n" * amount)
                    pending_newlines -= amount
            else:
                pending_newlines = 0
            digest.update(line.encode("utf-8"))
            started = True
        checkpoint()
    return digest.hexdigest()


@dataclass(slots=True)
class HashRow:
    role: str
    author_label: str | None
    turn_index: int | None
    current_version_id: uuid.UUID | None
    resolved_version_id: uuid.UUID | None
    plain_text: str | None


def ordered_hash_rows(db, conversation_id):
    """Stream the exact current versions in reader order, including missing pointers.

    One long answer must not turn a large conversation into one fetch per
    message. Keep the fast path and its length measurement in the same query.
    The caller serializes writes to the target conversation. Fetch wider
    versions by their original parent and ID in byte-bounded groups. Neither
    query loads display Markdown or block data.
    """
    budget = 512 * 1024
    postgres = db.get_bind().dialect.name == 'postgresql'
    page = 256 if postgres else 8
    body = MessageVersion.plain_text
    size = func.octet_length(body) if postgres else func.length(body)
    preview = case((size <= budget // page, body)) if postgres else body
    rows = db.execute(
        select(Message.role, Message.author_label, Message.turn_index, Message.current_version_id,
               MessageVersion.id, preview, Message.id, size).select_from(Message)
        .outerjoin(MessageVersion, (Message.current_version_id == MessageVersion.id)
                   & (Message.id == MessageVersion.message_id))
        .where(Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
        .order_by(Message.order_key).execution_options(yield_per=page)
    )

    def resolve(group):
        wide = {row.resolved_version_id: mid for mid, row in group
                if row.plain_text is None and row.resolved_version_id is not None}
        bodies = {}
        if wide:
            bodies = {(vid, mid): value for vid, mid, value in db.execute(
                select(MessageVersion.id, MessageVersion.message_id, body).where(MessageVersion.id.in_(wide)))}
        for mid, row in group:
            if row.plain_text is None:
                row.plain_text = bodies.get((row.resolved_version_id, mid))
                if row.plain_text is None:
                    row.resolved_version_id = None
            yield row

    try:
        for batch in rows.partitions(page):
            group, used = [], 0
            for *header, mid, length in batch:
                if group and used + (length or 0) > budget:
                    yield from resolve(group)
                    group, used = [], 0
                group.append((mid, HashRow(*header)))
                used += length or 0
            yield from resolve(group)
    finally:
        rows.close()


def refresh_appended_stats(db, conversation):
    """Count visible rows and turns in the existing ordered content-hash pass."""
    from app.services.canonical.persistence import CommitImportError

    rows = ordered_hash_rows(db, conversation.id)
    turns = TurnCounter()
    count = 0
    first_user = None

    def texts():
        nonlocal count, first_user
        for row in rows:
            if row.plain_text is None:
                raise CommitImportError("Appended conversation has a missing current version.")
            count += 1
            turns.add(row)
            if row.role == "user" and first_user is None:
                first_user = row.plain_text[:2000]
            yield row

    try:
        conversation.content_hash = conversation_hash(texts())
    finally:
        rows.close()
    conversation.message_count = count
    conversation.turn_count = turns.count
    return first_user


def _short_record_size(message, record):
    """Only combine small, independent records from verified v2 spools."""
    if (message.versions or record.get("annotations") or record.get("notebooks")
            or len(message.display_text) > 4096 or len(message.plain_text) > 4096
            or len(message.display_text.splitlines()) > 32):
        return None
    for key in ("source_refs", "attachments"):
        refs = record.get(key, ())
        if len(refs) > 16 or any(
            not message.source_message_id or not isinstance(ref, dict)
            or ref.get("message_id") != message.source_message_id for ref in refs
        ):
            return None
    # Metadata may be much larger than the text. Walk the decoded record
    # without serializing a second copy of an oversized value.
    size = 0
    stack = [record]
    while stack:
        value = stack.pop()
        size += 32
        if isinstance(value, str):
            size += len(value) * 4
        elif isinstance(value, (list, dict)):
            if len(value) > 128:
                return None
            if isinstance(value, dict):
                stack.extend(value.keys())
                stack.extend(value.values())
            else:
                stack.extend(value)
        if size > 32 * 1024:
            return None
    return size


def _messages_and_records(draft):
    """Apply the existing projections once to each verified spool record."""
    from app.services.import_pipeline.record_spool import MappedSequence, RecordSpool

    source = draft.messages
    projections = []
    while isinstance(source, MappedSequence):
        projections.append(source.transform)
        source = source.source
    if not projections or not isinstance(source, RecordSpool) or source is not draft.stream_records:
        yield from zip(draft.messages, draft.stream_records, strict=True)
        return
    projections.reverse()
    for record in source:
        message = record
        for transform in projections:
            message = transform(message)
        yield message, record


def _message_units(draft, rewrites):
    from app.services.canonical.persistence import _rewrite_persistable_attachment_ids
    from app.services.import_pipeline.record_spool import RecordSpool

    batchable = isinstance(draft.stream_records, RecordSpool) and not draft.context_restore
    batch, identities, size = [], set(), 0
    for message, record in _messages_and_records(draft):
        checkpoint()
        if rewrites:
            message = _rewrite_persistable_attachment_ids([message], rewrites)[0]
        cost = _short_record_size(message, record) if batchable else None
        if batch and (cost is None or len(batch) >= 25 or size + cost > 256 * 1024
                      or message.source_message_id in identities):
            yield batch
            batch, identities, size = [], set(), 0
        if cost is None:
            yield [(message, record)]
            continue
        batch.append((message, record))
        if message.source_message_id:
            identities.add(message.source_message_id)
        size += cost
    if batch:
        yield batch


def persist_stream_messages(db, conversation, draft, attachment_map, report, processed_before, total):
    from app.services.adaptive_import.memory_budget import record_stream_write
    from app.services.canonical.persistence import (
        AttachmentRewrites, _default_source_ref, _persist_canjson_private_content, _persist_messages, _report,
    )
    rewrites = AttachmentRewrites(attachment_map) if attachment_map else None
    annotation_id_map = {}
    first_user_persisted = False
    completed = processed_before
    turns = TurnCounter()
    for batch in _message_units(draft, rewrites):
        checkpoint()
        for message, _ in batch:
            turns.add(message)
        unit = replace(draft, messages=[m for m, _ in batch],
                       source_refs=[ref for _, r in batch for ref in r.get("source_refs", ())],
                       attachments=[ref for _, r in batch for ref in r.get("attachments", ())],
                       annotations=[ref for _, r in batch for ref in r.get("annotations", ())],
                       notebooks=[], stream_records=None)
        preserved = {str(ref["message_id"]) for ref in unit.source_refs
                     if isinstance(ref, dict) and ref.get("message_id")}
        if len(batch) == 1:
            message = unit.messages[0]
            identity = _persist_one(db, conversation, message)
            if not message.source_message_id or message.source_message_id not in preserved:
                message_id = identity[message.source_message_id][0]
                db.execute(insert(SourceMessageRef), [_default_source_ref(conversation, message, message_id)])
        else:
            identity = _persist_messages(conversation, unit.messages, db, preserved_source_message_ids=preserved)
        _persist_canjson_private_content(
            db, conversation, unit, identity, attachment_map, annotation_id_map=annotation_id_map,
        )
        if (draft.context_restore and unit.messages[0].role == "user" and not first_user_persisted
                and conversation.first_user_message is not None):
            # This field is a searchable summary, not the canonical message body.
            # Keep it bounded; the complete text is already stored in MessageVersion.
            conversation.first_user_message = unit.messages[0].plain_text[:2000]
            first_user_persisted = True
        db.flush()
        record_stream_write()
        completed += len(batch)
        _report(report, "persisting", min(75, 10 + round(65 * completed / max(total, 1))), completed, total)
        checkpoint()
    conversation.turn_count = turns.count
    if draft.context_restore or draft.annotations or draft.notebooks:
        private_content = replace(
            draft, messages=[], source_refs=[], attachments=[], stream_records=None,
        )
        _persist_canjson_private_content(
            db, conversation, private_content, {}, attachment_map, annotation_id_map=annotation_id_map,
        )
        db.flush()


def _persist_one(db, conversation, message, *, batch=None):
    from app.services.canonical.persistence import PersistableVersion
    message_id = uuid.uuid4()
    versions = message.versions or [PersistableVersion(
        source_id=message.source_current_version_id, version_number=1,
        plain_text=message.plain_text, display_text=message.display_text,
        content_hash=message.content_hash, edit_type=message.edit_type, edit_reason=None,
        created_at=None, based_on_source_version_id=None)]
    version_ids = {item.source_id or f"version-{index}": uuid.uuid4() for index, item in enumerate(versions)}
    if batch is not None:
        # The next selected answer needs its question's identity before the
        # bounded INSERT. The bulk writer must use these same identities.
        batch.stage(message, message_id, version_ids)
        return {message.source_message_id: (message_id, version_ids)}
    current_index = next((index for index, item in enumerate(versions)
                          if message.source_current_version_id and item.source_id == message.source_current_version_id), len(versions) - 1)
    current = versions[current_index]
    current_id = version_ids[current.source_id or f"version-{current_index}"]
    # Match the existing bulk writer: current_version_id is a logical pointer,
    # and the version's message FK is satisfied by inserting Message first.
    db.execute(insert(Message), [{
        "id": message_id, "conversation_id": conversation.id, "role": message.role,
        "author_label": message.author_label,
        "order_key": message.order_key, "turn_index": message.turn_index, "created_at": message.created_at,
        "current_version_id": current_id, "created_by": "import", "source_type": "import",
        "content_hash": current.content_hash, "block_count": 0, "char_count": len(current.display_text),
        "is_heavy": len(current.display_text) > 12000,
    }])
    current_blocks = 0
    for version_index, version in enumerate(versions):
        version_id = version_ids[version.source_id or f"version-{version_index}"]
        db.execute(insert(MessageVersion), [{
            "id": version_id, "message_id": message_id, "version_number": version.version_number,
            "plain_text": version.plain_text, "display_text": version.display_text, "blocks": [],
            "edit_type": version.edit_type, "edit_reason": version.edit_reason,
            "created_at": version.created_at or datetime.now(timezone.utc), "created_by": "import",
            "based_on_version_id": version_ids.get(version.based_on_source_version_id or ""),
            "content_hash": version.content_hash, "normalizer_version": NORMALIZER_VERSION,
            "markdown_parser_version": MARKDOWN_PARSER_VERSION, "block_builder_version": BLOCK_BUILDER_VERSION,
            "search_document_version": SEARCH_DOCUMENT_VERSION,
        }])
        rows, size = [], 0
        for block_index, block in enumerate(iter_basic_render_blocks(version.display_text)):
            row = {"id": uuid.uuid4(), "message_version_id": version_id, "block_index": block_index,
                   "block_type": block.block_type, "plain_text": block.plain_text, "data": block.data,
                   "char_count": block.char_count, "collapsed_by_default": block.collapsed_by_default,
                   "render_priority": block.render_priority}
            row_size = len(json.dumps(row, ensure_ascii=False, default=str).encode("utf-8"))
            if rows and (len(rows) >= 500 or size + row_size > 256 * 1024):
                insert_rows(db, RenderBlock, rows)
                rows, size = [], 0
                checkpoint()
            rows.append(row)
            size += row_size
            if version_index == current_index:
                current_blocks += 1
        if rows:
            insert_rows(db, RenderBlock, rows)
    db.query(Message).filter(Message.id == message_id).update(
        {"block_count": current_blocks, "is_heavy": len(current.display_text) > 12000 or current_blocks > 80},
        synchronize_session=False)
    return {message.source_message_id: (message_id, version_ids)}
