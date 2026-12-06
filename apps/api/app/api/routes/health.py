import hashlib
from functools import lru_cache

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session
from app.core.database import get_db
from pydantic import BaseModel

from app.core.config import get_settings
from app.services.assets.scanner import configured_scanner_name
from app.services.app_info import app_info

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str
    service: str
    stage: str


class AttachmentCapabilities(BaseModel):
    upload_enabled: bool
    scanner_provider: str
    scanner_enabled: bool
    allow_unscanned_attachments: bool
    unscanned_status: str
    basic_preview_enabled: bool
    complex_preview_enabled: bool
    max_file_size_bytes: int
    max_pending_uploads: int
    viewer: bool
    range: bool
    imageDerivatives: bool
    textSearch: bool
    batchDownload: bool


class CapabilitiesResponse(BaseModel):
    attachments: AttachmentCapabilities


def health_payload() -> HealthResponse:
    return HealthResponse(
        status="ok",
        service="chat-reader-api",
        stage="stage-00-foundation",
    )


@router.get("/health", response_model=HealthResponse)
def root_health() -> HealthResponse:
    return health_payload()


@router.get("/api/health", response_model=HealthResponse)
def api_health(response: Response) -> HealthResponse:
    marker = _build_marker()
    if marker:
        response.headers["X-Chat-Reader-Build"] = marker
    response.headers["Cache-Control"] = "no-store"
    return health_payload()


@lru_cache(maxsize=1)
def _build_marker() -> str | None:
    revision = app_info()["revision"]
    return hashlib.sha256(("reader:api:" + revision).encode()).hexdigest() if revision else None


class AppInfoResponse(BaseModel):
    api_version: str
    revision: str | None


@router.get("/api/app-info", response_model=AppInfoResponse)
def read_app_info(response: Response) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    return app_info()


@router.get("/api/capabilities", response_model=CapabilitiesResponse)
def capabilities(request: Request, response: Response, db: Session = Depends(get_db)) -> CapabilitiesResponse:
    settings = get_settings()
    scanner_provider = configured_scanner_name()
    from app.services.feature_policies import scoped_policy
    from app.services.ownership import ownership_scope_from_request
    quotas = scoped_policy(db, ownership_scope_from_request(request).owner_user_id, initialize=False)
    response.headers["Cache-Control"] = "private, no-store"
    return CapabilitiesResponse(
        attachments=AttachmentCapabilities(
            upload_enabled=settings.attachment_upload_enabled,
            scanner_provider=scanner_provider,
            scanner_enabled=scanner_provider != "disabled",
            allow_unscanned_attachments=(
                settings.allow_unscanned_attachments if scanner_provider == "disabled" else False
            ),
            unscanned_status="scanner_disabled" if scanner_provider == "disabled" else "pending",
            basic_preview_enabled=True,
            complex_preview_enabled=bool(
                settings.complex_attachment_preview_enabled and settings.attachment_preview_origin
            ),
            max_file_size_bytes=quotas["attachment_size_mb"] * 1024 * 1024,
            max_pending_uploads=quotas["attachment_queue_count"],
            viewer=True,
            range=True,
            imageDerivatives=True,
            textSearch=True,
            batchDownload=True,
        )
    )
