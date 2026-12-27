import json
import re
import struct
import uuid
import zlib
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
from http import HTTPStatus
from urllib.parse import quote

from sqlalchemy import and_, func, or_, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, aliased, defer, joinedload

from app.models.conversation import Conversation
from app.services.exporting.selection_scope import check_export_selection, uuid_members
from app.models.attachment import Attachment, MessageVersionAttachment
from app.models.annotation import ConversationAnnotation, ConversationNotebook
from app.models.conversation_event import ConversationEvent
from app.models.heading import Heading
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.models.source_message_ref import SourceMessageRef
from app.schemas.export import ExportOptions, ExportResult, StreamingExportResult


_STREAM_CHUNK_BYTES = 64 * 1024
_ATTACHMENT_BATCH_SIZE = 64


def _iter_content_chunks(content: str | bytes | bytearray | memoryview | Iterable) -> Iterator[bytes]:
    """Bound both UTF-8 encoding and writes, including compatibility serializers."""
    scalar = isinstance(content, (str, bytes, bytearray, memoryview))
    source = iter((content,)) if scalar else iter(content)
    try:
        for chunk in source:
            if isinstance(chunk, str):
                # A Unicode code point takes at most four bytes in UTF-8.
                step = _STREAM_CHUNK_BYTES if chunk.isascii() else _STREAM_CHUNK_BYTES // 4
                for start in range(0, len(chunk), step):
                    yield chunk[start:start + step].encode("utf-8")
            elif isinstance(chunk, bytes) and len(chunk) <= _STREAM_CHUNK_BYTES:
                if chunk:
                    yield chunk
            else:
                view = memoryview(chunk).cast("B")
                for start in range(0, len(view), _STREAM_CHUNK_BYTES):
                    yield bytes(view[start:start + _STREAM_CHUNK_BYTES])
    finally:
        close = getattr(source, "close", None)
        if close is not None:
            close()


class ExportError(ValueError):
    def __init__(self, message: str, status_code: int = HTTPStatus.BAD_REQUEST) -> None:
        super().__init__(message)
        self.status_code = status_code


def _subject_key_for_conversation(conversation: Conversation) -> str:
    return str(conversation.owner_user_id) if conversation.owner_user_id is not None else "local:default"


def _snapshot_header(db: Session, conversation: Conversation, count: int) -> tuple[Conversation, int] | None:
    # Only the connection-bound, read-only archive snapshot guarantees that
    # the iterator sees the very same rows as the selection validation.
    transaction = db.info.get("archive_read_transaction")
    if transaction is not None and transaction is db.get_transaction() and transaction.is_active:
        return conversation, count
    return None


def export_conversation_markdown_v2(
    db: Session, conversation_id: uuid.UUID, options: ExportOptions, *, record_event: bool = True,
    object_paths: dict[uuid.UUID, str] | None = None,
    attachment_names: dict[uuid.UUID, str] | None = None,
) -> StreamingExportResult:
    conversation = _get_conversation(db, conversation_id)
    message_count = _validate_message_ids(db, conversation.id, options.message_ids)
    if record_event:
        _write_export_event(db, conversation.id, options, message_count)
    header = _snapshot_header(db, conversation, message_count)

    def load_names():
        return {
            row.id: row.display_name
            for row in db.query(Attachment.id, Attachment.display_name).filter(
                Attachment.conversation_id == conversation.id,
                Attachment.deleted_at.is_(None),
                Attachment.status != "detached",
            ).yield_per(_ATTACHMENT_BATCH_SIZE)
        }
    # Defer the single name scan only when the serializer is consumed inside
    # this same snapshot. Standalone iterators may outlive their DB session.
    names = attachment_names if options.preserve_attachment_uris else load_names if header else load_names()
    parts = _markdown_v2_parts(db.get_bind(), conversation.id, options, _utc_now().isoformat(), header=header)
    chunks = _markdown_attachment_chunks(parts, names, object_paths)
    return StreamingExportResult(
        content=chunks,
        media_type="text/markdown; charset=utf-8",
        filename=f"{_safe_filename(conversation.display_title)}--{str(conversation.id)[:8]}.md",
        message_count=message_count,
    )


def export_conversation_canjson_v2(
    db: Session, conversation_id: uuid.UUID, options: ExportOptions, *, record_event: bool = True,
    object_paths: dict[uuid.UUID, str] | None = None,
) -> StreamingExportResult:
    conversation = _get_conversation(db, conversation_id)
    message_count = _validate_message_ids(db, conversation.id, options.message_ids)
    if record_event:
        _write_export_event(db, conversation.id, options, message_count)
    chunks = _canjson_v2_chunks(db.get_bind(), conversation.id, options, _utc_now().isoformat(), object_paths,
                               header=_snapshot_header(db, conversation, message_count))
    compressed = options.compression == "gzip"
    if compressed:
        chunks = _gzip_chunks(chunks)
    suffix = ".canonical.jsonl.gz" if compressed else ".canonical.jsonl"
    return StreamingExportResult(
        content=chunks,
        media_type="application/gzip" if compressed else "application/x-ndjson; charset=utf-8",
        filename=f"{_safe_filename(conversation.display_title)}--{str(conversation.id)[:8]}{suffix}",
        message_count=message_count,
    )


def _markdown_v2_parts(
    bind: Engine | Connection,
    conversation_id: uuid.UUID,
    options: ExportOptions,
    exported_at: str,
    *,
    header: tuple[Conversation, int] | None = None,
) -> Iterator[str]:
    with Session(bind=bind) as stream_db, ExitStack() as cursors:
        conversation, count = header or (
            _get_conversation(stream_db, conversation_id),
            _message_count(stream_db, conversation_id, options.message_ids),
        )
        subject_key = _subject_key_for_conversation(conversation)
        front_matter = {
            "format": "chat-reader-markdown-export",
            "version": 2,
            "conversation_id": str(conversation.id),
            "title": conversation.display_title,
            "message_count": count,
            "content_scope": "all_versions" if options.include_versions else "current_versions",
        }
        if options.include_metadata:
            front_matter.update({"source_profile": conversation.source_profile, "exported_at": exported_at})
        yield "---\n"
        for key, value in front_matter.items():
            yield f"{key}: {json.dumps(value, ensure_ascii=False)}\n"
        yield f"---\n\n# {conversation.display_title}\n\n"

        if options.include_description and conversation.description_markdown:
            yield "## Description\n\n"
            yield conversation.description_markdown.strip()
            yield "\n\n"

        if options.toc_mode == "message_index":
            yield "## Message Index\n\n"
            for row in _iter_current_message_rows(stream_db, conversation_id, options.message_ids):
                yield f"- {row['role'].title()} {row['order_key']}\n"
            yield "\n"
        elif options.toc_mode == "bounded_headings":
            yield "## Contents\n\n"
            for heading in _iter_toc_payloads(stream_db, conversation_id, options.message_ids):
                if heading["heading_index"] >= 500:
                    break
                indent = "  " * max(0, int(heading["level"]) - 1)
                yield f"{indent}- {heading['text']}\n"
            yield "\n"

        history_for = _history_rows(cursors, stream_db, conversation_id, options) if options.include_versions else None
        for rows in _current_message_batches(stream_db, conversation_id, options.message_ids, markdown=True):
            for row in rows:
                marker = {
                    "id": str(row["message_id"]),
                    "role": row["role"],
                    "order_key": row["order_key"],
                    "created_at": _dt(row["message_created_at"]),
                }
                yield "<!-- chat-reader-message\n"
                for key, value in marker.items():
                    yield f"{key}: {json.dumps(value, ensure_ascii=False)}\n"
                yield "-->\n\n"
                yield f"## {str(row['role']).title()} · {row['order_key']}\n\n"
                yield str(row["display_text"])
                if history_for is not None:
                    for index, version in enumerate(history_for(row["message_id"])):
                        if index == 0:
                            yield "\n\n### Version History\n\n"
                        yield (
                            f"<!-- chat-reader-message-version id={json.dumps(str(version.id))} "
                            f"number={int(version.version_number)} -->\n\n"
                        )
                        yield f"#### Version {int(version.version_number)}\n\n"
                        yield str(version.display_text)
                        yield "\n\n<!-- /chat-reader-message-version -->\n"
                yield "\n\n<!-- /chat-reader-message -->\n\n"

        if options.include_annotations:
            yield "## Annotations\n\n"
            yield "This section is a readable projection; use a .cr archive for exact anchor restoration.\n\n"
            for annotation in _iter_annotation_payloads(
                stream_db, conversation_id, options.message_ids, subject_key=subject_key
            ):
                yield f"### {str(annotation['annotation_type']).replace('_', ' ').title()} · {annotation['id']}\n\n"
                if annotation.get("message_id"):
                    yield f"- Message: `{annotation['message_id']}`\n"
                if annotation.get("message_version_id"):
                    yield f"- Version: `{annotation['message_version_id']}`\n"
                if annotation.get("start_offset") is not None or annotation.get("end_offset") is not None:
                    yield f"- Range: {annotation.get('start_offset')}–{annotation.get('end_offset')}\n"
                yield "\n"
                if annotation.get("quote"):
                    yield _markdown_quote(str(annotation["quote"]))
                    yield "\n\n"
                if annotation.get("comment_markdown"):
                    yield str(annotation["comment_markdown"])
                    yield "\n\n"

        if options.include_notebook:
            notebook = _notebook_row(stream_db, conversation)
            if notebook is not None and notebook.blocks:
                annotation_ids: set[uuid.UUID] = set()
                for block in notebook.blocks:
                    if not isinstance(block, dict) or block.get("type") != "annotation_reference" or not block.get("annotation_id"):
                        continue
                    try:
                        annotation_ids.add(uuid.UUID(str(block["annotation_id"])))
                    except ValueError:
                        continue
                annotation_quotes = {
                    str(row.id): row.quote
                    for row in stream_db.query(ConversationAnnotation.id, ConversationAnnotation.quote).filter(
                        ConversationAnnotation.conversation_id == conversation_id,
                        uuid_members(stream_db, ConversationAnnotation.id, annotation_ids),
                        ConversationAnnotation.subject_key == subject_key,
                        ConversationAnnotation.is_deleted.is_(False),
                    ).yield_per(64)
                } if annotation_ids else {}
                yield "## Curated Notes\n\n"
                if notebook.title:
                    yield f"### {notebook.title}\n\n"
                for block in notebook.blocks:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "markdown":
                        markdown = str(block.get("markdown") or "")
                        if markdown:
                            yield markdown
                            yield "\n\n"
                    elif block.get("type") == "annotation_reference" and block.get("annotation_id"):
                        quote_text = annotation_quotes.get(str(block["annotation_id"]))
                        if quote_text:
                            yield _markdown_quote(quote_text)
                            yield "\n\n"


def _canjson_v2_chunks(
    bind: Engine | Connection,
    conversation_id: uuid.UUID,
    options: ExportOptions,
    exported_at: str,
    object_paths: dict[uuid.UUID, str] | None = None,
    *,
    header: tuple[Conversation, int] | None = None,
) -> Iterator[bytes]:
    with Session(bind=bind) as stream_db, ExitStack() as cursors:
        conversation, message_count = header or (
            _get_conversation(stream_db, conversation_id),
            _message_count(stream_db, conversation_id, options.message_ids),
        )
        subject_key = _subject_key_for_conversation(conversation)
        manifest = {
            "record_type": "manifest",
            "format": "chat-reader-canonical-jsonl",
            "version": 2,
            "exported_at": exported_at,
            "conversation": {
                "id": str(conversation.id),
                "title": conversation.title,
                "display_title": conversation.display_title,
                **({"description_markdown": conversation.description_markdown} if options.include_description else {}),
                **({
                    "source_type": conversation.source_type,
                    "source_profile": conversation.source_profile,
                    "created_at": _dt(conversation.created_at),
                    "updated_at": _dt(conversation.updated_at),
                } if options.include_metadata else {}),
            },
            "selection": {
                "scope": "selected_messages" if options.message_ids else "all_current_messages",
                "message_count": message_count,
            },
            "content": {
                "format": "markdown",
                "versions": (
                    "all"
                    if options.include_versions
                    else "current_plus_annotation_anchors"
                    if options.include_annotations
                    else "current_only"
                ),
                "attachments": "metadata_only",
            },
        }
        yield from _jsonl(manifest)
        record_count = 1
        has_messages = False
        history_for = None
        if options.include_versions or options.include_annotations:
            anchor = None if options.include_versions else _annotation_anchor(conversation_id, subject_key)
            history_for = _history_rows(cursors, stream_db, conversation_id, options, anchor=anchor)
        sources_for = _source_rows(cursors, stream_db, conversation_id, options) if options.include_source_refs else None
        for rows in _current_message_batches(stream_db, conversation_id, options.message_ids):
            has_messages = True
            for row in rows:
                current_version = _canjson_version(row, include_based_on=options.include_versions)
                yield from _jsonl({
                    "record_type": "message",
                    "id": str(row["message_id"]),
                    "seq": int(row["ordinal"]),
                    "order_key": row["order_key"],
                    "role": row["role"],
                    "turn_index": row["turn_index"],
                    "created_at": _dt(row["message_created_at"]),
                    "current_version": current_version,
                })
                record_count += 1
                for version in history_for(row["message_id"]) if history_for is not None else ():
                    yield from _jsonl({
                        "record_type": "message_version",
                        "message_id": str(row["message_id"]),
                        **_canjson_version(version._mapping, include_based_on=options.include_versions),
                    })
                    record_count += 1
                for ref in sources_for(row["message_id"]) if sources_for is not None else ():
                    yield from _jsonl(_source_ref_record(ref))
                    record_count += 1

        if options.include_annotations:
            from app.services.exporting.annotation_document import annotation_query, annotation_record
            query = annotation_query(stream_db, conversation_id, _subject_key_for_conversation(conversation),
                options.message_ids or None)
            for row in query.yield_per(1):
                yield from _jsonl(annotation_record(*row))
                record_count += 1
        if options.include_notebook:
            notebook = _notebook_row(stream_db, conversation)
            if notebook is not None:
                notebook_blocks = _exportable_notebook_blocks(
                    stream_db,
                    notebook.blocks,
                    conversation_id,
                    options.message_ids,
                    include_annotation_references=options.include_annotations,
                )
                markdown = "\n\n".join(
                    str(block.get("markdown") or "")
                    for block in notebook_blocks
                    if isinstance(block, dict) and block.get("type") == "markdown"
                )
                yield from _jsonl({
                    "record_type": "notebook",
                    "id": str(notebook.id),
                    "title": notebook.title,
                    "content_markdown": markdown,
                    "blocks": notebook_blocks,
                })
                record_count += 1
        if has_messages:
            # Keep metadata before occurrences, including unlinked attachments.
            attachments = (
                stream_db.query(Attachment).options(joinedload(Attachment.asset_object)).filter(
                    Attachment.conversation_id == conversation_id,
                    Attachment.deleted_at.is_(None),
                    Attachment.status != "detached",
                ).yield_per(_ATTACHMENT_BATCH_SIZE)
            )
            for attachment in attachments:
                asset = attachment.asset_object
                resolution_status = (
                    "not_included"
                    if attachment.resolution_status == "resolved" and asset is not None
                    else attachment.resolution_status
                )
                record = {
                    "record_type": "attachment",
                    "id": str(attachment.id),
                    "conversation_id": str(attachment.conversation_id),
                    "original_filename": attachment.original_filename,
                    "display_name": attachment.display_name,
                    "declared_mime_type": attachment.declared_mime_type,
                    "detected_mime_type": attachment.detected_mime_type,
                    "status": attachment.status,
                    "scan_status": attachment.scan_status,
                    "source_type": attachment.source_type,
                    "source_attachment_id": attachment.source_attachment_id,
                    "metadata": attachment.metadata_ or {},
                    "resolution_status": resolution_status,
                    "asset_object": ({
                        "sha256": asset.sha256,
                        "byte_size": asset.byte_size,
                        "detected_mime_type": asset.detected_mime_type,
                        "detected_extension": asset.detected_extension,
                    } if asset is not None else None),
                }
                if object_paths is not None:
                    path = object_paths.get(attachment.id)
                    record["resolution_status"] = "available" if path else "missing"
                    record["object"] = (
                        {"path": path, "sha256": asset.sha256, "byte_size": asset.byte_size}
                        if path and asset is not None else None
                    )
                yield from _jsonl(record)
                record_count += 1
            for link, message_id in _attachment_links(stream_db, conversation_id, options, subject_key):
                yield from _jsonl({
                    "record_type": "attachment_ref",
                    "attachment_id": str(link.attachment_id),
                    "message_id": str(message_id),
                    "message_version_id": str(link.message_version_id),
                    "occurrence_key": link.occurrence_key,
                    "placement": link.placement,
                    "relation_type": link.relation_type,
                    "display_order": link.display_order,
                    "block_index": link.block_index,
                    "display_mode": link.display_mode,
                    "alt_text": link.alt_text,
                    "caption": link.caption,
                })
                record_count += 1
        yield from _jsonl({"record_type": "end", "record_count": record_count + 1, "message_count": message_count})


def _annotation_anchor(conversation_id: uuid.UUID, subject_key: str):
    # A shared predicate keeps history rows and their attachment occurrences in sync.
    return select(ConversationAnnotation.id).where(
        ConversationAnnotation.conversation_id == conversation_id,
        ConversationAnnotation.subject_key == subject_key,
        ConversationAnnotation.is_deleted.is_(False),
        ConversationAnnotation.message_id == MessageVersion.message_id,
        ConversationAnnotation.message_version_id == MessageVersion.id,
    ).correlate(MessageVersion).exists()


def _current_version_match(version=MessageVersion):
    # current_version_id is nullable and is not a foreign key. A broken pointer
    # must never expose another message's content or its historical links.
    return and_(version.id == Message.current_version_id, version.message_id == Message.id)


def _attachment_link_statement(db: Session, conversation_id: uuid.UUID, options: ExportOptions, subject_key: str):
    # Resolve exported versions in the same snapshot, without building a Python
    # version -> message map or binding every version as an SQL parameter.
    statement = (
        select(MessageVersionAttachment, Message.id).select_from(MessageVersionAttachment)
        .join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id)
        .join(Message, Message.id == MessageVersion.message_id)
        .join(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
        .where(
            Message.conversation_id == conversation_id, Message.is_deleted.is_(False),
            Message.current_version_id.is_not(None), Attachment.conversation_id == conversation_id,
            Attachment.deleted_at.is_(None), Attachment.status != "detached",
        )
        .order_by(MessageVersionAttachment.message_version_id, MessageVersionAttachment.display_order)
    )
    if options.message_ids:
        # Filter the version side of the equality above so PostgreSQL can merge
        # ordered links without rescanning all selected versions for each link.
        statement = statement.where(uuid_members(db, MessageVersion.message_id, options.message_ids))
    if options.include_versions or options.include_annotations:
        current = aliased(MessageVersion)
        statement = statement.join(current, _current_version_match(current))
    if not options.include_versions:
        visible = Message.current_version_id == MessageVersion.id
        if options.include_annotations:
            visible = or_(visible, _annotation_anchor(conversation_id, subject_key))
        statement = statement.where(visible)
    return statement


@contextmanager
def _plan_full_attachment_cursor(db: Session, options: ExportOptions):
    if (options.message_ids or options.include_versions or options.include_annotations
            or db.get_bind().dialect.name != "postgresql"):
        yield
        return

    # The export consumes every occurrence. With fresh or partial statistics
    # a low startup cost can hide a repeated scan of all messages per link.
    connection = db.connection()
    previous = connection.exec_driver_sql("SHOW cursor_tuple_fraction").scalar_one()
    if previous == "1":
        yield
        return
    # Only DECLARE needs the hint. On failure the savepoint unwinds SET LOCAL
    # without attempting a second statement in an aborted transaction.
    with connection.begin_nested():
        connection.exec_driver_sql("SET LOCAL cursor_tuple_fraction = 1")
        yield
        connection.scalar(select(func.set_config("cursor_tuple_fraction", previous, True)))


def _attachment_links(db: Session, conversation_id: uuid.UUID, options: ExportOptions, subject_key: str):
    statement = _attachment_link_statement(db, conversation_id, options, subject_key)
    statement = statement.execution_options(yield_per=_ATTACHMENT_BATCH_SIZE)
    with ExitStack() as cursors:
        with _plan_full_attachment_cursor(db, options):
            rows = cursors.enter_context(closing(db.execute(statement)))
        yield from rows


_MARKDOWN_ATTACHMENT_RE = re.compile(
    r"(?P<image>!)?\[(?P<label>[^\]\n]*)\]\(cr-asset://(?P<id>[0-9a-fA-F-]{36})(?:[^\S\n]+[^)\n]*)?\)"
    r"|cr-asset://(?P<raw>[0-9a-fA-F-]{36})"
)


def _markdown_attachment_chunks(
    parts: Iterator[str], names: dict[uuid.UUID, str] | Callable[[], dict[uuid.UUID, str]] | None,
    paths: dict[uuid.UUID, str] | None,
) -> Iterator[bytes]:
    # Match on the original field before UTF-8 chunking. Fields are separated by
    # newlines, so a link cannot cross fields. Never accumulate a whole pending
    # line or scan the body once for every attachment in the conversation.
    def rewrite():
        nonlocal names
        with closing(parts):
            for text in parts:
                if names is None or "cr-asset://" not in text:
                    yield text
                    continue
                start = 0
                for match in _MARKDOWN_ATTACHMENT_RE.finditer(text):
                    if callable(names):
                        names = names()
                    identifier = _as_uuid(match["id"] or match["raw"])
                    name = names.get(identifier)
                    path = paths.get(identifier) if paths is not None else None
                    if match["raw"] and paths is not None and name is None:
                        continue
                    yield from _text_range(text, start, match.start())
                    start = match.end()
                    if path:
                        if match["raw"]:
                            yield quote(path, safe="/")
                        else:
                            yield "![" if match["image"] else "["
                            if match.start("label") != match.end("label"):
                                yield from _text_range(text, *match.span("label"))
                            else:
                                yield name or "Attachment"
                            yield f"]({quote(path, safe='/')})"
                    else:
                        yield "Image: " if match["image"] else "Attachment: "
                        if name is not None:
                            yield name
                        elif match["id"] and match.start("label") != match.end("label"):
                            yield from _text_range(text, *match.span("label"))
                        else:
                            yield "unknown attachment" if paths is None else "Attachment"
                        yield " (file not included in this export)" if paths is None else " (file unavailable in this export)"
                yield from _text_range(text, start, len(text))
    yield from _iter_content_chunks(rewrite())


def _text_range(value: str, start: int, end: int) -> Iterator[str]:
    step = _STREAM_CHUNK_BYTES // 4
    for offset in range(start, end, step):
        yield value[offset:min(offset + step, end)]


def _message_batches(db: Session, conversation_id: uuid.UUID, message_ids: list[uuid.UUID], statement, batch_size: int):
    # Bind a selection once, even when the caller consumes thousands of batches.
    statement = (
        statement.join(MessageVersion, _current_version_match())
        .where(Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
        .order_by(Message.order_key.asc())
    )
    if message_ids:
        statement = statement.where(uuid_members(db, Message.id, message_ids))
    with closing(db.execute(statement.execution_options(yield_per=batch_size))) as result:
        yield from result.mappings().partitions(batch_size)


def _current_message_batches(
    db: Session,
    conversation_id: uuid.UUID,
    message_ids: list[uuid.UUID],
    batch_size: int = 8,
    *,
    markdown: bool = False,
) -> Iterator[list[dict]]:
    columns = (Message.id.label("message_id"), Message.role, Message.order_key,
               Message.created_at.label("message_created_at"), MessageVersion.display_text)
    metadata = (
        Message.turn_index, MessageVersion.id.label("version_id"),
        MessageVersion.version_number, MessageVersion.content_hash,
        MessageVersion.edit_type, MessageVersion.edit_reason, MessageVersion.created_at.label("version_created_at"),
        MessageVersion.based_on_version_id, MessageVersion.normalizer_version,
        MessageVersion.markdown_parser_version, MessageVersion.block_builder_version,
        MessageVersion.search_document_version,
    )
    statement = select(*columns) if markdown else select(*columns, *metadata)
    ordinal = 0
    for rows in _message_batches(db, conversation_id, message_ids, statement, batch_size):
        batch = []
        for row in rows:
            ordinal += 1
            batch.append(dict(row, ordinal=ordinal))
        yield batch


def _iter_current_message_rows(db: Session, conversation_id: uuid.UUID, message_ids: list[uuid.UUID]) -> Iterator[dict]:
    for rows in _current_message_batches(db, conversation_id, message_ids):
        yield from rows


def _ordered_details(cursors: ExitStack, db: Session, conversation_id: uuid.UUID, options: ExportOptions, statement):
    # All cursors use the same unique conversation order and live-version scope.
    # Hold one lookahead row, even for a single message with many edits or refs.
    current = aliased(MessageVersion)
    statement = statement.join(current, _current_version_match(current)).where(
        Message.conversation_id == conversation_id, Message.is_deleted.is_(False),
    )
    if options.message_ids:
        statement = statement.where(uuid_members(db, Message.id, options.message_ids))
    result = cursors.enter_context(closing(db.execute(statement.execution_options(yield_per=8))))
    rows = iter(result)
    pending = next(rows, None)

    def take(message_id):
        nonlocal pending
        while pending is not None and pending.message_id == message_id:
            yield pending
            pending = next(rows, None)

    return take


def _history_rows(cursors: ExitStack, db: Session, conversation_id: uuid.UUID, options: ExportOptions, *, anchor=None):
    statement = (
        select(
            MessageVersion.id, MessageVersion.message_id, MessageVersion.version_number, MessageVersion.display_text,
            MessageVersion.content_hash, MessageVersion.edit_type, MessageVersion.edit_reason, MessageVersion.created_at,
            MessageVersion.based_on_version_id, MessageVersion.normalizer_version, MessageVersion.markdown_parser_version,
            MessageVersion.block_builder_version, MessageVersion.search_document_version,
        )
        .join(Message, Message.id == MessageVersion.message_id)
        .where(MessageVersion.id != Message.current_version_id)
        .order_by(Message.order_key, MessageVersion.version_number)
    )
    if anchor is not None:
        statement = statement.where(anchor)
    return _ordered_details(cursors, db, conversation_id, options, statement)


def _source_rows(cursors: ExitStack, db: Session, conversation_id: uuid.UUID, options: ExportOptions):
    statement = (
        select(SourceMessageRef.message_id, SourceMessageRef.source_type, SourceMessageRef.source_profile,
               SourceMessageRef.source_conversation_id, SourceMessageRef.source_message_id,
               SourceMessageRef.source_json_index, SourceMessageRef.source_markdown_index, SourceMessageRef.raw_metadata)
        .join(Message, Message.id == SourceMessageRef.message_id)
        .order_by(Message.order_key, SourceMessageRef.created_at, SourceMessageRef.id)
    )
    return _ordered_details(cursors, db, conversation_id, options, statement)


def _exportable_notebook_blocks(
    db: Session,
    raw_blocks: list[dict],
    conversation_id: uuid.UUID,
    message_ids: list[uuid.UUID],
    *,
    include_annotation_references: bool,
) -> list[dict]:
    if not include_annotation_references:
        return [dict(block) for block in raw_blocks if isinstance(block, dict) and block.get("type") == "markdown"]
    conversation = _get_conversation(db, conversation_id)
    referenced_ids: set[uuid.UUID] = set()
    for block in raw_blocks:
        if not isinstance(block, dict) or block.get("type") != "annotation_reference" or not block.get("annotation_id"):
            continue
        try:
            referenced_ids.add(uuid.UUID(str(block["annotation_id"])))
        except ValueError:
            continue
    query = db.query(ConversationAnnotation.id).outerjoin(
        MessageVersion,
        MessageVersion.id == ConversationAnnotation.message_version_id,
    ).filter(
        uuid_members(db, ConversationAnnotation.id, referenced_ids),
        ConversationAnnotation.conversation_id == conversation_id,
        ConversationAnnotation.message_id.is_not(None),
        or_(
            ConversationAnnotation.message_version_id.is_(None),
            MessageVersion.message_id == ConversationAnnotation.message_id,
        ),
        ConversationAnnotation.subject_key == _subject_key_for_conversation(conversation),
        ConversationAnnotation.is_deleted.is_(False),
    )
    if message_ids:
        query = query.filter(uuid_members(db, ConversationAnnotation.message_id, message_ids))
    exported_annotation_ids = {row[0] for row in query.yield_per(64)} if referenced_ids else set()
    return [
        dict(block)
        for block in raw_blocks
        if isinstance(block, dict)
        and (
            block.get("type") == "markdown"
            or (
                block.get("type") == "annotation_reference"
                and _as_uuid(block.get("annotation_id")) in exported_annotation_ids
            )
        )
    ]


def _source_refs_by_message(db: Session, message_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict]]:
    grouped: dict[uuid.UUID, list[dict]] = {}
    for ref in db.query(SourceMessageRef).filter(uuid_members(db, SourceMessageRef.message_id, message_ids)).yield_per(100):
        grouped.setdefault(ref.message_id, []).append(_source_ref_record(ref))
    return grouped


def _source_ref_record(ref) -> dict:
    return {
        "record_type": "source_ref",
        "message_id": str(ref.message_id),
        "source_type": ref.source_type,
        "source_profile": ref.source_profile,
        "source_conversation_id": ref.source_conversation_id,
        "source_message_id": ref.source_message_id,
        "source_index": ref.source_json_index if ref.source_json_index is not None else ref.source_markdown_index,
        "source_metadata": _exportable_source_metadata(ref.raw_metadata),
    }


def _exportable_source_metadata(raw: dict | None) -> dict:
    # Export only source display fields, never arbitrary provider payloads.
    if not isinstance(raw, dict):
        return {}
    result = {key: raw[key] for key in ("timestamp_display", "model") if isinstance(raw.get(key), str)}
    conversation = raw.get("conversation")
    if isinstance(conversation, dict):
        result["conversation"] = {key: conversation[key] for key in ("user", "created", "updated", "exported", "link")
                                  if isinstance(conversation.get(key), str)}
    return result


def _canjson_version(row: dict, *, include_based_on: bool) -> dict:
    return {
        "id": str(row["version_id"] if "version_id" in row else row["id"]),
        "number": int(row["version_number"]),
        "content_markdown": row["display_text"],
        "content_hash": row["content_hash"],
        "edit_type": row["edit_type"],
        "edit_reason": row.get("edit_reason"),
        "created_at": _dt(row.get("version_created_at") or row.get("created_at")),
        "based_on_version_id": (
            str(row["based_on_version_id"])
            if include_based_on and row.get("based_on_version_id")
            else None
        ),
        "normalizer_version": row.get("normalizer_version") or "legacy-v1",
        "markdown_parser_version": row.get("markdown_parser_version") or "legacy-v1",
        "block_builder_version": row.get("block_builder_version") or "legacy-v1",
        "search_document_version": row.get("search_document_version") or "legacy-v1",
    }


def _jsonl(value: dict) -> Iterator[bytes]:
    yield from _json_chunks(value, newline=True)


def _markdown_quote(value: str) -> str:
    lines = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(f"> {line}" if line else ">" for line in lines)


def _as_uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def content_disposition(filename: str) -> str:
    fallback = re.sub(r"[^A-Za-z0-9._-]+", "-", filename).strip(".-") or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


def _deflate_part(data: memoryview, level: int) -> bytes:
    # Finish on a byte boundary without marking the end of the DEFLATE stream.
    # Each subsequent part can start with an empty dictionary.
    encoder = zlib.compressobj(level, wbits=-zlib.MAX_WBITS)
    return encoder.compress(data) + encoder.flush(zlib.Z_FULL_FLUSH)


def _gzip_block(data: memoryview, ratio: int) -> bytes:
    minimum = (len(data) + ratio - 1) // ratio
    if minimum < len(data):
        compressed = _deflate_part(data, 6)
        if len(compressed) >= minimum:
            return compressed
        # Very repetitive text would fail Reader's expansion check. Store a
        # real prefix verbatim and compress the rest. No padding or second
        # database read, even with a single multi-megabyte JSONL record.
        return _deflate_part(data[:minimum], 0) + _deflate_part(data[minimum:], 6)
    return _deflate_part(data, 0)


def _gzip_chunks(chunks: Iterator[bytes]) -> Iterator[bytes]:
    from app.services.processing_quotas import get_settings

    settings = get_settings()
    ratio = settings.canjson_max_compression_ratio
    size = checksum = 0
    block = bytearray()
    with closing(_iter_content_chunks(chunks)) as source:
        # One RFC 1952 member, including for readers that stop at the first
        # trailer. The CRC and modulo-2**32 size cover the original bytes.
        yield b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff"
        for chunk in source:
            size += len(chunk)
            if size > settings.bundle_max_expanded_bytes:
                raise ExportError("Export exceeds the expanded size limit.", 413)
            checksum = zlib.crc32(chunk, checksum)
            block.extend(chunk)
            if len(block) >= 4 * _STREAM_CHUNK_BYTES:
                yield from _iter_content_chunks(_gzip_block(memoryview(block), ratio))
                block.clear()
        if block:
            yield from _iter_content_chunks(_gzip_block(memoryview(block), ratio))
        final = zlib.compressobj(wbits=-zlib.MAX_WBITS).flush(zlib.Z_FINISH)
        yield final + struct.pack("<II", checksum, size & 0xffffffff)


def export_conversation_markdown(db: Session, conversation_id: uuid.UUID, options: ExportOptions, *, record_event: bool = True) -> ExportResult:
    """Compatibility helper for callers explicitly requesting a string."""
    result = export_conversation_markdown_streaming(db, conversation_id, options, record_event=record_event)
    return ExportResult(
        content=b"".join(result.content).decode("utf-8"),
        media_type=result.media_type,
        filename=result.filename,
        message_count=result.message_count,
    )


def export_conversation_markdown_streaming(
    db: Session,
    conversation_id: uuid.UUID,
    options: ExportOptions,
    *,
    record_event: bool = True,
) -> StreamingExportResult:
    conversation = _get_conversation(db, conversation_id)
    count = _validate_message_ids(db, conversation.id, options.message_ids)
    if record_event:
        _write_export_event(db, conversation.id, options, count)
    return StreamingExportResult(
        content=_legacy_markdown_chunks(db.get_bind(), conversation.id, options, _utc_now().isoformat(), count),
        media_type="text/markdown; charset=utf-8",
        filename=f"{_safe_filename(conversation.display_title)}.md",
        message_count=count,
    )


def _legacy_markdown_chunks(
    bind: Engine | Connection,
    conversation_id: uuid.UUID,
    options: ExportOptions,
    exported_at: str,
    count: int,
) -> Iterator[bytes]:
    with Session(bind=bind) as stream_db:
        conversation = _get_conversation(stream_db, conversation_id)
        # Equivalent to "\n".join(lines).strip() + "\n", without retaining
        # earlier messages or the whole rendered document before spilling.
        pending_whitespace: list[str] = []
        first = True
        for line in _legacy_markdown_lines(stream_db, conversation, options, exported_at, count):
            if not first:
                pending_whitespace.append("\n")
            first = False
            content = line.rstrip()
            if content:
                for whitespace in pending_whitespace:
                    yield from _iter_content_chunks(whitespace)
                pending_whitespace.clear()
                yield from _iter_content_chunks(content)
            pending_whitespace.append(line[len(content):])
        yield b"\n"


def _legacy_markdown_lines(
    db: Session,
    conversation: Conversation,
    options: ExportOptions,
    exported_at: str,
    count: int,
) -> Iterator[str]:
    yield f"# {conversation.display_title}"
    yield ""
    if options.include_metadata:
        yield f"- Source profile: {conversation.source_profile}"
        yield f"- Exported at: {exported_at}"
        yield f"- Message count: {count}"
        yield ""

    if options.include_description and conversation.description_markdown:
        yield from ("## Description", "", conversation.description_markdown.strip(), "")

    if options.include_toc:
        query = db.query(Heading).filter(Heading.conversation_id == conversation.id)
        if options.message_ids:
            query = query.filter(uuid_members(db, Heading.message_id, options.message_ids))
        started = False
        for heading in query.order_by(Heading.heading_index.asc()).yield_per(100):
            if not started:
                yield from ("## Table of Contents", "")
                started = True
            indent = "  " * max(0, heading.level - 1)
            yield f"{indent}- {heading.text}"
        if started:
            yield ""

    yield from ("---", "")
    for message, version in _iter_legacy_message_rows(db, conversation.id, options.message_ids):
        yield f"## {message.role.title()} · {message.order_key}"
        yield ""
        block_text = _markdown_blocks(db, version)
        yield block_text or version.display_text
        yield ""

    if options.include_annotations:
        query = db.query(ConversationAnnotation).filter(
            ConversationAnnotation.conversation_id == conversation.id,
            ConversationAnnotation.subject_key == _subject_key_for_conversation(conversation),
            ConversationAnnotation.is_deleted.is_(False),
        )
        if options.message_ids:
            query = query.filter(uuid_members(db, ConversationAnnotation.message_id, options.message_ids))
        started = False
        for annotation in query.order_by(ConversationAnnotation.created_at.asc()).yield_per(8):
            if not started:
                yield from ("## Annotations", "")
                started = True
            quote = annotation.quote or "Whole message"
            yield f"### {annotation.annotation_type.replace('_', ' ').title()}"
            yield ""
            yield f"> {quote.replace(chr(10), ' ')}"
            if annotation.comment_markdown:
                yield from ("", annotation.comment_markdown)
            yield ""
    if options.include_notebook:
        notebook = _notebook_row(db, conversation)
        if notebook and notebook.blocks:
            yield from ("## Curated Notes", "")
            for block in notebook.blocks:
                if isinstance(block, dict) and block.get("type") == "markdown":
                    yield from (str(block.get("markdown") or ""), "")
                elif isinstance(block, dict) and block.get("type") == "annotation_reference":
                    annotation = db.get(ConversationAnnotation, uuid.UUID(str(block.get("annotation_id"))))
                    if annotation and annotation.quote:
                        yield from (f"> {annotation.quote}", "")


def export_conversation_canonical_json(db: Session, conversation_id: uuid.UUID, options: ExportOptions, *, record_event: bool = True) -> StreamingExportResult:
    conversation = _get_conversation(db, conversation_id)
    message_count = _validate_message_ids(db, conversation.id, options.message_ids)
    conversation_payload = {
        "id": str(conversation.id),
        "title": conversation.title,
        "display_title": conversation.display_title,
        "source_type": conversation.source_type,
        "source_profile": conversation.source_profile,
        "created_at": _dt(conversation.created_at),
        "updated_at": _dt(conversation.updated_at),
        "imported_at": _dt(conversation.imported_at),
        "message_count": message_count,
    }
    if options.include_description:
        conversation_payload["description_markdown"] = conversation.description_markdown

    if record_event:
        _write_export_event(db, conversation.id, options, message_count)
    return StreamingExportResult(
        content=_canonical_json_chunks(
            bind=db.get_bind(),
            conversation_id=conversation.id,
            conversation_payload=conversation_payload,
            exported_at=_utc_now().isoformat(),
            options=options,
        ),
        media_type="application/json; charset=utf-8",
        filename=f"{_safe_filename(conversation.display_title)}.canonical.json",
        message_count=message_count,
    )


def _canonical_json_chunks(
    *,
    bind: Engine | Connection,
    conversation_id: uuid.UUID,
    conversation_payload: dict,
    exported_at: str,
    options: ExportOptions,
) -> Iterator[bytes]:
    with Session(bind=bind) as stream_db:
        conversation = stream_db.get(Conversation, conversation_id)
        subject_key = _subject_key_for_conversation(conversation) if conversation else "local:default"
        yield b"{"
        yield from _json_field("format", "chat-reader-canonical-export", first=True)
        yield from _json_field("version", 1)
        yield from _json_field("exported_at", exported_at)
        yield from _json_field("conversation", conversation_payload)
        yield b',"messages":['
        first_message = True
        for payload in _iter_message_payloads(stream_db, conversation_id, options.message_ids, options.include_versions):
            if not first_message:
                yield b","
            first_message = False
            yield from _json_chunks(payload)
        yield b"]"

        yield b',"toc":['
        if options.include_toc:
            first_heading = True
            for heading in _iter_toc_payloads(stream_db, conversation_id, options.message_ids):
                if not first_heading:
                    yield b","
                first_heading = False
                yield from _json_chunks(heading)
        yield b"]"

        metadata = {
            "export_options": {
                "include_metadata": options.include_metadata,
                "include_toc": options.include_toc,
                "include_versions": options.include_versions,
                "include_description": options.include_description,
                "include_annotations": options.include_annotations,
                "include_notebook": options.include_notebook,
                "selected_message_count": len(options.message_ids),
            }
        } if options.include_metadata else {"export_options": {"include_metadata": False}}
        yield from _json_field("metadata", metadata)

        if options.include_annotations:
            yield b',"annotations":['
            first_annotation = True
            for annotation in _iter_annotation_payloads(
                stream_db, conversation_id, options.message_ids, subject_key=subject_key
            ):
                if not first_annotation:
                    yield b","
                first_annotation = False
                yield from _json_chunks(annotation)
            yield b"]"
        if options.include_notebook:
            notebook = stream_db.query(ConversationNotebook).filter(
                ConversationNotebook.conversation_id == conversation_id,
                ConversationNotebook.subject_key == subject_key,
                ConversationNotebook.is_conflict.is_(False),
            ).order_by(ConversationNotebook.created_at.asc()).first()
            yield from _json_field("notebook", _notebook_payload(notebook) if notebook else None)
        yield b"}"


def _iter_message_payloads(
    db: Session,
    conversation_id: uuid.UUID,
    message_ids: list[uuid.UUID],
    include_versions: bool,
    *,
    batch_size: int = 8,
) -> Iterator[dict]:
    statement = select(
        Message.id.label("message_id"),
        Message.role,
        Message.order_key,
        Message.turn_index,
        Message.created_at.label("message_created_at"),
        MessageVersion.id.label("version_id"),
        MessageVersion.version_number,
        MessageVersion.plain_text,
        MessageVersion.display_text,
        MessageVersion.edit_type,
        MessageVersion.edit_reason,
        MessageVersion.created_at.label("version_created_at"),
        MessageVersion.created_by,
        MessageVersion.based_on_version_id,
        MessageVersion.content_hash,
    )
    for rows in _message_batches(db, conversation_id, message_ids, statement, batch_size):
        message_id_batch = [row["message_id"] for row in rows]
        version_rows = _version_rows_for_batch(db, rows, message_id_batch, include_versions)
        version_ids = [row["id"] for row in version_rows]
        blocks_by_version = _blocks_for_versions(db, version_ids)
        versions_by_message: dict[uuid.UUID, list[dict]] = {}
        for version in version_rows:
            versions_by_message.setdefault(version["message_id"], []).append(
                _version_payload_from_mapping(version, blocks_by_version.get(version["id"], []))
            )

        for row in rows:
            versions = versions_by_message.get(row["message_id"], [])
            current_version = next((item for item in versions if item["id"] == str(row["version_id"])), None)
            if current_version is None:
                raise ExportError("Current message version is missing.", HTTPStatus.CONFLICT)
            payload = {
                "id": str(row["message_id"]),
                "role": row["role"],
                "order_key": row["order_key"],
                "turn_index": row["turn_index"],
                "created_at": _dt(row["message_created_at"]),
                "current_version": current_version,
            }
            if include_versions:
                payload["versions"] = versions
            yield payload


def _version_rows_for_batch(db: Session, current_rows: list, message_ids: list[uuid.UUID], include_versions: bool) -> list[dict]:
    if not include_versions:
        return [
            {
                "id": row["version_id"],
                "message_id": row["message_id"],
                "version_number": row["version_number"],
                "plain_text": row["plain_text"],
                "display_text": row["display_text"],
                "edit_type": row["edit_type"],
                "edit_reason": row["edit_reason"],
                "created_at": row["version_created_at"],
                "created_by": row["created_by"],
                "based_on_version_id": row["based_on_version_id"],
                "content_hash": row["content_hash"],
            }
            for row in current_rows
        ]
    statement = (
        select(
            MessageVersion.id,
            MessageVersion.message_id,
            MessageVersion.version_number,
            MessageVersion.plain_text,
            MessageVersion.display_text,
            MessageVersion.edit_type,
            MessageVersion.edit_reason,
            MessageVersion.created_at,
            MessageVersion.created_by,
            MessageVersion.based_on_version_id,
            MessageVersion.content_hash,
        )
        .where(uuid_members(db, MessageVersion.message_id, message_ids))
        .order_by(MessageVersion.message_id.asc(), MessageVersion.version_number.asc())
    )
    return [dict(row) for row in db.execute(statement).mappings()]


def _blocks_for_versions(db: Session, version_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict]]:
    if not version_ids:
        return {}
    statement = (
        select(
            RenderBlock.message_version_id,
            RenderBlock.block_index,
            RenderBlock.block_type,
            RenderBlock.plain_text,
            RenderBlock.data,
            RenderBlock.char_count,
            RenderBlock.collapsed_by_default,
            RenderBlock.render_priority,
        )
        .where(uuid_members(db, RenderBlock.message_version_id, version_ids))
        .order_by(RenderBlock.message_version_id.asc(), RenderBlock.block_index.asc())
    )
    grouped: dict[uuid.UUID, list[dict]] = {}
    for row in db.execute(statement).mappings():
        grouped.setdefault(row["message_version_id"], []).append({
            "block_index": row["block_index"],
            "block_type": row["block_type"],
            "plain_text": row["plain_text"],
            "data": row["data"],
            "char_count": row["char_count"],
            "collapsed_by_default": row["collapsed_by_default"],
            "render_priority": row["render_priority"],
        })
    return grouped


def _version_payload_from_mapping(version: dict, blocks: list[dict]) -> dict:
    return {
        "id": str(version["id"]),
        "version_number": version["version_number"],
        "plain_text": version["plain_text"],
        "display_text": version["display_text"],
        "blocks": blocks,
        "edit_type": version["edit_type"],
        "edit_reason": version["edit_reason"],
        "created_at": _dt(version["created_at"]),
        "created_by": version["created_by"],
        "based_on_version_id": str(version["based_on_version_id"]) if version["based_on_version_id"] else None,
        "content_hash": version["content_hash"],
    }


def _iter_toc_payloads(db: Session, conversation_id: uuid.UUID, message_ids: list[uuid.UUID]) -> Iterator[dict]:
    query = db.query(Heading).filter(Heading.conversation_id == conversation_id)
    if message_ids:
        query = query.filter(uuid_members(db, Heading.message_id, message_ids))
    for heading in query.order_by(Heading.heading_index.asc()).yield_per(200):
        yield {
            "id": str(heading.id),
            "heading_index": heading.heading_index,
            "level": heading.level,
            "text": heading.text,
            "slug": heading.slug,
            "message_id": str(heading.message_id),
            "block_index": heading.block_index,
            "order_key": heading.order_key,
        }


def _iter_annotation_payloads(
    db: Session,
    conversation_id: uuid.UUID,
    message_ids: list[uuid.UUID],
    *,
    require_message: bool = False,
    subject_key: str | None = None,
) -> Iterator[dict]:
    if subject_key is None:
        subject_key = _subject_key_for_conversation(_get_conversation(db, conversation_id))
    query = db.query(ConversationAnnotation).outerjoin(Message, Message.id == ConversationAnnotation.message_id).filter(
        ConversationAnnotation.conversation_id == conversation_id,
        ConversationAnnotation.subject_key == subject_key,
        ConversationAnnotation.is_deleted.is_(False),
    )
    if message_ids:
        query = query.filter(uuid_members(db, ConversationAnnotation.message_id, message_ids))
    if require_message:
        query = query.outerjoin(
            MessageVersion,
            MessageVersion.id == ConversationAnnotation.message_version_id,
        ).filter(
            ConversationAnnotation.message_id.is_not(None),
            or_(
                ConversationAnnotation.message_version_id.is_(None),
                MessageVersion.message_id == ConversationAnnotation.message_id,
            ),
        )
    for annotation in query.order_by(
        Message.order_key.asc(),
        ConversationAnnotation.start_block_index.asc(),
        ConversationAnnotation.start_offset.asc(),
        ConversationAnnotation.created_at.asc(),
    ).yield_per(100):
        yield _annotation_payload(annotation)


def _json_field(name: str, value: object, *, first: bool = False) -> Iterator[bytes]:
    if not first:
        yield b","
    yield json.dumps(name).encode("utf-8")
    yield b":"
    yield from _json_chunks(value)


def _compact_json_parts(value: object) -> Iterator[str]:
    # JSONEncoder.iterencode can still return an entire escaped message as one
    # token. Escape large strings piecewise *before* creating a UTF-8 copy.
    if isinstance(value, str):
        if len(value) <= _STREAM_CHUNK_BYTES // 8:
            yield json.encoder.encode_basestring(value)
        else:
            yield '"'
            for start in range(0, len(value), _STREAM_CHUNK_BYTES // 8):
                yield json.encoder.encode_basestring(value[start:start + _STREAM_CHUNK_BYTES // 8])[1:-1]
            yield '"'
    elif isinstance(value, dict):
        yield "{"
        for index, (key, item) in enumerate(value.items()):
            if index:
                yield ","
            # JSON columns and export records use string keys.
            yield from _compact_json_parts(key if isinstance(key, str) else json.dumps(key))
            yield ":"
            yield from _compact_json_parts(item)
        yield "}"
    elif isinstance(value, (list, tuple)):
        yield "["
        for index, item in enumerate(value):
            if index:
                yield ","
            yield from _compact_json_parts(item)
        yield "]"
    else:
        yield json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _json_chunks(
    value: object, *, target_size: int = _STREAM_CHUNK_BYTES, newline: bool = False, indent: int | None = None,
) -> Iterator[bytes]:
    if target_size < 1:
        raise ValueError("JSON chunk size must be positive.")
    parts = (_compact_json_parts(value) if indent is None else
             json.JSONEncoder(ensure_ascii=False, indent=indent).iterencode(value))
    buffer = bytearray()
    for part in parts:
        encoded = part.encode("utf-8")
        if len(buffer) + len(encoded) < target_size:
            buffer.extend(encoded)
            continue
        start = 0
        while start < len(encoded):
            stop = min(start + target_size - len(buffer), len(encoded))
            buffer.extend(encoded[start:stop])
            start = stop
            if len(buffer) == target_size:
                yield bytes(buffer)
                buffer.clear()
    if newline:
        buffer.append(10)
    if buffer:
        yield bytes(buffer)


def _validate_message_ids(db: Session, conversation_id: uuid.UUID, message_ids: list[uuid.UUID]) -> int:
    if message_ids:
        check_export_selection(db, _get_conversation(db, conversation_id).owner_user_id, message_ids)
    valid_count = _message_count(db, conversation_id, message_ids)
    if message_ids and valid_count != len(set(message_ids)):
        raise ExportError("Selected messages must still be available in the conversation.")
    return valid_count


def _message_count(db: Session, conversation_id: uuid.UUID, message_ids: list[uuid.UUID]) -> int:
    statement = select(func.count(Message.id)).join(MessageVersion, _current_version_match()).where(
        Message.conversation_id == conversation_id, Message.is_deleted.is_(False),
    )
    if message_ids:
        statement = statement.where(uuid_members(db, Message.id, message_ids))
    return int(db.scalar(statement) or 0)


def _get_conversation(db: Session, conversation_id: uuid.UUID) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None or conversation.deleted_at is not None:
        raise ExportError("Conversation not found.", HTTPStatus.NOT_FOUND)
    return conversation


def _legacy_message_query(
    db: Session,
    conversation_id: uuid.UUID,
    message_ids: list[uuid.UUID],
):
    query = (
        db.query(Message, MessageVersion)
        .options(defer(MessageVersion.blocks))
        .join(MessageVersion, _current_version_match())
        .filter(Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
    )
    if message_ids:
        query = query.filter(uuid_members(db, Message.id, message_ids))
    return query.order_by(Message.order_key.asc())


def _iter_legacy_message_rows(
    db: Session, conversation_id: uuid.UUID, message_ids: list[uuid.UUID],
) -> Iterator[tuple[Message, MessageVersion]]:
    yield from _legacy_message_query(db, conversation_id, message_ids).yield_per(1)


def _notebook_row(db: Session, conversation: Conversation) -> ConversationNotebook | None:
    return db.query(ConversationNotebook).filter(
        ConversationNotebook.conversation_id == conversation.id,
        ConversationNotebook.subject_key == _subject_key_for_conversation(conversation),
        ConversationNotebook.is_conflict.is_(False),
    ).order_by(ConversationNotebook.created_at.asc()).first()


def _annotation_payload(annotation: ConversationAnnotation) -> dict:
    return {
        "id": str(annotation.id),
        "message_id": str(annotation.message_id) if annotation.message_id else None,
        "message_version_id": str(annotation.message_version_id) if annotation.message_version_id else None,
        "annotation_type": annotation.annotation_type,
        "color": annotation.color,
        "start_block_index": annotation.start_block_index,
        "start_offset": annotation.start_offset,
        "end_block_index": annotation.end_block_index,
        "end_offset": annotation.end_offset,
        "quote": annotation.quote,
        "prefix": annotation.prefix,
        "suffix": annotation.suffix,
        "comment_markdown": annotation.comment_markdown,
        "anchor_status": annotation.anchor_status,
        "revision": annotation.revision,
    }


def _notebook_payload(notebook: ConversationNotebook) -> dict:
    return {
        "id": str(notebook.id),
        "title": notebook.title,
        "blocks": notebook.blocks,
        "revision": notebook.revision,
    }


def _markdown_blocks(db: Session, version: MessageVersion) -> str:
    blocks = (
        db.query(RenderBlock.block_type, RenderBlock.plain_text, RenderBlock.data)
        .filter(RenderBlock.message_version_id == version.id)
        .order_by(RenderBlock.block_index.asc())
        .yield_per(16)
    )
    parts: list[str] = []
    for block in blocks:
        if block.block_type == "heading":
            level = int(block.data.get("level", 2)) if isinstance(block.data, dict) else 2
            parts.append(f"{'#' * max(1, min(level, 6))} {block.plain_text or block.data.get('title', '')}")
        elif block.block_type == "code":
            language = str(block.data.get("language", "")) if isinstance(block.data, dict) else ""
            code = str(block.data.get("code", block.plain_text or "")) if isinstance(block.data, dict) else block.plain_text or ""
            parts.append(f"```{language}\n{code}\n```")
        else:
            text = block.plain_text or (str(block.data.get("text", "")) if isinstance(block.data, dict) else "")
            if text:
                parts.append(text)
    return "\n\n".join(parts).strip()


def _message_payload(db: Session, message: Message, version: MessageVersion, include_versions: bool) -> dict:
    payload = {
        "id": str(message.id),
        "role": message.role,
        "order_key": message.order_key,
        "turn_index": message.turn_index,
        "created_at": _dt(message.created_at),
        "current_version": _version_payload(db, version),
    }
    if include_versions:
        payload["versions"] = [
            _version_payload(db, row)
            for row in (
                db.query(MessageVersion)
                .filter(MessageVersion.message_id == message.id)
                .order_by(MessageVersion.version_number.asc())
                .all()
            )
        ]
    return payload


def _version_payload(db: Session, version: MessageVersion) -> dict:
    blocks = (
        db.query(RenderBlock)
        .filter(RenderBlock.message_version_id == version.id)
        .order_by(RenderBlock.block_index.asc())
        .all()
    )
    return {
        "id": str(version.id),
        "version_number": version.version_number,
        "plain_text": version.plain_text,
        "display_text": version.display_text,
        "blocks": [
            {
                "block_index": block.block_index,
                "block_type": block.block_type,
                "plain_text": block.plain_text,
                "data": block.data,
                "char_count": block.char_count,
                "collapsed_by_default": block.collapsed_by_default,
                "render_priority": block.render_priority,
            }
            for block in blocks
        ],
        "edit_type": version.edit_type,
        "edit_reason": version.edit_reason,
        "created_at": _dt(version.created_at),
        "created_by": version.created_by,
        "based_on_version_id": str(version.based_on_version_id) if version.based_on_version_id else None,
        "content_hash": version.content_hash,
    }


def _write_export_event(db: Session, conversation_id: uuid.UUID, options: ExportOptions, message_count: int) -> None:
    db.add(
        ConversationEvent(
            id=uuid.uuid4(),
            conversation_id=conversation_id,
            event_type="conversation_exported",
            payload={
                "format": options.format,
                "message_count": message_count,
                "include_metadata": options.include_metadata,
                "include_toc": options.include_toc,
                "include_versions": options.include_versions,
            },
            created_by="system",
        )
    )


def _safe_filename(value: str) -> str:
    safe = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "-", value)
    safe = re.sub(r"\s+", " ", safe).strip(" .-")[:120]
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if not safe or safe.upper() in reserved or safe in {".", ".."}:
        return "conversation"
    return safe


def _dt(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)
