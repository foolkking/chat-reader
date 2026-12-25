from __future__ import annotations

import hashlib
import re
import time
import uuid
import zipfile
from collections.abc import Iterable, Iterator
from contextlib import closing
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.services.processing_quotas import get_settings
from app.models.attachment import Attachment, AssetObject
from app.models.conversation import Conversation
from app.models.export_artifact import ExportArtifact
from app.models.user import User
from app.services.assets.asset_store import LocalAssetStore, get_asset_store
from app.services.assets.scanner import scan_status_allows_use
from app.services.artifact_lifecycle import publish_zip_artifact, staging_path
from app.services.exporting.archive_transaction import archive_read_snapshot, track_archive_object
from app.services.exporting.export_service import (
    ExportOptions, ExportError, _ATTACHMENT_BATCH_SIZE, _STREAM_CHUNK_BYTES, _iter_content_chunks,
    _attachment_link_statement, _json_chunks, _write_export_event, export_conversation_canjson_v2, export_conversation_markdown_v2,
)
from app.services.ownership import OwnershipScope


MARKDOWN_BUNDLE_FORMAT = "chat-reader-markdown-bundle"
CANJSON_BUNDLE_FORMAT = "chat-reader-canjson-bundle"
BUNDLE_VERSION = 1
BUNDLE_MIME = "application/zip"


def create_attachment_bundle(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    job_id: uuid.UUID,
    bundle_format: str,
    ownership_scope: OwnershipScope,
    options: ExportOptions | None = None,
    progress_callback=None,
) -> ExportArtifact:
    if bundle_format not in {MARKDOWN_BUNDLE_FORMAT, CANJSON_BUNDLE_FORMAT}:
        raise ExportError("Unsupported attachment bundle format.")
    export_options = options or ExportOptions(format="canjson_v2", message_ids=[])
    if export_options.message_ids or export_options.include_versions or export_options.compression != "none":
        raise ExportError("Attachment bundles export current full conversations only.", 422)
    export_options = ExportOptions(**{**export_options.__dict__,
        "format": "markdown_v2" if bundle_format == MARKDOWN_BUNDLE_FORMAT else "canjson_v2",
        "preserve_attachment_uris": True})
    root = Path(get_settings().export_storage_dir).resolve()
    directory = (root / str(job_id)).resolve()
    if not directory.is_relative_to(root):
        raise ExportError("ATTACHMENT_EXPORT_STORAGE_UNAVAILABLE", 503)
    temporary = None
    try:
        with archive_read_snapshot(db) as snapshot:
            conversation = _require_source(snapshot, conversation_id, ownership_scope)
            suffix = "-markdown.zip" if bundle_format == MARKDOWN_BUNDLE_FORMAT else ".context.zip"
            destination = directory / f"{_safe_filename(conversation.display_title)}{suffix}"
            temporary = staging_path(destination)
            asset_ids, message_count = _write_bundle(snapshot, conversation, temporary,
                bundle_format, export_options, progress_callback)
        # The snapshot provides content consistency, never continuing authorization.
        _require_source(db, conversation_id, ownership_scope)
        _require_assets(db, asset_ids)
        if progress_callback:
            progress_callback("publishing", 98, 1, 1)
        if temporary.stat().st_size > get_settings().bundle_max_compressed_bytes:
            raise ExportError("ATTACHMENT_EXPORT_LIMIT", 413)
        artifact_id = uuid.uuid4()
        track_archive_object(db, LocalAssetStore(root), destination.relative_to(root).as_posix())
        published = publish_zip_artifact(temporary, destination, category="export", artifact_id=artifact_id,
            required_entries=(
                ("conversation.md",)
                if bundle_format == MARKDOWN_BUNDLE_FORMAT
                else ("manifest.json", "conversation.canjsonl",
                      *(("annotations.md",) if export_options.include_annotations else ()))
            ))
        artifact = ExportArtifact(id=artifact_id, job_id=job_id, conversation_id=conversation_id,
            format=bundle_format, filename=destination.name, storage_uri=str(destination),
            sha256=published.sha256, byte_size=published.byte_size,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=24))
        db.add(artifact)
        _write_export_event(db, conversation_id, export_options, message_count)
        db.flush()
        if progress_callback:
            progress_callback("publishing", 99, 1, 1)
        return artifact
    except OSError as error:
        raise ExportError("ATTACHMENT_EXPORT_STORAGE_UNAVAILABLE", 503) from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _require_source(db: Session, conversation_id: uuid.UUID, scope: OwnershipScope) -> Conversation:
    if scope.owner_user_id is not None:
        user = db.get(User, scope.owner_user_id, populate_existing=True)
        if user is None or not user.can_login:
            raise ExportError("ATTACHMENT_EXPORT_ACCOUNT_UNAVAILABLE", 403)
    conversation = db.scalar(select(Conversation).where(Conversation.id == conversation_id,
        Conversation.deleted_at.is_(None), scope.predicate(Conversation)).execution_options(populate_existing=True))
    if conversation is None:
        raise ExportError("ATTACHMENT_EXPORT_SOURCE_UNAVAILABLE", 404)
    return conversation


def _require_assets(db: Session, asset_ids: set[uuid.UUID]) -> None:
    remaining = iter(asset_ids)
    while batch := list(islice(remaining, 200)):
        # Project fresh database values, even when this session has cached ORM objects.
        rows = db.execute(select(AssetObject.status, AssetObject.deleted_at, AssetObject.scan_status)
                          .where(AssetObject.id.in_(batch))).all()
        if len(rows) != len(batch) or any(row.status != "available" or row.deleted_at is not None
                or not scan_status_allows_use(row.scan_status) for row in rows):
            raise ExportError("ATTACHMENT_EXPORT_ASSET_UNAVAILABLE", 409)


def _write_bundle(db, conversation, temporary, bundle_format, export_options, progress_callback):
    budget = _WriteBudget(progress_callback)
    settings = get_settings()
    markdown = bundle_format == MARKDOWN_BUNDLE_FORMAT
    object_paths: dict[uuid.UUID, str] = {}
    names: dict[uuid.UUID, str] = {}
    used: set[str] = set()
    counters: dict[str, int] = {}
    physical_ids: set[uuid.UUID] = set()
    asset_ids: set[uuid.UUID] = set()
    # Insertion order is the original attachment order. CanJSON shares payloads
    # by object path; Markdown keeps one portable filename per attachment.
    assets: dict[str, tuple[Path, str, int]] = {}
    record_count = missing_attachments = 0
    store = None
    with closing(_current_attachments(db, conversation.id)) as rows:
        for row in rows:
            record_count += 1
            if record_count > settings.bundle_max_entries:
                raise ExportError("ATTACHMENT_EXPORT_LIMIT", 413)
            if row.asset_object_id is not None:
                physical_ids.add(row.asset_object_id)
            if markdown:
                names[row.id] = row.display_name
                # Missing attachments still reserve their original filename.
                object_path = _portable_attachment_path(row, used, counters)
            if (row.asset_status != "available" or row.asset_deleted_at is not None
                    or not scan_status_allows_use(row.scan_status)):
                missing_attachments += 1
                continue
            if row.byte_size > settings.bundle_max_object_bytes:
                raise ExportError("ATTACHMENT_EXPORT_LIMIT", 413)
            if not markdown:
                object_path = f"assets/objects/{row.sha256[:2]}/{row.sha256}"
                if row.asset_object_id in asset_ids:
                    object_paths[row.id] = object_path
                    continue
            try:
                if store is None:
                    store = get_asset_store()
                source = store.resolve_key(row.storage_key)
                source_size = source.stat().st_size
            except (ValueError, FileNotFoundError):
                missing_attachments += 1
                continue
            if source_size != row.byte_size:
                raise ExportError("ATTACHMENT_EXPORT_INTEGRITY", 409)
            object_paths[row.id] = object_path
            asset_ids.add(row.asset_object_id)
            assets.setdefault(object_path, (source, row.sha256, row.byte_size))
            if len(assets) > settings.bundle_max_objects:
                raise ExportError("ATTACHMENT_EXPORT_LIMIT", 413)
    object_count = len(assets)
    checksums: dict[str, dict[str, Any]] = {}

    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=6) as archive:
        if bundle_format == MARKDOWN_BUNDLE_FORMAT:
            result = export_conversation_markdown_v2(db, conversation.id, export_options, record_event=False,
                object_paths=object_paths, attachment_names=names)
            checksums["conversation.md"] = _write_stream(
                archive,
                "conversation.md",
                result.content,
                budget=budget,
            )
        else:
            result = export_conversation_canjson_v2(db, conversation.id, export_options, record_event=False,
                object_paths=object_paths)
            if result.message_count > get_settings().canjson_max_messages:
                raise ExportError("ATTACHMENT_EXPORT_LIMIT", 413)
            checksums["conversation.canjsonl"] = _write_stream(
                archive,
                "conversation.canjsonl",
                _checked_canjson_lines(result.content, settings.canjson_max_line_bytes),
                budget=budget,
            )

        available_objects = 0
        total_bytes = 0
        for path_name, (source, sha256, byte_size) in assets.items():
            budget.phase = "assets"
            budget.processed = available_objects
            budget.total = max(object_count, 1)
            actual = _write_stream(archive, path_name, _asset_chunks(source, byte_size), budget=budget)
            if actual != {"sha256": sha256, "byte_size": byte_size}:
                raise ExportError("ATTACHMENT_EXPORT_INTEGRITY", 409)
            checksums[path_name] = actual
            available_objects += 1
            total_bytes += byte_size
            budget.processed = available_objects
            if progress_callback:
                progress_callback("assets", 50 + int(45 * available_objects / budget.total), available_objects, budget.total)

        if bundle_format == CANJSON_BUNDLE_FORMAT:
            from app.services.exporting.annotation_document import annotation_query, iter_document, manifest_extension, DOCUMENT_PATH
            from app.services.exporting.export_service import _subject_key_for_conversation
            query = annotation_query(db, conversation.id, _subject_key_for_conversation(conversation))
            annotation_count = query.order_by(None).count() if export_options.include_annotations else 0
            if export_options.include_annotations:
                checksums[DOCUMENT_PATH] = _write_stream(archive, DOCUMENT_PATH,
                    iter_document(query, title=conversation.display_title or conversation.title,
                        exported_at=datetime.now(timezone.utc)), budget=budget)
            links = _attachment_link_statement(db, conversation.id, export_options, _subject_key_for_conversation(conversation))
            reference_count = db.scalar(links.order_by(None).with_only_columns(func.count()))
            completeness = _asset_completeness(
                requested=True,
                record_count=record_count,
                missing_count=missing_attachments,
                excluded_count=0,
            )
            manifest = {
                "format": "chat-reader-context-package",
                "format_version": "1.1",
                "entrypoint": "conversation.canjsonl",
                "conversation": {
                    "id": str(conversation.id),
                    "title": conversation.display_title,
                    "message_count": result.message_count,
                    "conversation_revision": conversation.offline_revision,
                    "current_versions_only": True,
                },
                "conversation_completeness": "complete",
                "asset_completeness": completeness,
                "attachments": {
                    "requested": True,
                    "metadata_included": True,
                    "binary_objects_included": bool(available_objects),
                    "record_count": record_count,
                    "reference_count": reference_count,
                    "resolved_attachment_count": len(object_paths),
                    "physical_object_count": len(physical_ids),
                    "available_object_count": available_objects,
                    "missing_object_count": missing_attachments,
                    "excluded_object_count": 0,
                    "completeness": completeness,
                    "total_available_bytes": total_bytes,
                },
                "included_content": {
                    "conversation_description": export_options.include_description,
                    "annotations": export_options.include_annotations,
                    "annotation_document": export_options.include_annotations,
                    "notebook": export_options.include_notebook,
                    "source_refs": export_options.include_source_refs,
                },
                "files": checksums,
                "extensions": {"chat_reader_annotation_export": manifest_extension(annotation_count,
                    included=export_options.include_annotations)},
            }
            _write_json(archive, "manifest.json", manifest, budget=budget)
    return asset_ids, result.message_count


def _current_attachments(db: Session, conversation_id: uuid.UUID):
    # Omit attachment metadata and ORM relationships from the ZIP planning pass.
    statement = (
        select(Attachment.id, Attachment.display_name, Attachment.original_filename, Attachment.asset_object_id,
               AssetObject.status.label("asset_status"), AssetObject.deleted_at.label("asset_deleted_at"),
               AssetObject.scan_status, AssetObject.sha256, AssetObject.byte_size, AssetObject.storage_key)
        .outerjoin(AssetObject, AssetObject.id == Attachment.asset_object_id)
        .where(Attachment.conversation_id == conversation_id, Attachment.deleted_at.is_(None),
               Attachment.status != "detached")
        .order_by(Attachment.created_at.asc(), Attachment.id.asc())
        .execution_options(yield_per=_ATTACHMENT_BATCH_SIZE)
    )
    with closing(db.execute(statement)) as rows:
        yield from rows


def _checked_canjson_lines(chunks: Iterable[bytes], limit: int) -> Iterator[bytes]:
    # The reader counts the final newline and the embedded object descriptor.
    # Validate the final wire bytes without retaining or decoding a whole record.
    size = 0
    with closing(_iter_content_chunks(chunks)) as source:
        for chunk in source:
            start = 0
            while start < len(chunk):
                end = chunk.find(b"\n", start)
                stop = len(chunk) if end < 0 else end + 1
                size += stop - start
                if size > limit:
                    raise ExportError("ATTACHMENT_EXPORT_LIMIT", 413)
                if end >= 0:
                    size = 0
                start = stop
            yield chunk


def _asset_chunks(source: Path, expected_size: int):
    size = 0
    with source.open("rb") as handle:
        while chunk := handle.read(min(_STREAM_CHUNK_BYTES, max(1, expected_size - size + 1))):
            size += len(chunk)
            if size > expected_size:
                raise ExportError("ATTACHMENT_EXPORT_INTEGRITY", 409)
            yield chunk


class _WriteBudget:
    def __init__(self, callback):
        self.callback = callback
        self.expanded = 0
        self.last_report = 0.0
        self.phase = "exporting"
        self.processed = 0
        self.total = 1

    def consume(self, size):
        self.expanded += size
        if self.expanded > get_settings().bundle_max_expanded_bytes:
            raise ExportError("ATTACHMENT_EXPORT_LIMIT", 413)

    def check(self, archive):
        if archive.fp.tell() > get_settings().bundle_max_compressed_bytes:
            raise ExportError("ATTACHMENT_EXPORT_LIMIT", 413)
        if self.callback and time.monotonic() - self.last_report >= 0.25:
            progress = 10 if self.phase == "exporting" else 50 + int(45 * self.processed / self.total)
            self.callback(self.phase, progress, self.processed, self.total)
            self.last_report = time.monotonic()


def _write_stream(archive: zipfile.ZipFile, name: str, chunks: Iterable[bytes], *, budget: _WriteBudget) -> dict[str, Any]:
    digest = hashlib.sha256()
    size = 0
    with closing(_iter_content_chunks(chunks)) as iterator:
        if len(archive.filelist) >= get_settings().bundle_max_entries:
            raise ExportError("ATTACHMENT_EXPORT_LIMIT", 413)
        with archive.open(name, "w", force_zip64=True) as destination:
            for part in iterator:
                budget.consume(len(part))
                digest.update(part)
                size += len(part)
                destination.write(part)
                budget.check(archive)
        budget.check(archive)
    return {"sha256": digest.hexdigest(), "byte_size": size}


def _write_json(archive: zipfile.ZipFile, name: str, value: dict[str, Any], *, budget: _WriteBudget) -> dict[str, Any]:
    return _write_stream(archive, name, _json_chunks(value, indent=2, newline=True), budget=budget)


def _safe_filename(value: str) -> str:
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", value)
    safe = " ".join(safe.split()).strip(" .-")[:120]
    return safe or "conversation"


def _portable_attachment_path(row, used: set[str], counters: dict[str, int]) -> str:
    original = _safe_portable_name(row.display_name or row.original_filename)
    candidate = original
    if candidate.casefold() in used:
        stem, suffix = _split_suffix(original)
        identity = row.sha256[:6] if row.sha256 is not None else str(row.id)[:6]
        candidate = f"{stem[:max(1, 110 - len(suffix))]}--{identity}{suffix}"
        if candidate.casefold() in used:
            prefix = f"{stem[:max(1, 104 - len(suffix))]}--{identity}-"
            key = (prefix + suffix).casefold()
            counter = counters.get(key, 2)
            while True:
                candidate = f"{prefix}{counter}{suffix}"
                counter += 1
                if candidate.casefold() not in used:
                    break
            counters[key] = counter
    used.add(candidate.casefold())
    return f"attachments/{candidate}"


def _safe_portable_name(value: str) -> str:
    basename = value.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "-", basename).strip().rstrip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    reserved_stem = cleaned.lstrip(".").upper().split(".")[0]
    if cleaned in {"", ".", ".."} or reserved_stem in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        cleaned = "attachment"
    return cleaned[:120].rstrip(" .") or "attachment"


def _split_suffix(value: str) -> tuple[str, str]:
    path = Path(value)
    suffix = path.suffix[:20]
    return (value[: -len(suffix)] if suffix else value, suffix)


def _asset_completeness(*, requested: bool, record_count: int, missing_count: int, excluded_count: int) -> str:
    if not requested:
        return "metadata_only" if record_count else "none"
    if record_count == 0:
        return "none"
    return "partial" if missing_count or excluded_count else "complete"
