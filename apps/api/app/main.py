from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from app.services.account_storage import StorageExceeded, StoragePolicyChanged
from app.api.processing_policy import ContentRequestBudget, request_processing_policy
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.health import router as health_router
from app.api.routes.reader_extension import router as extension_web_router, api as extension_router
from app.api.routes.extension_distribution import router as extension_distribution_router
from app.api.routes.extension_projects import web as extension_project_web, api as extension_project_api
from app.api.routes.append_imports import router as append_import_router
from app.api.routes.imports import router as imports_router
from app.api.routes.conversations import router as conversations_router
from app.api.routes.conversation_order import router as conversation_order_router
from app.api.routes.exports import router as exports_router
from app.api.routes.messages import router as messages_router
from app.api.routes.markdown_copy import router as markdown_copy_router
from app.api.routes.projects import router as projects_router
from app.api.routes.preferences import router as preferences_router
from app.api.routes.user_feature_entries import router as user_feature_entries_router
from app.api.routes.reading import router as reading_router
from app.api.routes.search import router as search_router
from app.api.routes.shares import router as shares_router
from app.api.routes.toc import router as toc_router
from app.api.routes.tasks import router as tasks_router
from app.api.routes.archive_exports import router as archive_exports_router
from app.api.routes.annotations import router as annotations_router
from app.api.routes.context_continuation import router as context_continuation_router
from app.api.routes.offline import router as offline_router
from app.api.routes.attachments import router as attachments_router
from app.api.routes.system_archives import router as system_archives_router
from app.api.routes.personal_archives import router as personal_archives_router
from app.api.routes.system_archive_tasks import router as system_archive_tasks_router
from app.core.config import get_settings
from app.api.routes.diagnostics import router as diagnostics_router
from app.api.routes.auth import router as auth_router
from app.api.routes.adaptive_imports import router as adaptive_imports_router
from app.api.routes.content_cleanup import router as content_cleanup_router
from app.api.routes.skills import router as skills_router
from app.api.routes.admin_access import router as admin_access_router
from app.api.routes.admin_content import router as admin_content_router
from app.api.routes.admin_system import router as admin_system_router
from app.api.routes.admin_updates import router as admin_updates_router
from app.api.routes.admin_noise_rules import router as admin_noise_rules_router
from app.api.routes.support_requests import router as support_requests_router
from app.core.auth_middleware import AuthenticationMiddleware
from app.core.observability import RequestObservabilityMiddleware
from app.services.app_info import API_VERSION
from app.services.uploads import configure_multipart_parser

settings = get_settings()
configure_multipart_parser(settings)

app = FastAPI(
    dependencies=[Depends(request_processing_policy)],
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

app.include_router(health_router)
app.include_router(extension_web_router)
app.include_router(extension_distribution_router)
app.include_router(extension_router)
app.include_router(extension_project_web)
app.include_router(extension_project_api)
app.include_router(append_import_router)
app.include_router(imports_router)
app.include_router(conversations_router)
app.include_router(conversation_order_router)
app.include_router(exports_router)
app.include_router(messages_router)
app.include_router(markdown_copy_router)
app.include_router(projects_router)
app.include_router(preferences_router)
app.include_router(user_feature_entries_router)
app.include_router(reading_router)
app.include_router(search_router)
app.include_router(shares_router)
app.include_router(toc_router)
app.include_router(tasks_router)
app.include_router(archive_exports_router)
app.include_router(annotations_router)
app.include_router(context_continuation_router)
app.include_router(offline_router)
app.include_router(attachments_router)
app.include_router(system_archives_router)
app.include_router(personal_archives_router)
app.include_router(system_archive_tasks_router)
app.include_router(diagnostics_router)
app.include_router(auth_router)
app.include_router(adaptive_imports_router)
app.include_router(content_cleanup_router)
app.include_router(skills_router)
app.include_router(admin_access_router)
app.include_router(admin_content_router)
app.include_router(admin_system_router)
app.include_router(admin_updates_router)
app.include_router(admin_noise_rules_router)
app.include_router(support_requests_router)


@app.exception_handler(StorageExceeded)
@app.exception_handler(StoragePolicyChanged)
async def storage_conflict(request, exc):
    return JSONResponse({"detail": {"code": exc.code, **getattr(exc, "details", {})}}, status_code=409,
                        headers={"Cache-Control": "no-store"})
