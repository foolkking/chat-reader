"""Exercise the same resources as the owner, another account, a guest and root."""
import hashlib
import uuid

from sqlalchemy import text

from app.api.routes import admin_updates
from app.core import auth_middleware
from app.core.config import get_settings
from app.models.administration import AdminAuditLog
from app.models.attachment import Attachment
from test_admin_pagination_materialization_postgres import client  # noqa: F401
from test_attachment_upload_api import _create_session, _upload
from test_auth import owner_login
from test_import_profile_postgres import isolated_schema, pytestmark  # noqa: F401
from test_support_requests import sign_in, user


def test_host_status_and_one_backup_request_across_accounts(client, monkeypatch):
    calls = []

    def host(operation, body=None):
        calls.append((operation, body))
        return {"state": "idle"}

    monkeypatch.setattr(admin_updates, "_call", host)
    path = "/api/admin/core-backup"
    with auth_middleware.SessionLocal() as db:
        # The host normally installs this mailbox outside the application schema.
        assert db.get_bind().url.database.startswith("settings_formats_")
        db.execute(text("CREATE SCHEMA chat_reader_backup"))
        db.execute(text("""CREATE TABLE chat_reader_backup.control (
            singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
            requested boolean NOT NULL DEFAULT false, heartbeat timestamptz,
            last_day date, status jsonb NOT NULL DEFAULT '{}'::jsonb)"""))
        db.execute(text("""INSERT INTO chat_reader_backup.control (heartbeat, status)
            VALUES (clock_timestamp(), '{"enabled": true, "state": "idle", "schedule": "03:00",
                "lag_bytes": 13, "available_bytes": 321, "target_available": true,
                "destination": "internal-only"}')"""))
        db.commit()
    _, token = user(client)
    assert client.get(path).status_code == client.post(path).status_code == 404
    assert client.get("/api/admin/updates").status_code == 404 and not calls
    assert owner_login(client).status_code == 200
    response = client.get("/api/admin/updates")
    assert response.status_code == 200 and response.json() == {"state": "idle"}
    assert "no-store" in response.headers["cache-control"] and calls == [("state", None)]
    status = {"state": "idle", "schedule": "03:00", "lag_bytes": 13, "available_bytes": 321,
              "target_available": True}
    assert client.get(path).json() == status
    for _ in range(2):
        response = client.post(path)
        assert response.status_code == 202 and "no-store" in response.headers["cache-control"]
        assert response.json() == {**status, "state": "queued"} == client.get(path).json()
    with auth_middleware.SessionLocal() as db:
        assert db.scalar(text("SELECT requested FROM chat_reader_backup.control"))
        assert db.query(AdminAuditLog).filter_by(action="CORE_BACKUP_REQUESTED").count() == 1
        db.execute(text("""UPDATE chat_reader_backup.control SET requested=false,
            heartbeat=clock_timestamp()-interval '100 seconds'"""))
        db.commit()
    assert client.get(path).json() == {**status, "state": "offline"}
    assert client.post(path).status_code == 503
    sign_in(client, token)
    assert client.post(path).status_code == 404
    with auth_middleware.SessionLocal() as db:
        assert not db.scalar(text("SELECT requested FROM chat_reader_backup.control"))
        assert db.query(AdminAuditLog).filter_by(action="CORE_BACKUP_REQUESTED").count() == 1


def test_private_skill_history_and_active_system_distribution(client):
    settings = {"category": "EXPORT_CONTEXT", "locale": "en", "name": "Synthetic"}

    def upload(path, body, **form):
        return client.post(path, data=form, files={"file": ("example.md", body, "text/markdown")})

    assert owner_login(client).status_code == 200
    admin = "/api/admin/system-skills"
    retired = client.post(admin, json={**settings, "content": "# old"})
    assert retired.status_code == 422 and "/system-skills/bundle" in retired.json()["detail"]
    system = upload(admin + "/bundle", b"# First", **settings)
    assert system.status_code == 201
    system_id = system.json()["id"]
    detail = f"{admin}/{system_id}"
    assert client.get(detail).json()["content"] == "# First"
    assert upload(detail + "/revisions", b"# Second", base_revision=1).status_code == 200
    for offset, number in enumerate((2, 1)):
        revisions = client.get(detail + "/revisions", params={"limit": 1, "offset": offset}).json()
        assert len(revisions) == 1 and revisions[0]["revision"] == number
        assert revisions[0]["is_current"] == (number == 2)
    _, token = user(client)
    assert client.get(detail).status_code == client.get(detail + "/revisions").status_code == 404
    public = f"/api/skills/system/{system_id}"
    assert client.get(public + "/content").content == b"# Second"
    assert client.get(public + "/bundle?revision=1").status_code == 404
    personal = upload("/api/skills", b"# Private", **settings)
    assert personal.status_code == 201
    history = f"/api/skills/{personal.json()['id']}/revisions"
    assert upload(history, b"# New", base_revision=1).status_code == 200
    member = next(item for item in client.get(history + "/1/members").json()
                  if item["path"].endswith("/legacy-instructions.md"))
    assert member["sha256"] == hashlib.sha256(b"# Private").hexdigest()
    path = history + "/1/member"
    query = {"path": member["path"]}
    user(client)
    assert client.get(path, params=query).status_code == 404
    assert client.get(history).status_code == 404
    sign_in(client, token)
    original = client.get(path, params=query)
    assert original.status_code == 200 and original.content == b"# Private"
    assert "no-store" in original.headers["cache-control"]
    assert client.get(history + "/2/member", params=query).content == b"# New"


def test_shared_attachment_range_scope_snapshot_and_revocation(client, monkeypatch):
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()
    _, token = user(client)
    created = client.post("/api/conversations", json={"title": "Synthetic", "messages": [
        {"role": "user", "content_markdown": "Original question"},
        {"role": "assistant", "content_markdown": "Original reply"},
    ]}).json()
    cid = created["conversation"]["id"]
    first, message = created["messages"]
    shares = f"/api/conversations/{cid}/shares"
    snapshot = client.post(shares, json={"content_mode": "frozen"}).json()
    session = _create_session(client, cid, message)
    data = b"# Synthetic attachment\n"
    item = _upload(client, session["id"], "example.md", data)
    asset = client.post(f"/api/conversations/{cid}/attachments",
                        json={"upload_item_ids": [item["id"]]}).json()["items"][0]
    aid = asset["id"]
    saved = client.patch(f"/api/messages/{message['id']}", json={
        "content_markdown": f"Answer\n\n[example](cr-asset://{aid})",
        "base_version_id": message["current_version"]["id"],
    })
    assert saved.status_code == 200
    with auth_middleware.SessionLocal() as db:
        row = db.get(Attachment, uuid.UUID(aid))
        row.metadata_ = {**row.metadata_, "private_source": "synthetic-private-location"}
        db.commit()
    hidden = client.post(shares, json={
        "scope": "selected_messages", "selected_message_ids": [first["id"]],
    }).json()
    password = "synthetic guest password"
    protected = client.post(shares, json={"share_password": password}).json()
    root = f"/api/shared/{protected['token']}"
    meta = f"{root}/attachments/{aid}"
    download = meta + "/content"
    direct = f"/api/attachments/{aid}"
    assert client.get(direct).json()["metadata"]["private_source"] == "synthetic-private-location"
    assert client.get(direct + "/content").content == data
    user(client)
    assert client.get(direct).status_code == 404
    assert client.post(f"/api/shares/{protected['id']}/revoke").status_code == 404
    client.cookies.clear()
    assert client.get(meta).status_code == client.head(download).status_code == 401
    assert client.post(root + "/unlock", json={"password": password}).status_code == 200
    head = client.head(download)
    assert head.status_code == 200 and not head.content and int(head.headers["content-length"]) == len(data)
    result = client.get(download, headers={"Range": "bytes=2-7"})
    assert result.status_code == 206 and result.content == data[2:8]
    assert result.headers["content-range"] == f"bytes 2-7/{len(data)}"
    assert "no-store" in result.headers["cache-control"]
    assert client.get(download, headers={"Range": "bytes=999-"}).status_code == 416
    detail = client.get(meta)
    assert detail.status_code == 200 and detail.json()["download_url"] == download + "?disposition=attachment"
    assert client.get(detail.json()["download_url"]).content == data
    turn = client.get(root + "/reader-turn")
    assert turn.status_code == 200 and download in turn.text
    for response in (turn, detail):
        assert "synthetic-private-location" not in response.text
        assert item["id"] not in response.text
    for share in (hidden, snapshot):
        excluded = f"/api/shared/{share['token']}/attachments/{aid}"
        assert client.get(excluded).status_code == client.head(excluded + "/content").status_code == 404
        assert client.get(excluded + "/content").status_code == 404
    sign_in(client, token)
    assert client.post(f"/api/shares/{protected['id']}/revoke").status_code == 200
    assert client.get(meta).status_code == client.head(download).status_code == 410
    assert client.get(direct + "/content").content == data
