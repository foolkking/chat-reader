import logging
import mimetypes
import uuid
import shutil
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Body, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.observability import structured_event
from app.models.import_record import ImportRecord
from app.services.account_storage import StorageExceeded, StoragePolicyChanged
from app.models.conversation import Conversation
from app.models.source_artifact import SourceArtifact
from app.models.project import Project
from app.schemas.import_schema import (
    ConversationPreview,
    ImportPreviewFile,
    ImportPreviewResponse,
    ImportCommitOptions,
    ImportAlignmentIssue,
    ImportWarningsResponse,
    ImportStatusResponse,
    MessagePreview,
    SourceDetectionResult,
    SourceArtifactRead,
    SourceProfile,
)
from app.schemas.canonical import CommitImportResponse
from app.services.canonical.persistence import CommitImportError, ImportExecutionBusy, commit_import_preview
from app.services.import_queue import (
    ACTIVE_IMPORT_STATUSES,
    conversation_ids_for_import,
    primary_filename,
    queue_import,
    _safe_error as safe_import_error,
)
from app.services.task_errors import import_failure_from_exception, public_task_error
from app.services.import_pipeline.canonical_draft import CanonicalDraftConversation, preview_markdown, preview_text
from app.services.adaptive_import.contracts import AdaptiveImportError, SourceDocument
from app.services.import_pipeline.exporter_json_parser import ExporterJsonParseError
from app.services.import_pipeline.exporter_markdown_parser import ExporterMarkdownPairingError
from app.services.import_pipeline.canjson_parser import CanJsonParseError
from app.services.import_pipeline.draft_store import attach_import_draft
from app.services.import_pipeline.source_detector import detect_source_profile
from app.services.content_cleanup import queue_import_scan
from app.services.storage.local_storage import save_import_file_stream
from app.services.exporting.cr_archive import CrArchiveError, inspect_cr_archive
from app.services.ownership import OwnershipScope, get_owned, ownership_scope_from_request
from app.services.feature_policies import scoped_policy, effective_import_size_mb, get_feature_policy
from app.services.uploads import (
    UploadLimitError, bounded_upload_staging_sync, upload_size,
)

router = APIRouter(prefix="/api/imports", tags=["imports"])
logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {
    ".cr",
    ".json",
    ".md",
    ".markdown",
    ".jsonl",
    ".gz",
    ".canonical.json",
    ".canonical.jsonl",
    ".canonical.jsonl.gz",
}
PREVIEW_MESSAGE_LIMIT = 20
PREVIEW_CONVERSATION_LIMIT = 20


@router.post("/preview", response_model=ImportPreviewResponse)
def preview_import(
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> ImportPreviewResponse:
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one file is required.")
    if len(files) > 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "unsupported_file_set",
                "message": "Import preview accepts at most one JSON file and one Markdown file.",
            },
        )
    if len(files) == 1 and _extension(files[0].filename or "") == ".cr":
        return _preview_cr_import_stream(files[0], db, ownership_scope)
    return _preview_indexed_sources(files, db, ownership_scope)


def _preview_indexed_sources(files: list[UploadFile], db: Session, ownership_scope: OwnershipScope) -> ImportPreviewResponse:
    """Stage the sources in upload order; keep both companion files off the heap."""
    settings = get_settings()
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(status_code=403, detail="User import is disabled by the system administrator.")
    max_size_mb = effective_import_size_mb(db, ownership_scope.owner_user_id)
    max_bytes = max_size_mb * 1024 * 1024 or None
    total_limit = scoped_policy(db, ownership_scope.owner_user_id)["import_total_mb"] * 1024 * 1024
    total = 0
    for upload in files:
        extension = _extension(upload.filename or "")
        if extension not in ALLOWED_EXTENSIONS:
            raise HTTPException(422, detail={"code": "unsupported_source_profile", "message": "Unsupported file extension."})
        if extension == ".cr":
            raise HTTPException(422, detail={"code": "invalid_import_form", "message": ".cr must be imported by itself."})
        size = upload_size(upload)
        if not size:
            raise HTTPException(400, detail="Uploaded file is empty.")
        if max_bytes and size > max_bytes:
            raise HTTPException(413, detail={"code": "FILE_TOO_LARGE", "message": f"File exceeds {max_size_mb}MB limit."})
        total += size
        if total_limit and total > total_limit:
            raise HTTPException(413, detail={"code": "IMPORT_TOTAL_SIZE_LIMIT", "message": "The combined files exceed this deployment's import limit."})
    import_id = uuid.uuid4()
    commit_attempted = False
    try:
        staged = []
        with bounded_upload_staging_sync(files):
            for upload in files:
                filename = upload.filename or "upload"
                extension = _extension(filename)
                upload.file.seek(0)
                stored_file, digest = save_import_file_stream(
                    import_id, filename, upload.file, max_bytes=max_bytes, chunk_size=64 * 1024, check_disk=True,
                )
                source_path = Path(settings.import_storage_dir) / str(import_id) / stored_file.safe_filename
                document = SourceDocument(str(uuid.uuid4()), filename, Path(filename).suffix.casefold(), b"", path=source_path)
                staged.append((document, stored_file, digest, extension))
        json_docs = [item[0] for item in staged if item[0].extension in {".json", ".jsonl", ".gz"}]
        markdown_docs = [item[0] for item in staged if item[0].extension in {".md", ".markdown"}]
        from types import SimpleNamespace
        from app.services.adaptive_import.analysis import analyze_documents
        from app.services.adaptive_import.memory_budget import bounded_unit_admission
        from app.services.adaptive_import.profiles import match_builtin, normalize_builtin

        with bounded_unit_admission(db, SimpleNamespace(id=import_id), stage="analysis"):
            try:
                if not json_docs:
                    from app.services.import_pipeline.exporter_pair_stream import check_markdown_only
                    for companion in markdown_docs:
                        check_markdown_only(companion.path)
                    raise HTTPException(422, detail={"code": "json_required", "message": "Standardized JSON is required; Markdown is an optional validation companion."})
                if len(json_docs) != 1:
                    raise HTTPException(422, detail={"code": "invalid_import_form", "message": "Upload one JSON file and optionally one Markdown file."})
                source_document = json_docs[0]
                analysis = analyze_documents([source_document])
            except ExporterMarkdownPairingError as exc:
                raise HTTPException(422, detail={"code": exc.code, "message": str(exc)}) from exc
            except AdaptiveImportError as exc:
                status_code = 507 if exc.code == "IMPORT_STORAGE_FULL" else 422
                code = exc.code if status_code == 507 else "unsupported_source_profile"
                detail = {"code": code, "message": str(exc)}
                warnings = (exc.details or {}).get("warnings")
                if isinstance(warnings, list):
                    detail["warnings"] = [str(item) for item in warnings if isinstance(item, str)]
                raise HTTPException(
                    status_code=status_code,
                    detail=detail,
                ) from exc
            builtin = match_builtin(analysis, [source_document])
            if builtin is None or builtin.key not in {
                "builtin:canjson-v1", "builtin:canjson-v2", "builtin:chat-reader-exporter",
            }:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "unsupported_source_profile",
                        "message": "JSON does not match a supported standardized import format.",
                    },
                )
            try:
                if markdown_docs:
                    if builtin.key != "builtin:chat-reader-exporter":
                        raise HTTPException(422, detail={"code": "invalid_import_form", "message": "CanJSON must be imported by itself."})
                    from app.services.import_pipeline.exporter_json_stream import normalize_exporter_json_path
                    drafts = [normalize_exporter_json_path(source_document.path, builtin.name,
                              markdown_path=markdown_docs[0].path, require_structure=True)]
                else:
                    drafts = normalize_builtin(builtin.key, [source_document])
            except ExporterMarkdownPairingError as exc:
                raise HTTPException(422, detail={"code": exc.code, "message": str(exc)}) from exc
            except ExporterJsonParseError as exc:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "invalid_exporter_json", "message": str(exc)},
                ) from exc
            except CanJsonParseError as exc:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "invalid_canjson", "message": str(exc)},
                ) from exc
            except AdaptiveImportError as exc:
                status_code = 507 if exc.code == "IMPORT_STORAGE_FULL" else 422
                raise HTTPException(
                    status_code=status_code,
                    detail={"code": exc.code, "message": str(exc)},
                ) from exc
            except ValueError as exc:
                error_code = (
                    "invalid_canjson"
                    if builtin.key in {"builtin:canjson-v1", "builtin:canjson-v2"}
                    else "invalid_exporter_json"
                )
                raise HTTPException(
                    status_code=422,
                    detail={"code": error_code, "message": str(exc)},
                ) from exc
            if not drafts:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "alignment_failed", "message": "A canonical draft could not be built."},
                )

            json_profile = {
                "builtin:canjson-v1": SourceProfile.chat_reader_canjson_v1,
                "builtin:canjson-v2": SourceProfile.chat_reader_canjson_v2,
                "builtin:chat-reader-exporter": SourceProfile.chatgpt_exporter_json,
            }[builtin.key]
            preview_files = []
            for document, stored_file, digest, extension in staged:
                profile = json_profile if document is source_document else SourceProfile.chatgpt_exporter_markdown
                confidence = {SourceProfile.chatgpt_exporter_markdown: 0.95, SourceProfile.chatgpt_exporter_json: 0.98}.get(profile, 1.0)
                mime_guess = mimetypes.guess_type(document.filename)[0]
                artifact = SourceArtifact(
                    id=uuid.UUID(document.artifact_id), import_id=import_id, source_type=profile.value,
                    source_profile=profile.value, filename=document.filename, safe_filename=stored_file.safe_filename,
                    sha256=digest, byte_size=stored_file.byte_size, mime_guess=mime_guess, file_extension=extension,
                    raw_storage_uri=stored_file.raw_storage_uri, parsed_summary={},
                )
                db.add(artifact)
                preview_files.append(ImportPreviewFile(
                    artifact_id=artifact.id, filename=document.filename, source_profile=profile, confidence=confidence,
                    sha256=digest, byte_size=stored_file.byte_size, mime_guess=mime_guess, file_extension=extension, warnings=[],
                ))
            conversation_preview = _preview_from_draft(drafts[0])
            import_warnings = list(conversation_preview.warnings)
            record = ImportRecord(
                id=import_id, owner_user_id=ownership_scope.owner_user_id,
                source_profile=_combined_source_profile([file.source_profile.value for file in preview_files]),
                source_fingerprint=_combined_source_fingerprint(preview_files), status="previewed",
                alignment_status=conversation_preview.alignment_status, warnings=import_warnings,
                file_count=len(staged), total_bytes=sum(item.byte_size for item in preview_files),
                json_filename=source_document.filename, md_filename=markdown_docs[0].filename if markdown_docs else None,
            )
            db.add(record)
            attach_import_draft(record, drafts)
            commit_attempted = True
            db.commit()

        can_commit = conversation_preview.alignment_status not in {"conflict_detected", "failed"}
        return ImportPreviewResponse(
            import_id=import_id,
            status="previewed",
            files=preview_files,
            warnings=import_warnings,
            conversation_preview=conversation_preview,
            conversation_previews=[],
            can_commit=can_commit,
            commit_endpoint=f"/api/imports/{import_id}/commit" if can_commit else None,
            archive_summary=None,
            duplicate_conversation_id=None,
            compatibility=None,
        )
    except HTTPException:
        db.rollback()
        raise
    except UploadLimitError as exc:
        db.rollback()
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
            headers={"Retry-After": "15"} if exc.status_code == 429 else None,
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        if commit_attempted:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "code": "IMPORT_PREVIEW_UNCONFIRMED",
                    "message": "The preview submission is not confirmed. Do not automatically upload or restore it again.",
                },
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Import preview could not be saved.",
        ) from exc
    except Exception as exc:
        db.rollback()
        if commit_attempted:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "code": "IMPORT_PREVIEW_UNCONFIRMED",
                    "message": "The preview submission is not confirmed. Do not automatically upload or restore it again.",
                },
            ) from exc
        raise
    finally:
        if not commit_attempted:
            try:
                _cleanup_import_directory(import_id)
            except (OSError, RuntimeError, ValueError) as exc:
                structured_event(
                    logger,
                    logging.WARNING,
                    "import_preview_cleanup_failed",
                    error_class=type(exc).__name__,
                )


def _preview_cr_import_stream(
    upload: UploadFile,
    db: Session,
    ownership_scope: OwnershipScope,
) -> ImportPreviewResponse:
    """Keep the legacy .cr restore UI, but stage and inspect its ZIP on disk."""
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(status_code=403, detail="User import is disabled by the system administrator.")
    settings = get_settings()
    max_size_mb = effective_import_size_mb(db, ownership_scope.owner_user_id)
    max_bytes = max_size_mb * 1024 * 1024 or None
    total_limit = scoped_policy(db, ownership_scope.owner_user_id)["import_total_mb"] * 1024 * 1024
    size = upload_size(upload)
    if max_bytes is not None and size > max_bytes:
        raise HTTPException(
            status_code=413,
            detail={"code": "FILE_TOO_LARGE", "message": f"File exceeds {max_size_mb}MB limit."},
        )
    if total_limit and size > total_limit:
        raise HTTPException(
            status_code=413,
            detail={"code": "IMPORT_TOTAL_SIZE_LIMIT", "message": "The file exceeds this deployment's import limit."},
        )
    upload.file.seek(0)
    if upload.file.read(2) != b"PK":
        raise HTTPException(
            status_code=422,
            detail={"code": "unsupported_source_profile", "message": "The .cr file is not a ZIP archive."},
        )
    upload.file.seek(0)

    import_id = uuid.uuid4()
    commit_attempted = False
    try:
        with bounded_upload_staging_sync([upload]):
            stored, digest = save_import_file_stream(
                import_id, upload.filename or "archive.cr", upload.file,
                max_bytes=max_bytes, chunk_size=64 * 1024, check_disk=True,
            )
        archive_path = Path(settings.import_storage_dir) / str(import_id) / stored.safe_filename
        from types import SimpleNamespace
        from app.services.adaptive_import.memory_budget import bounded_unit_admission
        with bounded_unit_admission(db, SimpleNamespace(id=import_id), stage="analysis"):
            detection = detect_source_profile(upload.filename or "archive.cr", b"PK")
            if detection.source_profile != SourceProfile.chat_reader_cr_v2:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "unsupported_source_profile",
                        "message": detection.reason,
                        "warnings": detection.warnings,
                    },
                )
            archive_summary = inspect_cr_archive(archive_path)

        detection = SourceDetectionResult(
            source_profile=SourceProfile.chat_reader_cr_v2,
            confidence=detection.confidence,
            reason=detection.reason,
            file_extension=detection.file_extension,
            mime_guess=detection.mime_guess,
            size_bytes=stored.byte_size,
            sha256=digest,
            warnings=detection.warnings,
        )
        artifact = SourceArtifact(
            id=uuid.uuid4(), import_id=import_id,
            source_type=detection.source_profile.value,
            source_profile=detection.source_profile.value,
            filename=upload.filename or "archive.cr",
            safe_filename=stored.safe_filename,
            sha256=digest,
            byte_size=stored.byte_size,
            mime_guess=detection.mime_guess,
            file_extension=detection.file_extension,
            raw_storage_uri=stored.raw_storage_uri,
            parsed_summary=archive_summary,
        )
        existing = (
            db.query(ImportRecord)
            .filter(
                ownership_scope.predicate(ImportRecord),
                ImportRecord.source_fingerprint == archive_summary["archive_fingerprint"],
                ImportRecord.status == "committed",
                ImportRecord.conversation_id.is_not(None),
            )
            .order_by(ImportRecord.committed_at.desc())
            .first()
        )
        duplicate_id = existing.conversation_id if existing else None
        archive_summary = {
            **archive_summary,
            "duplicate_conversation_id": str(duplicate_id) if duplicate_id else None,
        }
        artifact.parsed_summary = archive_summary
        preview_file = ImportPreviewFile(
            artifact_id=artifact.id,
            filename=artifact.filename,
            source_profile=detection.source_profile,
            confidence=detection.confidence,
            sha256=detection.sha256,
            byte_size=detection.size_bytes,
            mime_guess=detection.mime_guess,
            file_extension=detection.file_extension,
            warnings=detection.warnings,
        )
        conversation_preview = ConversationPreview(
            title=archive_summary["title"],
            source_type="chat_reader_archive",
            source_profile="chat_reader_cr_v2",
            alignment_status="archive_ready",
            message_count=archive_summary["message_count"],
            prompt_count=0,
            response_count=0,
            empty_message_count=0,
            cleaned_thinking_summary_count=0,
            first_user_message=None,
            warnings=[],
            messages=[],
        )
        record = ImportRecord(
            id=import_id,
            owner_user_id=ownership_scope.owner_user_id,
            source_profile="chat_reader_cr_v2",
            source_fingerprint=archive_summary["archive_fingerprint"],
            status="previewed",
            alignment_status="archive_ready",
            warnings=[],
            file_count=1,
            total_bytes=stored.byte_size,
        )
        db.add_all([artifact, record])
        commit_attempted = True
        db.commit()
        return ImportPreviewResponse(
            import_id=import_id,
            status="previewed",
            files=[preview_file],
            warnings=[],
            conversation_preview=conversation_preview,
            conversation_previews=[],
            can_commit=True,
            commit_endpoint=f"/api/imports/{import_id}/commit",
            archive_summary=archive_summary,
            duplicate_conversation_id=duplicate_id,
            compatibility="compatible",
        )
    except HTTPException:
        db.rollback()
        raise
    except CrArchiveError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UploadLimitError as exc:
        db.rollback()
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
            headers={"Retry-After": "15"} if exc.status_code == 429 else None,
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail={
                "code": "IMPORT_PREVIEW_UNCONFIRMED",
                "message": "The preview submission is not confirmed. Check Imports before uploading again.",
            } if commit_attempted else "Import preview could not be saved.",
        ) from exc
    except Exception as exc:
        db.rollback()
        if not commit_attempted:
            raise
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "code": "IMPORT_PREVIEW_UNCONFIRMED",
                "message": "The preview submission is not confirmed. Do not automatically upload or restore it again.",
            },
        ) from exc
    finally:
        if not commit_attempted:
            try:
                _cleanup_import_directory(import_id)
            except (OSError, RuntimeError, ValueError) as exc:
                structured_event(logger, logging.WARNING, "import_preview_cleanup_failed",
                                 error_class=type(exc).__name__)


@router.get("/{import_id}/source-artifacts", response_model=list[SourceArtifactRead])
def list_source_artifacts(
    import_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> list[SourceArtifactRead]:
    _get_import_or_404(import_id, db, ownership_scope)
    artifacts = (
        db.query(SourceArtifact)
        .filter(SourceArtifact.import_id == import_id)
        .order_by(SourceArtifact.created_at.asc())
        .all()
    )
    return [
        SourceArtifactRead(
            artifact_id=artifact.id,
            import_id=artifact.import_id,
            filename=artifact.filename,
            safe_filename=artifact.safe_filename,
            source_profile=artifact.source_profile,
            source_type=artifact.source_type,
            sha256=artifact.sha256,
            byte_size=artifact.byte_size,
            mime_guess=artifact.mime_guess,
            file_extension=artifact.file_extension,
        )
        for artifact in artifacts
    ]


@router.get("/{import_id}/warnings", response_model=ImportWarningsResponse)
def get_import_warnings(
    import_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> ImportWarningsResponse:
    import_record = _get_import_or_404(import_id, db, ownership_scope)
    return ImportWarningsResponse(import_id=import_record.id, warnings=import_record.warnings)


@router.get("/{import_id:uuid}", response_model=ImportStatusResponse)
def get_import(
    import_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> ImportStatusResponse:
    return _import_status(_get_import_or_404(import_id, db, ownership_scope), db)


@router.delete("/{import_id:uuid}", status_code=status.HTTP_204_NO_CONTENT)
def abandon_import(
    import_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> Response:
    record = _get_import_or_404(import_id, db, ownership_scope)
    # Serialize abandonment with canonical commit/worker claims. Adaptive
    # analysis has its own cancellation protocol; this legacy endpoint must
    # never remove its live source directory.
    db.refresh(record, with_for_update=True)
    from app.services.adaptive_import.service import cancel_session
    from app.services.adaptive_import.source_cleanup import public_receipt

    receipt = public_receipt(record)
    if receipt and receipt["state"] in {"pending", "running", "completed"}:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    try:
        if record.status in {"queued", "processing", "analyzing"} or record.session_state in {"ANALYZING", "IMPORTING", "CANCELING"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "SESSION_STATE_INVALID", "message": "An active import must be stopped through its task before its sources can be discarded."},
            )
        cancel_session(record)
        db.commit()
    except AdaptiveImportError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    except HTTPException:
        db.rollback()
        raise
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/active", response_model=list[ImportStatusResponse])
def list_active_imports(
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> list[ImportStatusResponse]:
    records = (
        db.query(ImportRecord)
        .filter(
            ownership_scope.predicate(ImportRecord),
            ImportRecord.status.in_((*ACTIVE_IMPORT_STATUSES, "failed")),
        )
        .order_by(ImportRecord.queued_at.asc(), ImportRecord.created_at.asc())
        .limit(20)
        .all()
    )
    return [_import_status(record, db) for record in records]


@router.get("/{import_id}/status", response_model=ImportStatusResponse)
def get_import_status(
    import_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> ImportStatusResponse:
    return _import_status(_get_import_or_404(import_id, db, ownership_scope), db)


@router.post("/{import_id}/commit", response_model=CommitImportResponse, status_code=status.HTTP_202_ACCEPTED)
def commit_import(
    import_id: uuid.UUID,
    response: Response,
    options: ImportCommitOptions = Body(default_factory=ImportCommitOptions),
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> CommitImportResponse:
    import_record = _get_import_or_404(import_id, db, ownership_scope)
    if (import_record.analysis_summary or {}).get("append_only"):
        raise HTTPException(409, detail={"code": "APPEND_REVIEW_REQUIRED"})
    if import_record.source_profile != "adaptive_json_markdown" or (
        import_record.session_state not in {"COLLECTING", "ANALYZING"}
        and import_record.status not in {"queued", "processing", "committed"}
    ):
        # Serialize canonical queueing with ZIP classification/replacement.
        db.refresh(import_record, with_for_update=True)
    if import_record.status == "committed":
        response.status_code = status.HTTP_200_OK
        return _commit_response(import_record, db)
    if (
        import_record.source_profile == "adaptive_json_markdown"
        and import_record.status not in {"queued", "processing"}
        and (
            not import_record.draft_storage_uri
            or import_record.session_state not in {"READY", "FAILED"}
            or import_record.phase == "analysis_failed"
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "SESSION_STATE_INVALID", "message": "Finish the background analysis and resolve this import session before importing."},
        )
    if import_record.alignment_status in {"conflict_detected", "failed"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Import preview contains unresolved JSON/Markdown alignment conflicts.",
        )
    if import_record.source_profile == "adaptive_json_markdown" and import_record.status not in {"queued", "processing"}:
        from app.services.adaptive_import.source_preview import verify_preview_bindings
        from app.services.adaptive_import.contracts import AdaptiveImportError
        try:
            verify_preview_bindings(import_record)
        except AdaptiveImportError as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc

    effective_project_id = options.project_id
    if import_record.source_profile == "adaptive_json_markdown" and "project_id" not in options.model_fields_set:
        raw_target_project_id = (import_record.analysis_summary or {}).get("target_project_id")
        if raw_target_project_id:
            try:
                effective_project_id = uuid.UUID(str(raw_target_project_id))
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"code": "IMPORT_PROJECT_INVALID", "message": "The saved import destination is invalid. Choose an import destination again."},
                ) from exc
    if import_record.status not in {"queued", "processing"} and effective_project_id is not None:
        target_project = get_owned(db, Project, effective_project_id, ownership_scope)
        if target_project is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "IMPORT_PROJECT_NOT_FOUND", "message": "The selected import project is unavailable."},
            )
        if target_project.is_archived:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "IMPORT_PROJECT_ARCHIVED", "message": "Restore the selected project before importing into it."},
            )
        if target_project.is_default:
            effective_project_id = None
    if import_record.source_profile == "adaptive_json_markdown" and import_record.status not in {"queued", "processing"}:
        summary = dict(import_record.analysis_summary or {})
        commit_options = dict(summary.get("commit_options") or {})
        commit_options["project_id"] = str(effective_project_id) if effective_project_id else None
        # A queued/retried import uses its original reading-lane snapshot, not
        # whichever device happens to retry it. Archive restoration is separate.
        if options.image_lane_width is not None:
            commit_options.setdefault("image_lane_width", options.image_lane_width)
        summary["commit_options"] = commit_options
        import_record.analysis_summary = summary

    archive_artifact = (
        db.query(SourceArtifact)
        .filter(
            SourceArtifact.import_id == import_id,
            SourceArtifact.source_profile.in_(("chat_reader_cr_v2", "chat_reader_archive_v1")),
        )
        .first()
    )
    if archive_artifact is not None and import_record.status not in {"queued", "processing"}:
        summary = dict(archive_artifact.parsed_summary or {})
        duplicate_id = summary.get("duplicate_conversation_id")
        duplicate_policy = "clone" if options.duplicate_policy == "copy" else options.duplicate_policy
        if duplicate_policy not in {"clone", "reject", "replace", "merge_if_same_hash"}:
            raise HTTPException(status_code=422, detail="Unsupported archive duplicate policy.")
        if duplicate_id and duplicate_policy == "reject":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"message": "Archive already exists.", "conversation_id": duplicate_id},
            )
        summary["commit_options"] = {
            "duplicate_policy": duplicate_policy,
            "duplicate_conversation_id": duplicate_id,
            "project_id": str(effective_project_id) if effective_project_id else None,
            "create_archive_project": options.create_archive_project,
        }
        archive_artifact.parsed_summary = summary

    queue_import(import_record, db)
    db.commit()

    if not get_settings().import_commit_inline:
        return _commit_response(import_record, db)

    # A background worker/another inline request may have claimed the queued
    # row after our commit. Do not reset its execution identity or phase.
    db.refresh(import_record, with_for_update=True)
    if import_record.status != "queued":
        if import_record.status == "committed":
            response.status_code = status.HTTP_200_OK
        return _commit_response(import_record, db)
    import_record.status = "processing"
    import_record.phase = "parsing"
    import_record.started_at = datetime.now(timezone.utc)
    import_record.heartbeat_at = import_record.started_at
    db.commit()
    try:
        result = commit_import_preview(import_id, db)
        # Import commit is authoritative; noise review is an independent,
        # low-priority follow-up and must not make a successful import fail.
        try:
            with db.begin_nested():
                queue_import_scan(db, result.conversation_ids, ownership_scope, source_import_id=import_record.id)
        except Exception as exc:  # pragma: no cover - operational guard
            structured_event(logger, logging.WARNING, "post_import_noise_scan_queue_failed", import_id=str(import_id), error_class=type(exc).__name__)
        db.commit()
    except ImportExecutionBusy as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": "IMPORT_ALREADY_PROCESSING",
            "message": str(exc),
        }) from exc
    except (CommitImportError, StorageExceeded, StoragePolicyChanged) as exc:
        db.rollback()
        failure = import_failure_from_exception(exc, stage="commit")
        if failure["code"] != "TASK_FAILED":
            failed_record = db.get(ImportRecord, import_id)
            failed_record.status = "failed"
            failed_record.phase = "failed"
            failed_record.session_state = "FAILED"
            failed_record.error_message = safe_import_error(exc)
            failed_record.analysis_summary = {
                **(failed_record.analysis_summary or {}),
                "failure": failure,
            }
            failed_record.completed_at = datetime.now(timezone.utc)
            db.commit()
            if isinstance(exc, (StorageExceeded, StoragePolicyChanged)):
                raise
            raise HTTPException(
                status_code=429 if failure["retryable"] else 400,
                detail={"code": failure["code"], "failure": failure},
                headers={"Retry-After": "15"} if failure["retryable"] else None,
            ) from exc
        message = str(exc)
        status_code = status.HTTP_404_NOT_FOUND if "not found" in message.lower() else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=status_code, detail=message) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Import commit could not be saved.",
        ) from exc
    response.status_code = status.HTTP_200_OK
    db.refresh(import_record)
    return _commit_response(import_record, db, result.message_count)


def _get_import_or_404(
    import_id: uuid.UUID,
    db: Session,
    ownership_scope: OwnershipScope,
) -> ImportRecord:
    import_record = get_owned(db, ImportRecord, import_id, ownership_scope)
    if import_record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import record not found.")
    return import_record


def _import_status(record: ImportRecord, db: Session) -> ImportStatusResponse:
    conversation_ids = conversation_ids_for_import(db, record)
    message_count = _message_count(db, conversation_ids)
    return ImportStatusResponse(
        import_id=record.id,
        status=record.status,
        phase=record.phase,
        progress=record.progress,
        processed_messages=record.processed_messages,
        total_messages=record.total_messages,
        conversation_ids=conversation_ids,
        conversation_count=len(conversation_ids),
        message_count=message_count,
        filename=primary_filename(record),
        error_message=public_task_error(record.error_message, fallback="IMPORT_FAILED"),
        warnings=record.warnings or [],
        queued_at=record.queued_at,
        started_at=record.started_at,
        heartbeat_at=record.heartbeat_at,
        completed_at=record.completed_at,
    )


def _commit_response(record: ImportRecord, db: Session, message_count: int | None = None) -> CommitImportResponse:
    task = _import_status(record, db)
    payload = task.model_dump()
    payload["message_count"] = message_count if message_count is not None else task.message_count
    return CommitImportResponse(**payload)


def _message_count(db: Session, conversation_ids: list[uuid.UUID]) -> int:
    if not conversation_ids:
        return 0
    rows = db.query(Conversation.message_count).filter(Conversation.id.in_(conversation_ids)).all()
    return sum(row[0] for row in rows)


def _extension(filename: str) -> str:
    lowered = Path(filename).name.lower()
    for suffix in (".canonical.jsonl.gz", ".canonical.jsonl", ".canonical.json"):
        if lowered.endswith(suffix):
            return suffix
    return Path(lowered).suffix


def _cleanup_import_directory(import_id: uuid.UUID) -> None:
    root = Path(get_settings().import_storage_dir).resolve()
    directory = (root / str(import_id)).resolve()
    if directory.parent != root or directory.name != str(import_id):
        return
    if directory.is_dir():
        shutil.rmtree(directory)


def _combined_source_profile(source_profiles: list[str]) -> str:
    if not source_profiles:
        return "unknown"
    unique_profiles = set(source_profiles)
    if len(unique_profiles) == 1:
        return source_profiles[0]
    if unique_profiles == {"chatgpt_exporter_json", "chatgpt_exporter_markdown"}:
        return "chatgpt_exporter_combo"
    return "mixed"


def _combined_source_fingerprint(files: list[ImportPreviewFile]) -> str:
    return ",".join(sorted(file.sha256 for file in files))


def _preview_from_draft(conversation: CanonicalDraftConversation) -> ConversationPreview:
    summary: dict[str, int] = {}
    for message in conversation.messages:
        summary[message.alignment_status] = summary.get(message.alignment_status, 0) + 1
    first_user = next((message for message in conversation.messages if message.role == "user"), None)

    return ConversationPreview(
        title=conversation.title,
        source_type=conversation.source_type,
        source_profile=conversation.source_profile,
        alignment_status=conversation.alignment_status,
        message_count=conversation.message_count,
        prompt_count=conversation.prompt_count,
        response_count=conversation.response_count,
        empty_message_count=conversation.empty_message_count,
        cleaned_thinking_summary_count=conversation.cleaned_thinking_summary_count,
        first_user_message=preview_text(conversation.first_user_message or ""),
        first_user_message_markdown=preview_markdown(first_user.display_text) if first_user is not None else None,
        warnings=conversation.warnings,
        messages=[
            MessagePreview(
                role=message.role,
                order_key=message.order_key,
                plain_text_preview=preview_text(message.plain_text),
                display_text_preview=preview_text(message.display_text),
                source_json_index=message.source_json_index,
                source_markdown_index=message.source_markdown_index,
                warnings=message.warnings,
                alignment_status=message.alignment_status,
            )
            for message in conversation.messages[:PREVIEW_MESSAGE_LIMIT]
        ],
        alignment_summary=summary,
        alignment_issues=[ImportAlignmentIssue(**issue) for issue in conversation.alignment_issues],
        ignored_json_empty_count=conversation.ignored_json_empty_count,
        ignored_markdown_empty_count=conversation.ignored_markdown_empty_count,
    )
