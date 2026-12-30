import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import func, select, text, update, or_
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
from app.services.toc.toc_builder import appended_suffix, rebuild_headings_for_all, rebuild_headings_for_conversation
from app.services.search.annotation_indexer import sync_annotations_for_conversation
from app.services.search.personal_content_indexer import sync_personal_content
from app.services.adaptive_import.memory_budget import streaming_budget

_MAX_DOCUMENT_TEXT_CHARS = 256 * 1024
_MAX_DOCUMENT_ROWS = 48
_BODY_READ_BATCH_SIZE = 8


def _read_batch():
    return 1 if streaming_budget() else _BODY_READ_BATCH_SIZE


def _short_projection(query, names):
    """Only widen cursors over small, newly written data in the caller's transaction."""
    columns = [column["expr"] for column in query.column_descriptions if column["name"] in names]
    if len(columns) != len(names):
        return query
    wide = or_(*(func.octet_length(column) > 4096 // len(columns) for column in columns))
    if query.order_by(None).filter(wide).with_entities(Message.id).first() is not None:
        return query
    return query.yield_per(128)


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


def _heading_document(conversation, heading):
    search_text = f"{heading.text} {conversation.display_title}".strip()
    return {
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


def sync_heading_documents(db: Session, conversation: Conversation) -> None:
    """Manual TOC refresh must preserve unrelated message and attachment documents."""
    from app.services.search.projection_check import heading_search_changed
    if not heading_search_changed(db, conversation):
        return
    db.query(SearchDocument).filter_by(conversation_id=conversation.id, document_type="heading").delete(
        synchronize_session=False)
    batch, chars = [], 0
    for heading in db.query(Heading).filter_by(conversation_id=conversation.id).yield_per(_read_batch()):
        row = _heading_document(conversation, heading)
        batch.append(row)
        chars += len(row["plain_text"]) + len(row["search_text"])
        if len(batch) >= _MAX_DOCUMENT_ROWS or chars >= _MAX_DOCUMENT_TEXT_CHARS:
            insert_rows(db, SearchDocument, batch)
            batch, chars = [], 0
    if batch:
        insert_rows(db, SearchDocument, batch)
    db.flush()


def rebuild_search_documents_for_conversation(
    db: Session, conversation_id: uuid.UUID, *, on_indexed: Callable[[int], None] | None = None,
    message_ids=None, initial: InitialIndexContent | None = None, new_copy: bool = False,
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
    small_reads = (initial is None and (new_copy or suffix is not None) and conversation.message_count >= 128
                   and not streaming_budget() and db.get_bind().dialect.name == "postgresql")
    message_filter = None
    if message_ids is not None:
        message_filter = suffix.whereclause if suffix is not None else Message.id.in_(message_ids)
    message_rows = _message_version_rows(db, conversation.id)
    if message_filter is not None:
        message_rows = message_rows.filter(message_filter)
    if small_reads:
        message_rows = _short_projection(message_rows, {"role", "plain_text", "display_text"})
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
    if suffix is not None and "reader_append_through" in suffix.get_execution_options():
        # The TOC builder just wrote these headings with the source order key.
        # Before ANALYZE a semi-join can rescan the entire new suffix per row.
        # Prefix repair deliberately uses a different, unmarked selection.
        bounds = suffix.get_execution_options()
        heading_query = heading_query.filter(
            Heading.order_key > bounds["reader_append_after"],
            Heading.order_key <= bounds["reader_append_through"],
        )
    elif message_ids is not None:
        heading_query = heading_query.filter(Heading.message_id.in_(message_ids))
    headings = heading_query.yield_per(1 if streaming_budget() else 500)
    for heading in headings if initial is None or initial.headings else ():
        document = _heading_document(conversation, heading)
        document_rows.append(document)
        document_text_chars += len(heading.text) + len(document["search_text"])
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
        .join(MessageVersion, (MessageVersion.id == Message.current_version_id)
              & (MessageVersion.message_id == Message.id))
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
    if small_reads:
        attachment_rows = _short_projection(attachment_rows, {
            "role", "display_name", "original_filename", "mime_type", "extract_storage_key", "extract_status",
        })
    for row in attachment_rows:
        extracted = _attachment_excerpt(row)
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


def _attachment_excerpt(row, *, store=None):
    if row.extract_status == "available":
        try:
            with (store or get_asset_store()).resolve_key(row.extract_storage_key).open("rb") as source:
                return source.read(256 * 1024).decode("utf-8", errors="replace")
        except (OSError, ValueError):
            if store is not None:
                # A maintenance preview must not turn unreadable derivatives
                # into permission to discard existing searchable text.
                raise
            pass
    return ""


def rebuild_search_and_toc_for_conversation(db: Session, conversation_id: uuid.UUID, *, message_ids=None) -> SearchIndexResult:
    suffix = appended_suffix(message_ids)
    if suffix is not None and (after := suffix.get_execution_options()["reader_append_after"]):
        from app.services.search.projection_check import inspect_projection
        drift = inspect_projection(db, conversation_id, through=after, deep=False)
        if drift.invalid_source:
            raise ValueError("Cannot index a missing or foreign current version.")
        if drift.messages and not drift.whole:
            # An orphan projection cannot be addressed via a valid message
            # selection. Never follow a foreign reference to build its body.
            owned = db.query(Message.id).filter(Message.conversation_id == conversation_id,
                                                Message.id.in_(drift.messages)).count()
            drift.whole = owned != len(drift.messages)
        if drift.whole:
            message_ids = None
        elif drift.messages:
            # The caller still holds the destination lock. Include the damaged
            # prefix keys and suffix in one write, preserving unaffected IDs.
            message_ids = select(Message.id).where(
                Message.conversation_id == conversation_id,
                or_(suffix.whereclause, Message.id.in_(drift.messages)),
            )
    toc_result = rebuild_headings_for_conversation(db, conversation_id, message_ids=message_ids)
    search_result = rebuild_search_documents_for_conversation(db, conversation_id, message_ids=message_ids)
    return SearchIndexResult(
        conversation_count=search_result.conversation_count,
        indexed_count=search_result.indexed_count,
        heading_count=toc_result.heading_count,
    )


def _sync_navigation_metadata(db, conversation_id):
    """Repair only shifted navigation fields, without rereading/indexing bodies."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("""
            UPDATE search_documents d SET order_key=m.order_key,turn_index=m.turn_index
            FROM messages m
            WHERE d.conversation_id=:cid AND m.conversation_id=:cid AND d.message_id=m.id
              AND NOT m.is_deleted AND d.document_type<>'heading'
              AND (d.order_key IS DISTINCT FROM m.order_key OR d.turn_index IS DISTINCT FROM m.turn_index)
        """), {"cid": conversation_id})
        db.execute(text("""
            UPDATE search_documents d SET order_key=h.order_key,turn_index=NULL,
                metadata=CAST(d.metadata AS jsonb) || jsonb_build_object('heading_index',h.heading_index,
                    'slug',h.slug,'render_block_id',h.render_block_id)
            FROM headings h
            WHERE d.conversation_id=:cid AND h.conversation_id=:cid AND d.document_type='heading'
              AND d.message_id=h.message_id AND d.message_version_id=h.message_version_id
              AND d.metadata->>'block_index'=CAST(h.block_index AS text)
              AND (d.order_key IS DISTINCT FROM h.order_key OR d.turn_index IS NOT NULL
                   OR d.metadata->>'heading_index' IS DISTINCT FROM CAST(h.heading_index AS text)
                   OR d.metadata->>'slug' IS DISTINCT FROM h.slug
                   OR d.metadata->>'render_block_id' IS DISTINCT FROM CAST(h.render_block_id AS text))
        """), {"cid": conversation_id})
        return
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
        .join(MessageVersion, (MessageVersion.id == Message.current_version_id)
              & (MessageVersion.message_id == Message.id))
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
