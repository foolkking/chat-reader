from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.services.processing_quotas import get_settings
from app.core.database import get_db
from app.schemas.task import BackgroundTaskRead
from app.services.ownership import ownership_scope_from_request
from app.api.routes.admin_access import _admin
from app.models.administration import SystemBackupRecord
from app.models.user import User
from app.services.administration import record_admin_audit, request_id_from


router = APIRouter(prefix="/api/system/archive", tags=["system-archive"])


class SystemArchiveExportRequest(BaseModel):
    include_archived: bool = True


@router.post("/exports", response_model=BackgroundTaskRead, status_code=status.HTTP_202_ACCEPTED)
def queue_system_archive(
    payload: SystemArchiveExportRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=160),
    db: Session = Depends(get_db),
) -> BackgroundTaskRead:
    actor = _require_admin_if_enabled(request, db)
    from app.api.routes.tasks import background_job_read
    from app.services.background_jobs import queue_system_archive_export
    from app.services.exporting.system_archive import SystemArchiveError

    try:
        job = queue_system_archive_export(
            db,
            include_archived=payload.include_archived,
            idempotency_key=idempotency_key,
            ownership_scope=ownership_scope_from_request(request),
        )
    except SystemArchiveError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, str(exc)) from exc
    if actor is not None:
        record = db.query(SystemBackupRecord).filter(SystemBackupRecord.background_job_id == job.id).one_or_none()
        if record is None:
            record = SystemBackupRecord(
                operation="BACKUP",
                status="QUEUED",
                requested_by_user_id=actor.id,
                background_job_id=job.id,
                summary={"include_archived": payload.include_archived},
            )
            db.add(record)
            db.flush()
            record_admin_audit(
                db,
                actor_user_id=actor.id,
                action="SYSTEM_BACKUP",
                resource_type="system_backup",
                resource_id=record.id,
                metadata={"background_job_id": job.id},
                request_id=request_id_from(request),
            )
    db.commit()
    return background_job_read(job)


def _require_admin_if_enabled(request: Request, db: Session) -> User | None:
    """Keep the pre-auth test/development mode while enforcing ADMIN in production."""
    if get_settings().auth_enabled:
        return _admin(request, db)
    return None
