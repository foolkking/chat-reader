"""Keep unvisited endpoint groups out of the small server's working set."""
from importlib import import_module
from threading import Lock

from fastapi import APIRouter, FastAPI
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send


def defer_routes(capacity: int | None, available: int | None) -> bool:
    # A shared machine can have a large physical capacity but very little
    # headroom at startup. Only the timing of imports depends on this sample.
    return ((capacity is not None and capacity <= 1 << 30)
            or (available is not None and available <= 512 << 20))


# Original registration order, router export, and first path segments. These
# segments only trigger loading. FastAPI still matches paths, methods and data.
GROUPS = (
    ("health", "router", "app-info capabilities health"),
    ("reader_extension", "router", "conversations extension-devices preferences"),
    ("extension_distribution", "router", "extension extension-distribution"),
    ("reader_extension", "api", "extension"),
    ("extension_projects", "web", "extension-devices"),
    ("extension_projects", "api", "extension"),
    ("append_imports", "router", "append-imports conversations"),
    ("imports", "router", "imports"),
    ("conversations", "router", "conversations"),
    ("conversation_order", "router", "conversation-order"),
    ("exports", "router", "conversations"),
    ("messages", "router", "messages"),
    ("markdown_copy", "router", "attachments messages public-images"),
    ("projects", "router", "projects"),
    ("preferences", "router", "preferences"),
    ("user_feature_entries", "router", "user-feature-entries"),
    ("reading", "router", "conversations reading-list recent-items"),
    ("search", "router", "search"),
    ("shares", "router", "conversations shared shares"),
    ("toc", "router", "conversations"),
    ("tasks", "router", "tasks"),
    ("archive_exports", "router", "conversations exports projects"),
    ("annotations", "router", "annotations conversations"),
    ("context_continuation", "router", "conversations"),
    ("offline", "router", "offline"),
    ("attachments", "router", "attachment-upload-sessions attachments conversations shared"),
    ("system_archives", "router", "system"),
    ("personal_archives", "router", "me"),
    ("system_archive_tasks", "router", "system"),
    ("diagnostics", "router", "internal"),
    ("auth", "router", "auth"),
    ("adaptive_imports", "router", "adaptive-import admin import-formats"),
    ("content_cleanup", "router", "content-cleanup"),
    ("skills", "router", "skills"),
    ("admin_access", "router", "admin"),
    ("admin_content", "router", "admin"),
    ("admin_system", "router", "admin"),
    ("admin_updates", "router", "admin"),
    ("admin_noise_rules", "router", "admin"),
    ("support_requests", "router", "admin me"),
)


def segment(path: str) -> str:
    return path.removeprefix("/api/").lstrip("/").partition("/")[0]


_ADMIN_GROUPS = {
    "access": "admin_access", "content": "admin_content", "noise-rules": "admin_noise_rules",
    "updates": "admin_updates", "import-formats": "adaptive_imports", "requests": "support_requests",
}
_CONVERSATION_GROUPS = {
    "quick-context": "reader_extension", "append-imports": "append_imports",
    "new-messages": "reading", "reading-position": "reading", "recent": "reading",
    "shares": "shares", "share-creations": "shares", "toc": "toc",
    "annotations": "annotations", "notebook": "annotations", "continuation": "context_continuation",
    "attachment-upload-sessions": "attachments", "attachments": "attachments",
    "attachment-downloads": "attachments", "export": "exports", "auto-clean": "archive_exports",
    "derived-rebuild": "archive_exports",
}


def path_groups(path: str) -> tuple[str, ...] | None:
    """Narrow only known branches. Retain overlapping dynamic and literal routes."""
    parts = path.removeprefix("/api/").strip("/").split("/", 3)
    if parts[0] == "extension" and len(parts) >= 3 and parts[1] == "v1":
        if parts[2] == "distribution":
            return ("extension_distribution",)
        if parts[2] == "project-management":
            return ("extension_projects",)
        return ("reader_extension",)
    if parts[0] == "extension-devices":
        if len(parts) == 3 and parts[2] == "project-access":
            return ("extension_projects",)
        return ("reader_extension",)
    if parts[0] == "preferences":
        return ("reader_extension",) if parts[1:] == ["context-quick-preset"] else ("preferences",)
    if parts[0] == "messages":
        return ("markdown_copy",) if parts[2:] == ["markdown-copy"] else ("messages",)
    if parts[0] == "attachments":
        if len(parts) == 3 and parts[2] in {"image-display", "markdown-copy-preview"}:
            return ("markdown_copy",)
        return ("attachments",)
    if parts[0] == "projects":
        return ("archive_exports",) if parts[2:] == ["export-preview"] else ("projects",)
    if parts[0] == "me" and len(parts) > 1:
        return ("personal_archives",) if parts[1] == "archive" else ("support_requests",)
    if parts[:2] == ["system", "archive"]:
        return ("system_archives",) if parts[2:] == ["exports"] else ("system_archive_tasks",)
    if parts[0] == "admin" and len(parts) > 1:
        if parts[1] == "users":
            return "admin_system", "support_requests"
        return (_ADMIN_GROUPS.get(parts[1], "admin_system"),)
    if parts[0] == "conversations":
        if len(parts) > 1 and parts[1] == "batch-export":
            # May also match a dynamic conversation ID, including on 405.
            return None
        branch = parts[2] if len(parts) > 2 else ""
        if branch == "exports":
            return "exports", "archive_exports"
        return (_CONVERSATION_GROUPS.get(branch, "conversations"),)
    return None


def load_router(module: str, export: str) -> APIRouter:
    return getattr(import_module(f"app.api.routes.{module}"), export)


class ReaderAPI(FastAPI):
    def __init__(self, *, deferred: bool, processing_dependency=None, **kwargs):
        super().__init__(**kwargs)
        self._group_lock = Lock()
        self._pending = {}
        self._by_segment = {}
        for module, export, segments in GROUPS:
            # Parser policy never applies to auth. Attaching it there would
            # still enter and exit the synchronous DB dependency for every
            # anonymous place check. Password admission stays global.
            dependencies = [processing_dependency] if processing_dependency and module != "auth" else []
            if not deferred or module == "health":
                self.include_router(load_router(module, export), dependencies=dependencies)
                continue
            # Reserve a stable slot so overlapping routes keep the same priority
            # for any order of first requests. Only the slot's contents change.
            key = module, export
            slot = self._pending[key] = APIRouter()
            self.include_router(slot, dependencies=dependencies)
            for name in segments.split():
                self._by_segment.setdefault(name, []).append(key)
        if deferred:
            self.add_middleware(LoadEndpoints, registry=self)

    def load(self, name: str | None = None, groups: tuple[str, ...] | None = None) -> None:
        with self._group_lock:
            keys = tuple(self._pending) if name is None else self._by_segment.get(name, ())
            for key in keys:
                if key in self._pending and (groups is None or key[0] in groups):
                    self._pending[key].include_router(load_router(*key))
                    del self._pending[key]
            if name is None:
                self._by_segment.clear()
            elif groups is None or not any(key in self._pending for key in keys):
                self._by_segment.pop(name, None)

    def openapi(self):
        self.load()
        return super().openapi()

    def url_path_for(self, name: str, /, **path_params):
        self.load()
        return super().url_path_for(name, **path_params)


class LoadEndpoints:
    """Run cold imports after auth and outside the event loop, before routing."""
    def __init__(self, app: ASGIApp, registry: ReaderAPI):
        self.app = app
        self.registry = registry

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            path = scope["path"]
            root = scope.get("root_path", "")
            if root and path.startswith(root + "/"):
                path = path[len(root):]
            name = segment(path)
            if keys := self.registry._by_segment.get(name):
                groups = path_groups(path)
                if groups is None or any(k[0] in groups and k in self.registry._pending for k in keys):
                    await run_in_threadpool(self.registry.load, name, groups)
        await self.app(scope, receive, send)
