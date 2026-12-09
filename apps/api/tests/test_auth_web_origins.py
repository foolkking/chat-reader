"""Trusted Reader aliases, using the same isolated auth DB as the primary-only tests."""
from urllib.parse import urlsplit

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.routes import admin_updates
from app.core import auth_middleware
from app.core.config import Settings, get_settings
from app.core.web_origins import match_web_origin
from app.models.auth import AuthSession
from app.services.auth import SESSION_COOKIE_NAME, SESSION_PRESENCE_COOKIE_NAME, authenticate_session, register_user
from test_auth import auth_client, owner_login  # noqa: F401


PRIMARY = "https://reader.example.test"
ALIAS = "https://archive.example.test:8443"
CORS_ONLY = "https://cors-only.example.test"
EXTENSION_ID = "a" * 32


@pytest.fixture
def alias_client(auth_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("PUBLIC_WEB_BASE_URL", PRIMARY)
    monkeypatch.setenv("PUBLIC_WEB_ORIGIN_ALIASES", ALIAS)
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("CORS_ORIGINS", CORS_ONLY)
    monkeypatch.setenv("READER_EXTENSION_IDS", EXTENSION_ID)
    get_settings.cache_clear()
    auth_client.base_url = ALIAS
    auth_client.headers["Origin"] = ALIAS
    return auth_client


@pytest.mark.parametrize("bad", [
    "", "*", "https://*.example.test", "http://localhost", "//reader.example.test",
    "https://user:pass@example.test", "https://@example.test", "https://",
    PRIMARY + "/", PRIMARY + "/sub", PRIMARY + "?q=1", PRIMARY + "?", PRIMARY + "#",
    PRIMARY + "#fragment", PRIMARY + "\\path", PRIMARY + ":65536", PRIMARY + ":",
    "https://[bad", "https://archive.\nexample.test", "chrome-extension://" + EXTENSION_ID,
])
def test_bad_alias_invalidates_whole_configuration(bad: str) -> None:
    with pytest.raises(ValidationError, match="PUBLIC_WEB_ORIGIN_ALIASES"):
        Settings(_env_file=None, APP_ENV="test", PUBLIC_WEB_ORIGIN_ALIASES=ALIAS + "," + bad)


def test_match_returns_browser_form_from_configuration() -> None:
    configured = "HTTPS://MixedCase:443"
    browser_origin = "https://mixedcase"  # new URL(configured).origin
    ipv6 = "https://[2001:db8::1]:8443"
    settings = Settings(_env_file=None, APP_ENV="test", PUBLIC_WEB_BASE_URL=PRIMARY.upper() + ":443/reader/",
                        PUBLIC_WEB_ORIGIN_ALIASES=f" {configured}, {ipv6} ")
    assert match_web_origin(settings, PRIMARY.upper()) == PRIMARY
    # The download client compares the returned value to window.location.origin verbatim.
    for supplied in (browser_origin, configured, "https://MiXeDcAsE"):
        assert match_web_origin(settings, supplied) == browser_origin
    assert match_web_origin(settings, ipv6) == ipv6
    for other in (None, "", "null", PRIMARY + "/", browser_origin + ":8443", browser_origin + "/",
                  browser_origin + "?", "http://mixedcase", "https://user@mixedcase", "https://%6dixedcase",
                  "https://[2001:db8::1]", PRIMARY + "\n", PRIMARY + " " + ipv6):
        assert match_web_origin(settings, other) is None


def test_aliases_off_by_default(monkeypatch: pytest.MonkeyPatch, auth_client: TestClient) -> None:
    monkeypatch.delenv("PUBLIC_WEB_ORIGIN_ALIASES", raising=False)
    settings = Settings(_env_file=None)
    assert not settings.public_web_origin_aliases
    assert match_web_origin(settings, "http://testserver") == "http://testserver"
    assert match_web_origin(settings, ALIAS) is None
    monkeypatch.setenv("PUBLIC_WEB_ORIGIN_ALIASES", "")
    get_settings.cache_clear()
    auth_client.headers["Origin"] = ALIAS
    assert owner_login(auth_client).status_code == 403
    auth_client.headers["Origin"] = "http://testserver"
    assert owner_login(auth_client).status_code == 200


@pytest.mark.parametrize("origin,other", [(PRIMARY, ALIAS), (ALIAS, PRIMARY)])
def test_each_web_host_can_login_and_write_but_does_not_share_cookies(
    alias_client: TestClient, origin: str, other: str,
) -> None:
    alias_client.base_url = origin
    alias_client.headers["Origin"] = origin
    assert owner_login(alias_client, "wrong passphrase").status_code == 401
    logged_in = owner_login(alias_client)
    assert logged_in.status_code == 200
    cookies = list(logged_in.cookies.jar)
    assert {c.name for c in cookies} == {SESSION_COOKIE_NAME, SESSION_PRESENCE_COOKIE_NAME}
    assert all(c.secure and not c.domain_specified and c.domain == urlsplit(origin).hostname for c in cookies)
    assert alias_client.get(other + "/api/preferences").status_code == 401

    saved = alias_client.patch("/api/preferences", json={"theme_mode": "dark"})
    assert saved.status_code == 200
    assert alias_client.get("/api/preferences").json()["theme_mode"] == "dark"
    invitation = alias_client.post("/api/admin/access/invitations", json={"expires_in_hours": 1})
    assert invitation.status_code == 201
    assert invitation.json()["invite_url"].startswith(PRIMARY + "/register?")


def test_only_one_configured_origin_can_login_or_change_state(alias_client: TestClient) -> None:
    assert owner_login(alias_client).status_code == 200
    before = alias_client.get("/api/preferences").json()["theme_mode"]
    different = "light" if before == "dark" else "dark"
    del alias_client.headers["Origin"]
    fake_host = urlsplit(CORS_ONLY).netloc
    # Matching a request destination, proxy metadata, Referer or CORS entry
    # is not evidence of a trusted web origin.
    hints = [("Host", fake_host), ("X-Forwarded-Host", fake_host), ("X-Forwarded-Proto", "https"),
             ("Forwarded", f"host={fake_host};proto=https"), ("Referer", ALIAS + "/login")]
    for origins in ([], ["null"], [CORS_ONLY], [PRIMARY + ".other.test"], [ALIAS.replace(":8443", "")],
                    [PRIMARY + "?"], [ALIAS + "/"], [ALIAS + "," + PRIMARY], [ALIAS, PRIMARY],
                    ["chrome-extension://" + EXTENSION_ID]):
        headers = hints + [("Origin", item) for item in origins]
        denied = alias_client.post("/api/auth/login", headers=headers, json={})
        assert denied.status_code == 403 and not denied.headers.get_list("set-cookie")
        write = alias_client.patch("/api/preferences", headers=headers, json={"theme_mode": different})
        assert write.status_code == 403
    assert alias_client.get("/api/preferences").json()["theme_mode"] == before
    with auth_middleware.SessionLocal() as db:
        assert db.query(AuthSession).count() == 1


def test_alias_web_session_cannot_authorize_plugin(alias_client: TestClient) -> None:
    assert owner_login(alias_client).status_code == 200
    assert alias_client.get("/api/extension/v1/capabilities").status_code == 403
    response = alias_client.get("/api/extension/v1/capabilities", headers={"Origin": "chrome-extension://" + EXTENSION_ID})
    assert response.status_code == 401  # registered origin, but only a web cookie


def test_alias_admin_bridge_and_independent_origin_check(alias_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    monkeypatch.setattr(admin_updates, "_call", lambda op, body: calls.append((op, body)) or {"ticket": "a" * 64})
    assert owner_login(alias_client).status_code == 200
    ticket = alias_client.post("/api/admin/updates/ticket", json={"id": "b" * 32})
    assert ticket.status_code == 200 and ticket.json() == {"ready": True}
    monitor, = ticket.cookies.jar
    assert monitor.name == "cr_update_monitor" and monitor.path == "/__updates/"
    assert monitor.secure and not monitor.domain_specified and monitor.domain == urlsplit(ALIAS).hostname
    assert calls == [("ticket", {"id": "b" * 32})]

    # Test the route's second guard without the outer middleware masking it.
    with auth_middleware.SessionLocal() as db:
        auth = authenticate_session(db, alias_client.cookies.get(SESSION_COOKIE_NAME), get_settings())
        assert auth is not None
        request = Request({"type": "http", "headers": [(b"origin", CORS_ONLY.encode())]})
        request.state.auth = auth.context
        with pytest.raises(HTTPException) as denied:
            admin_updates.check_update(request, db)
        assert denied.value.status_code == 403 and denied.value.detail == "ORIGIN_DENIED"

        register_user(db, "user@example.test", "synthetic non-root passphrase")
        db.commit()
    alias_client.cookies.clear()
    login = alias_client.post("/api/auth/login", json={"email": "user@example.test", "password": "synthetic non-root passphrase"})
    assert login.status_code == 200
    assert alias_client.post("/api/admin/updates/check").status_code == 404
    assert calls == [("ticket", {"id": "b" * 32})]
