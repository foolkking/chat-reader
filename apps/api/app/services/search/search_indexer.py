import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import func, select, update, or_
from sqlalchemy.orm import Session, aliased

from app.models.conversation import Conversation
from app.models.heading import Heading
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.models.search_document import SearchDocument
from app.models.attachment import Attachment, AssetDerivative, AssetObject, MessageVersionAttachment
from app.services.database.bulk_insert import insert_rows
from app.services.execution_control import business_progress
from app.services.assets.asset_store import get_asset_store
from app.services.toc.toc_builder import _heading_text, appended_suffix, rebuild_headings_for_all, rebuild_headings_for_conversation
from app.services.search.annotation_indexer import sync_annotations_for_conversation
from app.services.search.personal_content_indexer import sync_personal_content
from app.services.adaptive_import.memory_budget import streaming_budget

_MAX_DOCUMENT_TEXT_CHARS = 256 * 1024
_MAX_DOCUMENT_ROWS = 48
_BODY_READ_BATCH_SIZE = 8


def _read_batch():
    return 1 if streaming_budget() else _BODY_READ_BATCH_SIZE


@dataclass(frozen=True)
class SearchIndexResult:
    conversation_count: int
    indexed_count: int
    heading_count: int = 0


def delete_search_documents_for_conversation(db: Session, conversation_id: uuid.UUID) -> None:
    db.query(SearchDocument).filter(SearchDocument.conversation_id == conversation_id).delete(synchronize_session=False)
    db.flush()


@dataclass(frozen=True)
class InitialIndexContent:
    conversation_id: uuid.UUID
    headings: bool
    code: bool
    attachments: bool
    annotations: bool
    notebook: bool


def initial_index_content(db: Session, conversation: Conversation) -> InitialIndexContent:
    """Check the just-written rows, including annotations embedded in a spool.

    Only usable before the first index of a private, newly inserted conversation.
    A preview or a filename cannot prove that there is no other content to index.
    """
    from app.models.annotation import ConversationAnnotation, ConversationNotebook

    if conversation.status != "importing":
        raise ValueError("Only a new import can initialize an index.")
    db.flush()
    cid = conversation.id
    blocks = db.query(Message.id).join(
        RenderBlock, RenderBlock.message_version_id == Message.current_version_id,
    ).filter(Message.conversation_id == cid)
    present = db.query(
        blocks.filter(RenderBlock.block_type == "heading").exists(),
        blocks.filter(RenderBlock.block_type == "code").exists(),
        db.query(Attachment.id).filter_by(conversation_id=cid).exists(),
        db.query(ConversationAnnotation.id).filter_by(conversation_id=cid).exists(),
        db.query(ConversationNotebook.id).filter_by(conversation_id=cid).exists(),
    ).one()
    return InitialIndexContent(cid, *present)


def rebuild_search_documents_for_conversation(
    db: Session, conversation_id: uuid.UUID, *, on_indexed: Callable[[int], None] | None = None,
    message_ids=None, initial: InitialIndexContent | None = None,
) -> SearchIndexResult:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None or conversation.deleted_at is not None:
        return SearchIndexResult(conversation_count=0, indexed_count=0, heading_count=0)

    if initial is not None:
        if conversation.status != "importing" or message_ids is not None or initial.conversation_id != conversation_id:
            raise ValueError("Index input does not match this new conversation.")
    elif message_ids is None:
        delete_search_documents_for_conversation(db, conversation_id)
    else:
        db.query(SearchDocument).filter(SearchDocument.conversation_id == conversation_id,
            or_(SearchDocument.document_type == "conversation",
                SearchDocument.message_id.in_(message_ids) & SearchDocument.document_type.in_(
                    ("message", "heading", "code", "attachment")))).delete(synchronize_session=False)
        db.flush()
    indexed_count = 0

    conversation_text = " ".join(
        part
        for part in [
            conversation.title,
            conversation.display_title,
            conversation.first_user_message,
            conversation.summary,
        ]
        if part
    )
    document_rows: list[dict] = []
    document_text_chars = 0
    written = 0

    def publish_batch(*, force=False):
        nonlocal written, document_text_chars
        if not document_rows or (not force and len(document_rows) < _MAX_DOCUMENT_ROWS
                                 and document_text_chars < _MAX_DOCUMENT_TEXT_CHARS):
            return
        insert_rows(db, SearchDocument, document_rows)
        written += len(document_rows)
        document_rows.clear()
        document_text_chars = 0
        if on_indexed is None:
            business_progress(("search_documents", conversation_id, written))
        else:
            on_indexed(written)

    if conversation_text.strip():
        document_rows.append(
            {
                "id": uuid.uuid4(),
                "conversation_id": conversation.id,
                "document_type": "conversation",
                "title": conversation.display_title,
                "plain_text": conversation_text,
                "search_text": conversation_text,
                "source_type": conversation.source_type,
                "source_profile": conversation.source_profile,
                "created_at": conversation.created_at or conversation.imported_at,
                "metadata_": {},
            }
        )
        document_text_chars += 2 * len(conversation_text)
        indexed_count += 1

    # An append holds the target lock and knows both ends of its new suffix.
    # Avoid joining messages back to itself before PostgreSQL has statistics
    # for the newly inserted rows. Tables without order keys still use IDs.
    suffix = appended_suffix(message_ids)
    message_filter = None
    if message_ids is not None:
        message_filter = suffix.whereclause if suffix is not None else Message.id.in_(message_ids)
    message_rows = _message_version_rows(db, conversation.id)
    if message_filter is not None:
        message_rows = message_rows.filter(message_filter)
    for row in message_rows:
        # Search snippets use the rendered plain-text representation. Keep
        # Markdown source as the canonical authority, but do not leak its
        # presentation syntax into the result UI.
        canonical_body = row.plain_text.strip() or row.display_text.strip()
        search_text = f"{row.role} {canonical_body}".strip()
        if not search_text:
            continue
        document_rows.append(
            {
                "id": uuid.uuid4(),
                "conversation_id": conversation.id,
                "message_id": row.message_id,
                "message_version_id": row.message_version_id,
                "document_type": "message",
                "role": row.role,
                "title": conversation.display_title,
                "plain_text": row.plain_text,
                "search_text": search_text,
                "source_type": conversation.source_type,
                "source_profile": conversation.source_profile,
                "order_key": row.order_key,
                "turn_index": row.turn_index,
                "created_at": row.created_at,
                "metadata_": {"char_count": row.char_count, "block_count": row.block_count},
            }
        )
        document_text_chars += len(row.plain_text) + len(search_text)
        indexed_count += 1
        publish_batch()

    heading_query = db.query(Heading).filter(Heading.conversation_id == conversation.id)
    if message_ids is not None:
        heading_query = heading_query.filter(Heading.message_id.in_(message_ids))
    headings = heading_query.yield_per(1 if streaming_budget() else 500)
    for heading in headings if initial is None or initial.headings else ():
        search_text = f"{heading.text} {conversation.display_title}".strip()
        document_rows.append(
            {
                "id": uuid.uuid4(),
                "conversation_id": conversation.id,
                "message_id": heading.message_id,
                "message_version_id": heading.message_version_id,
                "document_type": "heading",
                "title": conversation.display_title,
                "plain_text": heading.text,
                "search_text": search_text,
                "source_type": conversation.source_type,
                "source_profile": conversation.source_profile,
                "order_key": heading.order_key,
                "metadata_": {
                    "heading_index": heading.heading_index,
                    "block_index": heading.block_index,
                    "render_block_id": str(heading.render_block_id) if heading.render_block_id else None,
                    "slug": heading.slug,
                },
            }
        )
        document_text_chars += len(heading.text) + len(search_text)
        indexed_count += 1
        publish_batch()

    code_rows = (
        db.query(
            Message.id.label("message_id"),
            Message.role,
            Message.order_key,
            Message.turn_index,
            Message.created_at,
            MessageVersion.id.label("message_version_id"),
            RenderBlock.block_index,
            RenderBlock.id.label("render_block_id"),
            RenderBlock.plain_text,
            RenderBlock.data,
        )
        .join(MessageVersion, MessageVersion.id == Message.current_version_id)
        .join(RenderBlock, RenderBlock.message_version_id == MessageVersion.id)
        .filter(
            Message.conversation_id == conversation.id,
            Message.is_deleted.is_(False),
            RenderBlock.block_type == "code",
        )
        .order_by(Message.order_key.asc(), RenderBlock.block_index.asc())
        .yield_per(_read_batch())
    )
    if message_filter is not None:
        code_rows = code_rows.filter(message_filter)
    for row in code_rows if initial is None or initial.code else ():
        block_data = row.data if isinstance(row.data, dict) else {}
        code_text = _code_text(block_data, row.plain_text)
        if not code_text:
            continue
        language = str(block_data.get("language") or "text")
        document_rows.append(
            {
                "id": uuid.uuid4(),
                "conversation_id": conversation.id,
                "message_id": row.message_id,
                "message_version_id": row.message_version_id,
                "document_type": "code",
                "role": row.role,
                "title": conversation.display_title,
                "plain_text": code_text,
                "search_text": f"{language} {code_text}",
                "source_type": conversation.source_type,
                "source_profile": conversation.source_profile,
                "order_key": row.order_key,
                "turn_index": row.turn_index,
                "created_at": row.created_at,
                "metadata_": {"block_index": row.block_index, "render_block_id": str(row.render_block_id), "language": language},
            }
        )
        document_text_chars += len(code_text) * 2 + len(language) + 1
        indexed_count += 1
        publish_batch()

    attachment_rows = _attachment_rows(db, conversation.id) if initial is None or initial.attachments else ()
    if message_filter is not None:
        attachment_rows = attachment_rows.filter(message_filter)
    for row in attachment_rows:
        extracted = ""
        if row.extract_status == "available":
            try:
                with get_asset_store().resolve_key(row.extract_storage_key).open("rb") as source:
                    extracted = source.read(256 * 1024).decode("utf-8", errors="replace")
            except (OSError, ValueError):
                extracted = ""
        search_text = " ".join(
            value for value in [row.display_name, row.original_filename, extracted] if value
        ).strip()
        if not search_text:
            continue
        document_rows.append(
            {
                "id": uuid.uuid4(),
                "conversation_id": conversation.id,
                "message_id": row.message_id,
                "message_version_id": row.message_version_id,
                "document_type": "attachment",
                "role": row.role,
                "title": row.display_name,
                "plain_text": extracted or row.display_name,
                "search_text": search_text,
                "source_type": conversation.source_type,
                "source_profile": conversation.source_profile,
                "order_key": row.order_key,
                "turn_index": row.turn_index,
                "created_at": row.created_at,
                "metadata_": {
                    "attachment_id": str(row.attachment_id),
                    "mime_type": row.mime_type,
                    "derivative_type": "text_extract" if extracted else None,
                },
            }
        )
        document_text_chars += len(extracted or row.display_name) + len(search_text)
        indexed_count += 1
        publish_batch()

    publish_batch(force=True)

    db.flush()
    if initial is None or initial.annotations:
        sync_annotations_for_conversation(db, conversation.id, message_ids=message_ids)
    if message_ids is None:
        if initial is None or initial.notebook or conversation.description_markdown:
            sync_personal_content(db, conversation)
    elif suffix is None:
        _sync_navigation_metadata(db, conversation.id)
    return SearchIndexResult(conversation_count=1, indexed_count=indexed_count, heading_count=0)


def rebuild_search_documents_for_all(db: Session) -> SearchIndexResult:
    toc_result = rebuild_headings_for_all(db)
    conversation_ids = [
        row[0]
        for row in db.query(Conversation.id).filter(Conversation.deleted_at.is_(None)).all()
    ]
    total = 0
    for conversation_id in conversation_ids:
        total += rebuild_search_documents_for_conversation(db, conversation_id).indexed_count
    return SearchIndexResult(
        conversation_count=len(conversation_ids),
        indexed_count=total,
        heading_count=toc_result.heading_count,
    )


def _code_text(data, plain_text):
    return (plain_text or str(data.get("text") or "")).strip()


def _prefix_is_complete(db: Session, conversation_id: uuid.UUID, after: str) -> bool:
    """Check structural gaps without transferring old messages or object bytes."""
    if not after:
        return True
    prefix = (Message.conversation_id == conversation_id, Message.is_deleted.is_(False),
              Message.order_key <= after)
    headings, first, last = db.query(
        func.count(), func.min(Heading.heading_index), func.max(Heading.heading_index),
    ).filter(Heading.conversation_id == conversation_id).one()
    if headings and (first != 0 or last != headings - 1):
        return False
    documents = db.query(
        SearchDocument.document_type, func.count(), func.count(SearchDocument.search_tsv),
    ).filter(SearchDocument.conversation_id == conversation_id,
             SearchDocument.document_type.in_(("message", "heading", "code", "attachment"))
             ).group_by(SearchDocument.document_type)
    indexed = {}
    for kind, count, vectors in documents:
        if db.get_bind().dialect.name == "postgresql" and count != vectors:
            return False
        indexed[kind] = count
    if indexed.get("heading", 0) != headings:
        return False
    if indexed.get("message", 0) != db.query(Message.id).filter(*prefix).count():
        return False
    blocks = db.query(RenderBlock.block_type, func.count()).select_from(Message).join(
        RenderBlock, RenderBlock.message_version_id == Message.current_version_id,
    ).filter(*prefix, RenderBlock.block_type.in_(("heading", "code")))
    counts = dict(blocks.group_by(RenderBlock.block_type).all())
    for kind in ("heading", "code"):
        count = counts.get(kind, 0)
        if indexed.get(kind, 0) == count:
            continue
        if indexed.get(kind, 0) > count:
            return False
        # A blank heading or empty fenced block legitimately has no document.
        # Consult block text only for the affected kind, one row at a time.
        rows = blocks.with_entities(RenderBlock.data, RenderBlock.plain_text).filter(RenderBlock.block_type == kind)
        text = _heading_text if kind == "heading" else _code_text
        expected = sum(bool(text(data if isinstance(data, dict) else {}, plain))
                       for data, plain in rows.yield_per(1))
        if expected != indexed.get(kind, 0):
            return False
    links = (_attachment_sources(db.query(func.count()), conversation_id)
             .filter(Message.order_key <= after).scalar())
    return indexed.get("attachment", 0) == links


def rebuild_search_and_toc_for_conversation(db: Session, conversation_id: uuid.UUID, *, message_ids=None) -> SearchIndexResult:
    suffix = appended_suffix(message_ids)
    if suffix is not None and not _prefix_is_complete(
        db, conversation_id, suffix.get_execution_options()["reader_append_after"],
    ):
        # The append and repair share the destination lock and transaction.
        message_ids = None
    toc_result = rebuild_headings_for_conversation(db, conversation_id, message_ids=message_ids)
    search_result = rebuild_search_documents_for_conversation(db, conversation_id, message_ids=message_ids)
    return SearchIndexResult(
        conversation_count=search_result.conversation_count,
        indexed_count=search_result.indexed_count,
        heading_count=toc_result.heading_count,
    )


def _sync_navigation_metadata(db, conversation_id):
    """Repair only shifted navigation fields, without rereading/indexing bodies."""
    headings = {(h.message_id, h.block_index): h for h in db.query(
        Heading.message_id, Heading.block_index, Heading.heading_index, Heading.slug, Heading.render_block_id,
    ).filter_by(conversation_id=conversation_id)}
    rows = db.query(SearchDocument.id, SearchDocument.document_type, SearchDocument.message_id,
        SearchDocument.metadata_, SearchDocument.order_key, SearchDocument.turn_index,
        Message.order_key.label("current_order"), Message.turn_index.label("current_turn"),
    ).join(Message, Message.id == SearchDocument.message_id).filter(
        SearchDocument.conversation_id == conversation_id, Message.is_deleted.is_(False))
    patches = []
    for row in rows.yield_per(100):
        values = {"id": row.id}
        if row.order_key != row.current_order:
            values["order_key"] = row.current_order
        if row.document_type != "heading" and row.turn_index != row.current_turn:
            values["turn_index"] = row.current_turn
        if row.document_type == "heading":
            old = row.metadata_ or {}
            h = headings.get((row.message_id, old.get("block_index")))
            if h:
                updated = {**old, "heading_index": h.heading_index, "slug": h.slug,
                           "render_block_id": str(h.render_block_id) if h.render_block_id else None}
                if updated != old:
                    values["metadata_"] = updated
        if len(values) > 1:
            patches.append(values)
        if len(patches) >= 100:
            db.execute(update(SearchDocument), patches, execution_options={"synchronize_session": False})
            patches.clear()
    if patches:
        db.execute(update(SearchDocument), patches, execution_options={"synchronize_session": False})


def _message_version_rows(db: Session, conversation_id: uuid.UUID):
    return (
        db.query(
            Message.id.label("message_id"),
            Message.role,
            Message.order_key,
            Message.turn_index,
            Message.created_at,
            Message.char_count,
            Message.block_count,
            MessageVersion.id.label("message_version_id"),
            MessageVersion.plain_text,
            MessageVersion.display_text,
        )
        .join(MessageVersion, MessageVersion.id == Message.current_version_id)
        .filter(Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
        .order_by(Message.order_key.asc())
        .yield_per(_read_batch())
    )


def _attachment_sources(query, conversation_id):
    # A current-version pointer alone does not prove ownership. Both the
    # indexer and the append integrity probe must check these joins.
    return (query.select_from(MessageVersionAttachment)
            .join(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
            .join(AssetObject, AssetObject.id == Attachment.asset_object_id)
            .join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id)
            .join(Message, (Message.id == MessageVersion.message_id) & (Message.current_version_id == MessageVersion.id))
            .filter(Message.conversation_id == conversation_id, Message.is_deleted.is_(False),
                    Attachment.conversation_id == conversation_id, Attachment.deleted_at.is_(None)))


def _attachment_rows(db: Session, conversation_id: uuid.UUID):
    # Attachment metadata and occurrence captions can be as large as source
    # text. They are not indexed: project only required fields and do not hold
    # all occurrences/derivative histories in Python dictionaries.
    extract = aliased(AssetObject)
    latest_extract_id = (
        select(AssetDerivative.derivative_asset_object_id)
        .where(
            AssetDerivative.source_asset_object_id == AssetObject.id,
            AssetDerivative.derivative_type == "text_extract",
            AssetDerivative.status == "ready",
        )
        .order_by(AssetDerivative.created_at.desc(), AssetDerivative.id.desc())
        .limit(1)
        .correlate(AssetObject)
        .scalar_subquery()
    )
    return (
        _attachment_sources(db.query(
            Message.id.label("message_id"),
            Message.role,
            Message.order_key,
            Message.turn_index,
            Message.created_at,
            MessageVersionAttachment.message_version_id,
            Attachment.id.label("attachment_id"),
            Attachment.display_name,
            Attachment.original_filename,
            AssetObject.detected_mime_type.label("mime_type"),
            extract.storage_key.label("extract_storage_key"),
            extract.status.label("extract_status"),
        ), conversation_id)
        .outerjoin(extract, extract.id == latest_extract_id)
        .order_by(Message.order_key.asc(), MessageVersionAttachment.display_order.asc(),
            MessageVersionAttachment.id.asc())
        .yield_per(_read_batch())
    )
