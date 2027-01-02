"""Request-local parser quota adapter; does not authorize any operation."""
import re
from collections.abc import Iterator
from contextlib import closing, contextmanager

from fastapi import Depends, HTTPException, Request
from starlette.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.request_slots import short_query
from app.core.database import get_db
from app.services.ownership import ownership_scope_from_request
from app.services.processing_quotas import processing_values
from app.services.feature_policies import scoped_policy


CONTENT_WRITE_PATH = re.compile(r"^/api/(conversations(/(batch-delete|batch-export|merge|order|[-0-9a-fA-F]+(/(messages/insert|notebook|annotations|shares(/preview)?|exports(/annotations)?|split|split-workspace(/(preview|requests))?))?))?|messages/(merge|[-0-9a-fA-F]+(/split)?)|(projects|annotations|shares|content-cleanup|user-feature-entries|append-imports|me/requests|admin/requests)(/.*)?)$")

# Only the small JSON manifest is a control request. POST on this same path
# carries a binary multipart part and has its own streaming protocol budget.
WEB_MANIFEST_PATH = re.compile(r"^/api/adaptive-import/requests/[-0-9a-fA-F]+/chunks$")

@contextmanager
def short_request_db(request):
    """Private, short-lived read before consuming a potentially large request."""
    resource = request.app.dependency_overrides.get(get_db, get_db)()
    if isinstance(resource, Iterator):
        with closing(resource):
            yield next(resource)
    else:
        yield resource


class ContentRequestBudget:
    """Apply the authenticated content quota before JSON is materialized."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        manifest = scope["type"] == "http" and scope["method"] == "PUT" and WEB_MANIFEST_PATH.fullmatch(scope["path"])
        if not manifest and (scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH", "DELETE"}
                             or not CONTENT_WRITE_PATH.fullmatch(scope["path"])):
            await self.app(scope, receive, send)
            return
        from app.core.config import get_settings
        from app.services.uploads import UploadLimitError, require_analysis_memory_headroom
        request = Request(scope, receive)
        def policy():
            with short_request_db(request) as db:
                return scoped_policy(db, ownership_scope_from_request(request).owner_user_id, initialize=False)
        values = await short_query(policy)
        request.state.content_quotas = values
        maximum = values["content_request_mb"] * 1024**2
        if values.get("storage_quota_enabled") and (manifest or scope["path"].startswith("/api/append-imports")):
            maximum = 0
        detail = {"code": "CONTENT_REQUEST_TOO_LARGE", "message": "Content exceeds the configured request size."}
        if manifest:
            detail = {"code": "IMPORT_MANIFEST_TOO_LARGE", "message": "Source list exceeds the configured control request size."}
        declared = request.headers.get("content-length", "")
        if maximum and declared.isascii() and declared.isdigit() and (len(declared) > 20 or int(declared) > maximum):
            await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)
            return
        received = 0
        next_check = max(1, get_settings().upload_heavy_threshold_mb) * 1024**2
        async def checked_receive():
            nonlocal received, next_check
            message = await receive()
            received += len(message.get("body", b""))
            if maximum and received > maximum:
                raise HTTPException(413, detail)
            if received >= next_check:
                try:
                    await run_in_threadpool(require_analysis_memory_headroom, received)
                except UploadLimitError as exc:
                    raise HTTPException(exc.status_code, {"code": exc.code}, headers={"Retry-After": "15"}) from exc
                next_check = received + 4 * 1024**2
            return message
        await self.app(scope, checked_receive, send)


async def request_processing_policy(request: Request, db: Session = Depends(get_db)):
    path = request.url.path
    # Only these exact GET handlers can answer from stored task state. A
    # ready extension review binds fresh limits when it opens the ZIP.
    # Append status also returns live selection limits and must stay scoped.
    if request.method == "GET" and getattr(request.scope.get("route"), "path", None) in (
        "/api/imports/{import_id}/status", "/api/extension/v1/imports/{iid}",
    ):
        yield
        return
    # Direct V2 downloads bind the owner and policy in the export snapshot.
    # Do not open a separate transaction before the read-only snapshot.
    if request.method == "GET" and path.startswith("/api/conversations/") and path.endswith(
        ("/exports/markdown", "/exports/canjson")
    ):
        yield
        return
    # Health/login/public reads must not depend on policy storage. Read-only
    # library navigation does not need an additional database lookup either.
    relevant = path.startswith(("/api/imports", "/api/adaptive-import", "/api/skills",
        "/api/admin/system-skills", "/api/me/archive", "/api/system/archive", "/api/exports", "/api/append-imports",
        "/api/extension/v1/imports", "/api/extension/v1/append-imports", "/api/extension/v1/transfers"))
    relevant = relevant or (path.startswith("/api/conversations/") and any(
        part in path for part in ("/export", "/continuation/", "/append-imports")))
    relevant = relevant or path == "/api/conversations/batch-export" or (
        path.startswith("/api/projects/") and path.endswith("/export-preview"))
    relevant = relevant or (request.method not in {"GET", "HEAD", "OPTIONS"} and path.startswith((
        "/api/conversations", "/api/messages", "/api/projects", "/api/annotations", "/api/notebooks",
        "/api/me/requests", "/api/admin/requests", "/api/annotation-sync", "/api/content-cleanup", "/api/user-feature-entries", "/api/shares")))
    if not relevant:
        yield
        return
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        from app.services.account_storage import watch_account
        watch_account(db, ownership_scope_from_request(request).owner_user_id)
    if request.method == "POST" and getattr(request.scope.get("route"), "path", None) in (
        "/api/imports/preview", "/api/extension/v1/imports", "/api/extension/v1/append-imports",
    ):
        # These multipart handlers bind the owner's parser limits together
        # with the live import permission. Keep storage accounting above.
        yield
        return
    # Async generator owns the ContextVar in the ASGI task; sync endpoints get
    # its context in the thread pool. No DB connection lives beyond this request.
    values = getattr(request.state, "content_quotas", None)
    if values is None:
        values = await run_in_threadpool(scoped_policy, db, ownership_scope_from_request(request).owner_user_id, initialize=False)
    with processing_values(values):
        yield
