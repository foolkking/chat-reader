"""Cross-account operations through the public HTTP contract, with disposable data."""
import hashlib
import io
import smtplib
import uuid
import zipfile
from types import SimpleNamespace

from app.core import auth_middleware
from app.core.config import get_settings
from app.models.administration import AdminAuditLog
from app.models.attachment import AssetObject, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.services.background_jobs import claim_next_job, process_background_job
from test_admin_system import _attachment
from test_auth import auth_client, owner_login  # noqa: F401
from test_reader_extension import CLIENT, EXT, ROWS, commit, paired, submit  # noqa: F401
from test_support_requests import create, decision, sign_in, user


def test_account_parallelism_never_exceeds_live_host_cap(auth_client):
    c = auth_client
    uid, token = user(c)
    request_id = create(c).json()["id"]
    other, _ = user(c)
    assert owner_login(c).status_code == 200
    path = f"/api/admin/users/{uid}/limit-overrides"
    second = f"/api/admin/users/{other}/limit-overrides"

    def global_cap(value):
        response = c.put("/api/admin/features", json={"maximum_background_tasks": value})
        assert response.status_code == 200 and response.json()["maximum_background_tasks"] == value

    def override(value, revision):
        return c.put(path, headers={"Idempotency-Key": f"parallel-{value}-{revision}"},
                     json={"base_revision": revision, "reason": "Synthetic schedule adjustment",
                           "limits": {"background_tasks": value}})

    global_cap(1)
    for index, value in enumerate((2, 0)):
        changed = override(value, index)
        assert changed.status_code == 200
        assert changed.json()["extra_approved"]["background_tasks"] == value
        assert changed.json()["extra_effective"]["background_tasks"] == 1
        assert c.get(path).json() == changed.json()
        assert c.get(second).json()["extra_approved"]["background_tasks"] is None
        assert c.get(second).json()["extra_effective"]["background_tasks"] == 1
    sign_in(c, token)
    assert c.get(f"/api/me/requests/{request_id}").json()["limits"]["extra_effective"]["background_tasks"] == 1
    assert c.get(second).status_code == 404
    assert owner_login(c).status_code == 200
    global_cap(2)
    assert override(1, 0).status_code == 409
    assert override(1, 2).json()["extra_effective"]["background_tasks"] == 1
    assert c.get(second).json()["extra_effective"]["background_tasks"] == 2
    reset = override(None, 3).json()
    assert reset["extra_approved"]["background_tasks"] is None
    assert reset["extra_effective"]["background_tasks"] == 2
    global_cap(0)
    assert c.get(path).json()["extra_effective"]["background_tasks"] == 0


def test_two_private_inboxes_admin_mail_retry_and_stale_decision(auth_client, monkeypatch):
    from app.services import support_notifications

    c = auth_client
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_ADDRESS", "notifications@example.test")
    get_settings.cache_clear()
    attempts = []

    def deliver(_settings, mail):
        attempts.append(mail["To"])
        if len(attempts) == 1:
            raise smtplib.SMTPDataError(451, b"synthetic rejection")

    monkeypatch.setattr(support_notifications, "_deliver", deliver)

    def run_notification():
        with auth_middleware.SessionLocal() as db:
            job = claim_next_job(db, job_type="support_notification")
            db.commit()
        assert job
        process_background_job(job, auth_middleware.SessionLocal)

    first, token = user(c)
    email = c.get("/api/auth/me").json()["email"]
    row = create(c, notify_replies=True).json()
    _, other = user(c)
    second = create(c).json()
    assert second["id"] != row["id"]
    me = f"/api/me/requests/{row['id']}"
    admin = f"/api/admin/requests/{row['id']}"
    assert c.get(me).status_code == 404
    assert owner_login(c).status_code == 200
    pages = [c.get("/api/admin/requests", params={"limit": 1, "offset": n}).json() for n in range(2)]
    assert {page["items"][0]["id"] for page in pages} == {second["id"], row["id"]}
    assert all(page["total"] == 2 for page in pages)
    reply = c.post(admin + "/messages", headers={"Idempotency-Key": "request-details"},
                   json={"base_revision": 1, "body": "Synthetic detail request", "notify": True}).json()
    assert reply["owner"]["id"] == str(first) and reply["status"] == "WAITING"
    run_notification()
    message = c.get(admin).json()["messages"][-1]
    assert message["mail_state"] == "FAILED" and message["can_retry_mail"]
    retry = f"/messages/{message['id']}/retry-mail"
    headers = {"Idempotency-Key": "retry"}
    sign_in(c, token)
    assert c.post(me + retry, headers=headers).status_code == 404
    answer = {"base_revision": 2, "body": "Synthetic details"}
    response = c.post(me + "/messages", headers={"Idempotency-Key": "answer"}, json=answer)
    assert response.status_code == 200
    assert response.json()["status"] == "OPEN" and response.json()["message_total"] == 3
    sign_in(c, other)
    assert c.post(me + "/messages", headers=headers, json=answer).status_code == 404
    assert owner_login(c).status_code == 200
    assert decision(c, reply, action="REJECT").status_code == 409
    for _ in range(2):
        assert c.post(admin + retry, headers=headers).status_code == 200
    run_notification()
    assert attempts == [email, email]
    assert decision(c, response.json(), key="reject", action="REJECT").json()["status"] == "REJECTED"
    with auth_middleware.SessionLocal() as db:
        assert db.query(BackgroundJob).filter_by(job_type="support_notification").count() == 2
    sign_in(c, token)
    final = c.get(me).json()
    assert final["messages"][1]["mail_state"] == "ACCEPTED"
    assert final["status"] == "REJECTED" and final["revision"] == 4
    assert c.get(f"/api/me/requests/{second['id']}").status_code == 404


def test_profile_archive_account_lookup_password_reset_and_revocation(auth_client, monkeypatch):
    from app.api.routes import auth

    c = auth_client
    addresses = []
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_ADDRESS", "notifications@example.test")
    monkeypatch.setattr(auth, "send_password_reset", lambda settings, address, url: addresses.append(address))
    get_settings.cache_clear()
    uid, token = user(c)
    profile = c.patch("/api/auth/me", json={"display_name": "  合成 %_  "}).json()
    assert profile["user_id"] == str(uid) and profile["display_name"] == "合成 %_"
    assert c.get("/api/auth/me").json()["display_name"] == profile["display_name"]
    _, other = user(c)
    lookup = "/api/system/archive/account-targets"
    revoke = f"/api/admin/access/users/{uid}/sessions/revoke"
    assert c.get(lookup).status_code == c.post(revoke).status_code == 404
    assert owner_login(c).status_code == 200
    found = c.get(lookup, params={"q": "%_", "limit": 1}).json()
    assert found["total"] == 1 and found["items"][0]["id"] == str(uid)
    assert c.get(lookup, params={"q": "%_", "offset": 1}).json()["items"] == []
    assert c.post(revoke).json() == {"id": str(uid), "revoked_sessions": 1}
    assert c.post(revoke).json()["revoked_sessions"] == 0
    sign_in(c, token)
    assert not c.get("/api/auth/session").json()["authenticated"]
    sign_in(c, other)
    assert c.get("/api/auth/session").json()["authenticated"]
    c.cookies.clear()
    for address in (profile["email"], "absent@example.test"):
        response = c.post("/api/auth/password-reset/request", json={"email": address})
        assert response.status_code == 204 and not response.content
    assert addresses == [profile["email"]]


def test_admin_search_scopes_detail_and_attachment_bytes(auth_client, tmp_path, monkeypatch):
    c = auth_client
    root = tmp_path / "assets"
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(root))
    get_settings.cache_clear()
    uid, token = user(c)
    created = c.post("/api/conversations", json={"title": "Synthetic %_ title", "messages": [
        {"role": "user", "content_markdown": "Synthetic first question"},
        {"role": "assistant", "content_markdown": "Synthetic answer"},
    ]}).json()
    cid = created["conversation"]["id"]
    body = "合成附件".encode()
    key = "objects/ab/synthetic"
    (root / key).parent.mkdir(parents=True, exist_ok=True)
    (root / key).write_bytes(body)
    with auth_middleware.SessionLocal() as db:
        asset = AssetObject(sha256=hashlib.sha256(body).hexdigest(), byte_size=len(body),
                            detected_mime_type="text/plain", storage_key=key, storage_backend="local",
                            status="available", scan_status="clean")
        db.add(asset)
        db.flush()
        attachment = _attachment(uuid.UUID(cid), asset.id, "synthetic-account")
        db.add(attachment)
        db.flush()
        aid = str(attachment.id)
        version = uuid.UUID(created["messages"][1]["current_version"]["id"])
        db.add(MessageVersionAttachment(message_version_id=version, attachment_id=attachment.id, block_index=0))
        db.commit()
    direct = f"/api/attachments/{aid}/content"
    assert c.head(direct).status_code == 200
    other, _ = user(c)
    assert c.head(direct).status_code == 404
    prefix = f"/api/admin/content/users/{uid}"
    search = "/api/admin/content/search"
    assert c.get(search).status_code == 404
    assert owner_login(c).status_code == 200
    query = {"q": "%_", "user_id": str(uid)}
    found = c.get(search, params=query).json()
    assert found["total"] == 1 and found["items"][0]["conversation_id"] == cid
    assert c.get(search, params={**query, "user_id": str(other)}).json()["total"] == 0
    assert c.get(prefix + "/projects").status_code == 200
    detail = c.get(prefix + f"/conversations/{cid}").json()
    assert detail["id"] == cid and detail["message_count"] == 2
    resource = prefix + f"/attachments/{aid}"
    assert c.get(resource).json()["id"] == aid
    link = resource + "/content"
    head = c.head(link)
    assert head.status_code == 200 and not head.content and int(head.headers["content-length"]) == len(body)
    assert c.get(link + "?disposition=attachment").content == body
    assert c.get(link.replace(str(uid), str(other))).status_code == 404
    with auth_middleware.SessionLocal() as db:
        actions = {item.action for item in db.query(AdminAuditLog).filter_by(target_user_id=uid)}
        assert {"VIEW_USER_ATTACHMENT", "DOWNLOAD_USER_ATTACHMENT", "VIEW_USER_CONVERSATION"} <= actions
    sign_in(c, token)
    assert c.get(link).status_code == 404 and c.get(direct).content == body

    # The retired APIs must not become a way to discover another owner's data.
    for suffix in ("", "/historical"):
        retired = f"/api/conversations/{cid}/continuation/candidates" + suffix
        for method in ("GET", "POST", "PUT", "DELETE"):
            response = c.request(method, retired)
            assert response.status_code == 410
            assert response.json()["detail"]["code"] == "CONTEXT_CANDIDATE_FLOW_RETIRED"
            other_path = retired.replace(cid, str(uuid.uuid4()))
            assert c.request(method, other_path).status_code == 404


def test_project_and_batch_share_current_archive_limits_before_queueing(auth_client, monkeypatch, tmp_path):
    from app.models.export_artifact import ExportArtifact

    c = auth_client
    monkeypatch.setenv("EXPORT_STORAGE_DIR", str(tmp_path / "exports"))
    # This deployment value seeds a fresh policy only. It must not reappear
    # when an administrator later raises or removes the per-account maximum.
    monkeypatch.setenv("BUNDLE_MAX_ENTRIES", "1")
    get_settings.cache_clear()
    assert owner_login(c).status_code == 200
    assert c.put("/api/admin/features", json={
        "maximum_bundle_entries": 2, "maximum_export_batch_count": 0,
    }).status_code == 200
    identity, token = user(c)
    project = c.post("/api/projects", json={"name": "Synthetic project"}).json()["id"]
    ids = []
    for i in range(2):
        row = c.post("/api/conversations", json={"title": f"Synthetic {i}", "messages": [
            {"role": "user", "content_markdown": f"synthetic-question-{i}"},
            {"role": "assistant", "content_markdown": f"synthetic-answer-{i}"},
        ]}).json()
        ids.append(row["conversation"]["id"])
        assert c.post(f"/api/projects/{project}/conversations/{ids[-1]}").status_code == 200

    preview = f"/api/projects/{project}/export-preview"
    path = "/api/conversations/batch-export"
    key = str(uuid.uuid4())
    lookup = path + "/requests/" + key
    headers = {"Idempotency-Key": "batch-export-" + key}
    payload = {"conversation_ids": list(reversed(ids))}
    review = c.get(preview).json()
    assert review["limit"] == 2 and set(review["active_ids"]) == set(ids)

    def change_limit(value, revision):
        assert owner_login(c).status_code == 200
        result = c.put(f"/api/admin/users/{identity}/limit-overrides",
                       headers={"Idempotency-Key": f"quota-{revision}"},
                       json={"base_revision": revision, "limits": {"bundle_entries": value},
                             "reason": "Synthetic batch change"})
        assert result.status_code == 200
        sign_in(c, token)

    change_limit(1, 0)
    review = c.get(preview).json()
    assert review["limit"] == 1 and review["count"] == 2 and review["active_ids"] == []
    rejected = c.post(path, json=payload, headers=headers)
    assert rejected.status_code == 413 and rejected.json()["detail"] == "BATCH_EXPORT_LIMIT"
    assert c.get(lookup).json() == {"found": False, "task": None}
    change_limit(0, 1)
    assert set(c.get(preview).json()["active_ids"]) == set(ids)
    accepted = c.post(path, json=payload, headers=headers)
    assert accepted.status_code == 202
    job = accepted.json()["job_id"]
    assert c.post(path, json=payload, headers=headers).json()["job_id"] == job
    assert c.get(lookup).json()["task"]["job_id"] == job
    assert c.post(path, json={"conversation_ids": ids}, headers=headers).status_code == 409
    with auth_middleware.SessionLocal() as db:
        assert claim_next_job(db, job_type="conversation_batch_export") == uuid.UUID(job)
        db.commit()
    process_background_job(uuid.UUID(job), auth_middleware.SessionLocal)
    with auth_middleware.SessionLocal() as db:
        result = db.get(BackgroundJob, uuid.UUID(job))
        assert result.status == "committed", result.error_message
        artifact = db.query(ExportArtifact).filter_by(job_id=result.id).one()
        url = f"/api/exports/{artifact.id}"
        digest = artifact.sha256
    viewer = {"session_id": str(uuid.uuid4())}
    claim = {"session_id": str(uuid.uuid4())}
    assert c.post(url + "/usage", json=viewer).json()["status"] == "available"
    download = c.post(url + "/download-claims", json=claim).json()["download_url"]
    user(c)
    assert c.get(preview).status_code == 404
    assert c.get(lookup).json() == {"found": False, "task": None}
    assert c.get(download).status_code == 404
    assert c.post(url + "/release", json=viewer).status_code == 404
    sign_in(c, token)
    data = c.get(download)
    assert data.status_code == 200 and hashlib.sha256(data.content).hexdigest() == digest
    with zipfile.ZipFile(io.BytesIO(data.content)) as archive:
        assert archive.testzip() is None and len(archive.infolist()) == 2
        for i, entry in zip((1, 0), archive.infolist()):
            text = archive.read(entry).decode("utf8")
            assert ids[i] in text and ids[1-i] not in text
            assert f"synthetic-question-{i}" in text and f"synthetic-answer-{i}" in text
    assert c.get(download).status_code == 410
    assert c.post(url + "/release", json=viewer).status_code == 200


def test_device_import_web_receipt_preset_and_disconnect_across_accounts(paired, monkeypatch):
    from app.api.routes import extension_distribution
    from app.models.conversation import Conversation
    from app.services.extension_template import EXTENSION_ID

    c, headers, grant = paired
    monkeypatch.setenv("READER_EXTENSION_IDS", f"{CLIENT},{EXTENSION_ID}")
    monkeypatch.setenv("READER_EXTENSION_RELEASE_ENABLED", "true")
    get_settings.cache_clear()
    monkeypatch.setattr(extension_distribution, "_latest", lambda: SimpleNamespace(version="0.3.29", stale=True))
    distribution = EXT + "/distribution"
    assert c.get(distribution, headers=headers).json() == {"version": "0.3.29", "stale": True}
    iid, review = submit(c, headers, ROWS)
    cid = commit(c, headers, iid, review)
    imported = c.get("/api/imports/" + iid).json()
    assert imported["status"] == "committed" and imported["conversation_ids"] == [cid]
    item = c.get(EXT + "/files", headers=headers).json()["items"][0]
    route = f"{EXT}/conversations/{cid}"
    renamed = "合成-附件.txt"
    assert c.patch(route + "/files/" + item["id"], headers=headers, json={"display_name": renamed}).status_code == 204
    assert c.patch(route + "/pin", headers=headers, json={"is_pinned": True}).status_code == 204
    files = c.get(EXT + "/files", headers=headers, params={"q": renamed}).json()["items"]
    assert [f["id"] for f in files] == [item["id"]] and files[0]["name"] == renamed
    with auth_middleware.SessionLocal() as db:
        conv = db.get(Conversation, uuid.UUID(cid))
        assert str(conv.owner_user_id) == grant["user_id"] and conv.is_global_pinned
    options = EXT + "/context/options"
    preset = c.put(options, headers=headers, json={
        "preset_id": None, "revision": 0, "include_attachments": False, "include_continuation": False,
    }).json()["preset_id"]
    default = "/api/preferences/context-quick-preset"
    for value, policy in ((None, "include"), (preset, "metadata_only")):
        assert c.put(default, json={"preset_id": value}).status_code == 200
        assert c.get(options, headers=headers).json()["attachments"] == policy

    key = str(uuid.uuid4())
    export = f"/api/conversations/{cid}/exports"
    accepted = c.post(export + "?background=true", headers={"Idempotency-Key": key}, json={"format": "markdown_v2"})
    assert accepted.status_code == 202
    receipt = export + "/by-request/" + key
    assert c.get(receipt).json()["task"]["job_id"] == accepted.json()["job_id"]
    other, _ = user(c)
    assert c.get(receipt).status_code == 404
    assert c.get("/api/imports/" + iid).status_code == 404
    assert c.put(default, json={"preset_id": preset}).status_code == 409
    assert c.get(default).json()["preset_id"] is None
    assert c.get(options, headers=headers).json()["preset_id"] == preset
    assert c.delete(EXT + "/device", headers=headers).status_code == 204
    assert c.get(distribution, headers=headers).status_code == 401
    assert c.get("/api/auth/me").json()["user_id"] == str(other)
