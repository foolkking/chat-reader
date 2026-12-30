from fastapi import Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.processing_policy import ContentRequestBudget, request_processing_policy
from app.api.request_slots import request_slot
from app.api.route_groups import ReaderAPI, defer_routes
from app.core.auth_middleware import AuthenticationMiddleware
from app.core.config import get_settings
from app.core.database import verify_service_identity
from app.core.memory import available_memory_bytes, effective_total_memory_bytes
from app.core.observability import RequestObservabilityMiddleware
from app.services.account_storage import StorageExceeded, StoragePolicyChanged
from app.services.app_info import API_VERSION
from app.services.auth import PasswordBusy
from app.services.uploads import configure_multipart_parser

settings = get_settings()
verify_service_identity("reader_api")
configure_multipart_parser(settings)

app = ReaderAPI(
    deferred=defer_routes(effective_total_memory_bytes(), available_memory_bytes()),
    dependencies=[Depends(request_slot)],
    processing_dependency=Depends(request_processing_policy),
    title="chat-reader API",
    version=API_VERSION,
    description="Canonical archive, search, editing, project, share, and export API for Chat Reader.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(ContentRequestBudget)
app.add_middleware(AuthenticationMiddleware)
app.add_middleware(RequestObservabilityMiddleware)


@app.exception_handler(PasswordBusy)
async def password_busy(request, exc):
    return JSONResponse({"detail": "Password verification temporarily unavailable."}, status_code=503,
                        headers={"Cache-Control": "no-store", "Retry-After": "3"})


@app.exception_handler(StorageExceeded)
@app.exception_handler(StoragePolicyChanged)
async def storage_conflict(request, exc):
    return JSONResponse({"detail": {"code": exc.code, **getattr(exc, "details", {})}}, status_code=409,
                        headers={"Cache-Control": "no-store"})
