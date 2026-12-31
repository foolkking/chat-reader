"""Attachment lifetime through the upload, storage and offline package APIs."""
import io
import json
import uuid
from datetime import timedelta
from zipfile import ZipFile

import pytest

from app.core import auth_middleware
from app.core.config import get_settings
from app.models.attachment import AssetObject, AssetObjectLease, Attachment, MessageVersionAttachment
from app.models.import_record import utc_now
from app.services.assets.asset_store import get_asset_store
from app.services.background_jobs import claim_next_job, process_background_job
from test_attachment_upload_api import _create_session, _upload
from test_auth import auth_client as _auth_client, owner_login
from test_selective_append import target
from test_support_requests import sign_in, user

auth_client = _auth_client
BODY = b"a" * 16384


@pytest.fixture
def owner(auth_client, monkeypatch, tmp_path):
    for kind in ("ASSET", "OFFLINE", "EXPORT", "IMPORT"):
        monkeypatch.setenv(f"{kind}_STORAGE_DIR", str(tmp_path / kind))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()
    assert owner_login(auth_client).status_code == 200
    return auth_client


def catalog(client, cid):
    response = client.get("/api/offline/catalog")
    assert response.status_code == 200
    return next(row for row in response.json()["conversations"] if row["id"] == cid)


def run_package_job(client, cid, known=None, mode="all"):
    response = client.post("/api/offline/packages", headers={"Idempotency-Key": str(uuid.uuid4())}, json={
        "scope": "conversation", "conversation_id": cid, "include_assets": mode,
        "known_revisions": {} if known is None else {cid: known},
    })
    assert response.status_code == 202
    job_id = uuid.UUID(response.json()["job_id"])
    factory = auth_middleware.SessionLocal
    with factory() as db:
        assert claim_next_job(db, job_type="offline_package") == job_id
        db.commit()
    process_background_job(job_id, session_factory=factory)
    return client.get(f"/api/tasks/{job_id}").json()


def package(client, cid, known=None, mode="all"):
    task = run_package_job(client, cid, known, mode)
    assert task["status"] == "committed", task.get("error_message")
    download = client.get(task["result"]["download_url"])
    assert download.status_code == 200
    with ZipFile(io.BytesIO(download.content)) as archive:
        rows = json.loads(archive.read("package.json"))["conversations"]
        objects = {name: archive.read(name) for name in archive.namelist() if name.startswith("assets/objects/")}
        return rows, objects


def stage(client, cid):
    item = _upload(client, _create_session(client, cid)["id"], "synthetic.md", BODY)
    return {"upload_item_ids": [item["id"]], "image_lane_width": 720}


def add(client, cid, payload=None):
    result = client.post(f"/api/conversations/{cid}/attachments", json=payload or stage(client, cid))
    assert result.status_code == 201
    return result.json()["items"][0]["id"]


def test_unplaced_upload_and_detach_change_real_delta_exactly_once(owner):
    cid = target(owner)
    path = f"/api/conversations/{cid}/attachments"
    before = catalog(owner, cid)
    payload = stage(owner, cid)
    aid = add(owner, cid, payload)
    added = catalog(owner, cid)
    assert added["revision"] == before["revision"] + 1
    assert added["estimated_bytes"] > before["estimated_bytes"]
    assert add(owner, cid, payload) == aid
    assert catalog(owner, cid) == added
    rows, objects = package(owner, cid, before["revision"])
    row, = rows
    file, = row["attachments"]
    assert row["offline_revision"] == added["revision"]
    assert file["id"] == aid and file["occurrences"] == []
    assert objects == {file["content_path"]: BODY}
    assert package(owner, cid, added["revision"]) == ([], {})

    assert owner.delete(f"{path}/{aid}").status_code == 204
    removed = catalog(owner, cid)
    assert removed["revision"] == added["revision"] + 1
    assert removed["estimated_bytes"] == before["estimated_bytes"]
    assert owner.delete(f"{path}/{aid}").status_code == 204
    assert catalog(owner, cid) == removed
    for known, mode in ((added["revision"], "all"), (None, "small"), (None, "none")):
        rows, objects = package(owner, cid, known, mode)
        row, = rows
        assert row["offline_revision"] == removed["revision"]
        assert row["attachments"] == [] and not objects


def test_detach_at_quota_releases_bytes_and_failed_finalize_is_retryable(owner):
    cid = target(owner)
    path = f"/api/conversations/{cid}/attachments"
    before = catalog(owner, cid)
    used = owner.get("/api/me/storage").json()["used_bytes"]
    payload = stage(owner, cid)

    def set_limit(limit):
        features = {"storage_quota_enabled": True, "maximum_storage_bytes": limit}
        assert owner.put("/api/admin/features", json=features).status_code == 200

    set_limit(used + len(BODY) - 1)
    denied = owner.post(path, json=payload)
    assert denied.status_code == 409 and denied.json()["detail"]["code"] == "ACCOUNT_STORAGE_EXCEEDED"
    assert catalog(owner, cid) == before
    assert owner.get(path).json()["items"] == []
    set_limit(used + len(BODY))
    aid = add(owner, cid, payload)
    full = owner.get("/api/me/storage").json()
    assert full["available_bytes"] == 0 and full["items"][0]["references"] == 1
    assert owner.delete(f"{path}/{aid}").status_code == 204
    released = owner.get("/api/me/storage").json()
    assert released["available_bytes"] == len(BODY)
    assert released["breakdown"]["attachments"] == 0 and released["items"] == []
    assert owner.get(f"/api/attachments/{aid}/content").content == BODY
    assert catalog(owner, cid)["revision"] == before["revision"] + 2
    rows, objects = package(owner, cid)
    assert rows[0]["attachments"] == [] and not objects
    assert owner.post("/api/conversations", json={"title": "Synthetic", "messages": [
        {"role": "user", "content_markdown": "y"}, {"role": "assistant", "content_markdown": "z"},
    ]}).status_code == 201


def test_detach_keeps_historical_versions_and_rejects_current_references(owner):
    cid = target(owner)
    aid = add(owner, cid)
    path = f"/api/conversations/{cid}/attachments/{aid}"
    message = owner.get(f"/api/conversations/{cid}/message-window").json()["items"][0]
    url = f"/api/messages/{message['id']}"
    placed = owner.patch(url, json={"content_markdown": f"[file](cr-asset://{aid})",
                                   "base_version_id": message["current_version"]["id"]})
    assert placed.status_code == 200
    before = catalog(owner, cid)
    blocked = owner.delete(path)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "attachment_in_use"
    assert catalog(owner, cid) == before
    version = placed.json()["current_version_id"]
    changed = owner.patch(url, json={"content_markdown": "New version", "base_version_id": version})
    assert changed.status_code == 200
    assert owner.delete(path).status_code == 204
    assert owner.get(f"/api/conversations/{cid}/attachments").json()["items"] == []
    assert owner.get(f"/api/attachments/{aid}/content").content == BODY
    assert owner.get("/api/me/storage").json()["breakdown"]["attachments"] == len(BODY)
    # Forcing a package ahead of its index must not publish stale references.
    pending = run_package_job(owner, cid)
    assert pending["status"] == "failed" and pending["error_message"] == "OFFLINE_INDEX_PENDING"
    assert not (pending.get("result") or {}).get("download_url")
    # Both edits were queued before the worker could claim the first one.
    rebuild = uuid.UUID(changed.json()["derived_job_id"])
    assert rebuild == uuid.UUID(placed.json()["derived_job_id"])
    factory = auth_middleware.SessionLocal
    with factory() as db:
        assert claim_next_job(db) == rebuild
        db.commit()
    process_background_job(rebuild, session_factory=factory)
    assert owner.get(f"/api/tasks/{rebuild}").json()["status"] == "committed"
    rows, objects = package(owner, cid)
    current = rows[0]["messages"][0]["current_version"]
    assert current["id"] == changed.json()["current_version_id"] and current["display_text"] == "New version"
    document, = [row for row in rows[0]["search_documents"]
                 if row["message_id"] == message["id"] and row["document_type"] == "message"]
    assert document["message_version_id"] == current["id"] and document["plain_text"] == current["display_text"]
    file, = rows[0]["attachments"]
    assert file["id"] == aid and file["status"] == "detached" and file["occurrences"] == []
    assert objects == {file["content_path"]: BODY}
    with auth_middleware.SessionLocal() as db:
        assert db.query(MessageVersionAttachment).filter_by(
            attachment_id=uuid.UUID(aid), message_version_id=uuid.UUID(version)).count() == 1


def test_shared_object_releases_only_last_owner_reference_and_preserves_lease(owner):
    first, second = target(owner), target(owner)
    a, b = add(owner, first), add(owner, second)
    _, token = user(owner)
    other = target(owner)
    foreign = add(owner, other)
    assert owner.delete(f"/api/conversations/{first}/attachments/{a}").status_code == 404
    with auth_middleware.SessionLocal() as db:
        links = [db.get(Attachment, uuid.UUID(key)) for key in (a, b, foreign)]
        assert len({row.asset_object_id for row in links}) == 1
        asset = links[0].asset_object
        stored = get_asset_store().resolve_key(asset.storage_key)
        db.add(AssetObjectLease(asset_object_id=asset.id, holder_type="test", holder_id="fixture",
                                expires_at=utc_now() + timedelta(hours=1)))
        db.commit()
    assert owner_login(owner).status_code == 200
    assert owner.get("/api/me/storage").json()["items"][0]["references"] == 2
    assert owner.delete(f"/api/conversations/{first}/attachments/{a}").status_code == 204
    usage = owner.get("/api/me/storage").json()
    assert usage["breakdown"]["attachments"] == len(BODY)
    item, = usage["items"]
    assert item["references"] == 1 and [row["id"] for row in item["conversations"]] == [second]
    assert owner.delete(f"/api/conversations/{second}/attachments/{b}").status_code == 204
    assert owner.get("/api/me/storage").json()["items"] == []
    sign_in(owner, token)
    assert owner.get(f"/api/attachments/{foreign}/content").content == BODY
    assert owner.get("/api/me/storage").json()["breakdown"]["attachments"] == len(BODY)
    assert owner.delete(f"/api/conversations/{other}/attachments/{foreign}").status_code == 204
    assert stored.read_bytes() == BODY
    with auth_middleware.SessionLocal() as db:
        lease = db.query(AssetObjectLease).filter_by(holder_id="fixture").one()
        assert db.get(AssetObject, lease.asset_object_id).status == "available"
