from __future__ import annotations
from typing import Annotated
from pydantic import AfterValidator
from app.services.processing_quotas import processing_values, quota_length

import logging
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import and_, event, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.observability import structured_event
from app.models.background_job import BackgroundJob
from app.models.import_profile import ImportInputGroup, ImportProfile, ImportProfileAlias, ImportProfilePublication, ImportProfileRevision, ImportStructureFamily
from app.models.import_record import ImportRecord
from app.models.project import Project
from app.models.source_artifact import SourceArtifact
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.adaptive_import import web_upload
from app.services.adaptive_import.archive_sources import (
    ARCHIVE_SOURCE_TYPE,
    archive_catalog_view,
    archive_file_recovery,
    remove_archive_sidecar,
)
from app.services.adaptive_import.memory_budget import import_analysis_admission, bounded_zip_session, sequential_analysis_admission
from app.services.adaptive_import.operations import queue_operation
from app.services.adaptive_import.reentry import matches_upload_action
from app.services.adaptive_import.upload_receipts import (
    find_upload_request, lock_upload_request, request_import, request_key,
    staged_binding, verify_repeated_upload,
)
from app.services.adaptive_import.profile_access import available_revisions, canonical_profile_id, publish_revision, related_profile_ids, revision_payload, visible_profile
from app.services.administration import require_root_admin, record_admin_audit, request_id_from
from app.services.adaptive_import.service import (
    add_session_source_stream,
    begin_session,
    cancel_session,
    check_family_health,
    exclude_session_source,
    list_profiles,
    preview_family_mapping,
    reclassify_archive,
    reanalyze_session,
    remove_input_group,
    remove_source_paths,
    remove_session_files,
    queue_session_analysis,
    replace_session_artifact,
    resolve_grouping,
    select_profile_revision,
    session_payload,
    session_recovery_status,
    update_profile,
    verify_family_mapping,
    validate_source_exclusion,
)
from app.services.ownership import OwnershipScope, get_owned, ownership_scope_from_request
from app.services.feature_policies import get_feature_policy, scoped_policy
from app.services.uploads import (
    UploadLimitError,
    bounded_upload_staging_sync,
    upload_size,
)

class ImportUploadRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        if self.endpoint.__name__ == "receive_upload_chunk":
            async def receive_part(request):
                from app.services.fixed_append_upload import upload_form
                async with upload_form(request, 1, file_limit=web_upload.CHUNK_BYTES, stage_sources=False) as form:
                    request._form = form
                    return await handler(request)
            return receive_part
        if self.endpoint.__name__ != "create_adaptive_import_session":
            from app.api.upload_route import stage_file_form
            return stage_file_form(self, handler, source=True)

        async def receive(request):
            # Read before FastAPI spools the form. Use the same injectable DB
            # provider as the handler, close it before receiving, then recheck
            # in stage_import_session (policy may change during an upload).
            from app.services.fixed_append_upload import upload_form
            from starlette.concurrency import run_in_threadpool
            from app.services.feature_policies import quota_bytes
            from app.api.processing_policy import short_request_db
            def policy():
                with short_request_db(request) as db:
                    return scoped_policy(db, ownership_scope_from_request(request).owner_user_id, initialize=False)
            limits = await run_in_threadpool(policy)
            async with upload_form(request, limits["import_files"], max_fields=2,
                                   file_limit=quota_bytes(limits["import_size_mb"]),
                                   total_limit=quota_bytes(limits["import_total_mb"])) as form:
                request._form = form
                return await handler(request)
        return receive


router = APIRouter(tags=["adaptive-import"], route_class=ImportUploadRoute)


class GroupSpec(BaseModel):
    artifact_ids: list[uuid.UUID] = Field(min_length=1, max_length=2)
    display_name: str | None = Field(default=None, max_length=300)


class GroupingRequest(BaseModel):
    groups: Annotated[list[GroupSpec], AfterValidator(quota_length("import_files"))] = Field(min_length=1)


class FamilyMappingRequest(BaseModel):
    profile_name: str = Field(min_length=1, max_length=200)
    mapping_spec: dict[str, Any]


class ProfileSelectionRequest(BaseModel):
    revision_id: uuid.UUID


class FamilyMappingPreviewRequest(BaseModel):
    profile_name: str = Field(default="Preview format", min_length=1, max_length=200)
    mapping_spec: dict[str, Any]
    sample_group_id: uuid.UUID | None = None


class ProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    status: str | None = None


class ImportDestinationRequest(BaseModel):
    target_project_id: uuid.UUID | None = None


class ArchiveMemberChange(BaseModel):
    member_id: uuid.UUID
    use: str
    owner_document_ids: Annotated[list[uuid.UUID], AfterValidator(quota_length("archive_catalog_links"))] = Field(default_factory=list)


class ArchiveReferenceChange(BaseModel):
    reference_id: uuid.UUID
    target_member_id: uuid.UUID | None


class ArchiveClassificationRequest(BaseModel):
    expected_version: int = Field(ge=1)
    changes: Annotated[list[ArchiveMemberChange], AfterValidator(quota_length("bundle_entries"))] = Field(default_factory=list)
    reference_changes: Annotated[list[ArchiveReferenceChange], AfterValidator(quota_length("bundle_entries"))] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_distinct_changes(self):
        if not self.changes and not self.reference_changes:
            raise ValueError("At least one classification or reference change is required.")
        ids = [item.reference_id for item in self.reference_changes]
        if len(ids) != len(set(ids)):
            raise ValueError("Each reference can only have one target.")
        return self


class RebuildPreviewRequest(BaseModel):
    expected_updated_at: datetime


@router.get("/api/adaptive-import/sessions")
def list_unfinished_sessions(
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
):
    """Pending decisions are not terminal notifications and must remain discoverable."""
    query = db.query(ImportRecord).filter(
        ownership_scope.predicate(ImportRecord),
        or_(
            ImportRecord.session_state.in_(("READY", "RESOLVING", "NEEDS_GROUPING", "FAILED", "COLLECTING", "ANALYZING", "PAUSED", "CANCELING", "IMPORTING")),
            and_(ImportRecord.session_state == "CANCELED",
                 ImportRecord.analysis_summary["_source_cleanup"]["state"].as_string().in_(("pending", "failed", "blocked"))),
        ),
        ImportRecord.status != "committed",
    )
    rows = query.options(selectinload(ImportRecord.artifacts), selectinload(ImportRecord.structure_families),
                         selectinload(ImportRecord.input_groups)).order_by(
        ImportRecord.updated_at.desc(), ImportRecord.id).offset(offset).limit(limit + 1).all()
    items = []
    total = query.count()
    from app.services.adaptive_import.source_preview import source_title
    from app.services.adaptive_import.reentry import native_sources
    from app.services.task_errors import public_task_error
    from app.services.adaptive_import.source_cleanup import public_receipt
    def destination(row):
        summary = row.analysis_summary or {}
        value = (summary.get("commit_options") or {}).get("project_id", summary.get("target_project_id"))
        try:
            return uuid.UUID(str(value)) if value else None
        except ValueError:
            return None
    targets = {destination(row) for row in rows[:limit]} - {None}
    project_names = {project.id: project.name for project in db.query(Project).filter(
        ownership_scope.predicate(Project), Project.id.in_(targets), Project.is_default.is_(False)).all()} if targets else {}
    native = native_sources(db, rows[:limit])
    for row in rows[:limit]:
        expiry = row.draft_expires_at
        if expiry and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        items.append({
            "import_id": str(row.id), "state": row.session_state, "status": row.status,
            "title": source_title(row),
            "created_at": row.created_at.isoformat(),
            "target_project_id": str(destination(row)) if destination(row) else None,
            "target_project_name": project_names.get(destination(row)),
            "analysis_task_id": (row.analysis_summary or {}).get("analysis_task_id"),
            "phase": row.phase,
            "source_cleanup": public_receipt(row),
            "error_message": public_task_error(row.error_message, fallback="IMPORT_FAILED") if row.error_message else None,
            "updated_at": row.updated_at.isoformat(),
            "expires_at": expiry.isoformat() if expiry else None,
            **session_recovery_status(row, native=native),
        })
    return {"items": items, "total": total, "has_more": len(rows) > limit, "offset": offset, "limit": limit}


@router.get("/api/adaptive-import/sessions/{import_id}/groups/{group_id}/source-preview")
def get_source_preview(
    import_id: uuid.UUID, group_id: uuid.UUID, response: Response,
    expected_updated_at: datetime = Query(...), db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
):
    from app.services.adaptive_import.source_preview import read_preview
    response.headers["Cache-Control"] = "no-store"
    record = _record(import_id, db, ownership_scope, lock=False)
    actual = record.updated_at.replace(tzinfo=timezone.utc) if record.updated_at.tzinfo is None else record.updated_at
    expected = expected_updated_at.replace(tzinfo=timezone.utc) if expected_updated_at.tzinfo is None else expected_updated_at
    if actual != expected:
        raise HTTPException(status_code=409, detail={"code": "PREVIEW_STATE_CHANGED", "message": "Refresh this import before reading the preview."})
    group = next((item for item in record.input_groups if item.id == group_id), None)
    if group is None:
        raise HTTPException(status_code=404, detail="Source group not found.")
    family = next((item for item in record.structure_families if item.id == group.family_id), None)
    if family is None or session_recovery_status(record)["draft_status"] != "ready":
        raise HTTPException(status_code=409, detail={"code": "PREVIEW_UNAVAILABLE", "message": "Rebuild the preview explicitly before viewing it."})
    try:
        return read_preview(record, group, family)
    except AdaptiveImportError as exc:
        raise HTTPException(409, detail={"code": exc.code, "message": str(exc)}) from exc


@router.get("/api/adaptive-import/requests/{request_id}")
def get_adaptive_upload_receipt(
    request_id: uuid.UUID, response: Response, db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
):
    response.headers["Cache-Control"] = "no-store"
    job = find_upload_request(db, ownership_scope, request_id)
    if job is None:
        return {"receipt": None}
    try:
        record = request_import(db, ownership_scope, job, identity_only=True)
    except AdaptiveImportError as exc:
        error = _http_error(exc)
        error.headers = {"Cache-Control": "no-store"}
        raise error from exc
    return {"receipt": {"import_id": str(record.id), "task_id": str(job.id), "status": job.status}}


@router.put("/api/adaptive-import/requests/{request_id}/chunks")
def start_chunk_upload(
    request_id: uuid.UUID, manifest: web_upload.Manifest, request: Request, db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
):
    if manifest.append_target and not getattr(getattr(request.state, "auth", None), "user_id", None):
        raise HTTPException(401)
    try:
        return web_upload.start(db, ownership_scope, request_id, manifest)
    except AdaptiveImportError as exc:
        raise _http_error(exc) from exc


@router.post("/api/adaptive-import/requests/{request_id}/chunks")
def receive_upload_chunk(
    request_id: uuid.UUID, offset: int = Query(ge=0), sha256: str = Header(alias="X-Chunk-SHA256", pattern="^[a-f0-9]{64}$"),
    chunk: UploadFile = File(...), db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
):
    try:
        return web_upload.receive(db, ownership_scope, request_id, offset, chunk, sha256)
    except AdaptiveImportError as exc:
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        raise _upload_error(exc) from exc


@router.post("/api/adaptive-import/sessions", status_code=status.HTTP_201_CREATED)
def create_adaptive_import_session(
    files: list[UploadFile] = File(...),
    repair_profile_id: uuid.UUID | None = Form(default=None),
    target_project_id: uuid.UUID | None = Form(default=None),
    idempotency_key: uuid.UUID | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    return stage_import_session(files, repair_profile_id, target_project_id, idempotency_key, db, ownership_scope)


def _upload_response(record, device):
    # Device uploads only acknowledge acceptance. Building a web review here
    # loads every artifact, family and group, including on a replay.
    if device is not None:
        return {"import_id": str(record.id), "state": record.session_state}
    return session_payload(record)


def stage_import_session(files, repair_profile_id, target_project_id, idempotency_key, db, ownership_scope, *, device=None, append_only=None):
    requested_target_project_id = target_project_id
    if not files:
        raise HTTPException(status_code=400, detail={"code": "FILES_REQUIRED", "message": "Choose at least one JSON, Markdown, or ZIP source file."})
    if idempotency_key is not None:
        try:
            # Before policy initialization: on a fresh instance the first
            # request can hold its creation lock until this upload commits.
            # A same-request repeat must still fail fast rather than queue.
            lock_upload_request(db, ownership_scope, idempotency_key)
        except AdaptiveImportError as exc:
            db.rollback()
            raise _http_error(exc) from exc
    # Keep the permission row alive while scoped_policy resolves this owner.
    policy = get_feature_policy(db)
    if not policy.allow_user_import:
        raise HTTPException(status_code=403, detail={"code": "IMPORT_DISABLED", "message": "User import is disabled by the system administrator."})
    if target_project_id is not None:
        target_project = get_owned(db, Project, target_project_id, ownership_scope)
        if target_project is None:
            raise HTTPException(status_code=404, detail={"code": "IMPORT_PROJECT_NOT_FOUND", "message": "The selected import project is unavailable."})
        if target_project.is_archived:
            raise HTTPException(status_code=409, detail={"code": "IMPORT_PROJECT_ARCHIVED", "message": "Restore the selected project before importing into it."})
        if target_project.is_default:
            target_project_id = None
    fixed_target = bool(append_only and append_only.get("target") and not device)
    limits = scoped_policy(db, ownership_scope.owner_user_id)
    if limits["import_files"] and len(files) > limits["import_files"]:
        raise HTTPException(422, {"code": "FILE_COUNT_LIMIT", "max_files": limits["import_files"]})
    size = limits["plugin_size_mb" if device else "append_size_mb" if fixed_target else "import_size_mb"]
    max_bytes = size * 1024 * 1024 if size else None
    total_limit = limits["import_total_mb"] * 1024 * 1024 if not fixed_target and not device and limits["import_total_mb"] else None
    sizes = [upload_size(item) for item in files]
    if max_bytes is not None and any(size > max_bytes for size in sizes):
        raise HTTPException(
            status_code=413,
            detail={"code": "FILE_TOO_LARGE", "message": "A source file exceeds the configured per-file limit."},
        )
    if total_limit is not None and sum(sizes) > total_limit:
        raise HTTPException(
            status_code=413,
            detail={"code": "SESSION_TOO_LARGE", "message": "The combined files exceed the configured import total."},
        )
    record: ImportRecord | None = None
    commit_attempted = False
    try:
        with (processing_values(limits) if device is not None else nullcontext()), bounded_upload_staging_sync(files):
            previous = find_upload_request(db, ownership_scope, idempotency_key) if idempotency_key is not None else None
            if previous is None and idempotency_key is not None and web_upload.pending(db, ownership_scope, idempotency_key):
                raise HTTPException(409, {"code": "IMPORT_UPLOAD_REQUEST_PENDING"})
            if previous is not None:
                existing = request_import(db, ownership_scope, previous)
                if not matches_upload_action(existing, device=device, append_only=append_only):
                    raise HTTPException(409, "Request belongs to a different import action or client.")
                verify_repeated_upload(previous, files, repair_profile_id, requested_target_project_id,
                    max_file_bytes=max_bytes, total_limit=total_limit)
                return _upload_response(existing, device)
            record = begin_session(
                db,
                len(files),
                repair_profile_id=repair_profile_id,
                target_project_id=target_project_id,
                owner_user_id=ownership_scope.owner_user_id,
                file_count_limit=limits["import_files"] if device is not None else None,
            )
            if device:
                record.analysis_summary = {**(record.analysis_summary or {}), "extension_device": str(device)}
            if append_only:
                record.analysis_summary = {**(record.analysis_summary or {}), "append_only": append_only}
            for item in files:
                item.file.seek(0)
                add_session_source_stream(
                    db,
                    record,
                    item.filename or "upload",
                    item.file,
                    max_file_bytes=max_bytes,
                    **({"fixed_target": True} if fixed_target else {}),
                )
            job = queue_session_analysis(db, record)
            if idempotency_key is not None:
                job.idempotency_key = request_key(idempotency_key)
                job.payload = {**job.payload, "upload_binding":
                    staged_binding(record, repair_profile_id, requested_target_project_id)}
            # Once COMMIT starts its outcome may be unknown to this request.
            # A refresh/response failure cannot revoke a durable queued job.
            commit_attempted = True
            db.commit()
            if device is not None:
                db.refresh(record, attribute_names=["id", "session_state"])
            else:
                db.refresh(record)
        return _upload_response(record, device)
    except HTTPException:
        db.rollback()
        raise
    except UploadLimitError as exc:
        db.rollback()
        if record is not None and not commit_attempted:
            _remove_failed_session(record.id)
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": "APPEND_STORAGE_FULL" if fixed_target and exc.status_code == 507 else exc.code,
                    "message": str(exc)},
            headers={"Retry-After": "15"} if exc.status_code == 429 else None,
        ) from exc
    except AdaptiveImportError as exc:
        db.rollback()
        if record is not None and not commit_attempted:
            _remove_failed_session(record.id)
        raise _http_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        if record is not None and not commit_attempted:
            _remove_failed_session(record.id)
        message = (
            "Import analysis submission is not confirmed. Check Tasks before uploading again."
            if commit_attempted else "Import analysis could not be saved."
        )
        raise HTTPException(status_code=500, detail={"code": "SESSION_PERSISTENCE_FAILED", "message": message}) from exc
    except Exception as exc:
        db.rollback()
        if record is not None and not commit_attempted:
            _remove_failed_session(record.id)
        message = (
            "Import analysis submission is not confirmed. Check Tasks before uploading again."
            if commit_attempted else "Import analysis failed safely."
        )
        raise HTTPException(status_code=500, detail={"code": "SESSION_ANALYSIS_FAILED", "message": message}) from exc


def _remove_failed_session(import_id: uuid.UUID) -> None:
    try:
        remove_session_files(import_id)
    except (OSError, RuntimeError, ValueError) as exc:
        # This is only pre-COMMIT admission rollback. A failed filesystem
        # cleanup must not turn a definite 413/422 into an unknown submission.
        # Durable explicit-disposal receipts use their separate cleanup path.
        structured_event(logging.getLogger(__name__), logging.WARNING,
                         "import_admission_cleanup_failed", error_class=type(exc).__name__)


@router.get("/api/adaptive-import/sessions/{import_id}")
def get_adaptive_import_session(
    import_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope, lock=False, allow_native=True)
    result = session_payload(record)
    task_id = result.get("analysis_task_id")
    if task_id and record.session_state in {"ANALYZING", "COLLECTING"}:
        job = get_owned(db, BackgroundJob, uuid.UUID(str(task_id)), ownership_scope)
        if job is not None and job.job_type == "adaptive_import_analysis":
            result.update(phase=job.phase, progress=job.progress)
            result["analysis_progress"] = (job.result or {}).get("analysis_progress")
            if job.status == "cancelling":
                result["state"] = "CANCELING"
    return result


@router.post("/api/adaptive-import/sessions/{import_id}/rebuild-preview", status_code=202)
def rebuild_adaptive_preview(
    import_id: uuid.UUID, payload: RebuildPreviewRequest, db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(status_code=403, detail={"code": "IMPORT_DISABLED", "message": "User import is disabled."})
    recovery = session_recovery_status(record)
    expected = payload.expected_updated_at.replace(tzinfo=timezone.utc) if payload.expected_updated_at.tzinfo is None else payload.expected_updated_at
    actual = record.updated_at.replace(tzinfo=timezone.utc) if record.updated_at.tzinfo is None else record.updated_at
    if actual != expected or "rebuild_preview" not in recovery["allowed_actions"]:
        raise HTTPException(status_code=409, detail={"code": "PREVIEW_STATE_CHANGED", "message": "Refresh this session before rebuilding its preview. Saved configuration is retained."})
    queue_session_analysis(db, record, rebuild_preview=True)
    db.commit()
    db.refresh(record)
    return session_payload(record)


@router.post("/api/adaptive-import/sessions/{import_id}/resume", status_code=202)
def resume_adaptive_import_session(
    import_id: uuid.UUID, payload: RebuildPreviewRequest, db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(status_code=403, detail={"code": "IMPORT_DISABLED", "message": "User import is disabled."})
    expected = payload.expected_updated_at.replace(tzinfo=timezone.utc) if payload.expected_updated_at.tzinfo is None else payload.expected_updated_at
    actual = record.updated_at.replace(tzinfo=timezone.utc) if record.updated_at.tzinfo is None else record.updated_at
    if record.session_state != "PAUSED" or actual != expected:
        raise HTTPException(status_code=409, detail={"code": "SESSION_STATE_CHANGED", "message": "Refresh this session before continuing. Saved files and configuration are retained."})
    if not session_recovery_status(record)["source_available"]:
        raise HTTPException(status_code=409, detail={"code": "SOURCE_MISSING", "message": "A retained source is unavailable. Replace it before continuing."})
    previous = ((record.analysis_summary or {}).get("pause") or {}).get("previous_state", "COLLECTING")
    job = queue_session_analysis(db, record)
    job.payload = {**job.payload, "resume_session": True, "previous_state": previous}
    db.commit()
    db.refresh(record)
    return session_payload(record)


@router.delete("/api/adaptive-import/sessions/{import_id}", status_code=status.HTTP_204_NO_CONTENT)
def cancel_adaptive_import_session(
    import_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
    expected_updated_at: datetime | None = None,
) -> None:
    from app.services.worker_maintenance import bound_worker_transaction
    from app.services.execution_control import request_stop
    from app.models.task_execution_control import TaskExecutionControl
    bound_worker_transaction(db)
    # Keep analysis cancellation job-first; the worker owns the record lock
    # while parsing and must still be able to observe this cancellation.
    record = _record(import_id, db, ownership_scope, lock=False, allow_native=True)
    def require_version():
        if expected_updated_at is None:
            return  # Compatibility for existing clients; new UI always binds a version.
        actual = record.updated_at.replace(tzinfo=timezone.utc) if record.updated_at.tzinfo is None else record.updated_at
        expected = expected_updated_at.replace(tzinfo=timezone.utc) if expected_updated_at.tzinfo is None else expected_updated_at
        if actual != expected:
            raise HTTPException(status_code=409, detail={"code": "SESSION_STATE_CHANGED", "message": "Refresh this import before discarding it."})
    require_version()
    try:
        task_id = (record.analysis_summary or {}).get("analysis_task_id")
        # A stop request must not queue behind the executor's canonical row
        # locks. Explicit session deletion requests discard only after the
        # supervised analysis has actually exited and its outcome is known.
        control = db.query(TaskExecutionControl).filter_by(task_id=uuid.UUID(str(task_id)), finished_at=None).with_for_update(skip_locked=True).one_or_none() if task_id else None
        if control and control.finished_at is None and control.task_kind == "job" and str(control.task_id) == str(task_id):
            owned_job = get_owned(db, BackgroundJob, control.task_id, ownership_scope)
            if owned_job and owned_job.job_type == "adaptive_import_analysis" and owned_job.attempt_count == control.attempt:
                request_stop(db, control, disposition="discard")
                db.commit()
                return
        job = None
        if task_id:
            try:
                job = (
                    db.query(BackgroundJob)
                    .filter(
                        BackgroundJob.id == uuid.UUID(str(task_id)),
                        ownership_scope.predicate(BackgroundJob),
                        BackgroundJob.job_type == "adaptive_import_analysis",
                    )
                    .with_for_update()
                    .one_or_none()
                )
            except ValueError:
                job = None
        if job is not None and job.status == "processing":
            now = datetime.now(timezone.utc)
            job.status = "cancelling"
            job.phase = "cancelling"
            job.heartbeat_at = now
            # The worker owns a transaction on this ImportRecord. Only update
            # its job here; writing the record would wait on that transaction
            # and could deadlock the worker's final cancellation check.
        elif job is not None and job.status == "cancelling":
            pass
        else:
            # A terminal analysis job does not own the record any more. Lock
            # and refresh it before deleting files: canonical commit may have
            # started after the initial read above.
            db.refresh(record, with_for_update=True)
            require_version()
            if job is not None and job.status == "queued":
                now = datetime.now(timezone.utc)
                job.status = "cancelled"
                job.phase = "cancelled"
                job.completed_at = now
                job.heartbeat_at = now
            cancel_session(record)
        db.commit()
    except AdaptiveImportError as exc:
        db.rollback()
        raise _http_error(exc) from exc


@router.put("/api/adaptive-import/sessions/{import_id}/groups")
def update_adaptive_import_groups(
    import_id: uuid.UUID,
    payload: GroupingRequest,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    if bounded_zip_session(record):
        return queue_operation(db, record, "groups", payload.model_dump(mode="json"))
    try:
        with sequential_analysis_admission(db, record):
            resolve_grouping(db, record, [item.model_dump(mode="json") for item in payload.groups])
        db.commit()
        db.refresh(record)
        return session_payload(record)
    except AdaptiveImportError as exc:
        db.rollback()
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        db.rollback()
        raise _upload_error(exc) from exc


@router.post("/api/adaptive-import/sessions/{import_id}/reanalyze")
def reanalyze_adaptive_import_session(
    import_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    if bounded_zip_session(record):
        return queue_operation(db, record, "reanalyze")
    try:
        with sequential_analysis_admission(db, record):
            reanalyze_session(db, record)
        db.commit()
        db.refresh(record)
        return session_payload(record)
    except AdaptiveImportError as exc:
        db.rollback()
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        db.rollback()
        raise _upload_error(exc) from exc


@router.put("/api/adaptive-import/sessions/{import_id}/destination")
def update_adaptive_import_destination(
    import_id: uuid.UUID,
    payload: ImportDestinationRequest,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    record = (
        db.query(ImportRecord)
        .filter(ImportRecord.id == record.id)
        .with_for_update()
        .one()
    )
    if record.status in {"queued", "processing", "committed"} or record.session_state in {"IMPORTING", "COMPLETED", "CANCELED"}:
        raise HTTPException(status_code=409, detail={"code": "IMPORT_DESTINATION_LOCKED", "message": "The destination can no longer be changed for this import."})

    target_project_id = payload.target_project_id
    if target_project_id is not None:
        target_project = get_owned(db, Project, target_project_id, ownership_scope)
        if target_project is None:
            raise HTTPException(status_code=404, detail={"code": "IMPORT_PROJECT_NOT_FOUND", "message": "The selected import project is unavailable."})
        if target_project.is_archived:
            raise HTTPException(status_code=409, detail={"code": "IMPORT_PROJECT_ARCHIVED", "message": "Restore the selected project before importing into it."})
        if target_project.is_default:
            target_project_id = None

    summary = dict(record.analysis_summary or {})
    summary["target_project_id"] = str(target_project_id) if target_project_id else None
    commit_options = dict(summary.get("commit_options") or {})
    commit_options["project_id"] = str(target_project_id) if target_project_id else None
    summary["commit_options"] = commit_options
    record.analysis_summary = summary
    db.commit()
    db.refresh(record)
    return session_payload(record)


def _commit_source_files(db: Session) -> Exception | None:
    """Return uncertain errors so file recovery exits normally before we report them.

    A rejected flush/before_commit still needs the old catalog and draft. Once
    the connection sends COMMIT, even a broken reply can mean durable new rows.
    """
    connection = db.connection()
    dispatched = False

    def committing(_connection):
        nonlocal dispatched
        dispatched = True

    event.listen(connection, "commit", committing)
    try:
        db.commit()
    except Exception as exc:
        if not dispatched:
            raise
        return exc
    finally:
        event.remove(connection, "commit", committing)
    return None


@router.put("/api/adaptive-import/sessions/{import_id}/artifacts/{artifact_id}")
def replace_adaptive_import_artifact(
    import_id: uuid.UUID,
    artifact_id: uuid.UUID,
    file: UploadFile = File(...),
    expected_updated_at: datetime | None = Form(default=None),
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    artifact = _artifact(import_id, artifact_id, db)
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(status_code=403, detail={"code": "IMPORT_DISABLED", "message": "User import is disabled by the system administrator."})
    from app.services.adaptive_import.service import _require_session_state, SOURCE_REPAIR_STATES
    try:
        _require_session_state(record, SOURCE_REPAIR_STATES)
    except AdaptiveImportError as exc:
        raise _http_error(exc) from exc
    if getattr(artifact, "source_type", None) == "adaptive_archive_document":
        raise HTTPException(status_code=409, detail={"code": "ARCHIVE_CLASSIFICATION_REQUIRED", "message": "Replace the original ZIP rather than its derived document."})
    if getattr(record, "committed_at", None) is not None or getattr(record, "status", None) in {"queued", "processing", "committed"}:
        raise HTTPException(status_code=409, detail={"code": "SESSION_STATE_INVALID", "message": "Canonical import has already started."})
    if record.session_state in {"FAILED", "PAUSED"} or isinstance(expected_updated_at, datetime):
        actual = record.updated_at.replace(tzinfo=timezone.utc) if record.updated_at.tzinfo is None else record.updated_at
        expected = (expected_updated_at.replace(tzinfo=timezone.utc)
                    if isinstance(expected_updated_at, datetime) and expected_updated_at.tzinfo is None
                    else expected_updated_at)
        if actual != expected:
            raise HTTPException(status_code=409, detail={"code": "SESSION_STATE_CHANGED", "message": "Refresh this session before replacing a source. Other files and settings are retained."})
    new_path = None
    preserve_publication = False
    # Keep the route testable with the minimal source artifact shape used by
    # the responsiveness harness; the real ownership lookup always returns a
    # full SourceArtifact.
    was_archive = getattr(artifact, "source_type", None) == ARCHIVE_SOURCE_TYPE
    replacement_is_archive = (Path(file.filename or "replacement").suffix.casefold() == ".zip")
    from app.services.adaptive_import.service import source_byte_limits
    maximum, session_limit = source_byte_limits(db, record)
    # Upload quotas do not choose the execution protocol. In particular, a
    # zero aggregate quota must not silently switch the legacy synchronous
    # repair/rollback contract to 202 with a staged replacement left behind.
    if get_settings().import_bounded_zip_enabled:
        from dataclasses import asdict
        from app.services.storage.local_storage import save_import_file_stream
        try:
            size = upload_size(file)
            if maximum is not None and size > maximum:
                raise AdaptiveImportError("FILE_TOO_LARGE", "The replacement exceeds the per-file limit.", layer="file")
            if session_limit is not None and record.total_bytes - artifact.byte_size + size > session_limit:
                raise AdaptiveImportError("SESSION_TOO_LARGE", "The replacement exceeds the session limit.", layer="file")
            with bounded_upload_staging_sync([file]):
                stored, digest = save_import_file_stream(record.id, file.filename or "replacement", file.file,
                                                        max_bytes=maximum, chunk_size=64 * 1024, check_disk=True)
        except AdaptiveImportError as exc:
            raise _http_error(exc) from exc
        except UploadLimitError as exc:
            raise _upload_error(exc) from exc
        return queue_operation(db, record, "replace", {
            "artifact_id": str(artifact.id), "filename": file.filename or "replacement",
            "stored": asdict(stored), "sha256": digest,
        })
    try:
        sizes = [
            int(getattr(item, "byte_size", 0) or 0)
            for item in record.artifacts
            if item.id != artifact_id
        ]
        sizes.append(upload_size(file))
        with archive_file_recovery(record) if was_archive or replacement_is_archive else nullcontext():
            with import_analysis_admission(
                db,
                record,
                stage="analysis",
                sizes=sizes,
                replacement=(artifact_id, file),
            ):
                from app.services.storage.local_storage import save_import_file_stream

                file.file.seek(0)
                with bounded_upload_staging_sync([file]):
                    stored, digest = save_import_file_stream(
                        record.id,
                        file.filename or "replacement",
                        file.file,
                        max_bytes=maximum,
                        chunk_size=64 * 1024,
                        check_disk=True,
                    )
                new_path = Path(get_settings().import_storage_dir) / str(record.id) / stored.safe_filename
                old_paths, new_path = replace_session_artifact(
                    db,
                    record,
                    artifact,
                    filename=file.filename or "replacement",
                    stored_source=(stored, digest),
                )
            commit_error = _commit_source_files(db)
            preserve_publication = True
        if commit_error is not None:
            # An exception in after_commit leaves the Session unable to roll back.
            db.close()
            raise SQLAlchemyError("Commit result unconfirmed") from commit_error
        db.refresh(record)
        remove_source_paths(old_paths)
        if was_archive and not replacement_is_archive:
            remove_archive_sidecar(import_id, artifact_id)
        return session_payload(record)
    except AdaptiveImportError as exc:
        db.rollback()
        if new_path is not None and not preserve_publication:
            remove_source_paths([new_path])
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        db.rollback()
        if new_path is not None and not preserve_publication:
            remove_source_paths([new_path])
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
            headers={"Retry-After": "15"} if exc.status_code == 429 else None,
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        if new_path is not None and not preserve_publication:
            remove_source_paths([new_path])
        raise HTTPException(
            status_code=500,
            detail={
                "code": "SOURCE_REPLACEMENT_RESPONSE_UNCONFIRMED" if preserve_publication else "SOURCE_REPLACEMENT_FAILED",
                "message": "The replacement result is unconfirmed. Refresh the session before retrying."
                if preserve_publication else "The replacement could not be saved.",
            },
        ) from exc
    except Exception:
        db.rollback()
        if new_path is not None and not preserve_publication:
            remove_source_paths([new_path])
        raise


@router.delete("/api/adaptive-import/sessions/{import_id}/artifacts/{artifact_id}")
def exclude_adaptive_import_source(
    import_id: uuid.UUID,
    artifact_id: uuid.UUID,
    payload: RebuildPreviewRequest,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    artifact = _artifact(import_id, artifact_id, db)
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(status_code=403, detail={"code": "IMPORT_DISABLED", "message": "User import is disabled."})
    actual = record.updated_at.replace(tzinfo=timezone.utc) if record.updated_at.tzinfo is None else record.updated_at
    expected = payload.expected_updated_at
    if expected.tzinfo is None:
        expected = expected.replace(tzinfo=timezone.utc)
    if actual != expected:
        raise HTTPException(status_code=409, detail={"code": "SESSION_STATE_CHANGED", "message": "Refresh the session before excluding a source."})
    try:
        validate_source_exclusion(record, artifact)
        arguments = {"artifact_id": str(artifact.id)}
        if get_settings().import_bounded_zip_enabled:
            return queue_operation(db, record, "exclude_source", arguments)
        from app.services.adaptive_import.operations import operation_admission
        # Admission must not reopen or charge the source being excluded.
        with operation_admission(db, record, {"operation": "exclude_source", "arguments": arguments}):
            with archive_file_recovery(record):
                exclude_session_source(db, record, artifact)
            # Do not erase newly published files on an uncertain COMMIT
            # acknowledgement: the transaction may already reference them.
            db.commit()
        db.refresh(record)
        return session_payload(record)
    except AdaptiveImportError as exc:
        db.rollback()
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        db.rollback()
        raise _upload_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail={
            "code": "SOURCE_EXCLUSION_RESPONSE_UNCONFIRMED",
            "message": "The exclusion result is unconfirmed. Refresh this session before another change.",
        }) from exc


@router.get("/api/adaptive-import/sessions/{import_id}/archives/{artifact_id}")
def get_adaptive_import_archive(
    import_id: uuid.UUID,
    artifact_id: uuid.UUID,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    try:
        catalog = archive_catalog_view(record, artifact_id)
        members = catalog.get("members") or []
        references = catalog.get("unresolved_references") or []
        return {
            key: value
            for key, value in catalog.items()
            if key not in {"members", "unresolved_references"}
        } | {
            "members": members[offset:offset + limit],
            "member_count": len(members),
            "unresolved_references": references[offset:offset + limit],
            "reference_count": len(references),
            "offset": offset,
            "limit": limit,
            "has_more": offset + limit < max(len(members), len(references)),
        }
    except AdaptiveImportError as exc:
        raise _http_error(exc) from exc


@router.put("/api/adaptive-import/sessions/{import_id}/archives/{artifact_id}")
def update_adaptive_import_archive(
    import_id: uuid.UUID,
    artifact_id: uuid.UUID,
    payload: ArchiveClassificationRequest,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    artifact = _artifact(import_id, artifact_id, db)
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(status_code=403, detail={"code": "IMPORT_DISABLED", "message": "User import is disabled by the system administrator."})
    removed_paths: list[Path] = []
    bounded_archive = bounded_zip_session(record)
    if (bounded_archive or artifact.source_type == "adaptive_archive") and (
        int((artifact.parsed_summary or {}).get("classification_version") or 0) != payload.expected_version
    ):
        raise HTTPException(status_code=409, detail={
            "code": "ARCHIVE_CLASSIFICATION_STALE", "message": "The ZIP preview changed. Refresh before saving.",
        })
    if bounded_archive:
        return queue_operation(db, record, "classification", {
            "artifact_id": str(artifact.id), **payload.model_dump(mode="json"),
        })
    preserve_publication = False
    try:
        with archive_file_recovery(record):
            with sequential_analysis_admission(db, record, archive_changes={
                "artifact_id": str(artifact.id), **payload.model_dump(mode="json"),
            }):
                removed_paths = reclassify_archive(
                    db,
                    record,
                    artifact,
                    expected_version=payload.expected_version,
                    changes=[item.model_dump(mode="json") for item in payload.changes],
                    reference_changes=[item.model_dump(mode="json") for item in payload.reference_changes],
                )
            commit_error = _commit_source_files(db)
            preserve_publication = True
        if commit_error is not None:
            # An exception in after_commit leaves the Session unable to roll back.
            db.close()
            raise SQLAlchemyError("Commit result unconfirmed") from commit_error
        db.refresh(record)
        remove_source_paths(removed_paths)
        return session_payload(record)
    except AdaptiveImportError as exc:
        db.rollback()
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        db.rollback()
        raise _upload_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail={
                "code": "ARCHIVE_CLASSIFICATION_RESPONSE_UNCONFIRMED" if preserve_publication else "ARCHIVE_CLASSIFICATION_FAILED",
                "message": "The selection result is unconfirmed. Refresh the ZIP preview before retrying."
                if preserve_publication else "The ZIP contents selection could not be saved.",
            },
        ) from exc


@router.delete("/api/adaptive-import/sessions/{import_id}/groups/{group_id}")
def exclude_adaptive_import_group(
    import_id: uuid.UUID,
    group_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    group = _group(import_id, group_id, db)
    if bounded_zip_session(record):
        return queue_operation(db, record, "exclude", {"group_id": str(group.id)})
    try:
        with sequential_analysis_admission(db, record):
            removed_paths = remove_input_group(db, record, group)
        db.commit()
        db.refresh(record)
        remove_source_paths(removed_paths)
        return session_payload(record)
    except AdaptiveImportError as exc:
        db.rollback()
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        db.rollback()
        raise _upload_error(exc) from exc


@router.post("/api/adaptive-import/sessions/{import_id}/families/{family_id}/mapping")
def save_family_mapping(
    import_id: uuid.UUID,
    family_id: uuid.UUID,
    payload: FamilyMappingRequest,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    family = _family(import_id, family_id, db)
    if bounded_zip_session(record):
        return queue_operation(db, record, "mapping", {"family_id": str(family.id), **payload.model_dump(mode="json")})
    try:
        with sequential_analysis_admission(db, record):
            verify_family_mapping(
                db, record, family, mapping_spec=payload.mapping_spec, profile_name=payload.profile_name.strip()
            )
        db.commit()
        db.refresh(record)
        return session_payload(record)
    except AdaptiveImportError as exc:
        db.rollback()
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        db.rollback()
        raise _upload_error(exc) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"code": "PROFILE_VALIDATION_FAILED", "message": str(exc)}) from exc


@router.post("/api/adaptive-import/sessions/{import_id}/families/{family_id}/health")
def check_format_health(
    import_id: uuid.UUID, family_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    family = _family(import_id, family_id, db)
    if bounded_zip_session(record):
        return queue_operation(db, record, "health", {"family_id": str(family.id)})
    try:
        with sequential_analysis_admission(db, record):
            result = check_family_health(db, record, family)
        db.commit()
        return result
    except AdaptiveImportError as exc:
        db.rollback()
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        db.rollback()
        raise _upload_error(exc) from exc


@router.post("/api/adaptive-import/sessions/{import_id}/families/{family_id}/mapping/preview")
def preview_family_mapping_route(
    import_id: uuid.UUID,
    family_id: uuid.UUID,
    payload: FamilyMappingPreviewRequest,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    family = _family(import_id, family_id, db)
    if bounded_zip_session(record):
        return queue_operation(db, record, "preview", {"family_id": str(family.id), **payload.model_dump(mode="json")})
    try:
        with sequential_analysis_admission(db, record):
            return preview_family_mapping(
                record,
                family,
                mapping_spec=payload.mapping_spec,
                profile_name=payload.profile_name.strip(),
                sample_group_id=payload.sample_group_id,
            )
    except AdaptiveImportError as exc:
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        raise _upload_error(exc) from exc


@router.post("/api/adaptive-import/sessions/{import_id}/families/{family_id}/profile")
def choose_family_profile(
    import_id: uuid.UUID,
    family_id: uuid.UUID,
    payload: ProfileSelectionRequest,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    record = _record(import_id, db, ownership_scope)
    family = _family(import_id, family_id, db)
    if bounded_zip_session(record):
        return queue_operation(db, record, "profile", {"family_id": str(family.id), **payload.model_dump(mode="json")})
    try:
        with sequential_analysis_admission(db, record):
            select_profile_revision(db, record, family, payload.revision_id)
        db.commit()
        db.refresh(record)
        return session_payload(record)
    except AdaptiveImportError as exc:
        db.rollback()
        raise _http_error(exc) from exc
    except UploadLimitError as exc:
        db.rollback()
        raise _upload_error(exc) from exc


@router.get("/api/import-formats")
def get_import_formats(
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> list[dict[str, Any]]:
    return list_profiles(db, ownership_scope.owner_user_id)


@router.patch("/api/import-formats/{profile_id}")
def patch_import_format(
    profile_id: uuid.UUID,
    payload: ProfileUpdateRequest,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> dict[str, Any]:
    profile = visible_profile(db, ownership_scope.owner_user_id, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Import profile not found.")
    values = payload.model_dump(exclude_none=True)
    try:
        update_profile(db, profile, values, owner_user_id=ownership_scope.owner_user_id)
        db.commit()
        db.refresh(profile)
        return next(
            item
            for item in list_profiles(db, ownership_scope.owner_user_id)
            if item.get("id") == str(profile.id)
        )
    except AdaptiveImportError as exc:
        db.rollback()
        raise _http_error(exc) from exc


@router.delete("/api/import-formats/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_import_format(
    profile_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> None:
    profile = visible_profile(db, ownership_scope.owner_user_id, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Import profile not found.")
    if profile.kind != "LEARNED":
        raise HTTPException(status_code=409, detail={"code": "BUILTIN_READ_ONLY", "message": "Built-in import profiles cannot be deleted."})
    update_profile(db, profile, {"hidden": True}, owner_user_id=ownership_scope.owner_user_id)
    db.commit()


@router.get("/api/import-formats/{profile_id}/revisions")
def get_import_format_revisions(
    profile_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> list[dict[str, Any]]:
    profile = visible_profile(db, ownership_scope.owner_user_id, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Import profile not found.")
    visible = [revision for candidate, revision in available_revisions(db, ownership_scope.owner_user_id, include_disabled=True) if candidate.id == profile.id]
    effective = max(visible, key=lambda revision: (revision.id == profile.current_revision_id, revision.created_at, revision.revision))
    seen = set()
    result = []
    for item in sorted(visible, key=lambda revision: (revision.id == effective.id, revision.created_at, revision.revision), reverse=True):
        digest = item.configuration_digest or str(item.id)
        if digest not in seen:
            seen.add(digest)
            result.append(revision_payload(item, current=item.id == effective.id))
    return result


class ProfilePublicationRequest(BaseModel):
    revision_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)


@router.get("/api/admin/import-formats")
def admin_import_formats(request: Request, limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0), db: Session = Depends(get_db)) -> dict:
    require_root_admin(request, db)
    query = db.query(ImportProfile).filter(ImportProfile.kind == "LEARNED", ~ImportProfile.id.in_(db.query(ImportProfileAlias.old_profile_id)))
    total = query.count()
    items = []
    for profile in query.order_by(ImportProfile.created_at.desc(), ImportProfile.id).offset(offset).limit(limit):
        publication = db.get(ImportProfilePublication, profile.id)
        revisions = db.query(ImportProfileRevision).filter(ImportProfileRevision.profile_id.in_(related_profile_ids(db, profile.id))).order_by(ImportProfileRevision.created_at.desc()).all()
        seen = set()
        unique = []
        for revision in revisions:
            digest = revision.configuration_digest or str(revision.id)
            if digest not in seen:
                seen.add(digest)
                unique.append(revision_payload(revision, current=revision.id == profile.current_revision_id))
        items.append({"id": str(profile.id), "name": publication.name if publication else f"{profile.source_mode} format",
            "source_mode": profile.source_mode, "source_account_available": profile.owner_user_id is not None,
            "published_revision_id": str(publication.revision_id) if publication and publication.withdrawn_at is None else None,
            "revisions": unique})
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.put("/api/admin/import-formats/{profile_id}/publication")
def publish_import_format(profile_id: uuid.UUID, payload: ProfilePublicationRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    actor = require_root_admin(request, db)
    if not payload.name.strip():
        raise HTTPException(status_code=422, detail="Publication name is required.")
    try:
        publication = publish_revision(db, profile_id=profile_id, revision_id=payload.revision_id, actor_id=actor.id, name=payload.name.strip())
        record_admin_audit(db, actor_user_id=actor.id, action="IMPORT_FORMAT_PUBLISHED", resource_type="IMPORT_PROFILE", resource_id=publication.profile_id,
            metadata={"revision_id": str(publication.revision_id)}, request_id=request_id_from(request))
        db.commit()
        return {"profile_id": str(publication.profile_id), "revision_id": str(publication.revision_id), "published": True}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/api/admin/import-formats/{profile_id}/publication", status_code=204)
def withdraw_import_format(profile_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> None:
    from datetime import datetime, timezone
    actor = require_root_admin(request, db)
    canonical = canonical_profile_id(db, profile_id)
    db.query(ImportProfile).filter_by(id=canonical).with_for_update().first()
    publication = db.get(ImportProfilePublication, canonical)
    if publication and publication.withdrawn_at is None:
        publication.withdrawn_at = datetime.now(timezone.utc)
        record_admin_audit(db, actor_user_id=actor.id, action="IMPORT_FORMAT_WITHDRAWN", resource_type="IMPORT_PROFILE", resource_id=canonical, request_id=request_id_from(request))
    db.commit()



def _record(
    import_id: uuid.UUID,
    db: Session,
    ownership_scope: OwnershipScope,
    *,
    lock: bool = True,
    allow_native: bool = False,
) -> ImportRecord:
    from app.services.adaptive_import.reentry import NATIVE
    record = get_owned(db, ImportRecord, import_id, ownership_scope)
    if record is None or (record.source_profile != "adaptive_json_markdown"
                          and not (allow_native and record.source_profile == NATIVE)):
        raise HTTPException(status_code=404, detail="Adaptive import session not found.")
    # Serialize editable-session operations and catalog reads, not progress or
    # active worker cancellation. In-flight sessions remain ineligible for
    # edits; do not wait for a long analysis just to reject that edit.
    if lock and record.session_state not in {"COLLECTING", "ANALYZING"} and record.status not in {"queued", "processing"}:
        db.refresh(record, with_for_update=True)
    return record


def _analysis_sizes(record: ImportRecord) -> list[int]:
    """Return persisted source sizes for admission without reading file bodies."""
    return [max(0, int(artifact.byte_size or 0)) for artifact in record.artifacts]


def _family(import_id: uuid.UUID, family_id: uuid.UUID, db: Session) -> ImportStructureFamily:
    family = db.get(ImportStructureFamily, family_id)
    if family is None or family.import_id != import_id:
        raise HTTPException(status_code=404, detail="Structure family not found.")
    return family


def _artifact(import_id: uuid.UUID, artifact_id: uuid.UUID, db: Session) -> SourceArtifact:
    artifact = db.get(SourceArtifact, artifact_id)
    if artifact is None or artifact.import_id != import_id:
        raise HTTPException(status_code=404, detail="Source file not found.")
    return artifact


def _group(import_id: uuid.UUID, group_id: uuid.UUID, db: Session) -> ImportInputGroup:
    group = db.get(ImportInputGroup, group_id)
    if group is None or group.import_id != import_id:
        raise HTTPException(status_code=404, detail="Input group not found.")
    return group


def _http_error(exc: AdaptiveImportError) -> HTTPException:
    status_code = 410 if exc.code == "IMPORT_UPLOAD_RECEIPT_UNAVAILABLE" else 413 if exc.code in {
        "FILE_TOO_LARGE",
        "SESSION_TOO_LARGE",
        "ZIP_ENTRY_LIMIT",
        "ZIP_MEMBER_TOO_LARGE",
        "ZIP_EXPANDED_LIMIT",
        "ZIP_COMPRESSION_UNSAFE",
        "ZIP_PATH_DEPTH_LIMIT",
    } else 409 if exc.code in {
        "SESSION_STATE_INVALID",
        "SESSION_WOULD_BE_EMPTY",
        "GROUP_ARTIFACT_SHARED",
        "ARCHIVE_CLASSIFICATION_STALE",
        "ARCHIVE_CLASSIFICATION_REQUIRED",
        "IMPORT_UPLOAD_REQUEST_PENDING",
        "IMPORT_UPLOAD_REQUEST_CONFLICT",
    } else 422
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc), "diagnostic": exc.diagnostic()})


def _upload_error(exc: UploadLimitError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": str(exc)},
        headers={"Retry-After": "15"} if exc.status_code == 429 else None,
    )
