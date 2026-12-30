"""Faults at the receiving boundary, before an upload becomes a job."""
import errno
import hashlib
import io
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from starlette.requests import ClientDisconnect

from app.core import auth_middleware
from app.core.config import get_settings
from app.models.attachment import AssetObject, AttachmentUploadItem
from app.models.background_job import BackgroundJob
from app.models.import_record import ImportRecord
from app.services import extension_transfer
from app.services.adaptive_import import web_upload
from app.services.assets.asset_store import LocalAssetStore, S3CompatibleAssetStore
from app.services.fixed_append_upload import AppendMultipartParser
from app.services.storage import disk_admission as disk
from app.services.storage import local_storage
from app.services.storage import upload_chunk
from app.services.storage.upload_chunk import write_verified_chunk
from app.services.uploads import UploadLimitError
from test_attachment_upload_api import _conversation_with_message, _create_session, _upload
from test_auth import owner_login
from test_extension_transfer import send_chunk, transfer
from test_fixed_append_and_organize import target
from test_import_analysis_queue import database
from test_import_preview_api import client  # noqa: F401
from test_personal_archive_jobs import archive_client, upload  # noqa: F401
from test_reader_extension import EXT, ROWS, auth_client, package, paired  # noqa: F401
from test_system_archive_configuration import configuration_source
from test_system_archive_integrity import archive_db  # noqa: F401
from test_web_import_chunks import manifest, part, web_client  # noqa: F401


def _free(monkeypatch, amount):
    monkeypatch.setattr(disk, "shutil", SimpleNamespace(disk_usage=lambda _: SimpleNamespace(free=disk.RESERVE_BYTES + amount)))


def test_small_source_uses_exact_remaining_bytes_and_short_writes_never_publish(tmp_path, monkeypatch):
    monkeypatch.setattr(local_storage, "get_settings", lambda: SimpleNamespace(import_storage_dir=tmp_path))
    body = b"exact bytes"
    _free(monkeypatch, len(body))
    def save():
        return local_storage.save_import_file_stream(uuid.uuid4(), "a.md", io.BytesIO(body),
                                                      max_bytes=len(body), check_disk=True)
    saved, digest = save()
    assert saved.byte_size == len(body) and digest == hashlib.sha256(body).hexdigest()
    assert [p.read_bytes() for p in tmp_path.rglob("a.md")] == [body]
    with monkeypatch.context() as patch:
        _fault(patch, "short", lambda p: p.name.endswith(".part"))
        with pytest.raises(UploadLimitError) as failed:
            save()
        assert failed.value.status_code == 503
    assert not list(tmp_path.rglob("*.part"))
    assert [p.read_bytes() for p in tmp_path.rglob("a.md")] == [body]


def _fault(patch, mode, matches):
    original = Path.open
    class Fault:
        def __init__(self, handle):
            self.handle = handle
        def __getattr__(self, name):
            return getattr(self.handle, name)
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.handle.close()
        def write(self, data):
            size = self.handle.write(data[:max(1, len(data) // 2)])
            if mode == "short":
                return size
            raise OSError(mode, "private staging path")
    def open_path(path, *args, **kwargs):
        handle = original(path, *args, **kwargs)
        return Fault(handle) if matches(path) and handle.writable() else handle
    patch.setattr(Path, "open", open_path)


@pytest.mark.parametrize("mode", ["short", "enospc", "edquot", "flush"])
def test_web_failed_tail_rewinds_and_same_request_completes_once(web_client, monkeypatch, mode):
    url = f"/api/adaptive-import/requests/{uuid.uuid4()}/chunks"
    prefix = b"x" * web_upload.CHUNK_BYTES
    tail = b"the final bytes"
    spec = manifest([("input.md", prefix + tail)])
    assert web_client.put(url, json=spec).json() == {"offset": 0}
    assert part(web_client, url, 0, prefix).json() == {"offset": len(prefix)}
    with database() as db:
        path = web_upload._session_root(db.query(ImportRecord).one().id) / "web-00000000.md"
    with monkeypatch.context() as patch:
        if mode == "flush":
            sync = os.fsync
            def fail(fd):
                if os.path.samestat(os.fstat(fd), path.stat()):
                    raise OSError(errno.ENOSPC, "private staging path")
                sync(fd)
            patch.setattr(os, "fsync", fail)
        else:
            if mode == "edquot":
                patch.setattr(errno, "EDQUOT", getattr(errno, "EDQUOT", 122), raising=False)
            fault = errno.EDQUOT if mode == "edquot" else errno.ENOSPC if mode == "enospc" else "short"
            _fault(patch, fault, lambda p: p == path)
        response = part(web_client, url, len(prefix), tail)
        assert response.status_code == (503 if mode == "short" else 507)
        assert "private" not in response.text
    assert path.read_bytes() == prefix
    assert web_client.put(url, json=spec).json() == {"offset": len(prefix)}
    with database() as db:
        assert not db.query(BackgroundJob).count()
    receipt = part(web_client, url, len(prefix), tail)
    assert receipt.status_code == 200
    assert path.read_bytes() == prefix + tail
    assert web_client.put(url, json=spec).json()["session"]["import_id"] == receipt.json()["session"]["import_id"]
    with database() as db:
        assert db.query(BackgroundJob).count() == 1
        assert db.query(ImportRecord).one().artifacts[0].sha256 == hashlib.sha256(prefix + tail).hexdigest()


def test_device_checks_space_before_writing_and_recovers_one_confirmed_prefix(paired, monkeypatch):
    c, headers, grant = paired
    size = extension_transfer.CHUNK_BYTES
    raw = b"x" * size + b"small last chunk"
    key, url, binding, _ = transfer(c, headers, raw)
    identity = extension_transfer._identity(grant["device_id"], key)
    with auth_middleware.SessionLocal() as db:
        path = extension_transfer._part(db.get(ImportRecord, identity))
    assert send_chunk(c, headers, url, raw, 0).json()["offset"] == size
    with monkeypatch.context() as patch:
        _free(patch, len(raw) - size - 1)
        result = send_chunk(c, headers, url, raw, size)
        assert result.status_code == 507 and result.json()["detail"]["code"] == "IMPORT_STORAGE_FULL"
    for fault in ["short", errno.ENOSPC]:
        with monkeypatch.context() as patch:
            _fault(patch, fault, lambda p: p == path)
            result = send_chunk(c, headers, url, raw, size)
            assert result.status_code == (503 if fault == "short" else 507)
            assert "private" not in result.text
        assert path.read_bytes() == raw[:size]
        assert c.post(url, headers=headers, json=binding).json()["offset"] == size
    with path.open("ab") as handle:
        handle.write(b"unconfirmed suffix")
    with monkeypatch.context() as patch:
        _free(patch, len(raw) - size)
        assert send_chunk(c, headers, url, raw, size).json()["offset"] == len(raw)
    assert path.read_bytes() == raw
    assert send_chunk(c, headers, url, raw, size).status_code == 409
    assert c.delete(url, headers=headers).status_code == 204
    assert not path.exists()


def test_same_filesystem_charges_inflight_bytes_then_releases_on_abort(tmp_path, monkeypatch):
    _free(monkeypatch, 10)
    first = tmp_path / "imports"
    second = tmp_path / "assets"
    first.mkdir()
    second.mkdir()
    ready, release = Event(), Event()
    def reserve():
        with disk.reserve_upload_space(first, 8):
            ready.set()
            assert release.wait(10)
            raise ConnectionError("aborted")
    with ThreadPoolExecutor(max_workers=1) as pool:
        work = pool.submit(reserve)
        try:
            if not ready.wait(3):
                work.result()
                pytest.fail("Reservation did not start")
            with disk.reserve_upload_space(second, 2):
                pass
            with pytest.raises(UploadLimitError) as full:
                with disk.reserve_upload_space(second, 3):
                    pytest.fail("Double allocation")
            assert full.value.status_code == 507
            with monkeypatch.context() as patch:
                patch.setattr(disk, "_device", lambda _: "other volume")
                with disk.reserve_upload_space(second, 10):
                    pass
        finally:
            release.set()
        with pytest.raises(ConnectionError):
            work.result()
    with disk.reserve_upload_space(first, 10):
        pass


def test_capacity_classification_does_not_mask_other_errors_when_edquot_is_absent(monkeypatch):
    monkeypatch.delattr(errno, "EDQUOT", raising=False)
    for error in (OSError(), OSError(errno.EIO, "io"), PermissionError(errno.EACCES, "access")):
        assert not disk.is_storage_full(error)
    assert disk.is_storage_full(OSError(errno.ENOSPC, "disk"))
    windows = OSError("disk")
    windows.winerror = 112
    assert disk.is_storage_full(windows)


@pytest.mark.parametrize("mode", ["short", pytest.param(errno.ENOSPC, id="enospc")])
def test_quarantine_does_not_offer_incomplete_assets(tmp_path, monkeypatch, mode):
    store = LocalAssetStore(tmp_path)
    with monkeypatch.context() as patch:
        _fault(patch, mode, lambda p: p.name.endswith(".part"))
        with pytest.raises(UploadLimitError) as failure:
            store.stage(io.BytesIO(b"synthetic attachment"), max_bytes=None)
        assert failure.value.status_code == (503 if mode == "short" else 507)
    assert not list(tmp_path.rglob("*.part"))
    staged = store.stage(io.BytesIO(b"synthetic attachment"), max_bytes=None)
    assert staged.path.read_bytes() == b"synthetic attachment"


def test_disconnect_during_body_releases_only_unconfirmed_suffix(tmp_path):
    path = tmp_path / "partial"
    path.write_bytes(b"kept")

    class BrokenStream(io.BytesIO):
        def read(self, size):
            if self.tell():
                raise ClientDisconnect()
            return super().read(1)

    with pytest.raises(ClientDisconnect):
        write_verified_chunk(path, 4, 4, BrokenStream(b"tail"), hashlib.sha256(b"tail").hexdigest(),
                             invalid=ValueError(), missing=FileNotFoundError())
    assert path.read_bytes() == b"kept"
    assert disk._device(tmp_path) not in disk._inflight


def test_resume_never_truncates_a_second_link_to_a_staged_source(tmp_path):
    other = tmp_path / "original"
    path = tmp_path / "partial"
    other.write_bytes(b"not a partial upload")
    os.link(other, path)
    with pytest.raises(ValueError):
        write_verified_chunk(path, 0, 4, io.BytesIO(b"tail"), hashlib.sha256(b"tail").hexdigest(),
                             invalid=ValueError(), missing=FileNotFoundError())
    assert path.read_bytes() == other.read_bytes() == b"not a partial upload"


def test_web_and_plugin_confirm_the_same_bytes_and_never_rewrite_accepted_data(paired, monkeypatch):
    c, headers, _ = paired
    size = web_upload.CHUNK_BYTES
    assert size == extension_transfer.CHUNK_BYTES
    raw = package(ROWS, file=b"r" * (size * 2))
    expected = hashlib.sha256(raw).hexdigest()
    recorded = []
    original = upload_chunk.write_checked

    def observe(handle, data):
        recorded.append(len(data))
        return original(handle, data)
    monkeypatch.setattr(upload_chunk, "write_checked", observe)
    web_url = f"/api/adaptive-import/requests/{uuid.uuid4()}/chunks"
    spec = manifest([("source.zip", raw)])
    assert c.put(web_url, json=spec).json() == {"offset": 0}
    _, plugin_url, binding, _ = transfer(c, headers, raw)
    results = []
    for plugin in (False, True):
        offsets = []
        for offset in range(0, len(raw), size):
            recorded.clear()
            end = min(offset + size, len(raw))
            accepted = (send_chunk(c, headers, plugin_url, raw, offset) if plugin
                        else part(c, web_url, offset, raw[offset:end]))
            assert accepted.status_code == 200
            assert sum(recorded) == end - offset and max(recorded) <= 65536
            # The client lost the response. Reopening with the same intent
            # must prove the checkpoint without writing any more bytes.
            recorded.clear()
            reopened = (c.post(plugin_url, headers=headers, json=binding) if plugin
                        else c.put(web_url, json=spec))
            if not plugin and end == len(raw):
                assert reopened.json()["session"]["import_id"] == accepted.json()["session"]["import_id"]
            else:
                assert reopened.json()["offset"] == accepted.json()["offset"] == end
            assert recorded == []
            offsets.append(end)
        if plugin:
            result = c.post(plugin_url + "/finish", headers=headers)
            assert result.status_code == 200
            assert c.post(plugin_url + "/finish", headers=headers).json()["id"] == result.json()["id"]
        results.append(offsets)
    assert results == [[size, size * 2, len(raw)]] * 2
    with auth_middleware.SessionLocal() as db:
        assert [r.artifacts[0].sha256 for r in db.query(ImportRecord).all()] == [expected, expected]
        assert db.query(BackgroundJob).count() == 2


@pytest.mark.parametrize("kind", ["web", "plugin", "excerpt", "append"])
def test_http_spill_never_counts_multipart_headers_or_leaves_a_receipt(paired, monkeypatch, kind):
    c, headers, _ = paired
    key = str(uuid.uuid4())
    auth = {"Idempotency-Key": key}
    if kind == "append":
        url = f"/api/conversations/{target(c)}/append-imports"
    elif kind == "web":
        url = "/api/adaptive-import/sessions"
    else:
        url = EXT + ("/imports" if kind == "plugin" else "/append-imports")
        auth.update(headers)
    body = package(ROWS, partial=kind == "excerpt")
    monkeypatch.setattr(AppendMultipartParser, "spool_max_size", 8)

    def send():
        return c.post(url, files={"files": ("source.zip", body)}, headers=auth)

    with monkeypatch.context() as patch:
        _free(patch, len(body) - 1)
        error = send()
        assert error.status_code == 507
        assert error.json()["detail"]["code"] == ("APPEND_STORAGE_FULL" if kind == "append" else "IMPORT_STORAGE_FULL")
        assert not disk._inflight
        with auth_middleware.SessionLocal() as db:
            assert db.query(ImportRecord).count() == db.query(BackgroundJob).count() == 0
    with monkeypatch.context() as patch:
        _free(patch, len(body))
        accepted = send()
        assert accepted.status_code in (200, 201, 202), accepted.text
        assert send().json() == accepted.json()
    with auth_middleware.SessionLocal() as db:
        assert db.query(ImportRecord).one().artifacts[0].sha256 == hashlib.sha256(body).hexdigest()
        assert db.query(BackgroundJob).count() == 1


def test_personal_preflight_short_write_and_spill_failure_allow_same_key(archive_client, monkeypatch):
    c, path, *_ = archive_client
    key = str(uuid.uuid4())
    with monkeypatch.context() as patch:
        patch.setattr(AppendMultipartParser, "spool_max_size", 4)
        _free(patch, 3)
        assert upload(c, path, key).status_code == 507
    with monkeypatch.context() as patch:
        _fault(patch, "short", lambda p: ".cr.tmp." in p.name)
        assert upload(c, path, key).status_code == 503
    root = Path(get_settings().export_storage_dir)
    assert not list(root.rglob("*.cr.tmp.*")) and not list(root.rglob("personal-restore.cr"))
    result = upload(c, path, key)
    assert result.status_code == 202 and upload(c, path, key).json()["job_id"] == result.json()["job_id"]
    assert [p.read_bytes() for p in root.rglob("personal-restore.cr")] == [path.read_bytes()]


def test_system_preflight_late_failure_discards_incomplete_archive(auth_client, archive_db, monkeypatch):
    path, _ = configuration_source(archive_db)
    assert owner_login(auth_client).status_code == 200
    key = str(uuid.uuid4())

    def send():
        return auth_client.post("/api/system/archive/previews", headers={"Idempotency-Key": key},
                                files={"file": ("synthetic.cr", path.read_bytes())})
    with monkeypatch.context() as patch:
        _fault(patch, errno.ENOSPC, lambda p: ".cr.tmp." in p.name)
        result = send()
        assert result.status_code == 507 and "private" not in result.text
    root = Path(get_settings().export_storage_dir)
    assert not list(root.rglob("*.cr.tmp.*")) and not list(root.rglob("system-restore.cr"))
    first = send()
    assert first.status_code == 202 and send().json()["job_id"] == first.json()["job_id"]
    assert [p.read_bytes() for p in root.rglob("system-restore.cr")] == [path.read_bytes()]


def test_attachment_publication_failure_retains_input_for_same_item(client, monkeypatch):
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()
    conversation, _ = _conversation_with_message(client)
    item = _upload(client, _create_session(client, conversation)["id"])
    url = f"/api/conversations/{conversation}/attachments"
    data = {"upload_item_ids": [item["id"]]}
    root = Path(get_settings().asset_storage_dir)

    def full(*args):
        raise OSError(errno.ENOSPC, "private object path")

    with monkeypatch.context() as patch:
        patch.setattr(LocalAssetStore, "promote", full)
        result = client.post(url, json=data)
        assert result.status_code == 507 and "private" not in result.text
    with database() as db:
        row = db.get(AttachmentUploadItem, uuid.UUID(item["id"]))
        assert row.validation_status == "ready"
        assert hashlib.sha256((root / row.temporary_storage_key).read_bytes()).hexdigest() == row.sha256
        assert not db.query(AssetObject).count()
    assert not list((root / "temp").glob("*.part"))
    accepted = client.post(url, json=data)
    assert accepted.status_code == 201
    assert client.post(url, json=data).json()["items"][0]["id"] == accepted.json()["items"][0]["id"]
    with database() as db:
        assert db.query(AssetObject).count() == 1


def test_s3_staging_uses_local_working_volume_and_cache_full_is_not_missing(tmp_path, monkeypatch):
    store = S3CompatibleAssetStore.__new__(S3CompatibleAssetStore)
    store.staging = LocalAssetStore(tmp_path)
    store.bucket = "synthetic"
    store.cache_root = tmp_path / "cache"
    seen = []
    def space(directory):
        seen.append(directory)
        return SimpleNamespace(free=disk.RESERVE_BYTES + 3)
    monkeypatch.setattr(disk, "shutil", SimpleNamespace(disk_usage=space))
    store.require_staging_space(3)
    with pytest.raises(UploadLimitError):
        store.require_staging_space(4)
    assert seen == [tmp_path / "temp"] * 2

    def download(bucket, key, destination):
        Path(destination).write_bytes(b"bad")
        raise OSError(errno.ENOSPC, "private cache")
    store.client = SimpleNamespace(download_file=download)
    with pytest.raises(OSError) as failed:
        store.resolve_key("objects/test")
    assert disk.is_storage_full(failed.value)
    assert not list(store.cache_root.rglob("*.part"))
