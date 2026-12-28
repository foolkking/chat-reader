"""Reimport must respect both object deletion receipts and storage ownership."""
import hashlib
import io
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.core.database import get_db
from app.main import app
from app.models.attachment import AssetObject, AssetObjectLease, Attachment
from app.services.assets.asset_store import get_asset_store
from app.services.assets.lifecycle import CleanupCursor, cleanup_deleted_assets
from app.services.assets.scanner import ScanResult
from app.services.exporting import personal_restore
from app.services.exporting.system_archive import SystemArchiveError
from test_adaptive_import_api import _create, _dedicated_zip
from test_import_preview_api import client  # noqa: F401
from test_system_archive_integrity import archive_db  # noqa: F401


DATA = b"Synthetic note"
DIGEST = hashlib.sha256(DATA).hexdigest()


def test_cleanup_pass_advances_past_busy_files_and_rechecks_leases(client, monkeypatch):
    store = get_asset_store()
    dependency = app.dependency_overrides[get_db]()
    db = next(dependency)
    paths = []
    try:
        now = datetime.now(timezone.utc)
        for index in range(1, 6):
            key = store.object_key()
            path = store.resolve_key(key, must_exist=False)
            path.parent.mkdir(parents=True, exist_ok=True)
            body = bytes([index])
            path.write_bytes(body)
            paths.append(path)
            db.add(AssetObject(id=uuid.UUID(int=index), sha256=hashlib.sha256(body).hexdigest(), byte_size=1,
                               detected_mime_type="text/plain", storage_backend="local", storage_key=key,
                               status="deleted", scan_status="clean", deleted_at=now))
        db.commit()
        original = type(store).delete_key

        def busy(self, key):
            if self.resolve_key(key, must_exist=False) in paths[:2]:
                raise PermissionError("temporary lock")
            original(self, key)

        cursor = CleanupCursor()
        with monkeypatch.context() as patch:
            patch.setattr(type(store), "delete_key", busy)
            assert cleanup_deleted_assets(db, limit=2, cursor=cursor) == 0 and cursor.more
            db.add(AssetObjectLease(asset_object_id=uuid.UUID(int=3), holder_type="import", holder_id="active",
                                    expires_at=now + timedelta(hours=1)))
            db.commit()
            assert cleanup_deleted_assets(db, limit=2, cursor=cursor) == 2
            assert cleanup_deleted_assets(db, limit=2, cursor=cursor) == 0 and not cursor.more
            assert [path.exists() for path in paths] == [True, True, True, False, False]
        assert cleanup_deleted_assets(db, limit=20, cursor=CleanupCursor()) == 2
        assert [path.exists() for path in paths] == [False, False, True, False, False]
    finally:
        dependency.close()


def _tombstone(db):
    now = datetime.now(timezone.utc)
    obj = AssetObject(
        sha256=DIGEST, byte_size=len(DATA), detected_mime_type="text/plain",
        storage_backend="local", storage_key=get_asset_store().object_key(),
        status="deleted", scan_status="clean", deleted_at=now, storage_deleted_at=now,
    )
    db.add(obj)
    db.flush()
    return obj


def _archive(data=DATA):
    row = {"id": "source-id", "archive_path": "assets/note.txt",
           "sha256": DIGEST, "byte_size": len(DATA)}
    return SimpleNamespace(
        rows=lambda name: [row] if name == "asset_objects" else [],
        counts={"asset_objects": 1},
        archive=SimpleNamespace(open=lambda _: io.BytesIO(data)),
    )


def _protect(db, obj, reason):
    if reason == "lease":
        db.add(AssetObjectLease(asset_object_id=obj.id, holder_type="import", holder_id="active",
                                expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
    elif reason == "pending":
        obj.storage_deleted_at = None
    elif reason == "quarantine":
        obj.status = "quarantined"
    elif reason == "infected":
        obj.scan_status = "infected"
    db.commit()


@pytest.mark.parametrize("reason", ["reclaimed", "lease", "pending", "quarantine", "infected"])
def test_zip_reimport_recovers_only_a_reclaimed_object(client, reason):
    session = _create(client, [("reimport.zip", _dedicated_zip(), "application/zip")])
    dependency = app.dependency_overrides[get_db]()
    db = next(dependency)
    try:
        obj = _tombstone(db)
        oid, key = obj.id, obj.storage_key
        _protect(db, obj, reason)
        response = client.post(f"/api/imports/{session['import_id']}/commit")
        db.expire_all()
        restored = db.query(AssetObject).one()
        assert restored.id == oid
        if reason != "reclaimed":
            assert 400 <= response.status_code < 500
            assert db.query(Attachment).count() == 0
            assert restored.storage_key == key and restored.status != "available"
            return
        assert response.status_code == 200, response.text
        assert restored.status == "available" and restored.storage_key != key
        assert restored.deleted_at is restored.storage_deleted_at is None
        assert get_asset_store().resolve_key(restored.storage_key).read_bytes() == DATA
        attachment = db.query(Attachment).one()
        assert attachment.asset_object_id == oid
        assert client.get(f"/api/attachments/{attachment.id}/content").content == DATA
    finally:
        dependency.close()


@pytest.mark.parametrize("reason", ["lease", "pending", "quarantine", "infected", "bad_hash", "scanner"])
def test_cr_restore_does_not_reactivate_protected_or_unverified_objects(archive_db, monkeypatch, reason):
    obj = _tombstone(archive_db)
    key = obj.storage_key
    _protect(archive_db, obj, reason)
    if reason == "scanner":
        monkeypatch.setattr(personal_restore, "scan_attachment", lambda _: ScanResult("infected", "test", False))
    with pytest.raises(SystemArchiveError):
        personal_restore._restore_assets(archive_db, _archive(b"wrong" if reason == "bad_hash" else DATA), None)
    assert obj.storage_key == key and obj.status != "available"
    assert not list((get_asset_store().root / "quarantine").iterdir())


def test_cr_restore_rehydrates_rolls_back_and_reuses_verified_local_bytes(archive_db):
    obj = _tombstone(archive_db)
    original = obj.storage_key
    archive_db.commit()
    mapped, missing = personal_restore._restore_assets(archive_db, _archive(), None)
    assert not missing and mapped == {"source-id": obj.id}
    assert obj.deleted_at is obj.storage_deleted_at is None
    path = get_asset_store().resolve_key(obj.storage_key)
    assert path.read_bytes() == DATA
    archive_db.rollback()
    assert not path.exists()
    assert obj.status == "deleted" and obj.storage_key == original and obj.storage_deleted_at is not None
    personal_restore._restore_assets(archive_db, _archive(), None)
    key = obj.storage_key
    obj.storage_deleted_at = datetime.now(timezone.utc)
    archive_db.commit()
    personal_restore._restore_assets(archive_db, _archive(), None)
    archive_db.commit()
    assert obj.status == "available" and obj.storage_key == key
    assert obj.deleted_at is obj.storage_deleted_at is None
    assert get_asset_store().resolve_key(key).read_bytes() == DATA
