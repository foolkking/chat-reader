"""Account capacity is a net, owner-local byte limit, not an archive limit."""
import hashlib
import io
import struct
import uuid
import zipfile

import pytest

from app.core import auth_middleware
from app.models.attachment import AssetObject, Attachment
from app.models.conversation import Conversation
from app.services.account_storage import summary
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.adaptive_import.memory_budget import preflight_directory
from app.services.admin_users import user_rows
from app.services.feature_policies import scoped_policy
from app.services.processing_quotas import processing_policy, get_settings
from test_auth import auth_client, owner_login  # noqa: F401
from test_support_requests import user


def test_exact_bytes_reject_overage_without_publishing_and_allow_lowering(auth_client):
    c = auth_client
    assert owner_login(c).status_code == 200
    def save(limit):
        r = c.put("/api/admin/features", json={"storage_quota_enabled": True, "maximum_storage_bytes": limit})
        assert r.status_code == 200 and r.json()["maximum_storage_bytes"] == limit
    body = {"title": "Synthetic", "messages": [
        {"role": "user", "content_markdown": "文"}, {"role": "assistant", "content_markdown": "a"}]}
    save(3)
    denied = c.post("/api/conversations", json=body)
    assert denied.status_code == 409, denied.text
    assert denied.json()["detail"] == {"code": "ACCOUNT_STORAGE_EXCEEDED", "used_bytes": 0,
                                      "added_bytes": 4, "limit_bytes": 3, "shortage_bytes": 1}
    assert c.get("/api/me/storage").json()["used_bytes"] == 0
    save(4)
    assert c.post("/api/conversations", json=body).status_code == 201
    assert c.get("/api/me/storage").json()["available_bytes"] == 0
    save(1)
    assert c.get("/api/me/storage").json()["used_bytes"] == 4
    assert c.post("/api/conversations", json=body).status_code == 409
    assert len(c.get("/api/conversations").json()) == 1
    save(0)
    assert c.post("/api/conversations", json=body).status_code == 201
    assert c.get("/api/me/storage").json()["used_bytes"] == 8


def test_legacy_switch_and_account_inheritance_preserve_old_overrides(auth_client):
    c = auth_client
    assert owner_login(c).status_code == 200
    uid, _ = user(c)
    assert owner_login(c).status_code == 200
    url = f"/api/admin/users/{uid}/limit-overrides"
    def override(revision, **limits):
        r = c.put(url, json={"base_revision": revision, "limits": limits, "reason": "Synthetic change"},
                  headers={"Idempotency-Key": str(uuid.uuid4())})
        assert r.status_code == 200, r.text
        return r.json()
    assert override(0, import_size_mb=2, bundle_objects=7)["effective"]["import_size_mb"] == 2
    big = 2**32 + 17
    assert c.put("/api/admin/features", json={"storage_quota_enabled": True, "maximum_storage_bytes": big}).status_code == 200
    assert override(1, storage_bytes=0)["storage"]["limit_bytes"] == 0
    assert override(2, storage_bytes=1)["storage"]["limit_bytes"] == 1
    assert override(3, storage_bytes=None)["storage"]["limit_bytes"] == big
    with auth_middleware.SessionLocal() as db:
        owner = uuid.UUID(str(uid))
        values = scoped_policy(db, owner)
        assert all(values[name] == 0 for name in ("import_size_mb", "plugin_size_mb", "append_size_mb",
                   "import_files", "attachment_size_mb", "bundle_entries", "bundle_objects", "canonical_messages"))
        with processing_policy(db, owner):
            assert get_settings().bundle_max_object_bytes > big
            assert get_settings().bundle_max_entries > 65535
    assert c.put("/api/admin/features", json={"storage_quota_enabled": False}).status_code == 200
    result = c.get(url).json()
    assert result["effective"]["import_size_mb"] == 2 and result["extra_effective"]["bundle_objects"] == 7


def test_distinct_reference_lifetime_and_cross_owner_isolation(auth_client):
    from app.models.user import User
    c = auth_client
    assert owner_login(c).status_code == 200
    users = [uuid.UUID(str(user(c)[0])) for _ in range(2)]
    with auth_middleware.SessionLocal() as db:
        n = 2**32 + 17
        asset = AssetObject(sha256=hashlib.sha256(b"synthetic").hexdigest(), byte_size=n,
            detected_mime_type="application/octet-stream", storage_key="synthetic-key", scan_status="clean", status="available")
        db.add(asset)
        db.flush()
        links = []
        for owner in (users[0], users[0], users[1]):
            conv = Conversation(owner_user_id=owner, title="sample", display_title="sample", source_type="synthetic",
                                source_profile="synthetic", parser_version="1", content_hash="test")
            db.add(conv)
            db.flush()
            links.append(Attachment(conversation_id=conv.id, asset_object_id=asset.id, original_filename="a", display_name="a"))
            db.add(links[-1])
        db.flush()
        assert [r["stats"]["attachment_bytes"] for r in user_rows(db, [db.get(User, key) for key in users])] == [n, n]
        for link, expected in zip(links[:2], (n, 0)):
            db.delete(link)
            db.flush()
            assert summary(db, users[0])["used_bytes"] == expected
            assert summary(db, users[1])["used_bytes"] == n


def test_single_volume_zip64_checks_real_end_and_directory(monkeypatch):
    # Use a real small ZIP64 with both saturated and unsaturated legacy fields.
    stream = io.BytesIO()
    with monkeypatch.context() as patch:
        patch.setattr(zipfile, "ZIP64_LIMIT", 10)
        with zipfile.ZipFile(stream, "w") as writer:
            writer.writestr("conversation.md", b"x" * 24)
    stream.seek(5)
    preflight_directory(stream)
    assert stream.tell() == 5
    raw = bytearray(stream.getvalue())
    struct.pack_into("<LL", raw, len(raw) - 10, 0xffffffff, 0xffffffff)
    preflight_directory(io.BytesIO(raw))
    for index in (-26, -34, -42, -50, -66, -98):
        corrupt = raw.copy()
        corrupt[index] ^= 2
        with pytest.raises(AdaptiveImportError):
            preflight_directory(io.BytesIO(corrupt))


def test_checkpoint_is_bound_to_source_and_verified_prefix(tmp_path):
    from app.services.adaptive_import.reader_package import verify_assets

    path = tmp_path / "test.zip"
    source = "a" * 64
    proof = tmp_path / "receipt"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("assets/file", b"test")
    root = hashlib.sha256(bytes(32) + b"test").hexdigest()
    manifest = {"assets": [{"path": "assets/file", "root": root}]}
    with zipfile.ZipFile(path) as z:
        verify_assets(z, manifest, receipt=proof, source_digest=source)
        saved = proof.read_text()
        assert saved.startswith("1:")
        # A valid checkpoint completes without opening any member a second time.
        class NoReads:
            def open(self, name):
                raise AssertionError(name)
        verify_assets(NoReads(), manifest, receipt=proof, source_digest=source)
        for corrupt in ["1", "1:invalid", "2:" + saved[2:], saved]:
            proof.write_text(corrupt)
            with pytest.raises(AssertionError, match="assets/file"):
                verify_assets(NoReads(), manifest, receipt=proof, source_digest="b" * 64 if corrupt == saved else source)
        manifest["assets"][0]["root"] = "0" * 64
        with pytest.raises(AdaptiveImportError):
            verify_assets(z, manifest, receipt=proof, source_digest=source)


def test_catalog_page_uses_only_requested_rows(tmp_path, monkeypatch):
    from app.services.adaptive_import import catalog_index

    path = tmp_path / "catalog.json"
    artifact = uuid.uuid4()
    rows = ({"member_id": str(i), "path": f"assets/{i}"} for i in range(15000))
    catalog_index.write_index(path, {"artifact_id": str(artifact), "members": rows})
    members = catalog_index.read_index(path, artifact)["members"]
    assert len(members) == 15000
    calls = []
    decode = catalog_index.json.loads
    def counted(data):
        calls.append(1)
        return decode(data)
    monkeypatch.setattr(catalog_index.json, "loads", counted)
    assert [m["member_id"] for m in members[14998:15002]] == ["14998", "14999"]
    assert len(calls) == 2
    with pytest.raises(ValueError, match="Mismatched"):
        catalog_index.read_index(path, uuid.uuid4())


def test_analysis_failure_removes_only_current_attempt(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy.orm import Session
    from app.services.adaptive_import import analysis_output

    monkeypatch.setattr(analysis_output, "get_settings", lambda: SimpleNamespace(import_storage_dir=tmp_path))
    record = SimpleNamespace(id=uuid.uuid4())
    folder = tmp_path / str(record.id)
    folder.mkdir()
    old, fresh, unrelated = folder / "old", folder / "fresh", tmp_path / "unrelated"
    for p in (old, fresh, unrelated):
        p.write_bytes(b"data")
    with Session() as db:
        with pytest.raises(RuntimeError, match="synthetic"):
            with analysis_output.analysis_output(db, record):
                analysis_output.created(fresh, unrelated)
                raise RuntimeError("synthetic")
        assert not fresh.exists() and old.exists() and unrelated.exists()
        db.begin()
        with analysis_output.analysis_output(db, record):
            fresh.write_bytes(b"new generation")
            analysis_output.created(fresh)
        db.rollback()
        assert not fresh.exists() and old.exists() and unrelated.exists()
