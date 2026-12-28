"""Real application/auth boundaries; synthetic CI asset, no external calls."""
import hashlib
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import get_settings
from app.services import extension_release_feed as feed
from app.services.extension_template import EXTENSION_ID, NEUTRAL_ORIGIN, validate_neutral_template
from test_auth import auth_client, owner_login  # noqa: F401

WEB = "/api/extension-distribution/"
ALIAS = "https://my-reader.example.test"


def template(change=lambda m: None, *, config_origin=NEUTRAL_ORIGIN, extra="", compact=False):
    m = json.loads((Path(__file__).parent / "fixtures/extension_distribution_manifest.json").read_text("utf-8"))
    change(m)
    with io.BytesIO() as out:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(m, ensure_ascii=False, indent=None if compact else 2))
            z.writestr("config.js", f'globalThis.READER_ORIGIN="{config_origin}";\n')
            for name in ("source.js", "background.js", "native-scroll-main.js", "frame.html", "static-sandbox.html"):
                z.writestr(name, "")
            if extra:
                z.writestr(extra, "synthetic")
        return out.getvalue()


def test_neutral_template_checks_entire_crc_privilege_envelope_and_original_key():
    validate_neutral_template(template(), "0.3.24")
    validate_neutral_template(template(lambda m: m.update(incognito="split"), extra="private-storage.js"), "0.3.24")
    for change in (
        lambda m: m.update(incognito="spanning"), lambda m: m.pop("incognito"),
        lambda m: m.update(incognito="split"),  # Incomplete private-window package.
        lambda m: m.update(key="AAAA"), lambda m: m.update(version="0.3.25"),
        lambda m: m["permissions"].append("tabs"), lambda m: m["host_permissions"].append("<all_urls>"),
        lambda m: m.update(optional_permissions=["history"]), lambda m: m.update(update_url=ALIAS),
        lambda m: m["content_security_policy"].update(sandbox="sandbox allow-same-origin allow-scripts"),
        lambda m: m["content_scripts"][0].update(matches=["<all_urls>"]),
        lambda m: m["web_accessible_resources"][0].update(resources=["config.js"]),
    ):
        with pytest.raises(ValueError):
            validate_neutral_template(template(change), "0.3.24")
    for archive in (b"broken", template()[:-22], template(config_origin=ALIAS), template(compact=True),
                    template(extra="../x.js"), template(extra="MANIFEST.JSON"), template(extra="x/con.js")):
        with pytest.raises(ValueError):
            validate_neutral_template(archive, "0.3.24")


def test_authenticated_download_binds_verified_origin_and_version_not_headers_or_user_urls(auth_client, monkeypatch):
    archive = template()
    checksum = hashlib.sha256(archive).hexdigest()
    release = SimpleNamespace(archive=archive, sha256=checksum, stale=False, version="0.3.24")
    reads = []
    async def download():
        reads.append("download")
        return release

    monkeypatch.setattr(feed, "get_extension_release", lambda: reads.append(True) or release)
    monkeypatch.setattr(feed, "download_extension_release", download)
    monkeypatch.setenv("PUBLIC_WEB_ORIGIN_ALIASES", ALIAS)
    monkeypatch.setenv("READER_EXTENSION_IDS", EXTENSION_ID)
    get_settings.cache_clear()
    alias = {"Origin": ALIAS, "X-Forwarded-Host": "not-the-reader.example.test"}
    assert auth_client.post(WEB + "status", headers=alias).status_code == 401
    assert owner_login(auth_client).status_code == 200
    assert auth_client.get("/api/extension-devices").json()["distribution_enabled"] is True
    assert auth_client.post(WEB + "status", headers={**alias, "Origin": "https://another.example.test",
                                                     "X-Forwarded-Host": ALIAS.split("//")[1]}).status_code == 403
    assert not reads
    # These aliases can be explicitly configured, but must never be an install
    # destination. A DNS trailing dot must not bypass the source-host exclusion.
    for host in ("chatgpt.com", "chat.openai.com", "images.openai.com", "reader.example.test"):
        for suffix in ("", "."):
            blocked = "https://" + host + suffix
            monkeypatch.setenv("PUBLIC_WEB_ORIGIN_ALIASES", blocked)
            get_settings.cache_clear()
            assert auth_client.post(WEB + "status", headers={"Origin": blocked}).status_code == 403
            assert not reads
    monkeypatch.setenv("PUBLIC_WEB_ORIGIN_ALIASES", ALIAS)
    get_settings.cache_clear()
    data = auth_client.post(WEB + "status", headers=alias).json()
    assert data == {"origin": ALIAS, "version": "0.3.24", "stale": False, "sha256": checksum}
    pin = {"version": data["version"], "sha256": checksum}
    assert auth_client.post(WEB + "template", headers=alias, json={**pin, "url": ALIAS}).status_code == 422
    assert auth_client.post(WEB + "template", headers=alias, json={**pin, "sha256": "0"*64}).status_code == 409
    result = auth_client.post(WEB + "template", headers=alias, json=pin)
    assert result.status_code == 200 and result.content == archive
    assert reads.count("download") == 2  # legacy pins still trigger a live check, including a conflict
    assert result.headers["X-Reader-Install-Origin"] == ALIAS and "no-store" in result.headers["cache-control"]
    # Web cookies cannot call the device-only hint even if a browser origin is supplied.
    assert auth_client.get("/api/extension/v1/distribution",
                           headers={"Origin": "chrome-extension://" + EXTENSION_ID}).status_code == 401
    release.stale = True
    assert auth_client.post(WEB + "status", headers=alias).json()["stale"] is True
    def down():
        raise feed.ReleaseFeedError("feed_unavailable")
    monkeypatch.setattr(feed, "get_extension_release", down)
    assert auth_client.post(WEB + "status", headers=alias).status_code == 503
    assert auth_client.get("/api/extension-devices").status_code == 200
    monkeypatch.setenv("READER_EXTENSION_RELEASE_ENABLED", "false")
    get_settings.cache_clear()
    inventory = auth_client.get("/api/extension-devices").json()
    assert inventory["enabled"] is True and not inventory["distribution_enabled"]
    assert auth_client.post(WEB + "template", headers=alias, json=pin).status_code == 404
