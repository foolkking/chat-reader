import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import get_db
from app.models.offline_package_artifact import OfflinePackageArtifact
from app.models.background_job import BackgroundJob
from app.schemas.offline import OfflineCatalogResponse, OfflinePackageCreate, OfflinePackageQueued, OfflinePackageRead
from app.services.background_jobs import queue_offline_package
from app.services.offline_packages import OfflinePackageError, build_catalog
from app.services.artifact_lifecycle import validate_final_artifact
from app.services.offline_download import OfflineFileResponse, acquire_offline_download, offline_package_expired
from app.services.ownership import OwnershipScope, ownership_scope_from_request, subject_key_from_request

router = APIRouter(prefix="/api/offline", tags=["offline"])


@router.get("/catalog", response_model=OfflineCatalogResponse)
def get_offline_catalog(
    request: Request,
    db: Session = Depends(get_db),
) -> OfflineCatalogResponse:
    return build_catalog(db, ownership_scope_from_request(request))


@router.post("/packages", response_model=OfflinePackageQueued, status_code=status.HTTP_202_ACCEPTED)
def create_offline_package(
    payload: OfflinePackageCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> OfflinePackageQueued:
    try:
        ownership_scope = ownership_scope_from_request(request)
        job = queue_offline_package(
            db,
            scope=payload.scope,
            conversation_id=payload.conversation_id,
            project_id=payload.project_id,
            known_revisions=payload.known_revisions,
            include_assets=payload.include_assets,
            idempotency_key=idempotency_key,
            subject_key=subject_key_from_request(request),
            ownership_scope=ownership_scope,
        )
        catalog = build_catalog(db, ownership_scope)
        if payload.scope == "conversation":
            selected = next((item for item in catalog.conversations if item.id == payload.conversation_id), None)
            estimate = (
                selected.estimated_bytes
                if selected and payload.known_revisions.get(selected.id) != selected.revision
                else 0
            )
        elif payload.scope == "project":
            selected_project = next((item for item in catalog.projects if item.id == payload.project_id), None)
            project_ids = set(selected_project.conversation_ids) if selected_project else set()
            estimate = sum(
                item.estimated_bytes
                for item in catalog.conversations
                if item.id in project_ids and payload.known_revisions.get(item.id) != item.revision
            )
        else:
            estimate = sum(
                item.estimated_bytes
                for item in catalog.conversations
                if payload.known_revisions.get(item.id) != item.revision
            )
        db.commit()
        return OfflinePackageQueued(
            package_id=uuid.UUID(str(job.payload["package_id"])),
            job_id=job.id,
            status=job.status,
            scope=payload.scope,
            estimated_bytes=estimate,
            catalog_revision=catalog.revision,
        )
    except OfflinePackageError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/packages/{package_id}", response_model=OfflinePackageRead)
def get_offline_package(
    package_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> OfflinePackageRead:
    ownership_scope = ownership_scope_from_request(request)
    package = db.get(OfflinePackageArtifact, package_id)
    if package is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offline package not found.")
    job = db.get(BackgroundJob, package.job_id)
    if job is None or not _owns_job(job, ownership_scope):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offline package not found.")
    if package.scope_type != "conversation":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offline package not found.")
    if job.status != "committed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Offline package is not ready.")
    if offline_package_expired(package) or (job.result or {}).get("offline_superseded"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offline package not found.")
    return OfflinePackageRead(
        id=package.id,
        job_id=package.job_id,
        scope=package.scope_type,
        scope_id=package.scope_id,
        catalog_revision=package.catalog_revision,
        filename=package.filename,
        sha256=package.sha256,
        byte_size=package.byte_size,
        conversation_count=package.conversation_count,
        created_at=package.created_at,
    )


def archive_budget_mib(compressed: int, largest: int, expanded: int) -> str:
    """Fit the existing browser budget header to this one verified artifact."""
    mib = 1024**2
    return ",".join(str(max(1, (size + mib - 1) // mib)) for size in (compressed, largest, expanded))


@router.get("/packages/{package_id}/download")
def download_offline_package(
    package_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> OfflineFileResponse:
    ownership_scope = ownership_scope_from_request(request)
    package = db.scalar(
        select(OfflinePackageArtifact)
        .where(OfflinePackageArtifact.id == package_id)
        .with_for_update()
    )
    if package is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offline package not found.")
    job = db.get(BackgroundJob, package.job_id)
    if job is None or not _owns_job(job, ownership_scope):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offline package not found.")
    if package.scope_type != "conversation":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offline package not found.")
    if job.status != "committed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Offline package is not ready.")
    if offline_package_expired(package) or (job.result or {}).get("offline_superseded"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offline package not found.")
    root = Path(get_settings().offline_storage_dir).resolve()
    path = Path(package.storage_uri).resolve()
    if not path.is_relative_to(root) or not validate_final_artifact(path, expected_size=package.byte_size):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offline package file is missing.")
    from app.services.feature_policies import scoped_policy
    limits = scoped_policy(db, ownership_scope.owner_user_id, initialize=False)
    if limits.get("storage_quota_enabled"):
        sizes = (job.result or {}).get("offline_member_sizes")
        if sizes is None:
            # An in-flight package can outlive the worker version that built it.
            # Inspect only its directory, never materialize the files.
            from zipfile import ZipFile
            with ZipFile(path) as archive:
                sizes = (max(item.file_size for item in archive.infolist()),
                         sum(item.file_size for item in archive.infolist()))
        budget = archive_budget_mib(package.byte_size, *sizes)
    else:
        budget = ",".join(str(limits[key]) for key in ("offline_compressed_mb", "offline_entry_mb", "offline_expanded_mb"))
    lease_id = acquire_offline_download(db, str(path))
    package.download_count += 1
    db.commit()
    return OfflineFileResponse(
        path,
        media_type="application/zip",
        filename=package.filename,
        headers={"Cache-Control": "private, no-store", "X-Reader-Offline-Budget-MiB": budget},
        session_factory=sessionmaker(bind=db.get_bind(), autoflush=False),
        storage_uri=str(path),
        lease_id=lease_id,
    )


def _owns_job(job: BackgroundJob, scope: OwnershipScope) -> bool:
    if scope.owner_user_id is None:
        return scope.include_legacy_unowned and job.owner_user_id is None
    return job.owner_user_id == scope.owner_user_id or (
        scope.include_legacy_unowned and job.owner_user_id is None
    )
