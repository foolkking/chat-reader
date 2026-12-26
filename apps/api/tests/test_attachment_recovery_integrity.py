"""FILE-04. Only synthetic inputs and disposable stores."""
import hashlib
import io
import os
import uuid
import zipfile
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core import auth_middleware
from app.core.config import get_settings
from app.models.attachment import AssetObject, Attachment, AttachmentUploadItem, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.export_artifact import ExportArtifact
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.services.assets import scanner, upload_service
from app.services.assets.asset_store import get_asset_store
from app.services.assets.attachment_service import AttachmentAccessError, attachment_content, get_owner_attachment
from app.services.canonical import persistence
from app.services.ownership import OwnershipScope
from test_adaptive_import_api import _complete_analysis
from test_attachment_upload_api import _create_session, _upload
from test_bounded_zip_streaming import _attachment_zip, bounded_client as _bounded_client, queued
from test_conversation_batch_export import run, seed, state  # noqa: F401
from test_import_analysis_queue import database
from test_import_preview_api import client  # noqa: F401
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_reader_extension import ROWS, auth_client, commit, paired as _paired, submit  # noqa: F401
from test_selective_append import target


paired = _paired
bounded_client = _bounded_client
GOOD = b"good,2048\n"
BAD = b"xxxx,9999\n"


@pytest.fixture(autouse=True)
def local_store(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _stage(c, cid, data=GOOD):
    return _upload(c, _create_session(c, cid)["id"], "sample.csv", data)["id"]


def _finalize(c, cid, *items):
    return c.post(f"/api/conversations/{cid}/attachments", json={"upload_item_ids": items})


def _seed(c, cid, data=GOOD):
    result = _finalize(c, cid, _stage(c, cid, data))
    assert result.status_code == 201, result.text
    attachment = result.json()["items"][0]
    oid = uuid.UUID(attachment["asset_object"]["id"])
    with auth_middleware.SessionLocal() as db:
        path = get_asset_store().resolve_key(db.get(AssetObject, oid).storage_key)
    assert path.read_bytes() == data
    return attachment["id"], oid, path


@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("via", ["manual", "extension"])
def test_repair_preserves_existing_and_new_reads(paired, monkeypatch, missing, via):
    c, headers, _ = paired
    cid = target(c)
    original, oid, path = _seed(c, cid)
    if missing:
        path.unlink()
    else:
        path.write_bytes(BAD)
    scans = []

    def inspect(self, source):
        scans.append(source.read_bytes())
        return scanner.ScanResult("clean", "synthetic", True)

    monkeypatch.setattr(scanner.DisabledScanner, "scan", inspect)
    if via == "extension":
        iid, review = submit(c, headers, ROWS, file=GOOD)
        other = commit(c, headers, iid, review)
        with auth_middleware.SessionLocal() as db:
            fresh = db.query(Attachment).filter_by(conversation_id=uuid.UUID(other)).one()
            assert db.query(MessageVersionAttachment).filter_by(attachment_id=fresh.id).count() == 1
            new_id = str(fresh.id)
    else:
        item = _stage(c, cid)
        response = _finalize(c, cid, item)
        assert response.status_code == 201, response.text
        new_id = response.json()["items"][0]["id"]
        assert _finalize(c, cid, item).json()["items"][0]["id"] == new_id
    assert scans == [GOOD]
    assert original != new_id
    with auth_middleware.SessionLocal() as db:
        assert db.query(AssetObject).one().id == oid
        assert db.query(Attachment).filter_by(asset_object_id=oid).count() == 2
    for aid in (original, new_id):
        response = c.get(f"/api/attachments/{aid}/content")
        assert (response.status_code, response.content) == (200, GOOD)
    assert not path.exists()


def _batch(c, cid, ids):
    result = c.post(f"/api/conversations/{cid}/attachment-downloads", json={"attachment_ids": ids})
    assert result.status_code == 202, result.text
    return uuid.UUID(result.json()["job_id"])


@pytest.mark.parametrize("broken", [BAD, GOOD[:-1], GOOD + b"!"])
def test_batch_rejects_changed_bytes_after_queue(paired, broken):
    c, _, _ = paired
    cid = target(c)
    aid, _, path = _seed(c, cid)
    job_id = _batch(c, cid, [aid])
    path.write_bytes(broken)
    run(auth_middleware.SessionLocal, job_id)
    with auth_middleware.SessionLocal() as db:
        job = db.get(BackgroundJob, job_id)
        assert job.status == "failed" and "integrity" in job.error_message.lower()
        assert "download_url" not in (job.result or {})
        assert not db.query(ExportArtifact).count()
    assert not any(p.is_file() for p in (Path(get_settings().export_storage_dir) / str(job_id)).rglob("*"))


def test_blocked_or_rejected_repair_never_borrows_quota_exemption(paired, monkeypatch):
    c, _, _ = paired
    cid = target(c)
    _, oid, path = _seed(c, cid)
    used = c.get("/api/me/storage").json()["used_bytes"]
    assert c.put("/api/admin/features", json={
        "storage_quota_enabled": True, "maximum_storage_bytes": used,
    }).status_code == 200
    path.write_bytes(BAD)
    with monkeypatch.context() as patch:
        patch.setattr(upload_service, "scan_attachment", lambda _: scanner.ScanResult("infected", "test", False))
        assert _finalize(c, cid, _stage(c, cid)).status_code == 422
    item = _stage(c, cid)
    with auth_middleware.SessionLocal() as db:
        obj = db.get(AssetObject, oid)
        obj.scan_status = "infected"
        db.commit()
        assert _finalize(c, cid, item).status_code == 423
        obj.scan_status = "clean"
        db.commit()
        receipt = db.get(AttachmentUploadItem, uuid.UUID(item))
        source = get_asset_store().resolve_temporary_key(receipt.temporary_storage_key)
        source.write_bytes(BAD)
        assert _finalize(c, cid, item).status_code == 409
        assert path.read_bytes() == BAD and db.query(Attachment).count() == 1
        source.write_bytes(GOOD)
    assert _finalize(c, cid, item).status_code == 201
    assert c.get("/api/me/storage").json()["used_bytes"] == used


def test_repeated_zip_members_scan_each_source_and_verify_existing_object_once(bounded_client, monkeypatch):
    data, contents = _attachment_zip(2)
    assert contents[0] == contents[1]
    c = bounded_client
    cid = target(c)
    assert _finalize(c, cid, _stage(c, cid, contents[0])).status_code == 201
    with database() as db:
        oid = db.query(AssetObject).one().id
    ready = _complete_analysis(c, queued(c, data))
    scans, verified = [], []
    from app.services.assets import object_integrity
    real_verify = object_integrity.stored_bytes_match
    real_scan = persistence.scan_attachment

    def inspect(file):
        scans.append(file)
        return real_scan(file)

    def verify(store, asset):
        if asset.id == oid:
            verified.append(asset.id)
        return real_verify(store, asset)

    monkeypatch.setattr(object_integrity, "stored_bytes_match", verify)
    monkeypatch.setattr(persistence, "scan_attachment", inspect)
    monkeypatch.setattr(persistence, "_ATTACHMENT_BATCH_ROWS", 1)
    with database() as db:
        persistence.commit_import_preview(uuid.UUID(ready["import_id"]), db)
        assert db.query(Attachment).filter_by(asset_object_id=oid).count() == 3
    assert len(scans) == 2 and verified == [oid]


def test_duplicate_batch_reads_one_bounded_verified_source(paired, monkeypatch):
    c, _, _ = paired
    cid = target(c)
    data = GOOD * 110_000
    aid, _, path = _seed(c, cid, data)
    opens = []
    original_open = Path.open

    def observe(file, *args, **kwargs):
        if file == path:
            opens.append(file)
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(Path, "open", observe)
    duplicate = _finalize(c, cid, _stage(c, cid, data), _stage(c, cid, data))
    assert duplicate.status_code == 201
    assert len(opens) == 1
    opens.clear()
    ids = [aid, *(row["id"] for row in duplicate.json()["items"])]
    job_id = _batch(c, cid, ids)
    run(auth_middleware.SessionLocal, job_id)
    with auth_middleware.SessionLocal() as db:
        assert db.get(BackgroundJob, job_id).status == "committed"
        with zipfile.ZipFile(db.query(ExportArtifact).one().storage_uri) as archive:
            assert len(set(archive.namelist())) == 3
            assert all(archive.read(name) == data for name in archive.namelist())
    assert len(opens) == 1


def test_shared_repair_is_locked_and_rollback_keeps_history_and_retry_input(request):
    if os.environ.get("SETTINGS_POSTGRES_INTEGRATION") == "1":
        engine, migrate = request.getfixturevalue("isolated_schema")
        migrate("head")
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        owners, conversations = seed(factory)
    else:
        factory, _, owners, conversations = request.getfixturevalue("state")
    store = get_asset_store()
    with factory() as db:
        staged = store.stage(io.BytesIO(GOOD), max_bytes=len(GOOD))
        key = store.object_key()
        path = store.promote(staged.path, key)
        path.write_bytes(BAD)
        asset = AssetObject(sha256=hashlib.sha256(GOOD).hexdigest(), byte_size=len(GOOD),
                            detected_mime_type="text/plain", storage_backend=store.backend,
                            storage_key=key, scan_status="clean", status="available")
        db.add(asset)
        db.flush()
        historical = Attachment(conversation_id=conversations[0], asset_object_id=asset.id,
                                original_filename="old.txt", display_name="old.txt", status="detached")
        db.add(historical)
        db.flush()
        msg = db.query(Message).filter_by(conversation_id=conversations[0]).first()
        link = MessageVersionAttachment(message_version_id=msg.current_version_id, attachment_id=historical.id)
        db.add(link)
        current = MessageVersion(message_id=msg.id, version_number=2, plain_text="new", display_text="new",
                                 edit_type="manual", content_hash=hashlib.sha256(b"new").hexdigest())
        db.add(current)
        db.flush()
        msg.current_version_id = current.id
        cid = conversations[2]
        session = upload_service.create_upload_session(db, conversation_id=cid, target_message_id=None,
                                                       base_message_version_id=None)
        item = upload_service.add_upload_item(db, session_id=session.id, filename="new.csv",
                                              declared_mime_type=None, source=io.BytesIO(GOOD))
        source = store.resolve_temporary_key(item.temporary_storage_key)
        db.commit()
        repair = upload_service.finalize_upload_items(db, conversation_id=cid, item_ids=[item.id])
        replacement, = repair.promoted_storage_keys
        assert store.resolve_key(replacement).read_bytes() == GOOD
        if db.get_bind().dialect.name == "postgresql":
            with factory() as second, pytest.raises(OperationalError) as locked:
                second.scalar(select(AssetObject).where(AssetObject.id == asset.id).with_for_update(nowait=True))
            assert locked.value.orig.sqlstate == "55P03"
        db.rollback()
        assert not store.resolve_key(replacement, must_exist=False).exists()
        assert asset.storage_key == key and path.read_bytes() == BAD
        assert source.read_bytes() == GOOD and item.validation_status == "ready"
        final = upload_service.finalize_upload_items(db, conversation_id=cid, item_ids=[item.id])
        db.commit()
        assert not source.exists() and not path.exists()
        assert final.attachments[0].asset_object_id == historical.asset_object_id == asset.id
        assert link.attachment_id == historical.id and link.message_version_id != msg.current_version_id
        old = get_owner_attachment(db, historical.id, OwnershipScope(owners[0]))
        assert old.status == "detached" and attachment_content(old).path.read_bytes() == GOOD
        assert old.asset_object.detected_mime_type == "text/plain"
        with pytest.raises(AttachmentAccessError):
            get_owner_attachment(db, historical.id, OwnershipScope(owners[1]))
