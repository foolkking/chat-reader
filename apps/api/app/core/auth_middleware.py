from __future__ import annotations

import re
from datetime import timedelta

from fastapi import Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.request_slots import short_query, _mark, _probe
from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.core.http_middleware import LOGIN_POLL_PATH, on_response_start
from app.core.progress_pacing import observed, pace
from app.core.web_origins import match_request_web_origin
from app.services.auth import SESSION_COOKIE_NAME, SESSION_PRESENCE_COOKIE_NAME, SessionAuthentication, authenticate_session, session_rejection_reason

PUBLIC_PATHS = frozenset({
    "/health", "/api/health", "/api/auth/login", LOGIN_POLL_PATH, "/api/auth/register",
    "/api/auth/session", "/api/auth/logout", "/api/auth/setup/status",
    "/api/auth/setup/upgrade",
    "/api/auth/password-reset",
    "/api/auth/password-reset/request",
    "/api/auth/email-verification/request",
    "/api/auth/email-verification/confirm",
})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _prevent_caching(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


class AuthenticationMiddleware:
    """Protect every non-infrastructure route when single-owner auth is enabled."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope['path'] == '/api/imports/preview' and scope['method'] == 'POST':
            import os, time
            state = [time.monotonic_ns()] + [0]*20
            saved = _probe.set(state)
            try:
                return await self._process(scope, receive, send)
            finally:
                _mark(15)
                _probe.reset(saved)
                os.write(2, ('labpreview ' + ' '.join(str(n) for n in state[:20]) + '\n').encode())
        return await self._process(scope, receive, send)

    async def _process(self, scope, receive, send):
        request = Request(scope, receive)
        ticket = await pace(request) if get_settings().auth_enabled else None
        request.state.progress_ticket = ticket is not None
        result = await self._authorize(request, send)
        _mark(2)
        if isinstance(result, Response):
            if ticket is not None:
                observed(ticket, False)
            return await result(scope, receive, send)
        if ticket is not None:
            def record_poll(response: Response) -> None:
                observed(ticket, response.status_code == 200 and getattr(request.state, "queued_poll", False))

            result = on_response_start(result, record_poll)
        await self.app(scope, receive, result)

    async def _authorize(self, request: Request, send: Send) -> Response | Send:
        settings = get_settings()
        # A physically separate router. Never substitute an extension grant for
        # a web session or allow a web cookie to authorize extension RPCs.
        if request.url.path.startswith("/api/extension/v1/"):
            from fastapi import HTTPException
            from app.services.extension_access import authenticate_device
            if not settings.auth_enabled or not settings.reader_extension_ids:
                return _json_error(404, "Extension unavailable.")
            origin = request.headers.get("origin")
            if origin and origin not in {"chrome-extension://" + client for client in settings.reader_extension_ids}:
                return _json_error(403, "Unregistered origin.")
            public_grant = request.method == "POST" and request.url.path in {
                "/api/extension/v1/token", "/api/extension/v1/pair/start",
                "/api/extension/v1/pair/poll", "/api/extension/v1/pair/cancel",
            }
            if not public_grant:
                def verify():
                    with SessionLocal() as db:
                        return authenticate_device(db, request.headers.get("authorization"), origin)
                try:
                    request.state.auth = await short_query(verify, progress=request.state.progress_ticket)
                except HTTPException as exc:
                    return _json_error(exc.status_code, exc.detail)
                except SQLAlchemyError:
                    return _json_error(503, "Authentication service unavailable.")
            return on_response_start(send, _prevent_caching)
        if not settings.auth_enabled:
            return send

        path = request.url.path
        if request.method not in SAFE_METHODS and path != "/api/internal/diagnostics":
            if match_request_web_origin(settings, request) is None:
                return _json_error(403, "Cross-origin request denied.")

        # Share capabilities are a deliberate public-by-link surface. The
        # share service still enforces token scope and optional password
        # unlock before returning any content.
        public_image_read = request.method in {"GET", "HEAD"} and re.fullmatch(r"/api/public-images/[A-Za-z0-9_-]{43}", path)
        if path in PUBLIC_PATHS or path.startswith("/api/shared/") or public_image_read or path == "/api/internal/diagnostics" or request.method == "OPTIONS":
            if path.startswith("/api/auth/") or path.startswith("/api/shared/"):
                return on_response_start(send, _prevent_caching)
            return send

        token = request.cookies.get(SESSION_COOKIE_NAME)
        try:
            authentication = await short_query(
                _authenticate_request, token, settings,
                not _passive_request(request), progress=request.state.progress_ticket,
            )
        except SQLAlchemyError:
            return _json_error(503, "Authentication service unavailable.")

        if authentication is None:
            response = _json_error(401, "Authentication required.")
            try:
                reason = await short_query(_rejection_reason, token, settings, progress=request.state.progress_ticket)
            except SQLAlchemyError:
                return _json_error(503, "Authentication service unavailable.")
            response.headers["X-Chat-Reader-Auth-Reason"] = reason
            if SESSION_COOKIE_NAME in request.cookies:
                response.delete_cookie(SESSION_COOKIE_NAME, path="/", secure=settings.auth_cookie_secure, httponly=True, samesite="lax")
            if SESSION_PRESENCE_COOKIE_NAME in request.cookies:
                response.delete_cookie(SESSION_PRESENCE_COOKIE_NAME, path="/", secure=settings.auth_cookie_secure, samesite="lax")
            return response

        request.state.auth = authentication.context
        request.state.session_authentication = authentication
        return on_response_start(send, lambda response: self._session_headers(response, authentication, token, settings))

    @staticmethod
    def _session_headers(response: Response, authentication: SessionAuthentication,
                         token: str | None, settings: Settings) -> None:
        _prevent_caching(response)
        # Password changes can revoke this session and clear its cookies in
        # the route. A sliding refresh must not overwrite that explicit clear.
        route_sets_session = any(
            value.startswith(f"{SESSION_COOKIE_NAME}=")
            for value in response.headers.getlist("set-cookie")
        )
        if authentication.touched and token is not None and not route_sets_session:
            response.set_cookie(
                SESSION_COOKIE_NAME,
                token,
                max_age=settings.auth_inactivity_timeout_seconds,
                httponly=True,
                secure=settings.auth_cookie_secure,
                samesite="lax",
                path="/",
            )
            response.set_cookie(
                SESSION_PRESENCE_COOKIE_NAME,
                "1",
                max_age=settings.auth_inactivity_timeout_seconds,
                httponly=False,
                secure=settings.auth_cookie_secure,
                samesite="lax",
                path="/",
            )
        if not route_sets_session:
            response.headers["X-Chat-Reader-User"] = str(authentication.context.user_id or authentication.context.principal_id)
            response.headers["X-Chat-Reader-Session-Expires"] = (
                authentication.session.last_activity_at + timedelta(seconds=settings.auth_inactivity_timeout_seconds)
            ).isoformat()


def _authenticate_request(token: str | None, settings: Settings, touch: bool = True) -> SessionAuthentication | None:
    # Synchronous PostgreSQL I/O must not block the ASGI event loop, including
    # public login/session and health requests behind another request's query.
    # Only this single-use lookup keeps the checked identity across its
    # conditional touch. Close before dispatch, then recheck on the next request.
    with SessionLocal(expire_on_commit=False) as db:
        return authenticate_session(db, token, settings, touch=touch)


def _rejection_reason(token: str | None, settings: Settings) -> str:
    with SessionLocal() as db:
        return session_rejection_reason(db, token, settings)


def _passive_request(request: Request) -> bool:
    if request.method not in {"GET", "HEAD"}:
        return False
    path = request.url.path
    return (
        request.headers.get("X-Chat-Reader-Background") == "1"
        or path in {"/api/tasks/active", "/api/imports/active", "/api/content-cleanup/scans/pending", "/api/offline/catalog"}
        or bool(re.fullmatch(r"/api/(?:tasks/[^/]+|imports/[^/]+/status|adaptive-import/sessions/[^/]+)", path))
    )


def _json_error(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail},
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )
