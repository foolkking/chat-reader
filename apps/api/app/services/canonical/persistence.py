from __future__ import annotations

import hashlib
import re
import uuid
import zipfile
from contextlib import ExitStack, closing, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, TypeVar

from sqlalchemy import insert, text, tuple_
from sqlalchemy.orm import Session

from app.services.processing_quotas import get_settings
from app.services.account_storage import StorageExceeded
from app.services.canonical.import_capacity import check_new_conversation, message_bytes
from app.models.conversation import Conversation
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.annotation import ConversationAnnotation, ConversationNotebook
from app.models.conversation_event import ConversationEvent
from app.models.import_record import ImportRecord, utc_now
from app.models.message import Message
from app.services.canonical.turns import count_turns
from app.models.message_version import MessageVersion
from app.models.project import Project
from app.models.render_block import RenderBlock
from app.models.source_artifact import SourceArtifact
from app.models.source_message_ref import SourceMessageRef
from app.services.canonical.block_builder import build_basic_render_blocks
from app.services.adaptive_import.archive_sources import archive_member_stream, archive_missing_member, verify_archive_sources
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.assets.asset_store import StagedAsset, get_asset_store
from app.services.assets.scanner import (
    AssetScanError,
    MimeDetector,
    scan_attachment,
    scan_status_allows_use,
)
from app.services.database.bulk_insert import insert_rows
from app.services.import_pipeline.canonical_draft import (
    BLOCK_BUILDER_VERSION,
    MARKDOWN_PARSER_VERSION,
    NORMALIZER_VERSION,
    PARSER_VERSION,
    SEARCH_DOCUMENT_VERSION,
    CanonicalDraftConversation,
    content_hash,
    normalize_text,
)
from app.services.import_pipeline.draft_store import ImportDraftError, iter_import_draft
from app.services.import_pipeline.commit_progress import CommitProgress
from app.services.uploads import UploadLimitError
from app.services.projects.project_service import add_conversation_to_project, ensure_default_project
from app.services.search.search_indexer import initial_index_content, rebuild_search_documents_for_conversation
from app.services.toc.toc_builder import rebuild_headings_for_conversation
from app.services.exporting.archive_transaction import track_archive_object
from app.services.ownership import OwnershipScope

if TYPE_CHECKING:
    from app.services.import_pipeline.official_json_parser import OfficialConversationResult

_FORMAT_EXPORTS = {
    # Lazy Python tooling exports only. The public API rejects retired single-chat archives.
    "CrArchiveError": "app.services.exporting.cr_archive",
    "import_cr_archive": "app.services.exporting.cr_archive",
    "align_exporter_sources": "app.services.import_pipeline.exporter_aligner",
    "parse_exporter_json": "app.services.import_pipeline.exporter_json_parser",
    "parse_exporter_markdown": "app.services.import_pipeline.exporter_markdown_parser",
    "OfficialConversationResult": "app.services.import_pipeline.official_json_parser",
    "parse_official_json": "app.services.import_pipeline.official_json_parser",
    "_extract_content": "app.services.import_pipeline.official_normalizer",
    "_metadata_preview": "app.services.import_pipeline.official_normalizer",
    "resolve_primary_path": "app.services.import_pipeline.official_primary_path",
}


def __getattr__(name: str):
    # Queue/lease reads and canonical drafts do not parse legacy source formats.
    if name in _FORMAT_EXPORTS:
        from importlib import import_module

        value = getattr(import_module(_FORMAT_EXPORTS[name]), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class CommitImportError(ValueError):
    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        self.code = code


class ImportExecutionBusy(CommitImportError):
    """The original transaction still owns this source; never mark it failed."""


def try_import_execution_lock(db: Session, import_id: uuid.UUID) -> bool:
    if db.get_bind().dialect.name != "postgresql":
        return True
    key = int.from_bytes(hashlib.sha256(b"chat-reader:canonical-import:" + import_id.bytes).digest()[:8], "big", signed=True)
    return bool(db.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key}).scalar())


T = TypeVar("T")


@dataclass(frozen=True)
class CommitImportResult:
    import_id: uuid.UUID
    status: str
    conversation_ids: list[uuid.UUID]
    conversation_count: int
    message_count: int
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PersistableMessage:
    role: str
    plain_text: str
    display_text: str
    order_key: str
    turn_index: int | None
    created_at: datetime | None
    content_hash: str
    edit_type: str
    warnings: list[str]
    source_json_index: int | None = None
    source_markdown_index: int | None = None
    source_conversation_id: str | None = None
    source_node_id: str | None = None
    source_message_id: str | None = None
    parent_node_id: str | None = None
    child_node_ids: list[str] = field(default_factory=list)
    is_primary_path: bool = True
    raw_metadata: dict = field(default_factory=dict)
    source_current_version_id: str | None = None
    versions: list["PersistableVersion"] = field(default_factory=list)
    author_label: str | None = None


@dataclass(frozen=True)
class PersistableVersion:
    source_id: str | None
    version_number: int
    plain_text: str
    display_text: str
    content_hash: str
    edit_type: str
    edit_reason: str | None
    created_at: datetime | None
    based_on_source_version_id: str | None


@dataclass(frozen=True)
class PersistableConversation:
    title: str
    display_title: str
    source_type: str
    source_profile: str
    external_source_id: str | None
    created_at: datetime | None
    updated_at: datetime | None
    imported_at: datetime
    first_user_message: str | None
    parser_version: str
    render_version: int
    content_hash: str | None
    sort_time: datetime | None
    alignment_status: str
    branch_count: int
    cleaned_thinking_summary_count: int
    warnings: list[str]
    messages: list[PersistableMessage]
    annotations: list[dict] = field(default_factory=list)
    notebooks: list[dict] = field(default_factory=list)
    source_refs: list[dict] = field(default_factory=list)
    attachments: list[dict] = field(default_factory=list)
    description_markdown: str | None = None
    context_restore: dict = field(default_factory=dict)
    stream_records: object | None = field(default=None, repr=False)
    minimum_message_bytes: int | None = field(default=None, repr=False, compare=False)


ProgressCallback = Callable[[str, int, int, int], None]


def commit_import_preview(
    import_id: uuid.UUID,
    db: Session,
    progress_callback: ProgressCallback | None = None,
) -> CommitImportResult:
    # Unlike a heartbeat, this lease lives for the entire canonical transaction
    # and is released by PostgreSQL on commit, rollback or connection loss.
    if not try_import_execution_lock(db, import_id):
        raise ImportExecutionBusy("This import is already being processed. Check its task status before retrying.")
    import_record = db.get(ImportRecord, import_id, populate_existing=True)
    if import_record is None:
        raise CommitImportError("Import record not found.")
    if import_record.committed_at is not None or import_record.status == "committed":
        raise CommitImportError("Import has already been committed.")
    if (import_record.analysis_summary or {}).get("append_only"):
        from app.services.selective_append import persist
        result = persist(db, import_record, progress_callback)
        _publish_committed_import(db, import_record)
        return result

    artifacts = (
        db.query(SourceArtifact)
        .filter(SourceArtifact.import_id == import_id)
        .order_by(SourceArtifact.created_at.asc())
        .all()
    )
    if not artifacts:
        raise CommitImportError("Import has no source artifacts to commit.")

    _report(progress_callback, "parsing", 3, 0, 0)
    verified_archive_sources: set[str] = set()
    worker = progress_callback if isinstance(progress_callback, CommitProgress) else None
    if import_record.draft_storage_uri:
        expected_conversations = int((import_record.draft_summary or {}).get("conversation_count") or 0)
        total_expected_messages = int((import_record.draft_summary or {}).get("message_count") or 0)
        if expected_conversations <= 0:
            raise CommitImportError("No supported canonical conversation could be built from this import.")

        def persistable_iterator():
            with closing(iter_import_draft(import_record, db=db, verified_archives=verified_archive_sources,
                                           progress=worker)) as drafts:
                for draft in drafts:
                    converted = _from_exporter_draft(draft)
                    del draft
                    yield converted
                    del converted

        persistable = persistable_iterator()
    else:
        legacy_persistable = _build_persistable_conversations(import_id, artifacts)
        if not legacy_persistable:
            raise CommitImportError("No supported canonical conversation could be built from this import.")
        expected_conversations = len(legacy_persistable)
        total_expected_messages = sum(len(draft.messages) for draft in legacy_persistable)
        persistable = iter(legacy_persistable)

    if worker and (import_record.draft_summary or {}).get("format_version") == 2:
        worker.checking_draft(0, total_expected_messages)
    else:
        _report(progress_callback, "persisting", 10, 0, total_expected_messages)

    conversation_ids: list[uuid.UUID] = []
    any_changed = False
    total_messages = 0
    all_warnings: list[str] = []
    atomic_zip_import = any(artifact.source_type == "adaptive_archive" for artifact in artifacts)
    from app.services.ownership import OwnershipScope, get_owned
    import_scope = OwnershipScope(import_record.owner_user_id, include_legacy_unowned=import_record.owner_user_id is None)
    # PostgreSQL starts a real transaction on the reads above. Python's legacy
    # SQLite transaction mode may not: its first SAVEPOINT could otherwise
    # commit a streamed conversation before a later draft error is discovered.
    # Keep the same outer-transaction guarantee in isolated SQLite regressions.
    connection = db.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")
    raw_project_id = ((import_record.analysis_summary or {}).get("commit_options") or {}).get("project_id")
    if raw_project_id:
        try:
            target_project_id = uuid.UUID(str(raw_project_id))
        except ValueError as exc:
            raise CommitImportError("The selected import project is invalid.") from exc
        target_project = get_owned(db, Project, target_project_id, import_scope)
        if target_project is None or target_project.is_archived:
            raise CommitImportError("The selected import project is no longer available. Choose another destination and retry.")
    else:
        target_project = ensure_default_project(db, import_scope)

    from app.services.adaptive_import.source_preview import event_sources
    attribution = event_sources(db, import_record, artifacts, expected_conversations)
    batch_attach = None
    try:
        for ordinal, conversation_draft in enumerate(persistable, 1):
            event_sources_for_draft = next(attribution, None)
            try:
                with db.begin_nested():
                    attach_project = changed = True
                    if (import_record.analysis_summary or {}).get("extension_device"):
                        from app.services.extension_import import persist
                        if expected_conversations != 1:
                            raise CommitImportError("One source conversation is required.")
                        conversation, attach_project, changed = persist(db, import_record, artifacts,
                            conversation_draft, progress_callback, verified_archive_sources)
                    else:
                        conversation = _persist_conversation(import_record, artifacts, conversation_draft, db,
                            progress_callback=progress_callback, processed_before=total_messages,
                            total_messages=total_expected_messages, verified_archive_sources=verified_archive_sources,
                            event_source_ids=event_sources_for_draft)
                    if attach_project and atomic_zip_import and expected_conversations > 1:
                        if batch_attach is None:
                            from app.services.projects.project_service import import_project_writer
                            batch_attach = import_project_writer(db, target_project.id, import_scope)
                        batch_attach(conversation)
                    elif attach_project:
                        add_conversation_to_project(db, target_project.id, conversation.id, added_by="system", ownership_scope=import_scope)
                    if (import_record.analysis_summary or {}).get("extension_result"):
                        from app.services.extension_results import snapshot_project
                        db.flush()
                        snapshot_project(db, import_record, conversation.id)
                    if changed:
                        any_changed = True
                        # Intermediate conversations still have more writes
                        # ahead. Only announce the final index phases once.
                        final_progress = progress_callback if ordinal == expected_conversations else None
                        finished = min(total_expected_messages, total_messages + len(conversation_draft.messages))
                        _report(final_progress, "headings", 78, finished, total_expected_messages)
                        # Check the newly written rows once instead of opening empty cursors for
                        # every document kind in a batch of short conversations.
                        initial = initial_index_content(db, conversation) if expected_conversations > 1 else None
                        if initial is None or initial.headings:
                            rebuild_headings_for_conversation(db, conversation.id)
                        _report(final_progress, "search", 88, finished, total_expected_messages)
                        on_indexed = None
                        if worker is not None and final_progress is not None:
                            def on_indexed(count):
                                worker.publish("search", 88, finished, total_expected_messages, (count, None))
                        rebuild_search_documents_for_conversation(
                            db, conversation.id, on_indexed=on_indexed, initial=initial,
                        )
                        conversation.status = "active"
                    db.flush()
                conversation_ids.append(conversation.id)
                total_messages += conversation.message_count
                all_warnings.extend(conversation_draft.warnings)
            except StorageExceeded:
                db.rollback()
                raise
            except Exception as exc:
                from app.services.task_errors import import_failure_from_exception
                failure_code = import_failure_from_exception(exc, stage="commit")["code"]
                if atomic_zip_import or conversation_draft.stream_records is not None or failure_code in {"UPLOAD_MEMORY_PRESSURE", "IMPORT_WORKSPACE_EXCEEDED",
                                    "UPLOAD_QUEUE_FULL", "UPLOAD_QUEUE_TIMEOUT", "IMPORT_STORAGE_FULL"} or isinstance(exc, ImportDraftError):
                    db.rollback()
                    raise CommitImportError("The bounded import could not be committed; no conversation was published.") from exc
                failure = f"Conversation {conversation_draft.title!r} failed canonical commit ({type(exc).__name__}: {str(exc)[:300]})."
                all_warnings.append(failure)
                if expected_conversations == 1:
                    raise CommitImportError(failure) from exc
            del conversation_draft
    except (ImportDraftError, UploadLimitError) as exc:
        db.rollback()
        raise CommitImportError(str(exc)) from exc
    finally:
        # An exception traceback may keep this frame (and its generator) alive.
        # Release the current draft's admission slot before propagating failure.
        close = getattr(persistable, "close", None)
        if close is not None:
            close()

    if not conversation_ids:
        raise CommitImportError("No conversation could be committed from this import.")
    if any_changed:
        _report(progress_callback, "committing" if worker else "search", 98, total_messages, total_expected_messages)

    import_record.conversation_id = conversation_ids[0] if conversation_ids else None
    import_record.status = "committed"
    import_record.phase = "completed"
    import_record.session_state = "COMPLETED"
    import_record.progress = 100
    import_record.processed_messages = total_messages
    import_record.total_messages = total_expected_messages
    import_record.committed_at = datetime.now(timezone.utc)
    import_record.completed_at = import_record.committed_at
    import_record.heartbeat_at = import_record.committed_at
    import_record.error_message = None
    committed_warnings = list(dict.fromkeys((import_record.warnings or []) + all_warnings))
    import_record.warnings = committed_warnings
    from app.services.adaptive_import.profile_access import grant_successful_import
    grant_successful_import(db, import_record)
    # Import provenance is operational state. Canonical attachment rows keep
    # their content-addressed assets but must not depend on the disposable
    # import-session lifecycle.
    from app.models.attachment import AssetObjectLease
    db.query(AssetObjectLease).filter(
        AssetObjectLease.holder_type == "import", AssetObjectLease.holder_id == str(import_id),
    ).delete(synchronize_session=False)
    db.query(Attachment).filter(Attachment.import_id == import_id).update(
        {Attachment.import_id: None}, synchronize_session=False,
    )
    _publish_committed_import(db, import_record)

    return CommitImportResult(
        import_id=import_id,
        status="committed",
        conversation_ids=conversation_ids,
        conversation_count=len(conversation_ids),
        message_count=total_messages,
        warnings=committed_warnings,
    )


def _publish_committed_import(db: Session, record: ImportRecord) -> None:
    """Publish the recovery receipt in the same snapshot as the conversation."""
    from app.core.config import get_settings
    from app.services.adaptive_import.source_cleanup import schedule_receipt

    import_id = record.id
    root = Path(get_settings().import_storage_dir).resolve()
    revision = schedule_receipt(record, root, reason="committed")
    db.commit()
    _cleanup_committed_import_sources(db, import_id, root, revision)


def _cleanup_committed_import_sources(db: Session, import_id: uuid.UUID, root: Path, revision: str) -> None:
    """Only remove files after commit. Maintenance can resume the same revision."""
    from app.services.adaptive_import.service import remove_session_files
    from app.services.adaptive_import.source_cleanup import finish_receipt

    finish_receipt(db.get_bind(), import_id, root, revision, remove_session_files)


def _build_persistable_conversations(import_id: uuid.UUID, artifacts: list[SourceArtifact]) -> list[PersistableConversation]:
    profiles = {artifact.source_profile for artifact in artifacts}
    if profiles & {"chatgpt_exporter_json", "chatgpt_exporter_markdown"}:
        return _build_exporter_conversations(import_id, artifacts)
    if profiles & {"official_conversations_json", "official_conversation_json"}:
        return _build_official_conversations(import_id, artifacts)
    return []


def _build_exporter_conversations(import_id: uuid.UUID, artifacts: list[SourceArtifact]) -> list[PersistableConversation]:
    from app.services.import_pipeline.exporter_aligner import align_exporter_sources
    from app.services.import_pipeline.exporter_json_parser import parse_exporter_json
    from app.services.import_pipeline.exporter_markdown_parser import parse_exporter_markdown

    json_artifact = next((artifact for artifact in artifacts if artifact.source_profile == "chatgpt_exporter_json"), None)
    markdown_artifact = next((artifact for artifact in artifacts if artifact.source_profile == "chatgpt_exporter_markdown"), None)
    json_result = parse_exporter_json(_read_artifact(import_id, json_artifact)) if json_artifact else None
    markdown_result = (
        parse_exporter_markdown(
            _read_artifact(import_id, markdown_artifact),
            json_result.messages if json_result is not None else None,
        )
        if markdown_artifact
        else None
    )
    alignment = align_exporter_sources(json_result, markdown_result)
    if alignment.conversation is None:
        return []
    return [_from_exporter_draft(alignment.conversation)]


def _from_exporter_draft(draft: CanonicalDraftConversation) -> PersistableConversation:
    if draft.stream_records is not None:
        from dataclasses import replace
        from app.services.import_pipeline.record_spool import MappedSequence
        from app.services.canonical.stream_persistence import conversation_hash
        header = _from_exporter_draft(replace(draft, messages=[], stream_records=None))
        def convert(message):
            return _from_exporter_draft(replace(draft, messages=[message], stream_records=None,
                                               source_refs=[], attachments=[], annotations=[], notebooks=[])).messages[0]
        from app.services.processing_quotas import capacity_mode

        minimum = 0

        def measured():
            nonlocal minimum
            rewrites = bool(draft.attachments)
            for message in draft.messages:
                minimum += message_bytes(message, rewrites=rewrites)
                yield message

        measure = capacity_mode()
        digest = conversation_hash(measured() if measure else draft.messages)
        return replace(header, messages=MappedSequence(draft.messages, convert),
                       content_hash=digest, stream_records=draft.stream_records,
                       minimum_message_bytes=minimum if measure else None)
    messages = [
        PersistableMessage(
            role=message.role,
            plain_text=message.plain_text,
            display_text=message.display_text,
            order_key=message.order_key,
            turn_index=message.turn_index,
            created_at=_parse_datetime(message.created_at),
            content_hash=message.content_hash,
            edit_type=message.edit_type,
            warnings=message.warnings,
            source_json_index=message.source_json_index,
            source_markdown_index=message.source_markdown_index,
            raw_metadata={"display_source": message.display_source},
            source_message_id=message.source_message_id,
            source_current_version_id=message.source_current_version_id,
            author_label=message.author_label,
            versions=[
                PersistableVersion(
                    source_id=version.source_id,
                    version_number=version.version_number,
                    plain_text=version.plain_text,
                    display_text=version.display_text,
                    content_hash=version.content_hash,
                    edit_type=version.edit_type,
                    edit_reason=version.edit_reason,
                    created_at=_parse_datetime(version.created_at),
                    based_on_source_version_id=version.based_on_source_version_id,
                )
                for version in message.versions
            ],
        )
        for message in draft.messages
    ]
    return PersistableConversation(
        title=draft.title,
        display_title=draft.display_title,
        source_type=draft.source_type,
        source_profile=draft.source_profile,
        external_source_id=draft.external_source_id,
        created_at=_parse_datetime(draft.created_at),
        updated_at=_parse_datetime(draft.updated_at),
        imported_at=_parse_datetime(draft.imported_at) or datetime.now(timezone.utc),
        first_user_message=draft.first_user_message,
        parser_version=draft.parser_version,
        render_version=draft.render_version,
        content_hash=content_hash("\n".join(message.plain_text for message in draft.messages)),
        sort_time=_parse_datetime(draft.updated_at) or _parse_datetime(draft.created_at),
        alignment_status=draft.alignment_status,
        branch_count=0,
        cleaned_thinking_summary_count=draft.cleaned_thinking_summary_count,
        warnings=draft.warnings,
        messages=messages,
        annotations=draft.annotations,
        notebooks=draft.notebooks,
        source_refs=draft.source_refs,
        attachments=draft.attachments,
        description_markdown=draft.description_markdown,
        context_restore=draft.context_restore,
    )


def _build_official_conversations(import_id: uuid.UUID, artifacts: list[SourceArtifact]) -> list[PersistableConversation]:
    official_artifact = next(
        (
            artifact
            for artifact in artifacts
            if artifact.source_profile in {"official_conversations_json", "official_conversation_json"}
        ),
        None,
    )
    if official_artifact is None:
        return []
    from app.services.import_pipeline.official_json_parser import parse_official_json

    parse_result = parse_official_json(_read_artifact(import_id, official_artifact))
    return [_from_official_conversation(conversation, parse_result.source_profile) for conversation in parse_result.conversations]


def _from_official_conversation(
    conversation: OfficialConversationResult,
    source_profile: str,
) -> PersistableConversation:
    from app.services.import_pipeline.official_normalizer import _extract_content, _metadata_preview
    from app.services.import_pipeline.official_primary_path import resolve_primary_path

    primary = resolve_primary_path(conversation.mapping, conversation.current_node)
    messages: list[PersistableMessage] = []
    turn_index = 0
    warnings = list(conversation.warnings) + list(primary.warnings)

    for node_id in primary.primary_message_node_ids:
        node = conversation.mapping.get(node_id, {})
        message = node.get("message") if isinstance(node, dict) else {}
        if not isinstance(message, dict):
            continue
        role = _map_official_role(message.get("author", {}).get("role") if isinstance(message.get("author"), dict) else None)
        if role == "user":
            turn_index += 1
        text, content_warnings = _extract_content(message.get("content"))
        if not normalize_text(text):
            warnings.append(f"Filtered empty official message node {node_id}.")
            continue
        metadata_preview = _metadata_preview(message.get("metadata"))
        messages.append(
            PersistableMessage(
                role=role,
                plain_text=text,
                display_text=text,
                order_key=f"{len(messages) + 1:06d}",
                turn_index=turn_index if role in {"user", "assistant"} else None,
                created_at=_parse_datetime(message.get("create_time")),
                content_hash=content_hash(text),
                edit_type="imported",
                warnings=content_warnings,
                source_conversation_id=conversation.external_conversation_id,
                source_node_id=node_id,
                source_message_id=str(message.get("id")) if message.get("id") is not None else None,
                parent_node_id=str(node.get("parent")) if isinstance(node, dict) and node.get("parent") is not None else None,
                child_node_ids=[str(child) for child in node.get("children", [])] if isinstance(node, dict) and isinstance(node.get("children"), list) else [],
                is_primary_path=True,
                raw_metadata=metadata_preview,
            )
        )

    first_user_message = next((message.plain_text for message in messages if message.role == "user"), None)
    return PersistableConversation(
        title=conversation.title,
        display_title=conversation.title,
        source_type="official_chatgpt_export" if source_profile == "official_conversations_json" else "official_chatgpt_conversation",
        source_profile=source_profile,
        external_source_id=conversation.external_conversation_id,
        created_at=_parse_datetime(conversation.create_time),
        updated_at=_parse_datetime(conversation.update_time),
        imported_at=datetime.now(timezone.utc),
        first_user_message=first_user_message,
        parser_version=PARSER_VERSION,
        render_version=1,
        content_hash=content_hash("\n".join(message.plain_text for message in messages)),
        sort_time=_parse_datetime(conversation.update_time) or _parse_datetime(conversation.create_time),
        alignment_status="official_primary_path",
        branch_count=primary.branch_count,
        cleaned_thinking_summary_count=0,
        warnings=warnings,
        messages=messages,
    )


def _persistence_progress(callback, draft, before, total):
    """Share this conversation's 10–75% interval across flushed rows."""
    if callback is None or not draft.attachments or total <= 0:
        return None, callback
    from app.services.import_pipeline.record_spool import RecordSpool
    # A verified attachment spool holds only objects. Legacy inline lists
    # may contain references too, which are saved alongside their messages.
    attachments = (len(draft.attachments) if isinstance(draft.attachments, RecordSpool) else
                   sum(isinstance(row, dict) and row.get("record_type") == "attachment" for row in draft.attachments))
    if not attachments:
        return None, callback
    messages = len(draft.messages)
    start = 10 + round(65 * before / total)
    end = min(75, 10 + round(65 * (before + messages) / total))

    def percent(units):
        return start + (end - start) * units // (attachments + messages)

    def on_attachments(completed):
        if isinstance(callback, CommitProgress):
            callback.publish("saving_attachments", percent(completed), before, total, (completed, attachments))
        else:
            _report(callback, "persisting", percent(completed), before, total)

    def on_messages(_phase, _percent, processed, _total):
        _report(callback, "persisting", percent(attachments + processed - before), processed, total)

    if isinstance(callback, CommitProgress):
        on_attachments(0)
    return on_attachments, on_messages


def _persist_conversation(
    import_record: ImportRecord,
    artifacts: list[SourceArtifact],
    draft: PersistableConversation,
    db: Session,
    *,
    progress_callback: ProgressCallback | None = None,
    processed_before: int = 0,
    total_messages: int = 0,
    verified_archive_sources: set[str] | None = None,
    event_source_ids: list[str] | None = None,
) -> Conversation:
    if verified_archive_sources is None:
        verified_archive_sources = set()
    if not verified_archive_sources and any(
        artifact.source_type == "adaptive_archive" for artifact in artifacts
    ):
        # Draft iteration has already entered the real admission lane. Verify
        # all original ZIPs before the first canonical write, and share this
        # proof across their conversations and attachment streaming checks.
        verify_archive_sources(import_record, verified_archive_sources)
    conversation = Conversation(
        id=uuid.uuid4(),
        owner_user_id=import_record.owner_user_id,
        title=draft.title,
        display_title=draft.display_title,
        description_markdown=draft.description_markdown,
        source_type=draft.source_type,
        source_profile=draft.source_profile,
        external_source_id=draft.external_source_id,
        status="importing",
        created_at=draft.created_at,
        updated_at=draft.updated_at,
        imported_at=draft.imported_at,
        message_count=len(draft.messages),
        # The streaming writer counts while consuming each spool record.
        turn_count=0 if draft.stream_records is not None else count_turns(draft.messages),
        first_user_message=draft.first_user_message,
        parser_version=draft.parser_version,
        render_version=draft.render_version,
        content_hash=draft.content_hash,
        sort_time=draft.sort_time,
    )
    # Rank allocation takes the account directory lock. Acquire it AFTER writing
    # the private body, before publication, rather than serializing both writers
    # for the entire conversation. No intermediate commit is introduced.
    from app.services.execution_control import shared_parser_allowed
    defer_order = shared_parser_allowed() and db.get_bind().dialect.name == "postgresql"
    conversation._defer_plugin_order = defer_order
    db.add(conversation)
    db.flush()
    check_new_conversation(db, import_record, draft, verified_archive_sources)

    attachment_progress, message_progress = _persistence_progress(
        progress_callback, draft, processed_before, total_messages,
    )
    if draft.stream_records is not None:
        from app.services.adaptive_import.append_scratch import attachment_ids
        from app.services.canonical.stream_persistence import persist_stream_messages
        from app.services.import_pipeline.record_spool import RecordSpool

        ids = (attachment_ids(draft.attachments.path.parent)
               if isinstance(draft.attachments, RecordSpool) else nullcontext({}))
        with ids as attachment_map:
            _persist_canjson_attachments(
                db, import_record, conversation, draft, verified_archives=verified_archive_sources,
                mapping=attachment_map, on_batch=attachment_progress,
            )
            persist_stream_messages(db, conversation, draft, attachment_map,
                                    message_progress, processed_before, total_messages)
    else:
        attachment_map = _persist_canjson_attachments(
            db, import_record, conversation, draft, verified_archives=verified_archive_sources,
            on_batch=attachment_progress,
        )
        persistable_messages = _rewrite_persistable_attachment_ids(draft.messages, attachment_map)
        identity_map = _persist_messages(
            conversation,
            persistable_messages,
            db,
            preserved_source_message_ids={
                str(ref.get("message_id"))
                for ref in draft.source_refs
                if isinstance(ref, dict) and ref.get("message_id")
            },
            progress_callback=message_progress,
            processed_before=processed_before,
            total_messages=total_messages,
        )
        _persist_canjson_private_content(db, conversation, draft, identity_map, attachment_map)
    if draft.context_restore:
        from app.services.adaptive_import.context_archive import restore_files
        restore_files(db, import_record, conversation, draft.context_restore)

    event_payload = {
        "import_id": str(import_record.id),
        "source_profile": draft.source_profile,
        "source_artifact_ids": event_source_ids if event_source_ids is not None else [str(artifact.id) for artifact in artifacts],
        "message_count": len(draft.messages),
        "alignment_status": draft.alignment_status,
        "branch_count": draft.branch_count,
        "cleaned_thinking_summary_count": draft.cleaned_thinking_summary_count,
    }
    db.add(
        ConversationEvent(
            id=uuid.uuid4(),
            conversation_id=conversation.id,
            event_type="conversation_imported",
            payload=event_payload,
            created_by="system",
        )
    )
    if defer_order:
        from app.models.conversation import allocate_manual_position
        allocate_manual_position(db.connection(), conversation, publishing=True)
        conversation._defer_plugin_order = False
    return conversation


def _persist_messages(
    conversation: Conversation,
    drafts: list[PersistableMessage],
    db: Session,
    *,
    preserved_source_message_ids: set[str] | None = None,
    reserved_ids: dict[str, tuple[uuid.UUID, dict[str, uuid.UUID]]] | None = None,
    progress_callback: ProgressCallback | None = None,
    processed_before: int = 0,
    total_messages: int = 0,
) -> dict[str, tuple[uuid.UUID, dict[str, uuid.UUID]]]:
    preserved_source_message_ids = preserved_source_message_ids or set()
    completed = 0
    identity_map: dict[str, tuple[uuid.UUID, dict[str, uuid.UUID]]] = {}
    for batch in _batches(drafts, 25):
        message_rows: list[dict] = []
        version_rows: list[dict] = []
        block_rows: list[dict] = []
        source_ref_rows: list[dict] = []

        for draft in batch:
            reserved = reserved_ids[draft.source_message_id] if reserved_ids is not None else None
            message_id = reserved[0] if reserved else uuid.uuid4()
            version_drafts = draft.versions or [
                PersistableVersion(
                    source_id=draft.source_current_version_id,
                    version_number=1,
                    plain_text=draft.plain_text,
                    display_text=draft.display_text,
                    content_hash=draft.content_hash,
                    edit_type=draft.edit_type,
                    edit_reason=None,
                    created_at=None,
                    based_on_source_version_id=None,
                )
            ]
            version_ids = reserved[1] if reserved else {
                version.source_id or f"version-{index}": uuid.uuid4() for index, version in enumerate(version_drafts)
            }
            current_source_id = draft.source_current_version_id
            current_index = next(
                (index for index, version in enumerate(version_drafts) if current_source_id and version.source_id == current_source_id),
                len(version_drafts) - 1,
            )
            current_version_draft = version_drafts[current_index]
            current_key = current_version_draft.source_id or f"version-{current_index}"
            current_version_id = version_ids[current_key]
            if draft.source_message_id:
                identity_map[draft.source_message_id] = (message_id, dict(version_ids))
            block_count = 0
            for version_index, version in enumerate(version_drafts):
                version_key = version.source_id or f"version-{version_index}"
                version_id = version_ids[version_key]
                based_on_id = version_ids.get(version.based_on_source_version_id or "")
                version_rows.append(
                    {
                        "id": version_id,
                        "message_id": message_id,
                        "version_number": version.version_number,
                        "plain_text": version.plain_text,
                        "display_text": version.display_text,
                        "blocks": [],
                        "edit_type": version.edit_type,
                        "edit_reason": version.edit_reason,
                        "created_at": version.created_at or datetime.now(timezone.utc),
                        "created_by": "import",
                        "based_on_version_id": based_on_id,
                        "content_hash": version.content_hash,
                        "normalizer_version": NORMALIZER_VERSION,
                        "markdown_parser_version": MARKDOWN_PARSER_VERSION,
                        "block_builder_version": BLOCK_BUILDER_VERSION,
                        "search_document_version": SEARCH_DOCUMENT_VERSION,
                    }
                )
                version_blocks = build_basic_render_blocks(version.display_text)
                if version_index == current_index:
                    block_count = len(version_blocks)
                block_rows.extend(
                    {
                        "id": uuid.uuid4(),
                        "message_version_id": version_id,
                        "block_index": block_index,
                        "block_type": block.block_type,
                        "plain_text": block.plain_text,
                        "data": block.data,
                        "char_count": block.char_count,
                        "collapsed_by_default": block.collapsed_by_default,
                        "render_priority": block.render_priority,
                    }
                    for block_index, block in enumerate(version_blocks)
                )
            char_count = len(current_version_draft.display_text)
            message_rows.append(
                {
                    "id": message_id,
                    "conversation_id": conversation.id,
                    "role": draft.role,
                    "author_label": draft.author_label,
                    "order_key": draft.order_key,
                    "turn_index": draft.turn_index,
                    "created_at": draft.created_at,
                    "created_in_system_at": utc_now(),
                    "is_deleted": False,
                    "current_version_id": current_version_id,
                    "created_by": "import",
                    "source_type": "import",
                    "content_hash": current_version_draft.content_hash,
                    "block_count": block_count,
                    "char_count": char_count,
                    "is_heavy": char_count > 12000 or block_count > 80,
                }
            )
            if not draft.source_message_id or draft.source_message_id not in preserved_source_message_ids:
                source_ref_rows.append(_default_source_ref(conversation, draft, message_id))

        # The parent conversation has already been flushed. COPY runs on the
        # same transaction, bypassing Python column defaults, so provide those
        # explicitly and publish parents before their versions and references.
        insert_rows(db, Message, message_rows)
        insert_rows(db, MessageVersion, version_rows)
        for block_batch in _batches(block_rows, 500):
            insert_rows(db, RenderBlock, block_batch)
        if source_ref_rows:
            insert_rows(db, SourceMessageRef, source_ref_rows)
        completed += len(batch)
        processed = processed_before + completed
        progress = 10 + round(65 * processed / max(total_messages, 1))
        _report(progress_callback, "persisting", min(progress, 75), processed, total_messages)
    return identity_map


def _default_source_ref(conversation, draft, message_id):
    """Identical origin metadata for bulk and message-level canonical writers."""
    return {
        "id": uuid.uuid4(), "message_id": message_id,
        "source_type": conversation.source_type, "source_profile": conversation.source_profile,
        "source_conversation_id": draft.source_conversation_id or conversation.external_source_id,
        "source_node_id": draft.source_node_id, "source_message_id": draft.source_message_id,
        "source_json_index": draft.source_json_index, "source_markdown_index": draft.source_markdown_index,
        "parent_node_id": draft.parent_node_id, "child_node_ids": draft.child_node_ids,
        "is_primary_path": draft.is_primary_path,
        "raw_metadata": {"warnings": draft.warnings, **draft.raw_metadata},
        "created_at": utc_now(),
    }


def _persist_canjson_private_content(
    db: Session,
    conversation: Conversation,
    draft: PersistableConversation,
    identity_map: dict[str, tuple[uuid.UUID, dict[str, uuid.UUID]]],
    attachment_map: dict[str, uuid.UUID],
    *,
    annotation_id_map: dict[str, uuid.UUID] | None = None,
) -> None:
    subject_key = str(conversation.owner_user_id) if conversation.owner_user_id else "local:default"
    _persist_canjson_source_refs(db, draft, identity_map)
    _persist_canjson_attachment_refs(db, draft, identity_map, attachment_map)
    annotation_ids = annotation_id_map if annotation_id_map is not None else {}
    for raw in draft.annotations:
        if not isinstance(raw, dict):
            continue
        source_message_id = str(raw.get("message_id") or "")
        mapped = identity_map.get(source_message_id)
        if mapped is None and not (draft.context_restore and raw.get("message_id") is None):
            continue
        source_annotation_id = str(raw.get("id") or uuid.uuid4())
        annotation_id = uuid.uuid4()
        annotation_ids[source_annotation_id] = annotation_id
        source_version_id = str(raw.get("version_id") or raw.get("message_version_id") or "")
        mapped_version_id = mapped[1].get(source_version_id) if mapped else None
        status = str(raw.get("anchor_status") or "valid")
        status = {"active": "valid", "relocated": "remapped", "stale": "needs_review"}.get(status, status)
        if status not in {"valid", "remapped", "orphaned", "needs_review"}:
            status = "needs_review"
        db.add(
            ConversationAnnotation(
                id=annotation_id,
                subject_key=subject_key,
                conversation_id=conversation.id,
                message_id=mapped[0] if mapped else None,
                message_version_id=mapped_version_id,
                annotation_type=str(raw.get("annotation_type") or "highlight"),
                color=raw.get("color"),
                start_block_index=raw.get("start_block_index"),
                start_offset=raw.get("start_offset"),
                end_block_index=raw.get("end_block_index"),
                end_offset=raw.get("end_offset"),
                quote=raw.get("quoted_text") or raw.get("quote"),
                prefix=raw.get("prefix") or raw.get("before_context"),
                suffix=raw.get("suffix") or raw.get("after_context"),
                comment_markdown=str(raw.get("comment_markdown") or ""),
                anchor_status=status,
                revision=1,
                metadata_={**(raw.get("metadata") if isinstance(raw.get("metadata"), dict) and draft.context_restore else {}),
                           "source_annotation_id": source_annotation_id},
            )
        )

    for raw in draft.notebooks:
        if not isinstance(raw, dict):
            continue
        blocks = raw.get("blocks") if isinstance(raw.get("blocks"), list) else None
        if blocks is None:
            blocks = [{"id": str(uuid.uuid4()), "type": "markdown", "markdown": str(raw.get("content_markdown") or "")}]
        mapped_blocks = []
        for raw_block in blocks:
            if not isinstance(raw_block, dict):
                continue
            block = dict(raw_block)
            block["id"] = str(uuid.uuid4())
            if block.get("annotation_id"):
                mapped_annotation_id = annotation_ids.get(str(block["annotation_id"]))
                if mapped_annotation_id is None:
                    continue
                block["annotation_id"] = str(mapped_annotation_id)
            mapped_blocks.append(block)
        db.add(
            ConversationNotebook(
                id=uuid.uuid4(),
                subject_key=subject_key,
                conversation_id=conversation.id,
                title=str(raw.get("title") or "Imported notes"),
                blocks=mapped_blocks,
                revision=1,
            )
        )


def _persist_canjson_attachments(
    db: Session,
    import_record: ImportRecord,
    conversation: Conversation,
    draft: PersistableConversation,
    *,
    verified_archives: set[str] | None = None,
    mapping=None,
    on_batch: Callable[[int], None] | None = None,
):
    from app.services.adaptive_import.archive_sources import ArchiveMemberCursor

    with closing(ArchiveMemberCursor(import_record)) as cursor:
        return _store_attachments(db, import_record, conversation, draft, verified_archives, cursor,
                                  mapping=mapping, on_batch=on_batch)


_ATTACHMENT_BATCH_ROWS = 32
_ATTACHMENT_BATCH_BYTES = 4 * 1024**2


@dataclass
class _PendingAttachment:
    attachment: Attachment
    verified_keys: set[str]
    staged: StagedAsset | None = None
    extension: str | None = None

    def discard(self):
        if self.staged is not None:
            self.staged.path.unlink(missing_ok=True)
            self.staged = None


def _store_attachments(db, import_record, conversation, draft, verified_archives, cursor, *, mapping=None, on_batch=None):
    from app.services.adaptive_import.memory_budget import checkpoint, record_stream_write
    from app.services.feature_policies import quota_bytes, scoped_policy

    if mapping is None:
        mapping = {}
    if not draft.attachments:
        return mapping
    if verified_archives is None:
        verified_archives = set()
    attachment_limit = quota_bytes(scoped_policy(db, import_record.owner_user_id)["attachment_size_mb"])
    store = None
    detector = MimeDetector()
    pending = []
    pending_ids = {}
    # The row locks cover all flushes. Remember immutable keys only, never
    # ORM rows, file handles, or a scanner decision for another ZIP member.
    verified_keys: set[str] = set()
    pending_bytes = completed = 0

    # Only identities and scanned quarantine paths are buffered. A large member
    # goes through by itself. The outer transaction still owns every promotion.
    with ExitStack() as cleanup:
        def flush():
            nonlocal pending_bytes, completed
            if pending:
                published = _publish_attachments(db, import_record, store, pending)
                record_stream_write(published_objects=published)
                mapping.update(pending_ids)
                cleanup.close()
                completed += len(pending)
                pending.clear()
                pending_ids.clear()
                pending_bytes = 0
                if on_batch is not None:
                    on_batch(completed)

        for raw in draft.attachments:
            checkpoint()
            if not isinstance(raw, dict) or raw.get("record_type") != "attachment":
                continue
            source_id = str(raw.get("id") or "").strip()
            if not source_id or source_id in pending_ids or source_id in mapping:
                raise CommitImportError("CanJSON attachment ids must be present and unique.")
            attachment_id = uuid.uuid4()
            metadata = dict(raw.get("metadata")) if isinstance(raw.get("metadata"), dict) else {}
            # Raw imports cannot assert source geometry or an owner-selected size.
            metadata.pop("image_geometry_v1", None)
            metadata.pop("image_display_v1", None)
            if isinstance(raw.get("asset_object"), dict):
                metadata["asset_object"] = raw["asset_object"]
            original_filename = Path(str(raw.get("original_filename") or raw.get("display_name") or "attachment.bin")).name
            archive_attachment = bool(metadata.get("archive_artifact_id") and metadata.get("archive_member_id"))
            missing = archive_attachment and archive_missing_member(import_record, raw, verified_archives, cursor=cursor)
            attachment = Attachment(
                id=attachment_id, conversation_id=conversation.id, import_id=import_record.id,
                original_filename=original_filename[:500] or "attachment.bin",
                display_name=str(raw.get("display_name") or original_filename or "Attachment")[:500],
                declared_mime_type=_optional_text(raw.get("declared_mime_type")),
                detected_mime_type=_optional_text(raw.get("detected_mime_type")),
                status="missing", scan_status="not_available",
                source_type="adaptive_zip" if archive_attachment else "canjson",
                source_attachment_id=source_id, metadata_=metadata,
                resolution_status="missing" if missing else "unresolved",
            )
            item = _PendingAttachment(attachment, verified_keys)
            if archive_attachment and not missing:
                if store is None:
                    store = get_asset_store()
                try:
                    archive, source, member = archive_member_stream(import_record, raw, cursor=cursor)
                    with closing(source):
                        size = archive.getinfo(member["zip_path"]).file_size
                        if size != member.get("byte_size", size):
                            raise CommitImportError("The ZIP attachment size changed since analysis.")
                        if attachment_limit is not None and size > attachment_limit:
                            raise AdaptiveImportError("IMPORT_ATTACHMENT_TOO_LARGE", "An attachment exceeds its configured limit.", layer="archive")
                        if pending_bytes + size > _ATTACHMENT_BATCH_BYTES:
                            flush()
                        item.staged = store.stage(source, max_bytes=size, quarantine=True)
                        cleanup.callback(item.discard)
                    if item.staged.byte_size != size:
                        raise CommitImportError("A ZIP attachment does not match its declared size.")
                    checkpoint()
                    attachment.detected_mime_type, item.extension = detector.detect_staged(item.staged, original_filename)
                    scan = scan_attachment(item.staged.path)
                    checkpoint()
                    if not scan.allowed_by_policy:
                        raise CommitImportError(
                            "A ZIP attachment was rejected by the configured scanner.",
                            code="IMPORT_ATTACHMENT_BLOCKED" if scan.status == "infected" else "IMPORT_SCANNER_UNAVAILABLE",
                        )
                    attachment.scan_status = scan.status
                    pending_bytes += size
                except (CommitImportError, UploadLimitError):
                    raise
                except AssetScanError as exc:
                    raise CommitImportError("Attachment scanning is unavailable.", code="IMPORT_SCANNER_UNAVAILABLE") from exc
                except (AdaptiveImportError, OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile) as exc:
                    raise CommitImportError("A ZIP attachment could not be safely persisted.") from exc
            pending.append(item)
            pending_ids[source_id] = attachment_id
            if len(pending) >= _ATTACHMENT_BATCH_ROWS or pending_bytes >= _ATTACHMENT_BATCH_BYTES:
                flush()
        flush()
    return mapping


def _claim_zip_assets(db, store, pending):
    # Use only server-computed digests. Within a batch the first occurrence
    # supplies the object's MIME metadata, even if later names differ.
    unique = {}
    for item in pending:
        if item.staged is not None:
            unique.setdefault((item.staged.sha256, item.staged.byte_size), item)
    if not unique:
        return {}, set()

    def lock(keys):
        rows = (db.query(AssetObject)
                .filter(tuple_(AssetObject.sha256, AssetObject.byte_size).in_(keys))
                .order_by(AssetObject.sha256, AssetObject.byte_size)
                .populate_existing().with_for_update())
        return {(row.sha256, row.byte_size): row for row in rows}

    assets = lock(list(unique))
    fields = []
    for digest, size in sorted(unique.keys() - assets.keys()):
        item = unique[digest, size]
        fields.append(dict(id=uuid.uuid4(), sha256=digest, byte_size=size,
                           detected_mime_type=item.attachment.detected_mime_type, detected_extension=item.extension,
                           storage_backend=store.backend, storage_key=store.object_key(),
                           scan_status=item.attachment.scan_status, status="available"))
    if not fields:
        return assets, set()
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        statement = pg_insert(AssetObject).on_conflict_do_nothing(
            index_elements=[AssetObject.sha256, AssetObject.byte_size]).returning(AssetObject)
        created = db.scalars(statement, fields, execution_options={"render_nulls": True}).all()
    else:
        created = [AssetObject(**row) for row in fields]
        db.add_all(created)
        db.flush()
    inserted = {(row.sha256, row.byte_size): row for row in created}
    assets.update(inserted)
    # A concurrent winner was invisible to the initial SELECT. Lock it in a
    # fresh statement before reuse, exactly as for a pre-existing object.
    conflicts = unique.keys() - assets.keys()
    if conflicts:
        assets.update(lock(sorted(conflicts)))
        if len(assets) != len(unique):
            raise CommitImportError("A matching ZIP attachment object is unavailable.", code="IMPORT_ATTACHMENT_UNAVAILABLE")
    return assets, set(inserted)


def _publish_attachments(db, import_record, store, pending):
    from app.services.adaptive_import.memory_budget import checkpoint
    from app.services.assets.image_geometry import ingested_geometry
    from app.services.assets.lifecycle import can_rehydrate_deleted_asset
    from app.services.assets.object_integrity import repair_locked_object, stored_bytes_match

    assets, inserted = _claim_zip_assets(db, store, pending)
    published = 0
    lane = ((import_record.analysis_summary or {}).get("commit_options") or {}).get("image_lane_width")
    images = []
    for item in pending:
        checkpoint()
        attachment, staged = item.attachment, item.staged
        if staged is None:
            db.add(attachment)
            continue
        key = staged.sha256, staged.byte_size
        asset = assets[key]
        try:
            if key in inserted or asset.status == "deleted":
                if key in inserted:
                    inserted.remove(key)
                else:
                    if not can_rehydrate_deleted_asset(db, asset):
                        raise CommitImportError("A matching ZIP attachment object is unavailable.", code="IMPORT_ATTACHMENT_UNAVAILABLE")
                    asset.storage_backend, asset.storage_key = store.backend, store.object_key()
                    asset.detected_mime_type, asset.detected_extension = attachment.detected_mime_type, item.extension
                    asset.scan_status, asset.status = attachment.scan_status, "available"
                    asset.deleted_at = asset.storage_deleted_at = None
                store.promote(staged.path, asset.storage_key)
                track_archive_object(db, store, asset.storage_key)
                if store.backend == "local":
                    published += 1
                item.staged = None
            else:
                if (asset.status != "available" or asset.deleted_at is not None
                        or not scan_status_allows_use(asset.scan_status)):
                    raise CommitImportError(
                        "A matching ZIP attachment object is unavailable.",
                        code="IMPORT_ATTACHMENT_BLOCKED" if asset.status == "quarantined" or asset.scan_status == "infected"
                        else "IMPORT_ATTACHMENT_UNAVAILABLE",
                    )
                if asset.storage_deleted_at is not None and (asset.storage_backend != "local" or store.backend != "local"):
                    raise CommitImportError("A matching ZIP attachment object is unavailable.", code="IMPORT_ATTACHMENT_UNAVAILABLE")
                if asset.storage_key not in item.verified_keys and not stored_bytes_match(store, asset):
                    repair_locked_object(db, store, asset, staged)
                    item.staged = None
                else:
                    # Only verified local bytes can clear a stale deletion receipt.
                    asset.storage_deleted_at = None
                    item.discard()
            item.verified_keys.add(asset.storage_key)
        except (CommitImportError, UploadLimitError):
            raise
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            raise CommitImportError("A ZIP attachment could not be safely persisted.") from exc
        attachment.asset_object_id = asset.id
        attachment.detected_mime_type, attachment.scan_status = asset.detected_mime_type, asset.scan_status
        attachment.status, attachment.resolution_status = "available", "resolved"
        attachment.metadata_.update(ingested_geometry(asset))
        db.add(attachment)
        if type(lane) is int and 44 <= lane <= 8192 and asset.detected_mime_type.startswith("image/"):
            images.append(attachment)
    # A resized PNG can have the exact digest of a later original in the
    # batch. No derivative may see a claimed object before its promotion.
    db.flush()
    if images:
        from app.services.assets.image_display import initialize_import_display
        scope = OwnershipScope(import_record.owner_user_id, include_legacy_unowned=import_record.owner_user_id is None)
        for attachment in images:
            checkpoint()
            warning = initialize_import_display(db, attachment, lane, scope)
            if warning:
                import_record.warnings = list(dict.fromkeys([*(import_record.warnings or []), warning]))
    return published


_ASSET_UUID = re.compile(r"cr-asset://([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})")


class AttachmentRewrites:
    """Prepare once per conversation; ZIP member IDs are fixed-width UUIDs."""
    def __init__(self, mapping):
        self.ids = mapping
        # Legacy CanJSON can use arbitrary IDs or cascading replacements. Keep
        # its ordered replacement semantics instead of guessing token boundaries.
        self.direct = all(
            _ASSET_UUID.fullmatch(f"cr-asset://{key}") and str(target) not in mapping
            for key, target in mapping.items()
        )

    def line(self, text):
        if "cr-asset://" not in text:
            return text
        if self.direct:
            return _ASSET_UUID.sub(lambda m: f"cr-asset://{self.ids.get(m[1], m[1])}", text)
        for source_id, target_id in self.ids.items():
            text = text.replace(f"cr-asset://{source_id}", f"cr-asset://{target_id}")
        return text


def _rewrite_persistable_attachment_ids(
    messages: list[PersistableMessage],
    attachment_map: dict[str, uuid.UUID] | AttachmentRewrites,
) -> list[PersistableMessage]:
    if not attachment_map:
        return messages
    from dataclasses import replace

    rewritten: list[PersistableMessage] = []
    replacements = attachment_map if isinstance(attachment_map, AttachmentRewrites) else AttachmentRewrites(attachment_map)
    for message in messages:
        versions = []
        for version in message.versions:
            display_text = _rewrite_asset_markdown(version.display_text, replacements)
            versions.append(replace(
                version,
                display_text=display_text,
                plain_text=normalize_text(display_text),
                content_hash=content_hash(display_text, message.role),
            ))
        display_text = _rewrite_asset_markdown(message.display_text, replacements)
        current = next(
            (version for version in versions if version.source_id == message.source_current_version_id),
            versions[-1] if versions else None,
        )
        if current is not None:
            display_text = current.display_text
        rewritten.append(replace(
            message,
            display_text=display_text,
            plain_text=normalize_text(display_text),
            content_hash=content_hash(display_text, message.role),
            versions=versions,
        ))
    return rewritten


def _rewrite_asset_markdown(markdown: str, replacements: dict[str, str] | AttachmentRewrites) -> str:
    if "cr-asset://" not in markdown:
        return markdown
    if not isinstance(replacements, AttachmentRewrites):
        replacements = AttachmentRewrites(replacements)
    lines: list[str] = []
    fence: str | None = None
    for line in markdown.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            fence = None if fence == marker else marker if fence is None else fence
            lines.append(line)
            continue
        if fence is None:
            line = replacements.line(line)
        lines.append(line)
    return "".join(lines)


def _persist_canjson_attachment_refs(
    db: Session,
    draft: PersistableConversation,
    identity_map: dict[str, tuple[uuid.UUID, dict[str, uuid.UUID]]],
    attachment_map: dict[str, uuid.UUID],
) -> None:
    if not attachment_map:
        return
    current_versions = {
        message.source_message_id: message.source_current_version_id
        for message in draft.messages
        if message.source_message_id
    }
    seen: set[tuple[uuid.UUID, uuid.UUID, str, int]] = set()
    for raw in draft.attachments:
        if not isinstance(raw, dict) or raw.get("record_type") != "attachment_ref":
            continue
        attachment_id = attachment_map.get(str(raw.get("attachment_id") or ""))
        source_message_id = str(raw.get("message_id") or "")
        mapped = identity_map.get(source_message_id)
        if attachment_id is None or mapped is None:
            raise CommitImportError("CanJSON attachment reference is invalid.")
        source_version_id = str(raw.get("message_version_id") or current_versions.get(source_message_id) or "")
        version_id = mapped[1].get(source_version_id)
        if version_id is None:
            raise CommitImportError("CanJSON attachment reference points to an unknown version.")
        relation_type = str(raw.get("relation_type") or "file")[:50]
        display_order = int(raw.get("display_order") or 0)
        identity = (version_id, attachment_id, relation_type, display_order)
        if identity in seen:
            continue
        seen.add(identity)
        db.add(MessageVersionAttachment(
            id=uuid.uuid4(),
            message_version_id=version_id,
            attachment_id=attachment_id,
            occurrence_key=str(raw.get("occurrence_key") or uuid.uuid4().hex)[:255],
            placement=str(raw.get("placement") or "inline")[:50],
            relation_type=relation_type,
            display_order=display_order,
            block_index=raw.get("block_index"),
            display_mode=str(raw.get("display_mode") or "card")[:50],
            alt_text=_optional_text(raw.get("alt_text")),
            caption=_optional_text(raw.get("caption")),
        ))

def _persist_canjson_source_refs(
    db: Session,
    draft: PersistableConversation,
    identity_map: dict[str, tuple[uuid.UUID, dict[str, uuid.UUID]]],
) -> None:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[uuid.UUID, str, str, str | None, int | None]] = set()
    for raw in draft.source_refs:
        if not isinstance(raw, dict):
            continue
        mapped = identity_map.get(str(raw.get("message_id") or ""))
        if mapped is None:
            continue
        source_type = _bounded_text(raw.get("source_type"), draft.source_type)
        source_profile = _bounded_text(raw.get("source_profile"), draft.source_profile)
        source_message_id = _optional_text(raw.get("source_message_id"))
        source_index = _optional_non_negative_int(raw.get("source_index"))
        identity = (mapped[0], source_type, source_profile, source_message_id, source_index)
        if identity in seen:
            continue
        seen.add(identity)
        rows.append(
            {
                "id": uuid.uuid4(),
                "message_id": mapped[0],
                "source_type": source_type,
                "source_profile": source_profile,
                "source_conversation_id": _optional_text(raw.get("source_conversation_id")),
                "source_message_id": source_message_id,
                "source_json_index": source_index,
                "source_markdown_index": None,
                "child_node_ids": [],
                "is_primary_path": True,
                "raw_metadata": _sanitize_source_metadata(raw.get("source_metadata")),
            }
        )
    if rows:
        db.execute(insert(SourceMessageRef), rows)


def _sanitize_source_metadata(value: Any, *, depth: int = 0) -> Any:
    if depth >= 8:
        return None
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for raw_key, raw_value in list(value.items())[:100]:
            key = str(raw_key)[:200]
            lowered = key.casefold()
            if any(marker in lowered for marker in ("path", "uri", "token", "secret", "password", "cookie", "dsn", "connection")):
                continue
            sanitized = _sanitize_source_metadata(raw_value, depth=depth + 1)
            if sanitized is not None:
                result[key] = sanitized
        return result
    if isinstance(value, list):
        return [item for item in (_sanitize_source_metadata(item, depth=depth + 1) for item in value[:100]) if item is not None]
    if isinstance(value, str):
        normalized = value.strip()
        lowered = normalized.casefold()
        if (
            normalized.startswith(("/", "\\\\"))
            or (len(normalized) >= 3 and normalized[1:3] in {":\\", ":/"})
            or "storage/imports" in lowered
            or "postgresql://" in lowered
            or "postgresql+" in lowered
        ):
            return None
        return value[:16_384]
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return str(value)[:1_024]


def _bounded_text(value: Any, default: str) -> str:
    normalized = str(value or default).strip()
    return (normalized or default)[:200]


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip()
    return normalized[:2_048] if normalized else None


def _optional_non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _batches(items: list[T], size: int):
    for index in range(0, len(items), size):
        yield items[index : index + size]


def _report(
    callback: ProgressCallback | None,
    phase: str,
    progress: int,
    processed_messages: int,
    total_messages: int,
) -> None:
    if callback is not None:
        callback(phase, progress, processed_messages, total_messages)


def _read_artifact(import_id: uuid.UUID, artifact: SourceArtifact | None) -> bytes:
    if artifact is None:
        raise CommitImportError("Expected source artifact is missing.")
    path = Path(get_settings().import_storage_dir) / str(import_id) / artifact.safe_filename
    if not path.exists():
        raise CommitImportError("Source artifact file is missing from local storage.")
    return path.read_bytes()


def _map_official_role(role: Any) -> str:
    if role in {"user", "assistant", "system", "tool"}:
        return str(role)
    return "unknown"


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            try:
                return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            except ValueError:
                return None
    return None
