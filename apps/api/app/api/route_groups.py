"""Keep unvisited endpoint groups out of the small server's working set."""
from importlib import import_module
from threading import Lock

from fastapi import APIRouter, FastAPI
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send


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


def load_router(module: str, export: str) -> APIRouter:
    return getattr(import_module(f"app.api.routes.{module}"), export)


class ReaderAPI(FastAPI):
    def __init__(self, *, deferred: bool, **kwargs):
        super().__init__(**kwargs)
        self._group_lock = Lock()
        self._pending = {}
        self._by_segment = {}
        for module, export, segments in GROUPS:
            if not deferred or module == "health":
                self.include_router(load_router(module, export))
                continue
            # Reserve a stable slot so overlapping routes keep the same priority
            # for any order of first requests. Only the slot's contents change.
            key = module, export
            slot = self._pending[key] = APIRouter()
            self.include_router(slot)
            for name in segments.split():
                self._by_segment.setdefault(name, []).append(key)
        if deferred:
            self.add_middleware(LoadEndpoints, registry=self)

    def load(self, name: str | None = None) -> None:
        with self._group_lock:
            keys = tuple(self._pending) if name is None else self._by_segment.get(name, ())
            for key in keys:
                if key in self._pending:
                    self._pending[key].include_router(load_router(*key))
                    del self._pending[key]
            if name is None:
                self._by_segment.clear()
            else:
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
            if name in self.registry._by_segment:
                await run_in_threadpool(self.registry.load, name)
        await self.app(scope, receive, send)
