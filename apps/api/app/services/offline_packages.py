from __future__ import annotations

import hashlib
import json
import stat
import time
import uuid
import zlib
from collections import defaultdict
from collections.abc import Iterator
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from io import BufferedWriter
from itertools import chain
from pathlib import Path
from typing import Any, BinaryIO, Callable, Iterable
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer, joinedload, load_only, selectinload, with_loader_criteria

from app.core.config import get_settings
from app.models.annotation import ConversationAnnotation, ConversationNotebook
from app.models.attachment import Attachment, AssetObject, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.heading import Heading
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.offline_package_artifact import OfflinePackageArtifact
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.models.reading_position import ReadingPosition
from app.models.render_block import RenderBlock
from app.models.search_document import SearchDocument
from app.models.source_message_ref import SourceMessageRef
from app.models.user_feature_entry import UserFeatureEntry
from app.models.import_record import utc_now
from app.schemas.offline import (
    OfflineCatalogConversation,
    OfflineCatalogProject,
    OfflineCatalogResponse,
)
from app.services.account_storage import retained_attachment
from app.services.annotations import annotation_read, notebook_read
from app.services.assets.asset_store import AssetStore, LocalAssetStore, get_asset_store
from app.services.assets.attachment_service import (
    ArchiveLinks, attachment_available, authorized_export_links, usable_asset_predicate, usable_reference_predicate,
)
from app.services.assets.image_geometry import selected_display, selected_geometry
from app.services.artifact_lifecycle import publish_zip_artifact, staging_path
from app.services.exporting.export_service import _json_chunks, _source_ref_record
from app.services.exporting.context_package import _project_context
from app.services.exporting.selection_scope import uuid_members
from app.services.ownership import LEGACY_OWNERSHIP_SCOPE, OwnershipScope
from app.services.offline_continuation import OfflineDependencyError, offline_continuation

ProgressCallback = Callable[[str, int, int, int], None]
ConversationProgressCallback = Callable[[str, int, int], None]

# The driver can overlap adjacent fetch windows. Keep bodies in small windows
# even when metadata-only streams can safely fetch more rows.
_MESSAGE_BATCH_SIZE = 8
_METADATA_BATCH_SIZE = 64
_ASSET_CHUNK_BYTES = 1024 * 1024
_CONVERSATION_PHASE_RANGES = {
    "packaging_messages": (0, 52),
    "packaging_headings": (52, 59),
    "packaging_search": (59, 72),
    "packaging_annotations": (72, 78),
    "packaging_metadata": (78, 84),
    "packaging_attachments": (84, 90),
}
_JSON_ENCODER = json.JSONEncoder(
    ensure_ascii=False,
    separators=(",", ":"),
    default=lambda value: _json_value(value),
)


class OfflinePackageError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def build_catalog(
    db: Session,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
    *,
    conversation_id: uuid.UUID | None = None,
) -> OfflineCatalogResponse:
    query = (
        db.query(Conversation)
        .options(
            load_only(Conversation.id, Conversation.owner_user_id, Conversation.display_title, Conversation.offline_revision,
                      Conversation.updated_at, Conversation.message_count),
            selectinload(Conversation.project_links).joinedload(ProjectConversation.project),
            with_loader_criteria(Project, ownership_scope.predicate(Project), include_aliases=True),
        )
        .filter(
            Conversation.deleted_at.is_(None),
            Conversation.status == "active",
            ownership_scope.predicate(Conversation),
        )
        .order_by(Conversation.sort_time.desc(), Conversation.id.asc())
    )
    if conversation_id is not None:
        query = query.filter(Conversation.id == conversation_id)
    return _catalog_for_conversations(db, query.all())


def _catalog_for_conversations(db: Session, conversations: list[Conversation]) -> OfflineCatalogResponse:
    """Hash and estimate exactly the visible scope represented by this catalog."""
    items: list[OfflineCatalogConversation] = []
    estimates = estimate_catalog_bytes(db, conversations)
    project_rows: dict[uuid.UUID, tuple[Project, list[uuid.UUID], int]] = {}
    for conversation in conversations:
        project_id, project_name = _conversation_project(conversation)
        estimate = estimates[conversation.id]
        items.append(
            OfflineCatalogConversation(
                id=conversation.id,
                display_title=conversation.display_title,
                project_id=project_id,
                project_name=project_name,
                revision=conversation.offline_revision,
                estimated_bytes=estimate,
                updated_at=conversation.updated_at,
            )
        )
        for project in _visible_projects(conversation):
            existing = project_rows.get(project.id)
            if existing is None:
                project_rows[project.id] = (project, [conversation.id], estimate)
            else:
                existing[1].append(conversation.id)
                project_rows[project.id] = (existing[0], existing[1], existing[2] + estimate)
    revisions = {item.id: item.revision for item in items}
    projects = [
        OfflineCatalogProject(
            id=project.id,
            name=project.name,
            conversation_ids=conversation_ids,
            revision=_revision_for(project, conversation_ids, revisions),
            estimated_bytes=estimated_bytes,
        )
        for project, conversation_ids, estimated_bytes in project_rows.values()
    ]
    revision = _catalog_revision(items, projects)
    return OfflineCatalogResponse(
        revision=revision,
        generated_at=datetime.now(timezone.utc),
        estimated_bytes=sum(item.estimated_bytes for item in items),
        conversations=items,
        projects=projects,
    )


def estimate_catalog_bytes(db: Session, conversations: list[Conversation]) -> dict[uuid.UUID, int]:
    """Five grouped scalar projections; never materialize message text/bodies."""
    from app.models.context_continuation import ContinuationState, ContinuationRevision, ContextMemberObject
    ids = [row.id for row in conversations]
    if not ids:
        return {}
    body = dict(db.query(Message.conversation_id, func.sum(Message.char_count)).filter(
        uuid_members(db, Message.conversation_id, ids), Message.is_deleted.is_(False),
    ).group_by(Message.conversation_id).all())
    headings = dict(db.query(Heading.conversation_id, func.count(Heading.id)).filter(
        uuid_members(db, Heading.conversation_id, ids),
    ).group_by(Heading.conversation_id).all())
    annotations = dict(db.query(ConversationAnnotation.conversation_id, func.count(ConversationAnnotation.id)).filter(
        uuid_members(db, ConversationAnnotation.conversation_id, ids), ConversationAnnotation.is_deleted.is_(False),
    ).group_by(ConversationAnnotation.conversation_id).all())
    attachment_bytes = _catalog_asset_bytes(db, ids)

    def members(column):
        return db.query(ContinuationState.conversation_id.label("cid"), column.label("digest")).join(
            ContinuationRevision, ContinuationRevision.id == ContinuationState.adopted_revision_id,
        ).filter(uuid_members(db, ContinuationState.conversation_id, ids),
            ContinuationRevision.conversation_id == ContinuationState.conversation_id, column.is_not(None))
    refs = members(ContinuationRevision.current_sha256).union(members(ContinuationRevision.index_sha256)).subquery()
    context_bytes = dict(db.query(refs.c.cid, func.sum(ContextMemberObject.byte_size)).select_from(refs).join(
        ContextMemberObject, ContextMemberObject.sha256 == refs.c.digest,
    ).group_by(refs.c.cid).all())
    return {row.id: max(2_048, int(
        int(body.get(row.id) or 0) * 1.25 + row.message_count * 180
        + int(headings.get(row.id) or 0) * 180 + int(annotations.get(row.id) or 0) * 650
        + int(attachment_bytes.get(row.id) or 0) + int(context_bytes.get(row.id) or 0) + 1_500
    )) for row in conversations}


def _catalog_asset_bytes(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    # Match the package manifest, including files not yet placed in a message.
    assets = (
        db.query(Attachment.conversation_id.label("cid"), Attachment.asset_object_id)
        .filter(uuid_members(db, Attachment.conversation_id, ids), retained_attachment(),
                usable_reference_predicate(allow_detached=True))
        .distinct().subquery()
    )
    # Deduplicate physical identities, not byte sizes. An aggregate FILTER
    # keeps the scan/status test from driving repeated scans of the status
    # index when almost every freshly imported object is actually available.
    size = func.sum(AssetObject.byte_size).filter(usable_asset_predicate())
    return dict(db.query(assets.c.cid, func.coalesce(size, 0)).select_from(assets)
                .join(AssetObject, AssetObject.id == assets.c.asset_object_id).group_by(assets.c.cid).all())


def estimate_conversation_bytes(db: Session, conversation: Conversation) -> int:
    # The estimate intentionally includes compression overhead and annotation metadata.
    body = int(
        db.query(func.sum(Message.char_count))
        .filter(Message.conversation_id == conversation.id, Message.is_deleted.is_(False))
        .scalar() or 0
    )
    blocks = conversation.message_count * 180
    headings = db.query(Heading.id).filter(Heading.conversation_id == conversation.id).count() * 180
    annotations = db.query(ConversationAnnotation.id).filter(
        ConversationAnnotation.conversation_id == conversation.id,
        ConversationAnnotation.is_deleted.is_(False),
    ).count() * 650
    attachment_bytes = int(_catalog_asset_bytes(db, [conversation.id]).get(conversation.id, 0))
    from app.models.context_continuation import ContinuationState, ContinuationRevision, ContextMemberObject
    state = db.get(ContinuationState, conversation.id)
    revision = db.get(ContinuationRevision, state.adopted_revision_id) if state and state.adopted_revision_id else None
    context_bytes = 0
    if revision:
        for digest in {revision.current_sha256, revision.index_sha256} - {None}:
            obj = db.get(ContextMemberObject, digest)
            context_bytes += obj.byte_size if obj else 0
    return max(2_048, int((body * 1.25) + blocks + headings + annotations + attachment_bytes + context_bytes + 1_500))


def select_conversations(
    db: Session,
    *,
    scope: str,
    conversation_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> list[Conversation]:
    # Server-created delivery artifacts are intentionally scoped to one
    # conversation. Project/all-library management belongs to the browser's
    # local Dexie library and must not create large server-side packages.
    if scope != "conversation" or project_id is not None:
        raise OfflinePackageError("Server offline packages must target one conversation.", 422)
    if conversation_id is None:
        raise OfflinePackageError("conversation_id is required.")
    conversation = db.query(Conversation).filter(
        Conversation.id == conversation_id,
        Conversation.deleted_at.is_(None),
        Conversation.status == "active",
        ownership_scope.predicate(Conversation),
    ).one_or_none()
    if conversation is None:
        raise OfflinePackageError("Conversation not found.", 404)
    return [conversation]


def target_revisions(conversation_id: uuid.UUID, known: dict[uuid.UUID, int] | None) -> dict[uuid.UUID, int]:
    return {conversation_id: known[conversation_id]} if known and conversation_id in known else {}


def changed_conversations(
    conversations: Iterable[Conversation], known_revisions: dict[uuid.UUID, int]
) -> list[Conversation]:
    return [
        conversation
        for conversation in conversations
        if known_revisions.get(conversation.id) != conversation.offline_revision
    ]


def _check_offline_indexes(db: Session, conversation: Conversation) -> None:
    """Read edit receipts in the same snapshot as the bodies and indexes.

    Edit and enqueue commit together. The follow-up publishes the indexes
    without advancing offline_revision again, so publishing in between would
    leave a device permanently convinced that its stale index was current.
    """
    from app.services.background_jobs import ACTIVE_JOB_STATUSES

    states = set(db.scalars(select(BackgroundJob.status).where(
        BackgroundJob.job_type == "conversation_derived_rebuild",
        # Legacy unowned conversations may have been edited by the migrated owner.
        # The authorized conversation UUID, not a client field, scopes this read.
        BackgroundJob.payload["conversation_id"].as_string() == str(conversation.id),
        BackgroundJob.status != "committed",
    ).distinct()))
    if states.intersection(ACTIVE_JOB_STATUSES):
        raise OfflineDependencyError("OFFLINE_INDEX_PENDING")
    if states:
        # A failed/cancelled task may since have been repaired by a different
        # job. Its status alone cannot tell us whether this snapshot is valid.
        from app.services.search.projection_check import inspect_projection

        if inspect_projection(db, conversation.id).counts:
            raise OfflineDependencyError("OFFLINE_INDEX_INCOMPLETE")


def build_offline_package(
    db: Session,
    *,
    job_id: uuid.UUID,
    package_id: uuid.UUID,
    scope: str,
    conversation_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    known_revisions: dict[uuid.UUID, int] | None = None,
    change_base: dict | None = None,
    include_assets: str = "all",
    progress_callback: ProgressCallback | None = None,
    subject_key: str = "local:default",
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> OfflinePackageArtifact:
    from app.services.exporting.archive_transaction import archive_read_snapshot

    from app.services.offline_changes import open_changes, release_changes

    with archive_read_snapshot(db) as snapshot:
        targets = select_conversations(snapshot, scope=scope, conversation_id=conversation_id,
                                       project_id=project_id, ownership_scope=ownership_scope)
        with open_changes(job_id, package_id, change_base, subject_key, targets[0], include_assets) as changes:
            artifact = _build_offline_package(snapshot, publication_db=db, job_id=job_id,
                package_id=package_id, scope=scope, conversation_id=conversation_id,
                project_id=project_id, known_revisions=known_revisions,
                include_assets=include_assets, progress_callback=progress_callback,
                subject_key=subject_key, selected_conversations=targets, changes=changes)
        if change_base:
            release_changes(db, job_id, package_id)
        return artifact


def _build_offline_package(
    db: Session,
    *,
    publication_db: Session,
    job_id: uuid.UUID,
    package_id: uuid.UUID,
    scope: str,
    conversation_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    known_revisions: dict[uuid.UUID, int] | None = None,
    include_assets: str = "all",
    progress_callback: ProgressCallback | None = None,
    subject_key: str = "local:default",
    selected_conversations: list[Conversation],
    changes,
) -> OfflinePackageArtifact:
    if include_assets not in {"none", "small", "all"}:
        raise OfflinePackageError("Unsupported offline attachment mode.")
    base_revisions = target_revisions(selected_conversations[0].id, known_revisions)
    conversations = selected_conversations if changes else changed_conversations(selected_conversations, base_revisions)
    # Fail before serializing bodies, but retain final byte checks below: the
    # filesystem does not participate in the database's repeatable-read snapshot.
    affected = []
    failure_code = None
    for index, conversation in enumerate(conversations):
        _report(progress_callback, "checking_dependencies", 0, index, len(conversations))
        try:
            _check_offline_indexes(db, conversation)
            offline_continuation(db, conversation.id)
        except OfflineDependencyError as exc:
            failure_code = failure_code or str(exc)
            affected.append({"conversation_id": str(conversation.id), "code": str(exc)})
    if affected:
        raise OfflineDependencyError(failure_code, affected=affected, affected_count=len(affected))
    # Both passes use the same read snapshot. Keep only the current fetch
    # window in Python, not every ORM asset through message serialization.
    assets = _offline_asset_query(conversations, include_assets)
    asset_count = db.scalar(select(func.count()).select_from(assets.subquery())) if assets is not None else 0
    from app.core.memory import effective_total_memory_bytes, release_idle_heap
    capacity = effective_total_memory_bytes() if asset_count else None
    writeback = _CompactWriteback() if capacity and capacity <= 256 << 20 else None
    store = None
    reused = 0
    for index, asset in enumerate(_asset_rows(db, assets)):
        _report(progress_callback, "checking_dependencies", 0, index, asset_count)
        if changes and changes.has_asset(asset.sha256):
            reused += 1
            continue
        try:
            if store is None:
                store = get_asset_store()
            path = store.resolve_key(asset.storage_key)
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                raise OSError()
            if info.st_size != asset.byte_size:
                raise OfflineDependencyError("OFFLINE_ASSET_INTEGRITY", affected_count=1)
            with path.open("rb") as source:
                source.read(1)
                if writeback is not None:
                    writeback.release_cache(source)
        except OfflineDependencyError:
            raise
        except (OSError, ValueError) as exc:
            raise OfflineDependencyError("OFFLINE_ASSET_IO", affected_count=1) from exc
    asset_count -= reused
    # Include the target even for an empty delta. Never enumerate unrelated
    # conversations, estimate their assets or place their IDs in the archive.
    catalog = _catalog_for_conversations(db, selected_conversations)
    catalog_revision = catalog.revision
    total = max(len(conversations), 1)
    package_metadata = {
        "format": "chat-reader-offline-package",
        # An old reader must never interpret a partial set as a replacement.
        "version": 4 if changes else 3,
        "update_mode": "record-delta" if changes else "conversation-delta",
        "base_revisions": {str(key): value for key, value in base_revisions.items()},
        "catalog_revision": catalog_revision,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scope": scope,
        "scope_id": str(conversation_id or project_id) if scope != "all" else None,
        "projects": [project.model_dump(mode="json") for project in catalog.projects],
        "asset_mode": include_assets,
    }
    del catalog

    root = Path(get_settings().offline_storage_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    filename = f"offline-{scope}-{job_id}.crpkg"
    destination = (root / filename).resolve()
    if not destination.is_relative_to(root):
        raise OfflinePackageError("Invalid offline package path.")
    temporary = staging_path(destination)
    included_links = ArchiveLinks(temporary.parent)
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED, allowZip64=True, compresslevel=6) as archive:
            with BufferedWriter(archive.open("package.json", "w", force_zip64=True), 64 * 1024) as output:
                _write_package_payload(
                    output,
                    db,
                    package_metadata,
                    conversations,
                    subject_key=subject_key,
                    progress_callback=progress_callback,
                    included_links=included_links,
                    changes=changes,
                )
            _report(progress_callback, "packaging_assets", 92, 0, asset_count)
            if writeback is not None and asset_count >= _METADATA_BATCH_SIZE:
                # The message and search cursors are closed. Return parser
                # scratch space before the first attachment and ZIP directory.
                release_idle_heap()
            index = 0
            for asset in _asset_rows(db, assets):
                if changes and changes.has_asset(asset.sha256):
                    continue
                index += 1
                _write_verified_asset(archive, asset, progress_callback, index, asset_count,
                                      store=store, writeback=writeback)
                _report(
                    progress_callback,
                    "packaging_assets",
                    92 + round(index * 6 / max(asset_count, 1)),
                    index,
                    asset_count,
                )
        # Keep measurements from our own writer, not values supplied by the
        # client. A subsequent mode change must also work for a ready package.
        largest_member = max(item.file_size for item in archive.infolist())
        expanded_bytes = sum(item.file_size for item in archive.infolist())
        # Do not retain the writer's central directory while validation opens it again.
        del archive, output
        if writeback is not None and asset_count >= _METADATA_BATCH_SIZE:
            release_idle_heap()
        _report(progress_callback, "validating_package", 98, asset_count, asset_count)
        from app.services.exporting.archive_transaction import track_archive_object
        if not publication_db.in_transaction():
            publication_db.begin()
        published = publish_zip_artifact(
            temporary,
            destination,
            category="offline",
            artifact_id=package_id,
            required_entries=("package.json",),
        )
        track_archive_object(publication_db, LocalAssetStore(root, initialize=False), filename)
        if not authorized_export_links(publication_db, included_links, allow_detached=True):
            raise OfflineDependencyError("OFFLINE_ASSET_INTEGRITY", affected_count=1)
    finally:
        included_links.close()
        from app.services.artifact_lifecycle import discard_owned_temporary
        discard_owned_temporary(temporary, category="offline_package")
    digest = published.sha256
    artifact = OfflinePackageArtifact(
        id=package_id,
        job_id=job_id,
        subject_key=subject_key,
        scope_type=scope,
        scope_id=conversation_id or project_id,
        catalog_revision=catalog_revision,
        filename=filename,
        storage_uri=str(destination),
        sha256=digest,
        byte_size=published.byte_size,
        conversation_count=len(conversations),
        created_at=utc_now(),
    )
    previous_artifacts = (
        publication_db.query(OfflinePackageArtifact.id, BackgroundJob)
        .select_from(OfflinePackageArtifact)
        .join(BackgroundJob, BackgroundJob.id == OfflinePackageArtifact.job_id)
        .options(load_only(BackgroundJob.id, BackgroundJob.status, BackgroundJob.job_type, BackgroundJob.result))
        .filter(
            OfflinePackageArtifact.subject_key == subject_key,
            OfflinePackageArtifact.scope_type == scope,
            OfflinePackageArtifact.scope_id == (conversation_id or project_id),
        )
        .with_for_update(of=OfflinePackageArtifact)
        .yield_per(_METADATA_BATCH_SIZE)
    )
    superseded_ids = []
    for previous_id, previous_job in previous_artifacts:
        if previous_job.status != "committed" or previous_job.job_type != "offline_package":
            continue
        # Hide immediately at commit but keep a durable reference until unlink.
        # This also covers a crash after publication or a still-active response.
        previous_job.result = {**(previous_job.result or {}), "offline_superseded": True}
        superseded_ids.append(previous_id)
    publication_db.add(artifact)
    publication_db.flush()
    # The worker owns the outer transaction. Cleanup is deliberately deferred
    # until that transaction has committed successfully.
    setattr(artifact, "_superseded_ids", superseded_ids)
    setattr(artifact, "_member_sizes", (largest_member, expanded_bytes))
    _report(progress_callback, "publishing", 99, total, total)
    return artifact


def _asset_entry(name: str, first_chunk: bytes, size: int) -> str | ZipInfo:
    # Incompressible files pay for DEFLATE twice (generation and inflation)
    # and can even get larger. Only choose STORE when we have the whole
    # bounded member and independent samples agree. Preserve compression for
    # large streams with an unknown tail, small files and mixed content.
    sample = 4096
    if 4 * sample <= size == len(first_chunk):
        offsets = (0, (size - sample) // 2, size - sample)
        if all(len(zlib.compress(first_chunk[start:start + sample], 1)) >= sample for start in offsets):
            entry = ZipInfo(name, time.localtime()[:6])
            entry.compress_type = ZIP_STORED
            return entry
    return name


class _CompactWriteback:
    """Bound dirty ZIP pages across many small members as well as long streams."""
    def __init__(self):
        from app.services.adaptive_import.bounded_io import release_file_cache
        self.release_cache = release_file_cache
        self.synced = 0

    def checkpoint(self, source: BinaryIO, destination: BinaryIO) -> None:
        # A short member can share this output window with its neighbours.
        # ZipFile closes a member by seeking back to fill its local header.
        # Only flush here, leaving offsets and compression to the writer.
        self.release_cache(source)
        position = destination.tell()
        if position - self.synced >= 4 << 20:
            self.release_cache(destination, written=True)
            self.synced = position


def _write_verified_asset(
    archive, asset, callback, index: int, total: int, *, store: AssetStore | None = None,
    writeback: _CompactWriteback | None = None,
) -> None:
    """Check the exact bytes copied, with bounded reads and cancellation points."""
    digest = hashlib.sha256()
    size = 0
    last_report = time.monotonic()
    if asset.byte_size < 0:
        raise OfflinePackageError("OFFLINE_ASSET_INTEGRITY")
    try:
        path = (store or get_asset_store()).resolve_key(asset.storage_key)
        with path.open("rb") as source:
            chunk = source.read(min(_ASSET_CHUNK_BYTES, asset.byte_size + 1))
            entry = _asset_entry(f"assets/objects/{asset.id}", chunk, asset.byte_size)
            with archive.open(entry, "w", force_zip64=True) as output:
                while chunk:
                    size += len(chunk)
                    if size > asset.byte_size:
                        raise OfflinePackageError("OFFLINE_ASSET_INTEGRITY")
                    digest.update(chunk)
                    output.write(chunk)
                    if writeback is not None:
                        writeback.checkpoint(source, archive.fp)
                    if time.monotonic() - last_report >= 0.25:
                        _report(callback, "packaging_assets", 92 + round((index - 1) * 6 / max(total, 1)), index - 1, total)
                        last_report = time.monotonic()
                    chunk = source.read(min(_ASSET_CHUNK_BYTES, asset.byte_size - size + 1))
    except OSError as error:
        raise OfflinePackageError("OFFLINE_ASSET_IO") from error
    if size != asset.byte_size or digest.hexdigest() != asset.sha256:
        raise OfflinePackageError("OFFLINE_ASSET_INTEGRITY")


def _write_package_payload(
    output: BinaryIO,
    db: Session,
    package_metadata: dict[str, Any],
    conversations: list[Conversation],
    *,
    subject_key: str,
    progress_callback: ProgressCallback | None,
    included_links: ArchiveLinks,
    changes=None,
) -> None:
    output.write(b"{")
    first_field = True
    for key, value in package_metadata.items():
        first_field = _write_json_field(output, key, value, first=first_field)
    _write_json_key(output, "conversations", first=first_field)
    output.write(b"[")
    total = max(len(conversations), 1)
    tag_mapping = _offline_tag_mapping(db, [row.id for row in conversations], subject_key)
    for index, conversation in enumerate(conversations, start=1):
        if index > 1:
            output.write(b",")

        def report_conversation_phase(phase: str, processed: int, phase_total: int) -> None:
            start, end = _CONVERSATION_PHASE_RANGES[phase]
            fraction = min(1.0, processed / max(phase_total, 1))
            local_progress = start + ((end - start) * fraction)
            progress = round(90 * ((index - 1 + (local_progress / 90)) / total))
            _report(progress_callback, phase, progress, index, total)

        _write_conversation_payload(
            output,
            db,
            conversation,
            subject_key=subject_key,
            asset_mode=str(package_metadata.get("asset_mode") or "none"),
            included_links=included_links,
            tags=tag_mapping.get(conversation.id, []),
            progress_callback=report_conversation_phase,
            changes=changes,
        )
        _report(progress_callback, "packaging_conversations", min(92, round(index * 90 / total)), index, total)
    output.write(b"]")
    if changes:
        _write_json_field(output, "changes", changes.manifest(subject_key, conversations[0]), first=False)
    output.write(b"}")


def _write_conversation_payload(
    output: BinaryIO,
    db: Session,
    conversation: Conversation,
    *,
    subject_key: str,
    asset_mode: str = "none",
    progress_callback: ConversationProgressCallback | None = None,
    tags: list[str] | None = None,
    included_links: ArchiveLinks | None = None,
    changes=None,
) -> None:
    message_count = db.scalar(select(func.count()).select_from(Message).where(
        Message.conversation_id == conversation.id, Message.is_deleted.is_(False),
    ))
    notebook = (
        db.query(ConversationNotebook)
        .filter(
            ConversationNotebook.conversation_id == conversation.id,
            ConversationNotebook.subject_key == subject_key,
            ConversationNotebook.is_conflict.is_(False),
        )
        .order_by(ConversationNotebook.created_at.asc())
        .first()
    )
    position = db.query(ReadingPosition).filter(
        ReadingPosition.conversation_id == conversation.id,
        ReadingPosition.subject_key == subject_key,
    ).first()
    project_id, project_name = _conversation_project(conversation)
    from app.services.offline_continuation import offline_continuation
    metadata = {
        "id": conversation.id,
        "title": conversation.title,
        "display_title": conversation.display_title,
        "description_markdown": conversation.description_markdown,
        "source_type": conversation.source_type,
        "source_profile": conversation.source_profile,
        # The package aggregate is a completeness contract for the embedded
        # array, so derive it from the exact rows serialized below rather than
        # a conversation aggregate that may still be awaiting reconciliation.
        "message_count": message_count,
        "turn_count": conversation.turn_count,
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
        "imported_at": conversation.imported_at,
        "first_user_message": conversation.first_user_message,
        "status": conversation.status,
        "offline_revision": conversation.offline_revision,
        "render_version": conversation.render_version,
        "content_hash": conversation.content_hash,
        "project_id": project_id,
        "project_name": project_name,
        "project_context": _project_context(db, conversation.id),
        "continuation": offline_continuation(db, conversation.id),
        "tags": tags if tags is not None else _offline_conversation_tags(db, conversation.id, subject_key),
    }

    output.write(b"{")
    first_field = True
    for key, value in metadata.items():
        first_field = _write_json_field(output, key, value, first=first_field)

    def records(kind, values):
        _write_json_key(output, kind, first=False)
        if changes:
            changes.write(output, kind, values, _write_json_value)
        else:
            _write_json_array(output, values)

    if progress_callback:
        progress_callback("packaging_messages", 0, message_count)
    processed = 0

    def counted(messages):
        nonlocal processed
        for message in messages:
            yield message
            processed += 1
            del message
            if progress_callback and (processed % _MESSAGE_BATCH_SIZE == 0 or processed == message_count):
                progress_callback("packaging_messages", processed, message_count)

    with closing(_message_payloads(db, conversation.id, subject_key)) as messages:
        records("messages", counted(messages))
    if processed != message_count:
        raise OfflinePackageError("OFFLINE_MESSAGE_INCOMPLETE")
    if not message_count and progress_callback:
        progress_callback("packaging_messages", 1, 1)
    if progress_callback:
        progress_callback("packaging_headings", 0, 1)
    records(
        "headings",
        (
            _heading_payload(item)
            for item in db.query(Heading)
            .filter(Heading.conversation_id == conversation.id)
            .order_by(Heading.heading_index.asc())
            .yield_per(200)
        ),
    )
    if progress_callback:
        progress_callback("packaging_headings", 1, 1)
        progress_callback("packaging_search", 0, 1)
    records(
        "search_documents",
        (
            _search_payload(item)
            for item in db.query(SearchDocument).options(defer(SearchDocument.search_tsv))
            .filter(SearchDocument.conversation_id == conversation.id)
            .yield_per(_MESSAGE_BATCH_SIZE)
        ),
    )
    if progress_callback:
        progress_callback("packaging_search", 1, 1)
        progress_callback("packaging_annotations", 0, 1)
    records("annotations", _iter_annotations_payload(db, conversation.id, subject_key))
    if progress_callback:
        progress_callback("packaging_annotations", 1, 1)
        progress_callback("packaging_metadata", 0, 1)
    _write_json_field(
        output,
        "notebook",
        notebook_read(notebook).model_dump(mode="json") if notebook else None,
        first=False,
    )
    _write_json_field(output, "reading_position", _reading_position_payload(position), first=False)
    if progress_callback:
        progress_callback("packaging_metadata", 1, 1)
        progress_callback("packaging_attachments", 0, 1)
    with closing(_offline_attachment_payloads(db, conversation.id, asset_mode, stream_occurrences=True,
                                              included_links=included_links)) as items:
        records("attachments", items)
    if progress_callback:
        progress_callback("packaging_attachments", 1, 1)
    output.write(b"}")


def _offline_conversation_tags(db: Session, conversation_id: uuid.UUID, subject_key: str) -> list[str]:
    """Carry account-owned tag names with a package without changing v1/v2/v3 shape."""
    return _offline_tag_mapping(db, [conversation_id], subject_key).get(conversation_id, [])


def _offline_tag_mapping(db: Session, conversation_ids: list[uuid.UUID], subject_key: str) -> dict[uuid.UUID, list[str]]:
    selected = {str(value): value for value in conversation_ids}
    result: dict[uuid.UUID, set[str]] = defaultdict(set)
    if not selected:
        return {}
    for row in db.query(UserFeatureEntry).filter(
        UserFeatureEntry.subject_key == subject_key,
        UserFeatureEntry.collection == "conversation-tag",
    ).yield_per(_METADATA_BATCH_SIZE):
        value = row.value if isinstance(row.value, dict) else {}
        ids = value.get("conversation_ids") if isinstance(value.get("conversation_ids"), list) else []
        if not isinstance(value.get("name"), str):
            continue
        for item in ids:
            if str(item) in selected:
                result[selected[str(item)]].add(value["name"])
    return {cid: sorted(names, key=str.casefold) for cid, names in result.items()}


def _ordered_children(cursors: ExitStack, db: Session, statement, *, batch_size: int = _MESSAGE_BATCH_SIZE):
    """Consume each parent's rows once in the parent's SQL order, with one lookahead."""
    result = cursors.enter_context(closing(db.execute(statement.execution_options(yield_per=batch_size))))
    rows = iter(result)
    pending = next(rows, None)

    def take(parent_id):
        nonlocal pending
        while pending is not None and pending[0] == parent_id:
            yield pending
            pending = next(rows, None)

    return take


def _message_payloads(db: Session, conversation_id: uuid.UUID, subject_key: str) -> Iterator[dict[str, Any]]:
    # Separate ordered cursors avoid both the per-page IN queries and a
    # Cartesian product of history x source refs x render blocks x links.
    # order_key is unique per conversation. Consume each nested iterator
    # before advancing its parent, all inside the same read snapshot.
    live = (Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
    current = (MessageVersion.id == Message.current_version_id) & (MessageVersion.message_id == Message.id)
    messages = (
        select(Message, MessageVersion).outerjoin(MessageVersion, current)
        .options(defer(Message.delete_reason), defer(MessageVersion.edit_reason))
        .where(*live).order_by(Message.order_key)
    )
    sources = (
        select(Message.id, SourceMessageRef).join(SourceMessageRef, SourceMessageRef.message_id == Message.id)
        .options(defer(SourceMessageRef.child_node_ids))
        .where(*live).order_by(Message.order_key, SourceMessageRef.created_at, SourceMessageRef.id)
    )
    # EXISTS deduplicates multiple annotations on one version without sorting
    # or comparing the entire version (including its JSON body).
    owned_anchor = select(ConversationAnnotation.id).where(
        ConversationAnnotation.conversation_id == conversation_id,
        ConversationAnnotation.subject_key == subject_key,
        ConversationAnnotation.is_deleted.is_(False),
        ConversationAnnotation.message_id == MessageVersion.message_id,
        ConversationAnnotation.message_version_id == MessageVersion.id,
    ).exists()
    anchors = (
        select(Message.id, MessageVersion).join(MessageVersion, MessageVersion.message_id == Message.id)
        .options(defer(MessageVersion.edit_reason))
        .where(*live, MessageVersion.id.is_distinct_from(Message.current_version_id), owned_anchor)
        .order_by(Message.order_key, MessageVersion.version_number)
    )
    blocks = (
        select(Message.id, RenderBlock).select_from(Message).join(MessageVersion, current)
        .join(RenderBlock, RenderBlock.message_version_id == MessageVersion.id)
        .options(defer(RenderBlock.sanitized_html))
        .where(*live).order_by(Message.order_key, RenderBlock.block_index)
    )
    link = MessageVersionAttachment
    occurrences = (
        select(RenderBlock.id, link).select_from(Message).join(MessageVersion, current)
        .join(link, link.message_version_id == MessageVersion.id)
        .join(Attachment, (Attachment.id == link.attachment_id) & (Attachment.conversation_id == conversation_id))
        .join(RenderBlock, (RenderBlock.message_version_id == link.message_version_id)
              & (RenderBlock.block_index == link.block_index))
        .where(*live)
        .order_by(Message.order_key, RenderBlock.block_index, link.display_order, link.occurrence_key)
    )
    with ExitStack() as cursors:
        refs_for = _ordered_children(cursors, db, sources)
        anchors_for = _ordered_children(cursors, db, anchors, batch_size=_MESSAGE_BATCH_SIZE // 2)
        blocks_for = _ordered_children(cursors, db, blocks)
        links_for = _ordered_children(cursors, db, occurrences, batch_size=_METADATA_BATCH_SIZE)
        rows = cursors.enter_context(closing(db.execute(
            messages.execution_options(yield_per=_MESSAGE_BATCH_SIZE // 2)
        )))
        for message, version in rows:
            if version is None:
                raise OfflinePackageError("OFFLINE_MESSAGE_INCOMPLETE")
            yield {
                "id": message.id,
                "conversation_id": message.conversation_id,
                "role": message.role,
                "author_label": message.author_label,
                "order_key": message.order_key,
                "turn_index": message.turn_index,
                "created_at": message.created_at,
                "block_count": message.block_count,
                "char_count": message.char_count,
                "is_heavy": message.is_heavy,
                "current_version": _version_payload(version),
                "annotation_versions": (_version_payload(anchor) for _, anchor in anchors_for(message.id)),
                "source_refs": (_source_ref_record(ref) for _, ref in refs_for(message.id)),
                "render_blocks": (
                    _block_payload(block, (item for _, item in links_for(block.id)))
                    for _, block in blocks_for(message.id)
                ),
            }


def _offline_attachment_payloads(
    db: Session, conversation_id: uuid.UUID, asset_mode: str, *, stream_occurrences: bool = False,
    included_links: ArchiveLinks | None = None,
) -> Iterator[dict[str, Any]]:
    visible = (Attachment.conversation_id == conversation_id, retained_attachment())
    order = (Attachment.created_at, Attachment.id)
    attachments = (
        select(Attachment).options(joinedload(Attachment.asset_object))
        .where(*visible).order_by(*order)
    )
    link = MessageVersionAttachment
    occurrences = (
        select(Attachment.id, link, Message.id, RenderBlock.id).select_from(Attachment)
        .join(link, link.attachment_id == Attachment.id)
        .join(MessageVersion, MessageVersion.id == link.message_version_id)
        .join(Message, (Message.current_version_id == MessageVersion.id) & (Message.id == MessageVersion.message_id))
        .outerjoin(RenderBlock, (RenderBlock.message_version_id == link.message_version_id)
                   & (RenderBlock.block_index == link.block_index))
        .where(*visible, Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
        .order_by(*order, Message.order_key, link.display_order, link.occurrence_key)
    )
    with ExitStack() as cursors:
        links_for = _ordered_children(cursors, db, occurrences, batch_size=_METADATA_BATCH_SIZE)
        rows = cursors.enter_context(closing(db.scalars(attachments.execution_options(yield_per=_METADATA_BATCH_SIZE))))
        for attachment in rows:
            links = (
                _attachment_occurrence(item, message_id, block_id)
                for _, item, message_id, block_id in links_for(attachment.id)
            )
            first = next(links, None)
            items = chain((first,), links) if first else iter(())
            asset = attachment.asset_object
            downloadable = attachment_available(attachment, allow_detached=True)
            included = downloadable and (asset_mode == "all" or (asset_mode == "small" and asset.byte_size <= 10 * 1024 * 1024))
            if included and included_links is not None:
                included_links.add(attachment)
            yield {
                "id": str(attachment.id),
                "conversation_id": str(conversation_id),
                "message_id": first["message_id"] if first else None,
                "message_version_id": first["message_version_id"] if first else None,
                "display_name": attachment.display_name,
                "original_filename": attachment.original_filename,
                "declared_mime_type": attachment.declared_mime_type,
                "detected_mime_type": attachment.detected_mime_type or (
                    asset.detected_mime_type if asset else "application/octet-stream"
                ),
                "byte_size": asset.byte_size if asset else 0,
                "sha256": asset.sha256 if asset else "",
                "status": attachment.status,
                "scan_status": attachment.scan_status,
                "resolution_status": attachment.resolution_status,
                "source_type": attachment.source_type,
                "source_attachment_id": attachment.source_attachment_id,
                "occurrences": items if stream_occurrences else list(items),
                "content_path": f"assets/objects/{asset.id}" if included and asset else None,
                "downloadable": downloadable,
                "image_display_v1": selected_display(attachment),
                "image_geometry_v1": selected_geometry(attachment),
            }


def _attachment_occurrence(link: MessageVersionAttachment, message_id: uuid.UUID, block_id: uuid.UUID | None) -> dict:
    return {
        "message_id": str(message_id),
        "message_version_id": str(link.message_version_id),
        "render_block_id": str(block_id) if block_id else None,
        "occurrence_key": link.occurrence_key,
        "placement": link.placement,
        "relation_type": link.relation_type,
        "display_order": link.display_order,
        "block_index": link.block_index,
        "display_mode": link.display_mode,
        "alt_text": link.alt_text,
        "caption": link.caption,
    }


def _offline_asset_query(conversations: list[Conversation], asset_mode: str):
    if asset_mode == "none" or not conversations:
        return None
    conversation_ids = [conversation.id for conversation in conversations]
    admitted = usable_asset_predicate() & usable_reference_predicate(allow_detached=True)
    if asset_mode == "small":
        admitted &= AssetObject.byte_size <= 10 * 1024 * 1024
    # Grouping by the object PK deduplicates repeated references. As in the
    # catalog, apply the full admission predicate inside the aggregate so a
    # stale status estimate cannot cause an attachment scan per object.
    return (
        select(AssetObject.id, AssetObject.storage_key, AssetObject.byte_size, AssetObject.sha256)
        .join(Attachment, Attachment.asset_object_id == AssetObject.id)
        .where(Attachment.conversation_id.in_(conversation_ids), retained_attachment())
        .group_by(AssetObject.id)
        .having(func.count().filter(admitted) > 0)
    )


def _asset_rows(db: Session, statement):
    if statement is not None:
        ordered = statement.order_by(AssetObject.id).execution_options(yield_per=_METADATA_BATCH_SIZE)
        with closing(db.execute(ordered)) as rows:
            yield from rows


def _write_json_array(output: BinaryIO, values: Iterable[Any]) -> None:
    output.write(b"[")
    for index, value in enumerate(values):
        if index:
            output.write(b",")
        _write_json_value(output, value)
    output.write(b"]")


def _write_json_field(output: BinaryIO, key: str, value: Any, *, first: bool) -> bool:
    _write_json_key(output, key, first=first)
    _write_json_value(output, value)
    return False


def _write_json_key(output: BinaryIO, key: str, *, first: bool) -> None:
    if not first:
        output.write(b",")
    _write_json_value(output, key)
    output.write(b":")


def _write_json_value(output: BinaryIO, value: Any) -> None:
    # The outer ZIP writer coalesces these writes. Stream nested collections,
    # and escape long text in pieces rather than allocating an escaped copy
    # and its UTF-8 representation for a whole message.
    if isinstance(value, str):
        if len(value) <= 8192:
            output.write(json.encoder.encode_basestring(value).encode("utf-8"))
        else:
            for chunk in _json_chunks(value):
                output.write(chunk)
    elif isinstance(value, dict):
        output.write(b"{")
        first = True
        entries = value.items()
        if getattr(output, "sort_keys", False):
            entries = sorted(entries, key=lambda entry: str(entry[0]).encode("utf-16-be"))
        for key, item in entries:
            name = key if isinstance(key, str) else _JSON_ENCODER.encode(key)
            first = _write_json_field(output, name, item, first=first)
        output.write(b"}")
    elif value is None:
        output.write(b"null")
    elif isinstance(value, bool):
        output.write(b"true" if value else b"false")
    elif isinstance(value, (list, tuple, Iterator)):
        _write_json_array(output, value)
    else:
        output.write(_JSON_ENCODER.encode(value).encode("utf-8"))


def list_annotations_payload(db: Session, conversation_id: uuid.UUID, subject_key: str) -> list[dict[str, Any]]:
    return list(_iter_annotations_payload(db, conversation_id, subject_key))


def _iter_annotations_payload(db: Session, conversation_id: uuid.UUID, subject_key: str) -> Iterable[dict[str, Any]]:
    for item in db.query(ConversationAnnotation).filter(
        ConversationAnnotation.conversation_id == conversation_id,
        ConversationAnnotation.subject_key == subject_key,
        ConversationAnnotation.is_deleted.is_(False),
    ).order_by(ConversationAnnotation.created_at.asc()).yield_per(8):
        yield annotation_read(item).model_dump(mode="json")


def _visible_projects(conversation: Conversation) -> Iterator[Project]:
    for relation in conversation.project_links:
        project = relation.project
        if (project is not None and project.owner_user_id == conversation.owner_user_id
                and not project.is_default and not project.is_archived):
            yield project


def _conversation_project(conversation: Conversation) -> tuple[uuid.UUID | None, str | None]:
    for project in _visible_projects(conversation):
        return project.id, project.name
    return None, None


def _version_payload(version: MessageVersion | None) -> dict[str, Any] | None:
    if version is None:
        return None
    return {
        "id": version.id,
        "version_number": version.version_number,
        "plain_text": version.plain_text,
        "display_text": version.display_text,
        "blocks": version.blocks,
        "edit_type": version.edit_type,
        "created_at": version.created_at,
        "created_by": version.created_by,
        "content_hash": version.content_hash,
    }


def _block_payload(
    block: RenderBlock,
    occurrences: Iterable[MessageVersionAttachment] = (),
) -> dict[str, Any]:
    data = dict(block.data or {})
    links = iter(occurrences)
    first = next(links, None)
    if first is not None:
        # Keep the legacy singular fields for v1 readers, but expose every
        # occurrence so a block containing repeated attachments is lossless.
        data.update({
            "messageVersionId": str(first.message_version_id),
            "occurrenceKey": first.occurrence_key,
            "displayOrder": first.display_order,
            "displayMode": first.display_mode,
            "alt": first.alt_text,
            "caption": first.caption,
            "relationType": first.relation_type,
            "attachmentOccurrences": (
                {
                    "attachmentId": str(item.attachment_id),
                    "messageVersionId": str(item.message_version_id),
                    "occurrenceKey": item.occurrence_key,
                    "blockIndex": item.block_index,
                    "renderBlockId": str(block.id),
                    "startOffset": getattr(item, "start_offset", None),
                    "endOffset": getattr(item, "end_offset", None),
                    "displayOrder": item.display_order,
                    "displayMode": item.display_mode,
                    "alt": item.alt_text,
                    "caption": item.caption,
                    "relationType": item.relation_type,
                }
                for item in chain((first,), links)
            ),
        })
    return {
        "id": block.id,
        "block_index": block.block_index,
        "block_type": block.block_type,
        "plain_text": block.plain_text,
        "data": data,
        "char_count": block.char_count,
        "collapsed_by_default": block.collapsed_by_default,
        "render_priority": block.render_priority,
    }


def _heading_payload(heading: Heading) -> dict[str, Any]:
    return {
        "id": heading.id,
        "heading_index": heading.heading_index,
        "level": heading.level,
        "text": heading.text,
        "slug": heading.slug,
        "message_id": heading.message_id,
        "message_order_key": heading.order_key,
        "block_index": heading.block_index,
    }


def _search_payload(document: SearchDocument) -> dict[str, Any]:
    payload = {
        "id": document.id,
        "message_id": document.message_id,
        "message_version_id": document.message_version_id,
        "document_type": document.document_type,
        "role": document.role,
        "title": document.title,
        "plain_text": document.plain_text,
        "order_key": document.order_key,
        "turn_index": document.turn_index,
        "metadata": document.metadata_ or {},
    }
    # Most message documents index the same canonical text they display.
    # Omitting the duplicate field materially reduces large offline packages;
    # clients fall back to plain_text when search_text is absent.
    if document.search_text != document.plain_text:
        payload["search_text"] = document.search_text
    return payload


def _reading_position_payload(position: ReadingPosition | None) -> dict[str, Any] | None:
    if position is None:
        return None
    return {
        "id": position.id,
        "revision": position.revision,
        "conversation_id": position.conversation_id,
        "message_id": position.message_id,
        "block_index": position.block_index,
        "scroll_offset": position.scroll_offset,
        "anchor_data": position.anchor_data,
        "updated_at": position.updated_at,
        "created_at": position.created_at,
    }


def _catalog_revision(items: Iterable[OfflineCatalogConversation], projects: Iterable[OfflineCatalogProject]) -> str:
    value = {
        "conversations": [item.model_dump(mode="json") for item in items],
        "projects": [item.model_dump(mode="json") for item in projects],
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _revision_for(project: Project, ids: list[uuid.UUID], revisions: dict[uuid.UUID, int]) -> str:
    raw = f"{project.id}:{project.updated_at.isoformat()}:{','.join(f'{item}:{revisions.get(item, 0)}' for item in ids)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _json_value(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _report(callback: ProgressCallback | None, phase: str, progress: int, processed: int, total: int) -> None:
    if callback:
        callback(phase, max(0, min(progress, 99)), processed, total)
