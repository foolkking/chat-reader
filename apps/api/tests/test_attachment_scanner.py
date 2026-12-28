from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, BrokenBarrierError, Lock
from types import SimpleNamespace

import pytest

from app.core.config import get_settings
from app.services.assets import scanner as scanner_module
from app.services.assets.scanner import (
    AssetScanError,
    ClamAVScanner,
    DisabledScanner,
    RemoteScanner,
    configured_scanner_name,
    detect_mime_type,
)


@pytest.fixture(autouse=True)
def _reset_settings_cache() -> None:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_disabled_scanner_reports_policy_status_without_claiming_clean(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()

    result = DisabledScanner().scan(tmp_path / "not-opened.bin")

    assert result.status == "scanner_disabled"
    assert result.provider == "disabled"
    assert result.allowed_by_policy is True
    assert result.detail == "scan_skipped_by_deployment_policy"


class _FakeClamConnection:
    def __init__(self, response: bytes) -> None:
        self.response = response
        self.sent = bytearray()
        self._read = False

    def __enter__(self) -> _FakeClamConnection:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def sendall(self, data: bytes) -> None:
        self.sent.extend(data)

    def recv(self, size: int) -> bytes:
        del size
        if self._read:
            return b""
        self._read = True
        return self.response


@pytest.mark.parametrize(
    ("response", "expected_status", "expected_allowed"),
    [
        (b"stream: OK\0", "clean", True),
        (b"stream: Eicar-Test-Signature FOUND\0", "infected", False),
    ],
)
def test_clamav_scanner_parses_stream_result(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    response: bytes,
    expected_status: str,
    expected_allowed: bool,
) -> None:
    source = tmp_path / "sample.bin"
    source.write_bytes(b"sample-content")
    connection = _FakeClamConnection(response)
    monkeypatch.setattr(scanner_module.socket, "create_connection", lambda *args, **kwargs: connection)

    result = ClamAVScanner().scan(source)

    assert result.status == expected_status
    assert result.allowed_by_policy is expected_allowed
    assert bytes(connection.sent).startswith(b"zINSTREAM\0")
    assert bytes(connection.sent).endswith(b"\0\0\0\0")
    assert b"sample-content" in connection.sent


class _FakeRemoteResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, str]:
        return {"status": "clean", "detail": "remote-node"}


def test_remote_scanner_uses_configured_endpoint_and_token(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import httpx

    source = tmp_path / "sample.bin"
    source.write_bytes(b"remote-content")
    monkeypatch.setenv("REMOTE_SCANNER_URL", "https://scanner.invalid/v1/scan")
    monkeypatch.setenv("REMOTE_SCANNER_TOKEN", "test-token")
    get_settings.cache_clear()
    captured: dict[str, object] = {}

    def fake_post(url: str, **kwargs: object) -> _FakeRemoteResponse:
        captured["url"] = url
        captured.update(kwargs)
        return _FakeRemoteResponse()

    monkeypatch.setattr(httpx, "post", fake_post)

    result = RemoteScanner().scan(source)

    assert result.status == "clean"
    assert result.provider == "remote"
    assert result.allowed_by_policy is True
    assert result.detail == "remote-node"
    assert captured["url"] == "https://scanner.invalid/v1/scan"
    assert captured["headers"] == {"Authorization": "Bearer test-token"}
    assert captured["timeout"] == get_settings().remote_scanner_timeout_seconds


@pytest.mark.parametrize("failure", ["http", "json", "disk", "import_budget"])
def test_remote_scanner_retains_failure_and_import_budget_contract(monkeypatch, tmp_path, failure):
    import httpx
    from app.services.uploads import UploadLimitError

    source = tmp_path / "remote-failure.bin"
    source.write_bytes(b"synthetic retained remote bytes")
    monkeypatch.setenv("REMOTE_SCANNER_URL", "https://scanner.invalid/v1/scan")
    get_settings.cache_clear()
    error = {
        "http": httpx.HTTPError("Synthetic transport failure"),
        "json": ValueError("Synthetic invalid response JSON"),
        "disk": OSError("Synthetic remote IO failure"),
        "import_budget": UploadLimitError("IMPORT_WORKSPACE_EXCEEDED", "Synthetic import budget", status_code=422),
    }[failure]

    class InvalidJSONResponse(_FakeRemoteResponse):
        def json(self):
            raise error

    def failed_post(*args, **kwargs):
        if failure == "json":
            return InvalidJSONResponse()
        raise error

    monkeypatch.setattr(httpx, "post", failed_post)
    expected = UploadLimitError if failure == "import_budget" else AssetScanError
    with pytest.raises(expected) as caught:
        RemoteScanner().scan(source)
    if failure == "import_budget":
        assert caught.value is error
        assert caught.value.code == "IMPORT_WORKSPACE_EXCEEDED" and caught.value.status_code == 422
    else:
        assert str(caught.value) == "Remote attachment scanner is unavailable."
        assert caught.value.__cause__ is error
    assert source.read_bytes() == b"synthetic retained remote bytes"


@pytest.mark.parametrize("status", ["infected", "unknown"])
def test_remote_scanner_does_not_allow_infected_or_unknown_response(monkeypatch, tmp_path, status):
    import httpx

    source = tmp_path / "remote-policy.bin"
    source.write_bytes(b"synthetic remote policy bytes")
    monkeypatch.setenv("REMOTE_SCANNER_URL", "https://scanner.invalid/v1/scan")
    get_settings.cache_clear()

    class PolicyResponse(_FakeRemoteResponse):
        def json(self):
            return {"status": status}

    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: PolicyResponse())
    if status == "infected":
        result = RemoteScanner().scan(source)
        assert result.status == "infected" and result.allowed_by_policy is False
    else:
        with pytest.raises(AssetScanError, match="Remote attachment scanner returned an invalid response."):
            RemoteScanner().scan(source)
    assert source.read_bytes() == b"synthetic remote policy bytes"


def test_invalid_scanner_provider_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATTACHMENT_SCANNER", "unknown-provider")
    get_settings.cache_clear()

    with pytest.raises(AssetScanError, match="Unsupported attachment scanner provider"):
        configured_scanner_name()


def test_detect_mime_type_serializes_python_magic_first_use(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    sources = [tmp_path / "first.txt", tmp_path / "second.txt"]
    for source in sources:
        source.write_text("concurrent upload", encoding="utf-8")

    start = Barrier(3)
    overlap = Barrier(2, timeout=0.1)
    counter_lock = Lock()
    active = 0
    max_active = 0

    def from_file(path: str, *, mime: bool) -> str:
        nonlocal active, max_active
        del path, mime
        with counter_lock:
            active += 1
            max_active = max(max_active, active)
        try:
            try:
                overlap.wait()
            except BrokenBarrierError:
                pass
            if max_active > 1:
                raise NameError("MAGIC_NONE is not defined")
            return "text/plain"
        finally:
            with counter_lock:
                active -= 1

    monkeypatch.setitem(sys.modules, "magic", SimpleNamespace(from_file=from_file))

    def detect(source: Path) -> tuple[str, str | None]:
        start.wait()
        return detect_mime_type(source, source.name)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(detect, source) for source in sources]
        start.wait()
        results = [future.result(timeout=2) for future in futures]

    assert results == [("text/plain", ".txt"), ("text/plain", ".txt")]
    assert max_active == 1


def test_batch_mime_detector_only_caches_failed_library_discovery(tmp_path, monkeypatch):
    import builtins
    original = builtins.__import__
    probes = []

    def unavailable(name, *args, **kwargs):
        if name == "magic":
            probes.append(name)
            raise ImportError("unavailable")
        return original(name, *args, **kwargs)

    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"%PDF-1.7")
    b.write_bytes(b"GIF89a")
    monkeypatch.setattr(builtins, "__import__", unavailable)
    batch = scanner_module.MimeDetector()
    assert batch.detect(a)[0] == "application/pdf"
    assert batch.detect(b)[0] == "image/gif"
    assert len(probes) == 1
    assert detect_mime_type(b)[0] == "image/gif"
    assert len(probes) == 2


def test_staged_mime_probe_releases_native_reads_between_large_assets(tmp_path, monkeypatch):
    import os

    from app.services.adaptive_import import memory_budget
    from app.services.assets.asset_store import StagedAsset

    active = True
    events = []

    def from_file(path, *, mime):
        assert mime
        with Path(path).open("rb") as handle:
            handle.seek(-1, 2)
            assert handle.read() == b"x"
        events.append("inspected")
        if Path(path).name == "fallback":
            raise OSError("probe unavailable")
        return "text/plain"

    def advise(fd, offset, size, mode):
        assert (offset, size, mode) == (0, 0, os.POSIX_FADV_DONTNEED)
        events.append(os.fstat(fd).st_size)
        raise OSError("advice not supported by this volume")

    monkeypatch.setitem(sys.modules, "magic", SimpleNamespace(from_file=from_file))
    monkeypatch.setattr(memory_budget, "streaming_budget", lambda: active)
    monkeypatch.setattr(os, "POSIX_FADV_DONTNEED", 4, raising=False)
    monkeypatch.setattr(os, "posix_fadvise", advise, raising=False)
    detector = scanner_module.MimeDetector()
    for name, size, active in (
        ("first", 2**20, True), ("small", 100, True), ("fallback", 2**21, True), ("ordinary", 2**20, False),
    ):
        path = tmp_path / name
        with path.open("wb") as handle:
            handle.seek(size - 1)
            handle.write(b"x")
        assert detector.detect_staged(StagedAsset(path, "unused", size), "data.txt")[0] == "text/plain"
        assert path.stat().st_size == size
    assert events == ["inspected", 2**20, "inspected", "inspected", 2**21, "inspected"]


def test_csv_text_does_not_depend_on_windows_excel_registration(tmp_path, monkeypatch):
    from app.services.assets.derivatives import AssetDerivativeError, _text_payload

    monkeypatch.setitem(sys.modules, "magic", None)
    excel = "application/vnd.ms-excel"
    monkeypatch.setattr(scanner_module.mimetypes, "guess_type", lambda name: (excel, None))
    source = tmp_path / "object"
    text = ("a" * 4095 + "中,2\n").encode()
    source.write_bytes(text)
    assert detect_mime_type(source, "data.CSV") == ("text/csv", ".csv")
    assert detect_mime_type(source, "data.xls")[0] == excel
    legacy = SimpleNamespace(detected_mime_type=excel, byte_size=len(text))
    assert _text_payload(legacy, source, filename="data.csv")[:2] == (text, "text/plain")
    with pytest.raises(AssetDerivativeError):
        _text_payload(legacy, source, filename="renamed.xls")
    for binary in (b"PK\x03\x04payload", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"col,1\n\x00\x01", b"row,\xff\n"):
        source.write_bytes(binary)
        assert detect_mime_type(source, "data.csv")[0] != "text/csv"
        with pytest.raises(AssetDerivativeError):
            _text_payload(legacy, source, filename="data.csv")
    source.write_bytes(b"%PDF-1.7\n")
    assert detect_mime_type(source, "data.csv")[0] == "application/pdf"
