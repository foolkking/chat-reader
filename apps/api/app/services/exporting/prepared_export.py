"""Prepare direct downloads from one snapshot, without holding it for the client."""
from collections.abc import Iterator
from contextlib import closing, contextmanager
from tempfile import SpooledTemporaryFile
from typing import BinaryIO
from uuid import UUID
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from app.core.compact import current_workspace
from app.schemas.export import ExportOptions, StreamingExportResult
from app.services.exporting.archive_transaction import archive_read_snapshot
from app.services.exporting.selection_scope import uuid_members
from app.services.exporting.export_service import (
    ExportError,
    _checked_message_count,
    _iter_content_chunks,
    _message_count_statement,
    _STREAM_CHUNK_BYTES,
    _write_export_event,
    export_conversation_canjson_v2,
    export_conversation_canonical_json,
    export_conversation_markdown_streaming,
    export_conversation_markdown_v2,
    _get_conversation, _safe_filename, _subject_key_for_conversation,
)


@contextmanager
def _preparation_workspace():
    # Only the combined low-memory launcher shares space with a scan process.
    # Queue before opening a snapshot and release before serving a slow client.
    guard = current_workspace.get()
    if guard is None:
        yield
        return
    if guard.web_drain is not None:
        guard.web_drain.set()
    if not guard.acquire(timeout=8):
        raise ExportError("The server is busy preparing another task. Please retry the download.", 503)
    try:
        yield
    finally:
        guard.release()


class PreparedExportContent(Iterator[bytes]):
    def __init__(self, stream: BinaryIO, size: int):
        self.stream = stream
        self.size = size

    @property
    def inline(self) -> bool:
        # Only a completed, unrolled, single-chunk spool is safe on the event loop.
        # Unknown file implementations use the normal threaded path.
        return self.size <= _STREAM_CHUNK_BYTES and getattr(self.stream, "_rolled", True) is False

    def __next__(self) -> bytes:
        if self.stream.closed:
            raise StopIteration
        chunk = self.stream.read(_STREAM_CHUNK_BYTES)
        if not chunk:
            self.close()
            raise StopIteration
        return chunk

    def close(self) -> None:
        self.stream.close()


def prepare_annotation_export(db: Session, conversation_id: UUID, *, annotation_ids=None, scope="all", locale="zh-CN", readable=False) -> StreamingExportResult:
    from app.services.processing_quotas import get_settings
    from app.services.exporting.annotation_document import annotation_query, iter_document, annotation_record, readable_header, readable_entry
    from app.models.annotation import ConversationAnnotation
    stream = SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")
    try:
        with _preparation_workspace(), archive_read_snapshot(db) as snapshot:
            conversation = _get_conversation(snapshot, conversation_id)
            query = annotation_query(snapshot, conversation_id, _subject_key_for_conversation(conversation))
            if annotation_ids is not None:
                query = query.filter(uuid_members(snapshot, ConversationAnnotation.id, annotation_ids))
            count = query.order_by(None).count()
            if annotation_ids is not None and count != len(set(annotation_ids)):
                raise ExportError("Some selected annotations are no longer available. Refresh the selection.", 409)
            filename = f"{_safe_filename(conversation.display_title or conversation.title)}--annotations.md"
            def chunks():
                if not readable:
                    yield from iter_document(query, title=conversation.display_title or conversation.title,
                                             exported_at=datetime.now(timezone.utc), scope="all_non_deleted_annotations")
                    return
                yield readable_header(conversation.display_title or conversation.title, datetime.now(timezone.utc),
                                      count, scope=scope, zh=locale == "zh-CN")
                for ordinal, row in enumerate(query.yield_per(1), 1):
                    yield readable_entry(annotation_record(*row), ordinal, zh=locale == "zh-CN",
                                         source_base=get_settings().public_web_base_url)
            with closing(_iter_content_chunks(chunks())) as source:
                for chunk in source:
                    if stream.tell() + len(chunk) > get_settings().bundle_max_expanded_bytes:
                        raise ExportError("Annotation export exceeds the download size limit.", 413)
                    stream.write(chunk)
        size = stream.tell()
        stream.seek(0)
        return StreamingExportResult(content=PreparedExportContent(stream, size),
            media_type="text/markdown; charset=utf-8", filename=filename, message_count=count)
    except BaseException as exc:
        stream.close()
        if isinstance(exc, OSError):
            raise ExportError("The download could not be prepared. Please try again.", 503) from exc
        raise


@contextmanager
def _direct_snapshot(db, conversation_id, scope, options):
    with archive_read_snapshot(db) as snapshot:
        if scope is None:
            yield snapshot
            return
        from app.models.administration import InstanceFeaturePolicy
        from app.models.conversation import Conversation
        from app.models.support_request import UserLimitOverride
        from app.services.feature_policies import resolve_policy
        from app.services.processing_quotas import processing_values

        # The legacy owner can read unowned conversations. Always attach
        # limits to the authenticated account, not to a nullable source row.
        columns = [Conversation.id, Conversation.owner_user_id, Conversation.deleted_at,
                   Conversation.display_title, Conversation.title, Conversation.source_type,
                   Conversation.source_profile, Conversation.created_at, Conversation.updated_at]
        if options.include_description:
            columns.append(Conversation.description_markdown)
        query = select(Conversation, InstanceFeaturePolicy, UserLimitOverride)
        # Use canonical current versions, never the denormalized conversation
        # count. A correlated subquery runs only for the authorized row.
        transaction = snapshot.info.get("archive_read_transaction")
        count_markdown = transaction is not None and options.format == "markdown_v2" and not options.message_ids
        if count_markdown:
            query = query.add_columns(_message_count_statement(Conversation.id).correlate(Conversation).scalar_subquery())
        row = snapshot.execute(
            query
            .select_from(Conversation)
            .options(load_only(*columns))
            .outerjoin(InstanceFeaturePolicy, InstanceFeaturePolicy.id == 1)
            .outerjoin(UserLimitOverride, UserLimitOverride.user_id == scope.owner_user_id)
            .where(Conversation.id == conversation_id, Conversation.deleted_at.is_(None),
                   scope.predicate(Conversation))
        ).one_or_none()
        if row is None:
            raise ExportError("Conversation not found.", 404)
        if count_markdown:
            snapshot.info["direct_markdown_count"] = (conversation_id, transaction, _checked_message_count(row[3]))
        # Keep the authorized conversation in the identity map for the serializer.
        with processing_values(resolve_policy(row[1], row[2])):
            yield snapshot


def prepare_direct_export(db: Session, conversation_id: UUID, options: ExportOptions, *, scope=None) -> StreamingExportResult:
    from app.services.processing_quotas import get_settings
    exporters = {
        "markdown": export_conversation_markdown_streaming,
        "markdown_v2": export_conversation_markdown_v2,
        "canonical_json": export_conversation_canonical_json,
        "canjson_v2": export_conversation_canjson_v2,
    }
    exporter = exporters.get(options.format)
    if exporter is None:
        raise ExportError("Unsupported export format.")
    # Large responses spill to a private, automatically removed temporary file.
    # TEMP/TMP selects the task directory in local tests; no canonical file is used.
    stream = None
    try:
        stream = SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")
        with _preparation_workspace(), _direct_snapshot(db, conversation_id, scope, options) as snapshot:
            settings = get_settings()
            maximum = (settings.bundle_max_compressed_bytes if options.compression == "gzip"
                       else settings.bundle_max_expanded_bytes)
            # All HTTP routes supply a scope. Only the internal, unscoped
            # compatibility reader can recover the remaining healthy messages.
            result = exporter(
                snapshot, conversation_id, options, record_event=False, require_complete=scope is not None,
                quota_owner_id=scope.owner_user_id if scope is not None else None,
            )
            with closing(_iter_content_chunks(result.content)) as chunks:
                for chunk in chunks:
                    if stream.tell() + len(chunk) > maximum:
                        raise ExportError("Export exceeds the download size limit. Use a smaller selection.", 413)
                    stream.write(chunk)
        size = stream.tell()
        stream.seek(0)
        _write_export_event(db, conversation_id, options, result.message_count)
        return StreamingExportResult(
            content=PreparedExportContent(stream, size),
            media_type=result.media_type,
            filename=result.filename,
            message_count=result.message_count,
        )
    except BaseException as exc:
        if stream is not None:
            stream.close()
        if isinstance(exc, OSError):
            raise ExportError("The download could not be prepared. Please try again.", 503) from exc
        raise
