import uuid
from pathlib import Path

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.database import get_db
from app.models.conversation import Conversation
from app.models.background_job import BackgroundJob
from app.schemas.task import BackgroundTaskRead
from app.schemas.export import ExportRequest, ExportUsage, ConversationBatchExportRequest, ProjectExportScope
from app.services.background_jobs import queue_conversation_auto_clean, queue_conversation_derived_rebuild, queue_conversation_export
from app.services.editing.message_edit_service import MessageEditError
from app.api.routes.tasks import background_job_read
from app.services.exporting.attachment_bundle import BUNDLE_MIME, CANJSON_BUNDLE_FORMAT, MARKDOWN_BUNDLE_FORMAT
from app.services.exporting.context_package import CONTEXT_PACKAGE_FORMAT, CONTEXT_PACKAGE_MIME
from app.services.artifact_lifecycle import validate_final_artifact
from app.services.export_retention import owned_export, require_available, artifact_status, acquire_viewer, release_viewer, acquire_download, claim_download, regenerate_export
from app.services.export_download import ExportFileResponse
from app.services.ownership import OwnershipScope, get_owned, ownership_scope_from_request
from app.services.exporting.export_service import ExportError
from app.api.routes.exports import direct_export_response


router = APIRouter(tags=["exports"])
PORTABLE_ARCHIVE_MIME = "application/vnd.chat-reader.archive+zip"


@router.get("/api/projects/{project_id}/export-preview")
def project_export_preview(project_id: uuid.UUID, request: Request, response: Response,
    sort: str = Query(default="custom", pattern="^(recent_read|content_updated|updated|created|imported|title|message_count|custom)$"),
    direction: str = Query(default="asc", pattern="^(asc|desc)$"), db: Session = Depends(get_db)):
    from app.services.exporting.project_scope import project_review
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return project_review(db, ownership_scope_from_request(request),
            ProjectExportScope(project_id=project_id, mode="whole", sort=sort, direction=direction))
    except ExportError as error:
        raise HTTPException(error.status_code, str(error)) from error


@router.get("/api/conversations/batch-export/requests/{key}")
def check_batch_export(key: uuid.UUID, request: Request, response: Response, db: Session = Depends(get_db)):
    from app.services.exporting.conversation_batch import JOB_TYPE, require_receipt_sources
    scope = ownership_scope_from_request(request)
    response.headers["Cache-Control"] = "private, no-store"
    job = db.query(BackgroundJob).filter_by(owner_user_id=scope.owner_user_id, job_type=JOB_TYPE,
                                            idempotency_key=f"batch-export-{key}").first()
    if job is not None:
        try:
            require_receipt_sources(db, job, scope)
        except ExportError as error:
            raise HTTPException(error.status_code, str(error)) from error
    return {"found": bool(job), "task": background_job_read(job) if job else None}


@router.post("/api/conversations/batch-export", response_model=BackgroundTaskRead, status_code=202)
def queue_batch_export(
    payload: ConversationBatchExportRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=200),
    db: Session = Depends(get_db),
) -> BackgroundTaskRead:
    from app.services.exporting.conversation_batch import queue_conversation_batch_export
    from app.services.exporting.project_scope import ProjectExportChanged
    from app.services.processing_quotas import get_settings as processing_settings
    try:
        job = queue_conversation_batch_export(db, conversation_ids=payload.conversation_ids,
            idempotency_key=idempotency_key, ownership_scope=ownership_scope_from_request(request),
            project_scope=payload.project_scope, entry_limit=processing_settings().bundle_max_entries,
            recover_receipt=True)
        db.commit()
    except ProjectExportChanged as error:
        db.rollback()
        raise HTTPException(409, {"code": str(error), "review": error.review}) from error
    except ExportError as error:
        db.rollback()
        raise HTTPException(error.status_code, str(error)) from error
    return background_job_read(job)


@router.post(
    "/api/conversations/{conversation_id}/exports",
    response_model=None,
    status_code=status.HTTP_202_ACCEPTED,
)
def queue_archive_export(
    conversation_id: uuid.UUID,
    request: Request,
    payload: ExportRequest | None = Body(default=None),
    include_description: bool = False,
    include_annotations: bool = False,
    include_notebook: bool = False,
    background: bool = False,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=200),
    db: Session = Depends(get_db),
) -> BackgroundTaskRead | StreamingResponse:
    ownership_scope = ownership_scope_from_request(request)
    # Only omission means "whole conversation" on the wire. Stored jobs can
    # still contain a normalized null from ExportRequest.model_dump().
    if "message_ids" in request.query_params or (
        payload is not None and "message_ids" in payload.model_fields_set and not payload.message_ids
    ):
        raise HTTPException(422, "Provide a non-empty message_ids array in the request body or omit it.")
    plain = payload is not None and payload.format in {"markdown_v2", "canjson_v2"}
    if plain and not background:
        try:
            options = payload.to_options()
            return direct_export_response(db, conversation_id, options, scope=ownership_scope)
        except ExportError as exc:
            db.rollback()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    try:
        if payload is not None:
            include_description = payload.include_description
            include_annotations = payload.annotation_scope == "all"
            include_notebook = payload.notebook_scope == "current"
        job = queue_conversation_export(
            db,
            conversation_id=conversation_id,
            idempotency_key=idempotency_key,
            include_description=include_description,
            include_annotations=include_annotations,
            include_notebook=include_notebook,
            include_metadata=payload.include_metadata if payload is not None else True,
            include_source_refs=payload.include_source_refs if payload is not None else True,
            export_format=payload.format if payload is not None else "context_package",
            context_scope=payload.context_scope if payload is not None else "full_conversation",
            context_attachment_policy=payload.context_attachment_policy if payload is not None else "include",
            continuation_policy=payload.continuation_policy if payload is not None else "auto",
            context_split=payload.context_split if payload is not None else False,
            context_excluded_attachment_ids=[str(v) for v in payload.context_excluded_attachment_ids] if payload else [],
            start_message_id=payload.start_message_id if payload is not None else None,
            plain_options=payload.model_dump(mode="json") if plain else None,
            ownership_scope=ownership_scope,
        )
        db.commit()
    except (MessageEditError, ExportError) as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return background_job_read(job)


@router.get("/api/conversations/{conversation_id}/exports/by-request/{request_key}")
def read_export_request(conversation_id: uuid.UUID, request_key: str, request: Request,
                        response: Response, db: Session = Depends(get_db)):
    """A missing receipt is not proof that an in-flight submission was rejected."""
    scope = ownership_scope_from_request(request)
    conversation = get_owned(db, Conversation, conversation_id, scope)
    if conversation is None or conversation.deleted_at is not None:
        raise HTTPException(404, "Conversation not found.")
    if not request_key or len(request_key) > 200:
        raise HTTPException(422, "Invalid request key.")
    job = db.query(BackgroundJob).filter(
        scope.predicate(BackgroundJob), BackgroundJob.job_type == "conversation_export",
        BackgroundJob.idempotency_key == request_key,
    ).order_by(BackgroundJob.created_at.desc()).first()
    response.headers["Cache-Control"] = "private, no-store"
    return {"task": background_job_read(job) if job is not None
            and job.payload.get("conversation_id") == str(conversation_id) else None}


@router.post(
    "/api/conversations/{conversation_id}/auto-clean",
    response_model=BackgroundTaskRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def queue_archive_auto_clean(
    conversation_id: uuid.UUID,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> BackgroundTaskRead:
    try:
        job = queue_conversation_auto_clean(
            db,
            conversation_id=conversation_id,
            idempotency_key=idempotency_key,
            ownership_scope=ownership_scope_from_request(request),
        )
        db.commit()
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return background_job_read(job)


@router.post(
    "/api/conversations/{conversation_id}/derived-rebuild",
    response_model=BackgroundTaskRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def queue_derived_rebuild(
    conversation_id: uuid.UUID,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> BackgroundTaskRead:
    try:
        job = queue_conversation_derived_rebuild(
            db,
            conversation_id=conversation_id,
            idempotency_key=idempotency_key,
            ownership_scope=ownership_scope_from_request(request),
        )
        db.commit()
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return background_job_read(job)


@router.get("/api/exports/{artifact_id}/download")
def download_archive(
    artifact_id: uuid.UUID,
    request: Request,
    claim: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> FileResponse:
    artifact = owned_export(db, artifact_id, ownership_scope, lock=True, for_download=True)
    require_available(artifact)
    _check_attachment_batch_sources(db, artifact)
    export_root = Path(get_settings().export_storage_dir).resolve()
    path = Path(artifact.storage_uri).resolve()
    if not path.is_relative_to(export_root) or not validate_final_artifact(path, expected_size=artifact.byte_size):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Export file is missing.")
    lease_id = acquire_download(db, artifact, claim_id=claim)
    factory = sessionmaker(bind=db.get_bind(), autoflush=False)
    db.commit()
    media_type = (
        CONTEXT_PACKAGE_MIME
        if artifact.format == CONTEXT_PACKAGE_FORMAT
        else BUNDLE_MIME
        if artifact.format in {MARKDOWN_BUNDLE_FORMAT, CANJSON_BUNDLE_FORMAT, "attachment-batch-zip", "chat-reader-conversation-batch", "chat-reader-plain-export"}
        else PORTABLE_ARCHIVE_MIME
    )
    return ExportFileResponse(path, media_type=media_type, filename=artifact.filename,
                              headers={"Cache-Control": "private, no-store"},
                              session_factory=factory, artifact_id=artifact.id, lease_id=lease_id)


@router.post("/api/exports/{artifact_id}/download-claims")
def reserve_download(artifact_id: uuid.UUID, payload: ExportUsage, db: Session = Depends(get_db),
                     ownership_scope: OwnershipScope = Depends(ownership_scope_from_request)):
    artifact = owned_export(db, artifact_id, ownership_scope, lock=True, for_download=True)
    _check_attachment_batch_sources(db, artifact)
    lease_id = claim_download(db, artifact, payload.session_id)
    db.commit()
    return {"download_url": f"/api/exports/{artifact.id}/download?claim={lease_id}"}


def _check_attachment_batch_sources(db: Session, artifact) -> None:
    """A retained ZIP must not bypass a later scan block or source deletion."""
    if artifact.format != "attachment-batch-zip":
        return
    from app.models.background_job import BackgroundJob
    from app.services.exporting.attachment_download import validate_attachment_download, AttachmentDownloadError
    original = db.get(BackgroundJob, artifact.job_id)
    try:
        payload = original.payload if original is not None else {}
        validate_attachment_download(db, conversation_id=uuid.UUID(payload["conversation_id"]),
            attachment_ids=[uuid.UUID(value) for value in payload["attachment_ids"]])
    except AttachmentDownloadError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(409, "Export sources are unavailable. Review the original selection.") from exc


@router.get("/api/exports/{artifact_id}")
def read_export_status(artifact_id: uuid.UUID, response: Response, db: Session = Depends(get_db),
                       ownership_scope: OwnershipScope = Depends(ownership_scope_from_request)):
    response.headers["Cache-Control"] = "private, no-store"
    return artifact_status(owned_export(db, artifact_id, ownership_scope))


@router.post("/api/exports/{artifact_id}/usage")
def use_export(artifact_id: uuid.UUID, payload: ExportUsage, db: Session = Depends(get_db),
               ownership_scope: OwnershipScope = Depends(ownership_scope_from_request)):
    artifact = owned_export(db, artifact_id, ownership_scope, lock=True)
    acquire_viewer(db, artifact, payload.session_id)
    result = artifact_status(artifact)
    db.commit()
    return result


@router.post("/api/exports/{artifact_id}/release")
def close_export(artifact_id: uuid.UUID, payload: ExportUsage, db: Session = Depends(get_db),
                 ownership_scope: OwnershipScope = Depends(ownership_scope_from_request)):
    artifact = owned_export(db, artifact_id, ownership_scope, lock=True)
    release_viewer(db, artifact, payload.session_id)
    result = artifact_status(artifact)
    db.commit()
    return result


@router.post("/api/exports/{artifact_id}/regenerate", response_model=BackgroundTaskRead, status_code=202)
def regenerate_archive(artifact_id: uuid.UUID, request: Request, db: Session = Depends(get_db),
                       key: str = Header(alias="Idempotency-Key", min_length=1, max_length=100),
                       ownership_scope: OwnershipScope = Depends(ownership_scope_from_request)):
    if not key.isascii():
        raise HTTPException(422, "Invalid request key.")
    artifact = owned_export(db, artifact_id, ownership_scope, lock=True)
    from app.models.background_job import BackgroundJob
    if db.get(BackgroundJob, artifact.job_id).job_type == "system_archive_export":
        from app.services.administration import require_root_admin
        require_root_admin(request, db)
    try:
        job = regenerate_export(db, artifact, ownership_scope, key)
        db.commit()
    except (MessageEditError, ValueError) as exc:
        db.rollback()
        raise HTTPException(getattr(exc, "status_code", 422), "Export sources changed or are unavailable. Review the original selection.") from exc
    return background_job_read(job)
