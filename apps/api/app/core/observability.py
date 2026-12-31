from __future__ import annotations

import json
import logging
import re
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from starlette.responses import Response
    from starlette.types import ASGIApp, Receive, Scope, Send


def __getattr__(name: str) -> Any:
    # Preserve the public Request alias without starting the HTTP stack in
    # execution children that only emit structured events.
    if name == "Request":
        from starlette.requests import Request
        return Request
    raise AttributeError(name)


_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


@dataclass(slots=True)
class LoginMetrics:
    """One request, shared with its threadpool work. Never store inputs or identifiers."""

    queue_depth: int = 0
    queue_ms: float = 0
    lock_ms: float = 0
    reclaim_ms: float = 0
    verify_ms: float = 0
    lookup_ms: float = 0
    finalize_ms: float = 0
    available_bytes: int | None = None
    required_bytes: int | None = None
    busy_reason: str | None = None
    committed: bool = False


login_metrics: ContextVar[LoginMetrics | None] = ContextVar("login_metrics", default=None)


@contextmanager
def login_timer(field: str):
    metrics = login_metrics.get()
    if metrics is None:
        yield
        return
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = (time.perf_counter() - start) * 1000
        setattr(metrics, field, round(getattr(metrics, field) + elapsed, 3))


request_logger = logging.getLogger("chat_reader.request")
_structured_handler = logging.StreamHandler()
_structured_handler.setFormatter(logging.Formatter("%(message)s"))
_REDACTED = "[redacted]"
_SENSITIVE_FIELD_PARTS = (
    "authorization",
    "body",
    "content",
    "cookie",
    "error_message",
    "exception_message",
    "filename",
    "header",
    "password",
    "path",
    "prompt",
    "query",
    "quote",
    "secret",
    "text",
    "token",
    "traceback",
    "uri",
    "url",
)
_EVENT_RE = re.compile(r"^[a-z0-9_.-]{1,80}$")
_DATABASE_URL_RE = re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|redis)://[^\s\"']+")
_WINDOWS_PATH_RE = re.compile(r"(?i)\b[a-z]:[\\/][^\s\"']+")
_UNIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9])/(?:mnt|var|opt|tmp|home|srv|app)/[^\s\"']+")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]+")


def _query_endpoint_family(route_template: str) -> str | None:
    """Return a bounded family label for the read paths we troubleshoot most."""
    if route_template.startswith("/api/search"):
        return "search"
    if "/toc" in route_template:
        return "toc"
    if route_template == "/api/conversations/{conversation_id}/attachments":
        return "attachments"
    if route_template.startswith("/api/conversations"):
        if any(marker in route_template for marker in ("/reader-turn", "/message-window", "/dialogue-index", "/resolve-locator")):
            return "conversation_reader"
        if route_template == "/api/conversations":
            return "conversations"
    return None


def _duration_bucket(duration_ms: float) -> str:
    if duration_ms < 50:
        return "lt_50ms"
    if duration_ms < 250:
        return "50_249ms"
    if duration_ms < 1000:
        return "250_999ms"
    if duration_ms < 5000:
        return "1_4_999s"
    return "gte_5s"


def _ensure_structured_log_output(logger: logging.Logger) -> None:
    """Make application events visible without enabling raw HTTP access logs."""
    logger.setLevel(logging.INFO)
    current: logging.Logger | None = logger
    while current is not None:
        if current.handlers:
            return
        if not current.propagate:
            break
        current = current.parent
    logger.addHandler(_structured_handler)
    logger.propagate = False


def current_request_id() -> str | None:
    return _request_id.get()


def _safe_log_field(key: str, value: Any) -> Any:
    normalized_key = key.casefold()
    if any(part in normalized_key for part in _SENSITIVE_FIELD_PARTS):
        return _REDACTED
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if not isinstance(value, str):
        # Structured events intentionally accept only bounded scalar metadata.
        # Nested payloads are too easy to populate with request or user data.
        return _REDACTED
    sanitized = _DATABASE_URL_RE.sub(_REDACTED, value)
    sanitized = _WINDOWS_PATH_RE.sub(_REDACTED, sanitized)
    sanitized = _UNIX_PATH_RE.sub(_REDACTED, sanitized)
    sanitized = _BEARER_RE.sub(_REDACTED, sanitized)
    return sanitized[:256]


def structured_event(logger: logging.Logger, level: int, event: str, **fields: Any) -> None:
    # Observability is best-effort and must never turn a business operation into a failure.
    try:
        _ensure_structured_log_output(logger)
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event if _EVENT_RE.fullmatch(event) else "invalid_event",
        }
        request_id = current_request_id()
        if request_id is not None:
            payload["request_id"] = request_id
        payload.update({key: _safe_log_field(key, value) for key, value in fields.items()})
        logger.log(level, json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str))
    except Exception:
        return


class RequestObservabilityMiddleware:
    """Assign a server-owned request ID and emit one sanitized completion event."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        # Workers also import structured_event. Keep HTTP imports on the API side.
        from app.core.http_middleware import on_response_start

        request_id = str(uuid.uuid4())
        token: Token[str | None] = _request_id.set(request_id)
        scope.setdefault("state", {})["request_id"] = request_id
        login = LoginMetrics() if scope["path"] == "/api/auth/login" else None
        login_token = login_metrics.set(login) if login is not None else None
        started = time.perf_counter()
        sent_start = False
        error_class: str | None = None

        def prepare(response: Response) -> None:
            nonlocal sent_start
            sent_start = True
            response.headers["X-Request-ID"] = request_id
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            self._record(scope, response.status_code, duration_ms, login, error_class)

        forward = on_response_start(send, prepare)
        try:
            await self.app(scope, receive, forward)
            if not sent_start:
                raise RuntimeError("Missing HTTP response.")
        except Exception as exc:
            # Once a stream starts the status is final. Propagate disconnects
            # and stream failures instead of trying to send another response.
            if sent_start:
                raise
            from starlette.responses import JSONResponse
            error_class = type(exc).__name__
            response = JSONResponse(
                status_code=500,
                content={"detail": "Internal server error.", "request_id": request_id},
            )
            await response(scope, receive, forward)
        finally:
            if login_token is not None:
                login_metrics.reset(login_token)
            _request_id.reset(token)

    @staticmethod
    def _record(scope: Scope, status: int, duration_ms: float, login: LoginMetrics | None,
                error_class: str | None) -> None:
        route = scope.get("route")
        route_template = getattr(route, "path", None) or "unmatched"
        fields: dict[str, Any] = {
            "method": scope["method"],
            "route_template": route_template,
            "status": status,
            "duration_ms": duration_ms,
        }
        endpoint_family = _query_endpoint_family(route_template)
        if endpoint_family is not None:
            fields["endpoint_family"] = endpoint_family
            fields["duration_bucket"] = _duration_bucket(duration_ms)
        if error_class is not None:
            fields["error_class"] = error_class
        if login is not None:
            fields.update(asdict(login))
        structured_event(
            request_logger,
            logging.ERROR if status >= 500 else logging.INFO,
            "api_request_completed",
            **fields,
        )
