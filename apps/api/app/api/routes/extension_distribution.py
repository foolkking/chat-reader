"""Owner Web download vs. credential-scoped, read-only device version hint."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import get_settings
from app.services.extension_template import EXTENSION_ID, IMAGES, NEUTRAL_ORIGIN

router = APIRouter(tags=["Reader browser extension"])
_PRIVATE = {"Cache-Control": "private, no-store", "Vary": "Origin", "X-Content-Type-Options": "nosniff"}


def _registered(request: Request) -> None:
    settings = get_settings()
    if (not settings.auth_enabled or not settings.reader_extension_release_enabled
            or EXTENSION_ID not in settings.reader_extension_ids):
        raise HTTPException(404)
    if not getattr(getattr(request.state, "auth", None), "user_id", None):
        raise HTTPException(401)


def _web_origin(request: Request) -> str:
    from app.core.web_origins import match_request_web_origin
    from urllib.parse import urlsplit
    _registered(request)
    origin = match_request_web_origin(get_settings(), request)
    if not origin:
        raise HTTPException(403, detail="UNREGISTERED_READER_ORIGIN")
    url = urlsplit(origin)
    hostname = (url.hostname or "").removesuffix(".")
    if (hostname in {urlsplit(NEUTRAL_ORIGIN).hostname, "chatgpt.com", "chat.openai.com", urlsplit(IMAGES).hostname}
            or (url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost"}
                and get_settings().app_env.lower() not in {"prod", "production"}))):
        raise HTTPException(403, detail="UNREGISTERED_READER_ORIGIN")
    return origin


def _latest(*, local=False):
    from app.services.extension_release_feed import get_extension_release, local_extension_release, ReleaseFeedError
    try:
        return local_extension_release() if local else get_extension_release()
    except ReleaseFeedError as err:
        if err.code == "feed_checking":
            raise HTTPException(503, detail="EXTENSION_RELEASE_CHECKING",
                                headers={**_PRIVATE, "Retry-After": "3"}) from None
        raise HTTPException(503, detail="EXTENSION_RELEASE_UNAVAILABLE",
                            headers={**_PRIVATE, "Retry-After": "60"}) from None


@router.post("/api/extension-distribution/status")
def web_status(request: Request):
    # Native POST Origin identifies which of the configured aliases the user is
    # visiting. An internal reverse-proxy URL / Host is not this identity.
    origin = _web_origin(request)
    release = _latest(local=request.headers.get("X-Reader-Extension-Update") == "1")
    headers = dict(_PRIVATE)
    if getattr(release, "stale_reason", None) == "not_checked":
        headers["X-Reader-Extension-Status"] = "local"
    return JSONResponse({"origin": origin, "version": release.version,
                         "sha256": release.sha256, "stale": release.stale}, headers=headers)


class TemplatePin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern=r"^\d{1,5}(?:\.\d{1,5}){1,3}$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.post("/api/extension-distribution/template")
async def web_template(pin: TemplatePin, request: Request):
    from app.services.extension_release_feed import download_extension_release, newer_version, ReleaseFeedError

    origin = _web_origin(request)
    upgrade = request.headers.get("X-Reader-Extension-Update") == "1"
    headers = {**_PRIVATE, "X-Reader-Install-Origin": origin}
    try:
        release = await download_extension_release()
    except ReleaseFeedError:
        raise HTTPException(503, detail="EXTENSION_RELEASE_UNAVAILABLE",
                            headers={**_PRIVATE, "Retry-After": "60"}) from None
    if upgrade:
        # One immutable snapshot. A newer verified version is allowed, but
        # same-version substitutions and rollbacks never satisfy the pin.
        headers.update({"X-Reader-Extension-Version": release.version,
                        "X-Reader-Extension-SHA256": release.sha256,
                        "X-Reader-Extension-Stale": "1" if release.stale else "0"})
    if ((pin.version, pin.sha256) != (release.version, release.sha256) and
            not (upgrade and newer_version(release.version, pin.version))):
        raise HTTPException(409, detail="EXTENSION_RELEASE_CHANGED", headers=_PRIVATE)
    return Response(release.archive, media_type="application/octet-stream", headers=headers)


@router.get("/api/extension/v1/distribution")
def device_version(request: Request):
    # AuthenticationMiddleware rejects browser cookies on this particular surface.
    _registered(request)
    release = _latest()
    return JSONResponse({"version": release.version, "stale": release.stale}, headers=_PRIVATE)
