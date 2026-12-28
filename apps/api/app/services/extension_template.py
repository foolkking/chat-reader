"""Validate the neutral installer's format and privilege envelope before feed promotion.

A match here is not proof of authorship: the feed independently establishes the
repository, release, CI run and digest. Never extract or execute package members.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import re
import stat
import zipfile
import zlib

EXTENSION_ID = "gihbiofiiflkckcmomddkkjkoifkddfi"
NEUTRAL_ORIGIN = "https://reader.example.test"
SOURCE = "https://chatgpt.com/*"
IMAGES = "https://images.openai.com"
MAX_ZIP = 4 * 1024**2
_MAX_EXPANDED = 16 * 1024**2
_CSP = "script-src 'self'; object-src 'none'; base-uri 'none'; connect-src 'self' " + NEUTRAL_ORIGIN + " " + IMAGES
_SANDBOX = ("sandbox allow-scripts; default-src 'none'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
            "style-src 'unsafe-inline'; img-src data: blob:; worker-src blob:; frame-src 'self'; "
            "connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
_MANIFEST_FIELDS = frozenset("""
manifest_version minimum_chrome_version name version key description action icons permissions
host_permissions background sandbox web_accessible_resources content_scripts content_security_policy incognito
""".split())


def _need(condition: object) -> None:
    if not condition:
        raise ValueError("Incompatible browser extension template.")


def _browser_json(value: object) -> object:
    """Match JSON.stringify's key order for the manifest's JSON-only values.

    Fail closed for non-integer/unsafe numbers; the package manifest has none.
    Checking the serialized form also rejects duplicate keys and alternate
    whitespace before an otherwise valid release replaces the working cache.
    """
    if isinstance(value, dict):
        indices = sorted((k for k in value if re.fullmatch(r"0|[1-9][0-9]{0,9}", k)
                          and int(k) < 2**32 - 1), key=int)
        keys = indices + [k for k in value if k not in indices]
        return {k: _browser_json(value[k]) for k in keys}
    if isinstance(value, list):
        return [_browser_json(item) for item in value]
    _need(value is None or type(value) in {str, bool}
          or type(value) is int and abs(value) <= 2**53 - 1)
    return value


def validate_neutral_template(archive: bytes, version: str) -> None:
    _need(0 < len(archive) <= MAX_ZIP)
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            infos = z.infolist()
            _need(0 < len(infos) <= 128 and sum(i.file_size for i in infos) <= _MAX_EXPANDED)
            names = set()
            for info in infos:
                name = info.filename
                _need(info.orig_filename == name and len(name) <= 192 and name.casefold() not in names)
                _need(all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", p) and not p.endswith(".")
                          and not re.fullmatch(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", p, re.I)
                          for p in name.split("/")))
                names.add(name.casefold())
                _need(info.flag_bits & 1 == 0 and info.compress_type in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                      and stat.S_IFMT(info.external_attr >> 16) in {0, stat.S_IFREG})
            _need(z.getinfo("manifest.json").file_size <= 32 * 1024 and z.getinfo("config.js").file_size < 256)
            _need(z.testzip() is None)
            _need(z.read("config.js") == f'globalThis.READER_ORIGIN="{NEUTRAL_ORIGIN}";\n'.encode())
            raw = z.read("manifest.json").decode("utf-8")
            m = json.loads(raw)
            _need(raw == json.dumps(_browser_json(m), ensure_ascii=False, indent=2, allow_nan=False))
            _need(isinstance(m, dict) and set(m) == _MANIFEST_FIELDS)
            fingerprint = hashlib.sha256(base64.b64decode(m["key"], validate=True)).hexdigest()[:32]
            _need("".join(chr(97 + int(c, 16)) for c in fingerprint) == EXTENSION_ID)
            _need(m["name"] == "Chat Reader" and m["manifest_version"] == 3 and m["version"] == version)
            _need(m["permissions"] == ["identity", "storage", "offscreen", "downloads", "alarms"])
            _need(m["host_permissions"] == [NEUTRAL_ORIGIN + "/*", SOURCE, IMAGES + "/*"])
            _need(m["content_security_policy"] == {"extension_pages": _CSP, "sandbox": _SANDBOX})
            # Previously verified packages disabled private windows. A new package
            # may opt into separate extension processes, never a shared worker.
            _need(m["incognito"] in ("not_allowed", "split") and m["background"] == {"service_worker": "background.js"})
            if m["incognito"] == "split":
                _need("private-storage.js" in z.namelist())
            _need(m["sandbox"] == {"pages": ["static-sandbox.html"]})
            _need(m["web_accessible_resources"] == [
                {"resources": ["frame.html"], "matches": [SOURCE], "use_dynamic_url": True}])
            _need({"background.js", "frame.html", "static-sandbox.html"} <= set(z.namelist()))
            scripts = m["content_scripts"]
            _need(isinstance(scripts, list) and len(scripts) == 2)
            isolated, main = scripts
            _need(isinstance(isolated, dict) and set(isolated) == {"matches", "js"} and isolated["matches"] == [SOURCE])
            _need(isinstance(isolated["js"], list) and bool(isolated["js"]) and
                  all(isinstance(s, str) and s.endswith(".js") and s in z.namelist() for s in isolated["js"]))
            _need(main == {"matches": [SOURCE], "world": "MAIN", "js": ["native-scroll-main.js"]}
                  and "native-scroll-main.js" in z.namelist())
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, EOFError, zipfile.BadZipFile,
            binascii.Error, zlib.error) as exc:
        raise ValueError("Incompatible browser extension template.") from exc
