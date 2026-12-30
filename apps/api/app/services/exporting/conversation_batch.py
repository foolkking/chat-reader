"""Durable multi-conversation CanJSON download, with bounded sequential writes."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import time
import uuid
import zipfile

from sqlalchemy import select

from app.services.processing_quotas import get_settings
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.export_artifact import ExportArtifact
from app.services.artifact_lifecycle import publish_zip_artifact, staging_path
from app.services.assets.asset_store import LocalAssetStore
from app.services.exporting.archive_jobs import _existing
from app.models.user import User
from app.services.exporting.archive_transaction import archive_read_snapshot, track_archive_object
from app.services.exporting.export_service import ExportError, ExportOptions, _write_export_event, export_conversation_canjson_v2
from app.services.ownership import get_owned
from app.services.exporting.selection_scope import product_quota, uuid_members

JOB_TYPE = "conversation_batch_export"
FORMAT = "chat-reader-conversation-batch"


def _require_sources(db, ids, scope, *, review_missing=False, check_limit=True):
    if not ids or len(ids) != len(set(ids)):
        raise ExportError("Select distinct conversations.", 422)
    if scope.owner_user_id is not None:
        user = db.get(User, scope.owner_user_id, populate_existing=True)
        if user is None or not user.can_login:
            raise ExportError("BATCH_EXPORT_ACCOUNT_UNAVAILABLE", 403)
    found = set(db.scalars(select(Conversation.id).where(
        uuid_members(db, Conversation.id, ids), scope.predicate(Conversation), Conversation.deleted_at.is_(None))))
    available = found == set(ids)
    if not available and not review_missing:
        raise ExportError("BATCH_EXPORT_SOURCE_UNAVAILABLE", 404)
    # A receipt starts no work. A lowered quota must not hide the outcome of
    # a previous submission, but revoked access must still hide its contents.
    if check_limit:
        cap = product_quota(db, scope.owner_user_id, "export_batch_count")
        if cap and len(ids) > cap:
            raise ExportError("BATCH_EXPORT_LIMIT", 422)
    return available


def require_receipt_sources(db, job, scope, *, conversation_id=None):
    """A retained receipt never grants access to a transferred source."""
    try:
        if job.job_type == JOB_TYPE:
            ids = [uuid.UUID(value) for value in job.payload["conversation_ids"]]
        elif conversation_id is not None and job.payload["conversation_id"] == str(conversation_id):
            ids = [conversation_id]
        else:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ExportError("BATCH_EXPORT_SOURCE_UNAVAILABLE", 404) from exc
    _require_sources(db, ids, scope, check_limit=False)


def queue_conversation_batch_export(db, *, conversation_ids, idempotency_key, ownership_scope,
                                    project_scope=None, entry_limit=None, recover_receipt=False):
    from app.services.exporting.project_scope import check_project_scope
    existing = _existing(db, ownership_scope.owner_user_id, JOB_TYPE, idempotency_key)
    ids = [str(value) for value in conversation_ids]
    origin = project_scope.model_dump(mode="json", exclude_none=True) if project_scope else None
    if existing is not None:
        # HTTP replay recovers a possibly lost response. Internal submit and
        # regenerate operations always require the current admission policy.
        _require_sources(db, conversation_ids, ownership_scope, check_limit=not recover_receipt)
        if existing.payload.get("conversation_ids") != ids or existing.payload.get("project_scope") != origin:
            raise ExportError("This request key was already used for a different selection.", 409)
        return existing
    # Whole-project drift (including a deleted member) returns a new review of
    # this owned project, not a job. Do not disclose outside/foreign sources.
    if project_scope and project_scope.mode == "whole":
        project_name = check_project_scope(db, ownership_scope, project_scope, conversation_ids)
    selected_project = project_scope is not None and project_scope.mode == "selected"
    original_available = _require_sources(db, conversation_ids, ownership_scope, review_missing=selected_project)
    # Every selected conversation becomes one ZIP member. Check new HTTP
    # submissions after ownership and receipt lookup, before creating a job.
    if entry_limit is None and project_scope:
        entry_limit = get_settings().bundle_max_entries
    if entry_limit is not None and len(conversation_ids) > entry_limit:
        raise ExportError("BATCH_EXPORT_LIMIT", 413)
    if selected_project:
        project_name = check_project_scope(db, ownership_scope, project_scope, conversation_ids,
                                           can_export_original=original_available)
    # Snapshot only two owned titles, in selection order. Task reads need no
    # conversation lookup, and an idempotent retry retains the original label.
    titles = dict(db.execute(select(Conversation.id, Conversation.display_title).where(
        Conversation.id.in_(conversation_ids[:2]), ownership_scope.predicate(Conversation),
        Conversation.deleted_at.is_(None))).all())
    source_label = " · ".join(titles[value][:160] for value in conversation_ids[:2] if titles.get(value))
    job = BackgroundJob(id=uuid.uuid4(), owner_user_id=ownership_scope.owner_user_id,
        job_type=JOB_TYPE, status="queued", phase="queued", total_items=len(ids),
        progress=0, processed_items=0, payload={"conversation_ids": ids, "source_label": source_label,
            **({"include_legacy_unowned": True} if ownership_scope.include_legacy_unowned else {}),
            **({"project_scope": origin, "project_name": project_name} if origin else {})}, result={},
        idempotency_key=idempotency_key)
    db.add(job)
    db.flush()
    return job


def create_conversation_batch_export(db, *, job, ownership_scope, progress_callback):
    ids = [uuid.UUID(value) for value in job.payload["conversation_ids"]]
    settings = get_settings()
    root = Path(settings.export_storage_dir).resolve()
    directory = (root / str(job.id)).resolve()
    if not directory.is_relative_to(root):
        raise ExportError("BATCH_EXPORT_STORAGE_UNAVAILABLE", 503)
    name = job.payload.get("project_name")
    # Keep the established download prefix for both scopes. Project exports
    # remain distinguishable without changing the generic filename.
    scope_label = f"{_safe_name(name)}-" if name else ""
    filename = f"chat-reader-export-{scope_label}{job.queued_at:%Y-%m-%d}.zip"
    destination = directory / filename
    temporary = None
    entries, counts = [], []
    expanded = 0
    last_report = 0.0
    options = ExportOptions(format="canjson_v2", message_ids=[], include_annotations=False, include_notebook=False)
    try:
        temporary = staging_path(destination)
        if len(ids) > settings.bundle_max_entries:
            raise ExportError("BATCH_EXPORT_LIMIT", 413)
        with archive_read_snapshot(db) as snapshot:
            _require_sources(snapshot, ids, ownership_scope)
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED,
                                 allowZip64=True, compresslevel=6) as archive:
                for index, conversation_id in enumerate(ids):
                    progress_callback("exporting", 5 + int(85 * index / len(ids)), index, len(ids))
                    conversation = get_owned(snapshot, Conversation, conversation_id, ownership_scope)
                    name = f"{index + 1:03}-{_safe_name(conversation.display_title)}.canonical.jsonl"
                    entries.append(name)
                    result = export_conversation_canjson_v2(
                        snapshot, conversation_id, options, record_event=False,
                        limits=settings, limit_error="BATCH_EXPORT_LIMIT",
                    )
                    counts.append(result.message_count)
                    chunks = iter(result.content)
                    try:
                        with archive.open(name, "w", force_zip64=True) as entry:
                            for chunk in chunks:
                                expanded += len(chunk)
                                if expanded > settings.bundle_max_expanded_bytes:
                                    raise ExportError("BATCH_EXPORT_LIMIT", 413)
                                entry.write(chunk)
                                if archive.fp.tell() > settings.bundle_max_compressed_bytes:
                                    raise ExportError("BATCH_EXPORT_LIMIT", 413)
                                if time.monotonic() - last_report >= 0.25:
                                    progress_callback("exporting", 5 + int(85 * index / len(ids)), index, len(ids))
                                    last_report = time.monotonic()
                    finally:
                        close = getattr(chunks, "close", None)
                        if close is not None:
                            close()
        # Recheck current access before publishing; a missing source never becomes
        # an apparently complete download with silently omitted conversations.
        _require_sources(db, ids, ownership_scope)
        progress_callback("publishing", 95, len(ids), len(ids))
        if temporary.stat().st_size > settings.bundle_max_compressed_bytes:
            raise ExportError("BATCH_EXPORT_LIMIT", 413)
        artifact_id = uuid.uuid4()
        # Also cover cancellation/commit failures after rename, not only ZIP errors.
        track_archive_object(db, LocalAssetStore(root), destination.relative_to(root).as_posix())
        published = publish_zip_artifact(temporary, destination, category="export",
            artifact_id=artifact_id, required_entries=tuple(entries))
        artifact = ExportArtifact(id=artifact_id, job_id=job.id, scope_type="conversation_batch",
            format=FORMAT, filename=filename, storage_uri=str(destination),
            sha256=published.sha256, byte_size=published.byte_size,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=24))
        db.add(artifact)
        for conversation_id, count in zip(ids, counts):
            _write_export_event(db, conversation_id, options, count)
        db.flush()
        return artifact
    except OSError as error:
        raise ExportError("BATCH_EXPORT_STORAGE_UNAVAILABLE", 503) from error
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink(missing_ok=True)


def _safe_name(value):
    text = re.sub(r"\s+", " ", re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", value)).strip()
    # Prefix/date, staging suffix and the ZIP entry suffix must fit NAME_MAX
    # even with four-byte characters on a typical production filesystem.
    return text[:80].encode("utf-8")[:180].decode("utf-8", "ignore").rstrip(" .") or "conversation"
