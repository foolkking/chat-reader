"""Reader web origins are deployment configuration, not request destinations."""
from __future__ import annotations

import re
from functools import lru_cache
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, ValidationError

if TYPE_CHECKING:
    from starlette.requests import Request

    from app.core.config import Settings


_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ORIGIN = re.compile(
    rf"https?://(?:{_LABEL}(?:\.{_LABEL})*\.?|\[[0-9a-f:.]+\])(?::[0-9]{{1,5}})?",
    re.ASCII | re.IGNORECASE,
)


@lru_cache(maxsize=32)  # Only configuration values reach this parser.
def _serialized_origin(configured: str) -> str | None:
    # URL parsers alone also accept credentials, empty ?/#, paths and whitespace.
    if not _ORIGIN.fullmatch(configured):
        return None
    try:
        return str(AnyHttpUrl(configured)).removesuffix("/")
    except ValidationError:  # e.g. invalid IP literal or out-of-range port
        return None


def require_https_origin(value: str) -> str:
    if not value.lower().startswith("https://") or _serialized_origin(value) is None:
        raise ValueError("Expected an exact HTTPS origin without credentials, wildcard, path, query or fragment.")
    return value


def match_web_origin(settings: Settings, origin: str | None) -> str | None:
    """Return the matched configuration's browser-serialized origin, never the supplied string."""
    if not origin or not origin.isascii():
        return None
    # Legacy base URLs may have a path; browser origins never do.
    try:
        base = urlsplit(settings.public_web_base_url)
        primary = f"{base.scheme}://{base.netloc}"
    except ValueError:
        primary = ""
    supplied = origin.lower()
    for configured in (primary, *settings.public_web_origin_aliases):
        browser_form = _serialized_origin(configured)
        if browser_form is not None and supplied in (configured.lower(), browser_form):
            return browser_form
    return None


def match_request_web_origin(settings: Settings, request: Request) -> str | None:
    origins = request.headers.getlist("origin")
    return match_web_origin(settings, origins[0]) if len(origins) == 1 else None
