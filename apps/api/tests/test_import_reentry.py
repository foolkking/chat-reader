"""Real HTTP reentry after analysis, a retained commit stop, or disposal."""
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import io
from pathlib import Path
import secrets
import uuid
import zipfile

import pytest
from sqlalchemy.orm import sessionmaker

from app.core import auth_middleware
from app.core.config import get_settings
from app.models.administration import InstanceFeaturePolicy
from app.models.conversation import Conversation
from app.models.import_record import ImportRecord
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.models.share import Share
from app.services import uploads
from app.services.adaptive_import import bounded_io
from app.services.adaptive_import.resource_wait import defer_resource
from app.services.adaptive_import.source_cleanup import cleanup_terminal_import_sources, schedule_receipt
from app.services.import_pipeline import stream_draft
from app.services.import_queue import claim_next_import, process_import, queue_import
from test_adaptive_import_api import _complete_analysis
from test_append_create import project
from test_append_existing_conversation import stage as native_stage, touch_source
from test_auth import auth_client as _auth_client
from test_bounded_zip_streaming import _attachment_zip, bounded_client as _bounded_client, queued
from test_canjson_parser import _jsonl, _manifest, _message
from test_extension_transfer import send_chunk
from test_import_analysis_queue import database
from test_import_preview_api import client as _client
from test_reader_extension import EXT, ROWS, drive_analysis, package, paired as _paired
from test_selective_append import contents, endpoint, review, run, stage, target

auth_client = _auth_client
paired = _paired
client = _client
bounded_client = _bounded_client
SESSIONS = "/api/adaptive-import/sessions"


def device_source(c, headers, *, excerpt, chunked, data=None):
    key = str(uuid.uuid4())
    if data is None:
        data = package(ROWS, partial=True)
    if chunked:
        path = f"{EXT}/transfers/{key}"
        assert c.post(path, headers=headers, json={
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "excerpt": excerpt, "project": None,
        }).status_code == 200
        assert send_chunk(c, headers, path, data, 0).status_code == 200
        response = c.post(path + "/finish", headers=headers)
        assert response.status_code == 200
    else:
        path = EXT + ("/append-imports" if excerpt else "/imports")
        response = c.post(path, headers={**headers, "Idempotency-Key": key},
                          files={"files": ("reader.zip", data, "application/zip")})
        assert response.status_code == 201
    drive_analysis()
    return response.json()["id"], key


def check_excerpt_replay(c, headers, key, data, iid):
    def repeat(path, payload, auth):
        return c.post(path, headers={**auth, "Idempotency-Key": key},
                      files={"files": ("reader.zip", payload, "application/zip")})

    path = EXT + "/append-imports"
    wrong_action = repeat(EXT + "/imports", data, headers)
    wrong_client = repeat(SESSIONS, data, {})
    wrong_content = repeat(path, data + b"x", headers)
    assert wrong_action.status_code == wrong_client.status_code == wrong_content.status_code == 409
    accepted = repeat(path, data, headers)
    assert accepted.status_code == 201 and accepted.json()["id"] == iid
    assert c.get(f"{EXT}/requests/{key}", headers=headers).json() == {"id": iid}
    assert not (Path(get_settings().import_storage_dir) / iid).exists()


def check_mode(c, iid, mode):
    items = c.get(SESSIONS).json()["items"]
    row = next(item for item in items if item["import_id"] == iid)
    detail = c.get(f"{SESSIONS}/{iid}")
    assert detail.status_code == 200
    session = detail.json()
    assert row["recovery_mode"] == session["recovery_mode"] == mode
    assert session["can_import"] is (mode == "standard")
    assert c.get(f"/api/imports/{iid}/status").json()["recovery_mode"] == mode
    assert c.get(f"/api/tasks/{iid}").json()["recovery_mode"] == mode
    if jid := row["analysis_task_id"]:
        task = c.get(f"/api/tasks/{jid}").json()
        assert task["recovery_mode"] == mode and task["result"]["import_id"] == iid
        found = next(t for t in c.get("/api/tasks/active").json() if t["job_id"] == jid)
        assert found["recovery_mode"] == mode
    return session


def stop_wait(c, iid):
    with auth_middleware.SessionLocal() as db:
        assert claim_next_import(db) == uuid.UUID(iid)
        record = db.get(ImportRecord, uuid.UUID(iid))
        assert defer_resource(record, record, uploads._memory_pressure_error(), stage="commit")
        db.commit()
    stopped = c.post(f"/api/tasks/{iid}/cancel")
    assert stopped.status_code == 200 and stopped.json()["status"] == "cancelled"


def stop_running(c, iid):
    from app.models.task_execution_control import TaskExecutionControl
    from app.services.execution_control import EXECUTION_LOCK, SLOT, session_lease
    from app.services.execution_reconciliation import finish_under_lease
    from app.services.worker_supervisor import claim

    factory = auth_middleware.SessionLocal
    with factory() as db:
        engine = db.get_bind()
        identity = claim(db)
        assert identity[:2] == ("import", uuid.UUID(iid))
        row = db.get(ImportRecord, identity[1])
        original = row.draft_sha256, row.draft_expires_at, row.source_fingerprint
    with session_lease(engine, EXECUTION_LOCK) as lease:
        assert lease is not None
        stop = c.post(f"/api/tasks/{iid}/cancel")
        assert stop.status_code == 200 and stop.json()["execution_state"] == "stopping"
        with factory() as db:
            assert claim(db) is None
            assert db.get(ImportRecord, identity[1]).status == "processing"
        assert finish_under_lease(*identity, factory)
        assert finish_under_lease(*identity, factory)
    with factory() as db:
        row = db.get(ImportRecord, identity[1])
        assert db.get(TaskExecutionControl, SLOT).finished_at is not None
        assert (row.status, row.session_state) == ("cancelled", "READY")
        assert (row.draft_sha256, row.draft_expires_at, row.source_fingerprint) == original
        assert claim_next_import(db) is None


@pytest.mark.parametrize("chunked", [False, True])
def test_public_commit_never_approves_device_import_or_consumes_its_receipt(paired, chunked):
    c, headers, grant = paired
    iid, _ = device_source(c, headers, excerpt=False, chunked=chunked)
    path = f"{EXT}/imports/{iid}"
    preview = c.get(path, headers=headers).json()["review"]
    assert preview["partial"]
    snapshot = check_mode(c, iid, "extension")
    assert grant["device_id"] not in str(snapshot) and preview["receipt"] not in str(snapshot)
    public = f"/api/imports/{iid}/commit"
    rejected = c.post(public, params={"device_id": grant["device_id"]},
                      json={"image_lane_width": 777, "project_id": None, "accept_partial": True})
    assert rejected.status_code == 409 and rejected.json()["detail"]["code"] == "EXTENSION_REVIEW_REQUIRED"
    assert c.get(f"{SESSIONS}/{iid}").json() == snapshot
    with auth_middleware.SessionLocal() as db:
        assert claim_next_import(db) is None
    body = {"receipt": preview["receipt"]}
    assert c.post(path + "/commit", headers=headers, json=body).status_code == 409
    body["accept_partial"] = True
    assert c.post(path + "/commit", headers=headers, json=body).status_code == 202
    assert c.post(public, json={}).status_code == 409
    assert c.post(path + "/commit", headers=headers, json=body).status_code == 202
    run(iid)
    assert c.post(path + "/commit", headers=headers, json=body).status_code == 200
    assert c.post(public, json={}).status_code == 409
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 1


@pytest.mark.parametrize("chunked", [False, True])
def test_discarded_excerpt_retains_only_a_terminal_device_receipt(paired, chunked):
    c, headers, grant = paired
    data = package(ROWS, partial=True)
    iid, key = device_source(c, headers, excerpt=True, chunked=chunked, data=data)
    session = check_mode(c, iid, "selective_append")
    assert grant["device_id"] not in str(session)
    assert c.delete(f"{SESSIONS}/{iid}", params={"expected_updated_at": session["updated_at"]}).status_code == 204
    if not chunked:
        check_excerpt_replay(c, headers, key, data, iid)
    for _ in range(2):
        assert c.get(f"{EXT}/requests/{key}", headers=headers).json()["id"] == iid
        state = c.get(f"{EXT}/imports/{iid}", headers=headers).json()
        assert (state["mode"], state["state"], state["status"]) == ("selective_append", "CANCELED", "canceled")
        assert state["result"] is None and "review" not in state and grant["device_id"] not in str(state)
    assert c.get(f"/api/append-imports/{iid}").status_code == 404
    assert c.post(f"/api/tasks/{iid}/retry").status_code == 409
    assert c.post(f"/api/imports/{iid}/commit", json={}).status_code == 409
    assert c.post(f"{EXT}/imports/{iid}/retry", headers=headers).status_code == 409
    with auth_middleware.SessionLocal() as db:
        record = db.get(ImportRecord, uuid.UUID(iid))
        assert record.source_profile == "discarded-cleanup" and not record.artifacts and not record.draft_sha256
        assert not record.analysis_summary.get("append_only")
        assert not (Path(get_settings().import_storage_dir) / iid).exists()


@pytest.mark.parametrize("excerpt", [False, True])
def test_stopped_append_requires_new_tail_and_sharing_review_and_writes_once(paired, excerpt):
    c, headers, _ = paired
    cid = target(c)
    if excerpt:
        data = package(ROWS, partial=True)
        iid, key = device_source(c, headers, excerpt=True, chunked=False, data=data)
        state = c.get(f"/api/append-imports/{iid}").json()
        assert state["state"] == "READY"
        selection = {"target": cid, "edition": state["edition"], "volume": 0}
    else:
        iid, selection = stage(c, cid, ROWS, partial=True)
    selection.update(ranges=[[0, 2]], selected_count=2)
    check_mode(c, iid, "selective_append")
    path = endpoint(iid, "confirm")
    original = {**selection, "receipt": review(c, iid, selection)["receipt"], "allow_partial": True}
    assert c.post(path, json=original).status_code == 202
    stop_wait(c, iid)
    assert c.post(f"/api/tasks/{iid}/retry").status_code == 409
    assert c.post(f"/api/imports/{iid}/commit", json={}).status_code == 409
    meta = c.get(f"/api/append-imports/{iid}").json()
    assert meta["submitted_selection"] == selection and meta["recovery_mode"] == "selective_append"
    assert c.post(path, json=original).status_code == 409
    fresh = review(c, iid, selection)
    assert fresh["receipt"] != original["receipt"]
    if not excerpt:
        assert c.post(endpoint(iid, "review"), json={**selection, "target": target(c)}).status_code == 404
    tail = contents(cid)[-1]
    assert c.patch(f"/api/messages/{tail.id}", json={
        "base_version_id": str(tail.current_version_id), "content_markdown": "A changed tail",
    }).status_code == 200
    assert c.post(path, json={**original, "receipt": fresh["receipt"]}).status_code == 409
    with auth_middleware.SessionLocal() as db:
        db.add(Share(conversation_id=uuid.UUID(cid), scope="conversation", content_mode="live",
                     token_hash=secrets.token_hex(32), token_prefix="synthetic"))
        db.commit()
    current = review(c, iid, selection)
    assert current["partial"] and current["live_share"]
    updated = {**original, "receipt": current["receipt"]}
    assert c.post(path, json=updated).status_code == 409
    updated["allow_share"] = True
    for _ in range(2):
        assert c.post(path, json=updated).status_code == 202
    run(iid)
    assert c.post(path, json=updated).status_code == 200
    if excerpt:
        check_excerpt_replay(c, headers, key, data, iid)
        assert c.post(path, json=updated).status_code == 200
    assert len(contents(cid)) == 4


def test_stopped_whole_device_commit_reopens_only_on_device(paired):
    c, headers, _ = paired
    iid, _ = device_source(c, headers, excerpt=False, chunked=True)
    path = f"{EXT}/imports/{iid}"
    first = c.get(path, headers=headers).json()["review"]
    old = {"receipt": first["receipt"], "accept_partial": True}
    assert c.post(path + "/commit", headers=headers, json=old).status_code == 202
    stop_wait(c, iid)
    assert c.post(f"/api/tasks/{iid}/retry").status_code == 409
    assert c.post(f"/api/imports/{iid}/commit", json={}).status_code == 409
    with auth_middleware.SessionLocal() as db:
        row = db.get(ImportRecord, uuid.UUID(iid))
        root = Path(get_settings().import_storage_dir)
        for file in (root / iid / row.artifacts[0].safe_filename, root / row.draft_storage_uri):
            saved = file.read_bytes()
            file.unlink()
            state = c.get(path, headers=headers)
            assert state.status_code == 200 and state.json()["review"] is None
            assert c.post(path + "/commit", headers=headers, json=old).status_code == 409
            file.write_bytes(saved)
    fresh = c.get(path, headers=headers).json()["review"]
    assert fresh["receipt"] != old["receipt"]
    assert c.post(path + "/commit", headers=headers, json=old).status_code == 409
    assert c.post(path + "/commit", headers=headers, json={"receipt": fresh["receipt"]}).status_code == 409
    assert c.post(path + "/commit", headers=headers, json={**old, "receipt": fresh["receipt"]}).status_code == 202
    run(iid)
    assert c.get(path, headers=headers).json()["status"] == "committed"


def test_native_reentry_uses_owned_source_revision_without_a_file_draft(paired):
    c, _, _ = paired
    cid, source = target(c), target(c)
    iid = native_stage(c, cid, source).json()["id"]
    session = check_mode(c, iid, "selective_append")
    assert session["source_available"] and session["draft_status"] == "ready"
    assert c.post(f"/api/imports/{iid}/commit", json={}).status_code == 409
    meta = c.get(f"/api/append-imports/{iid}").json()
    selected = {"target": cid, "edition": meta["edition"], "volume": 0, "indexes": [0]}
    assert review(c, iid, selected)["add"] == 1
    touch_source(source)
    stale = check_mode(c, iid, "selective_append")
    assert stale["source_available"] and stale["draft_status"] == "expired"
    assert c.post(endpoint(iid, "review"), json=selected).status_code == 409
    with auth_middleware.SessionLocal() as db:
        db.get(Conversation, uuid.UUID(source)).deleted_at = datetime.now(timezone.utc)
        db.commit()
    missing = check_mode(c, iid, "selective_append")
    assert not missing["source_available"] and missing["draft_status"] == "missing"
    assert c.get(f"/api/append-imports/{iid}").status_code == 404
    assert c.delete(f"{SESSIONS}/{iid}").status_code == 204
    assert len(contents(cid)) == 2


@pytest.mark.parametrize("compressed", [False, True], ids=["json", "gzip"])
def test_direct_commit_keeps_destination_across_queue_and_retry(paired, compressed):
    c, _, _ = paired
    pid = project(c)
    source = ("input.canonical.jsonl.gz", gzip.compress(_jsonl(_manifest(), _message())), "application/gzip") if compressed else (
        "input.json", b'{"metadata":{"powered_by":"ChatGPT Exporter","title":"Input"},'
        b'"messages":[{"role":"Prompt","say":"Hello"}]}', "application/json",
    )
    preview = c.post("/api/imports/preview", files={"files": source})
    assert preview.status_code == 200
    iid = preview.json()["import_id"]
    path = f"/api/imports/{iid}/commit"
    assert c.post(path, json={"project_id": str(uuid.uuid4())}).status_code == 404
    assert c.post(path, json={"project_id": pid}).status_code == 202
    assert c.post(path, json={"project_id": None}).status_code == 202
    with auth_middleware.SessionLocal() as db:
        row = db.get(ImportRecord, uuid.UUID(iid))
        assert row.analysis_summary["commit_options"]["project_id"] == pid
        row.status = "failed"
        db.commit()
    assert c.post(path, json={}).status_code == 202
    run(iid)
    replay = c.post(path, json={"project_id": None})
    assert replay.status_code == 200
    cid, = replay.json()["conversation_ids"]
    assert c.get(f"/api/conversations/{cid}").json()["project_id"] == pid
    with auth_middleware.SessionLocal() as db:
        assert db.query(ProjectConversation).one().project_id == uuid.UUID(pid)
        assert db.query(Conversation).count() == 1


def ordinary_stop(c, pid, *, padded=False, stop=stop_wait):
    source = ("input.md",
              b'---\nformat: "chat-reader-markdown-export"\nversion: 2\n---\n'
              b'<!-- chat-reader-message\nrole: "user"\norder_key: "0001"\n-->'
              b'\nHello\n<!-- /chat-reader-message -->\n', "text/markdown")
    if padded:
        raw = (b'{"metadata":{"powered_by":"ChatGPT Exporter","title":"Input"},'
               b'"messages":[{"role":"Prompt","say":"Hello"}]}' + b" " * 1024**2)
        source = ("source.json", raw, "application/json")
    response = c.post(SESSIONS, files={"files": source}, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert response.status_code == 201
    iid = response.json()["import_id"]
    drive_analysis()
    check_mode(c, iid, "standard")
    assert c.post(f"/api/imports/{iid}/commit", json={
        "project_id": pid, "image_lane_width": 612, "duplicate_policy": "reject",
    }).status_code == 202
    stop(c, iid)
    return iid


def test_running_import_stops_without_losing_draft_or_duplicating_on_retry(paired):
    c, _, _ = paired
    pid = project(c)
    iid = ordinary_stop(c, pid, stop=stop_running)
    session = check_mode(c, iid, "standard")
    assert session["draft_status"] == "ready" and session["target_project_id"] == pid
    assert "_retained_commit" not in session["analysis_summary"]
    path = f"/api/tasks/{iid}/retry"
    for _ in range(2):
        assert c.post(path).json()["status"] == "queued"
    run(iid)
    assert c.post(path).json()["status"] == "committed"
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 1 and claim_next_import(db) is None
        assert db.query(ProjectConversation).one().project_id == uuid.UUID(pid)


def test_running_device_import_requires_fresh_review_after_stop(paired):
    c, headers, _ = paired
    iid, _ = device_source(c, headers, excerpt=False, chunked=True)
    path = f"{EXT}/imports/{iid}"
    old = c.get(path, headers=headers).json()["review"]["receipt"]
    decision = {"receipt": old, "accept_partial": True}
    assert c.post(path + "/commit", headers=headers, json=decision).status_code == 202
    stop_running(c, iid)
    assert c.post(f"/api/tasks/{iid}/retry").status_code == 409
    assert c.post(f"/api/imports/{iid}/commit").status_code == 409
    assert c.post(path + "/commit", headers=headers, json=decision).status_code == 409
    fresh = c.get(path, headers=headers).json()["review"]["receipt"]
    assert fresh != old
    assert c.post(path + "/commit", headers=headers, json={**decision, "receipt": fresh}).status_code == 202
    run(iid)
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 1 and claim_next_import(db) is None


def test_ordinary_retry_reuses_one_import_and_keeps_original_decisions(paired):
    c, _, _ = paired
    pid = project(c)
    iid = ordinary_stop(c, pid)
    session = check_mode(c, iid, "standard")
    assert session["state"] == "READY" and session["target_project_id"] == pid
    assert "_retained_commit" not in session["analysis_summary"]
    path = f"/api/tasks/{iid}/retry"
    for _ in range(2):
        response = c.post(path)
        assert response.status_code == 200
        value = response.json()
        assert (value["job_id"], value["status"], value["phase"], value["recovery_mode"]) == (
            iid, "queued", "queued", "standard")
        assert not value["resource_wait"] and not value["failure"] and value["processed_items"] == 0
    with auth_middleware.SessionLocal() as db:
        row = db.get(ImportRecord, uuid.UUID(iid))
        assert row.analysis_summary["commit_options"] == {"project_id": pid, "image_lane_width": 612}
        assert row.artifacts[0].parsed_summary["commit_options"]["duplicate_policy"] == "reject"
    run(iid)
    assert c.post(path).json()["status"] == "committed"
    with auth_middleware.SessionLocal() as db:
        assert claim_next_import(db) is None and db.query(Conversation).count() == 1
        assert db.query(ProjectConversation).one().project_id == uuid.UUID(pid)


def test_retained_retry_fails_closed_on_policy_project_source_and_expiry_changes(paired):
    c, _, _ = paired
    pid = project(c)
    iid = ordinary_stop(c, pid, padded=True)
    path = f"/api/tasks/{iid}/retry"
    root = Path(get_settings().import_storage_dir)

    def reject(status, code=None):
        response = c.post(path)
        assert response.status_code == status
        if code:
            assert response.json()["detail"]["code"] == code
        with auth_middleware.SessionLocal() as db:
            assert claim_next_import(db) is None
            assert db.get(ImportRecord, uuid.UUID(iid)).status == "cancelled"

    with auth_middleware.SessionLocal() as db:
        row = db.get(ImportRecord, uuid.UUID(iid))
        draft = root / row.draft_storage_uri
        source = root / iid / row.artifacts[0].safe_filename
        expires = row.draft_expires_at
        original = row.analysis_summary
        policy = db.get(InstanceFeaturePolicy, 1)
        policy.allow_user_import = False
        db.commit()
        reject(403)
        policy.allow_user_import = True
        policy.storage_quota_enabled = False
        policy.maximum_import_size_mb = 1
        db.commit()
        reject(413, "FILE_TOO_LARGE")
        policy.maximum_import_size_mb = 0
        policy.maximum_import_total_mb = 1
        db.commit()
        reject(413, "SESSION_TOO_LARGE")
        policy.maximum_import_total_mb = 0
        destination = db.get(Project, uuid.UUID(pid))
        destination.is_archived = True
        db.commit()
        reject(409, "IMPORT_PROJECT_ARCHIVED")
        destination.is_archived = False
        row.draft_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
        reject(409, "IMPORT_SOURCE_EXPIRED")
        row.draft_expires_at = expires
        row.analysis_summary = {**original, "_source_retention": {"first_uploaded_at_ms": 1}}
        db.commit()
        reject(409, "IMPORT_SOURCE_EXPIRED")
        row.analysis_summary = {**original, "commit_options": {"project_id": None}}
        db.commit()
        reject(409, "SESSION_STATE_INVALID")
        row.analysis_summary = {key: value for key, value in original.items() if key != "_retained_commit"}
        db.commit()
        reject(409, "SESSION_STATE_INVALID")
        row.analysis_summary = original
        metadata = row.draft_summary
        row.draft_summary = {**metadata, "format_version": 999}
        db.commit()
        reject(409, "SESSION_STATE_INVALID")
        row.draft_summary = metadata
        parsed = row.artifacts[0].parsed_summary
        row.artifacts[0].parsed_summary = {**parsed, "source_revision": 999}
        db.commit()
        reject(409, "SESSION_STATE_INVALID")
        row.artifacts[0].parsed_summary = parsed
        db.commit()
    for file in (source, draft):
        saved = file.read_bytes()
        file.write_bytes(bytes([saved[0] ^ 1]) + saved[1:])
        reject(409, "PREVIEW_SOURCE_MISMATCH")
        file.unlink()
        reject(409, "PREVIEW_SOURCE_MISMATCH")
        file.write_bytes(saved)
    assert c.delete(f"{SESSIONS}/{iid}").status_code == 204
    assert c.post(path).status_code == 409
    assert c.post(f"/api/imports/{iid}/commit", json={}).status_code == 409
    with auth_middleware.SessionLocal() as db:
        assert claim_next_import(db) is None and db.query(Conversation).count() == 0


def test_stopped_excerpt_cannot_reopen_after_expiry_or_device_revocation(paired):
    c, headers, grant = paired
    cid = target(c)
    iid, fields = stage(c, cid, ROWS, device=headers)
    selected = {**fields, "indexes": [0]}
    approved = {**selected, "receipt": review(c, iid, selected)["receipt"]}
    assert c.post(endpoint(iid, "confirm"), json=approved).status_code == 202
    stop_wait(c, iid)
    with auth_middleware.SessionLocal() as db:
        row = db.get(ImportRecord, uuid.UUID(iid))
        expires = row.draft_expires_at
        row.draft_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
        assert c.get(f"/api/append-imports/{iid}").status_code == 409
        assert c.get(endpoint(iid, "choices"), params={
            "edition": fields["edition"], "volume": 0, "page": 0,
        }).status_code == 409
        for op, request in (("review", selected), ("confirm", approved)):
            assert c.post(endpoint(iid, op), json=request).status_code == 409
        row.draft_expires_at = expires
        db.commit()
    fresh = review(c, iid, selected)
    assert c.delete("/api/extension-devices/" + grant["device_id"]).status_code == 204
    assert c.post(endpoint(iid, "review"), json=selected).status_code in {401, 403}
    assert c.post(endpoint(iid, "confirm"),
                  json={**selected, "receipt": fresh["receipt"]}).status_code in {401, 403}
    assert len(contents(cid)) == 2


def test_draft_only_cleanup_cannot_be_converted_to_abandonment_by_retry(paired):
    c, _, _ = paired
    iid = ordinary_stop(c, project(c))
    root = Path(get_settings().import_storage_dir)
    with auth_middleware.SessionLocal() as db:
        row = db.get(ImportRecord, uuid.UUID(iid))
        source = root / iid / row.artifacts[0].safe_filename
        draft = root / row.draft_storage_uri
        row.draft_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        schedule_receipt(row, root, reason="draft_expired")
        db.commit()
    assert c.post(f"/api/tasks/{iid}/retry").status_code == 409
    assert source.is_file() and draft.is_file()
    assert cleanup_terminal_import_sources(auth_middleware.SessionLocal, root)["completed"] == 1
    assert c.post(f"/api/tasks/{iid}/retry").status_code == 409
    state = c.get(f"{SESSIONS}/{iid}").json()
    assert state["source_available"] and state["draft_status"] == "expired" and not state["can_import"]
    assert source.is_file() and not draft.exists()
    with auth_middleware.SessionLocal() as db:
        assert claim_next_import(db) is None


def test_retained_stop_still_expires_at_absolute_source_deadline(paired):
    c, _, _ = paired
    iid = ordinary_stop(c, project(c))
    root = Path(get_settings().import_storage_dir)
    future = datetime.now(timezone.utc) + timedelta(hours=25)
    assert cleanup_terminal_import_sources(auth_middleware.SessionLocal, root, now=future)["completed"] == 1
    assert not (root / iid).exists()
    assert c.post(f"/api/tasks/{iid}/retry").status_code == 409
    assert c.post(f"/api/imports/{iid}/commit", json={}).status_code == 409
    with auth_middleware.SessionLocal() as db:
        row = db.get(ImportRecord, uuid.UUID(iid))
        assert row.phase == "source_expired" and not row.artifacts and not row.draft_storage_uri
        assert claim_next_import(db) is None


def test_retained_retry_uses_current_account_capacity_and_rolls_back_unpublished_rows(paired):
    c, _, _ = paired
    iid = ordinary_stop(c, project(c))
    with auth_middleware.SessionLocal() as db:
        policy = db.get(InstanceFeaturePolicy, 1)
        policy.storage_quota_enabled = True
        policy.maximum_storage_bytes = 1
        db.commit()
    path = f"/api/tasks/{iid}/retry"
    assert c.post(path).json()["status"] == "queued"
    run(iid)
    failed = c.get(f"/api/tasks/{iid}").json()
    assert failed["status"] == "failed" and failed["failure"]["code"] == "ACCOUNT_STORAGE_EXCEEDED"
    with auth_middleware.SessionLocal() as db:
        assert not db.query(Conversation).count()
        db.get(InstanceFeaturePolicy, 1).maximum_storage_bytes = 0
        db.commit()
    assert c.post(path).json()["status"] == "queued"
    run(iid)
    assert c.get(f"/api/tasks/{iid}").json()["status"] == "committed"
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 1


def test_zip_capacity_before_staging_and_exact_owner_reuse(paired, monkeypatch):
    from app.models.attachment import AssetObject, Attachment
    from app.services import account_storage
    from app.services.assets.asset_store import LocalAssetStore

    c, _, _ = paired
    payload = secrets.token_bytes(65537)
    staged = []
    stage_asset = LocalAssetStore.stage

    def observed(self, *args, **kwargs):
        staged.append(1)
        return stage_asset(self, *args, **kwargs)

    monkeypatch.setattr(LocalAssetStore, "stage", observed)

    def limit(n):
        with auth_middleware.SessionLocal() as db:
            policy = db.get(InstanceFeaturePolicy, 1)
            policy.storage_quota_enabled = True
            policy.maximum_storage_bytes = n
            db.commit()

    def upload(label):
        original, _ = _attachment_zip(count=2)
        stream = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(original)) as src, zipfile.ZipFile(stream, "w") as dest:
            for name in src.namelist():
                data = payload if name.endswith(".bin") else src.read(name).replace(b"Question", label)
                dest.writestr(name, data)
        result = c.post(SESSIONS, files={"files": ("capacity.zip", stream.getvalue(), "application/zip")})
        assert result.status_code == 201
        iid = result.json()["import_id"]
        drive_analysis()
        assert c.post(f"/api/imports/{iid}/commit", json={}).status_code == 202
        run(iid)
        return iid

    limit(len(payload) - 1)
    iid = upload(b"Question")
    failure = c.get(f"/api/tasks/{iid}").json()["failure"]
    assert failure["code"] == "ACCOUNT_STORAGE_EXCEEDED"
    assert not staged
    with auth_middleware.SessionLocal() as db:
        assert not db.query(Conversation).count() and not db.query(AssetObject).count()
        record = db.get(ImportRecord, uuid.UUID(iid))
        assert record.artifacts and record.draft_storage_uri
        owner = record.owner_user_id
    assert not list(Path(get_settings().import_storage_dir).rglob(".append-assets-*.sqlite"))
    limit(len(payload) + 2048)
    assert c.post(f"/api/tasks/{iid}/retry").json()["status"] == "queued"
    run(iid)
    assert c.get(f"/api/tasks/{iid}").json()["status"] == "committed"
    with auth_middleware.SessionLocal() as db:
        parts = account_storage.usage(db, owner)
        assert parts["attachments"] == len(payload)
    limit(sum(parts.values()) + parts["messages"])
    second = upload(b"Question".upper())
    assert c.get(f"/api/tasks/{second}").json()["status"] == "committed"
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 2 and db.query(Attachment).count() == 4
        assert db.query(AssetObject).count() == 1
        assert account_storage.summary(db, owner)["used_bytes"] == sum(parts.values()) + parts["messages"]


@pytest.mark.parametrize("change_after_queue", [False, True])
def test_v2_zip_stop_keeps_polling_light_and_revalidates_at_each_write_boundary(
    bounded_client, monkeypatch, change_after_queue, record_property,
):
    raw, _ = _attachment_zip(count=3)
    ready = _complete_analysis(bounded_client, queued(bounded_client, raw))
    iid = ready["import_id"]
    task = f"/api/tasks/{iid}"
    with database() as db:
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        row = db.get(ImportRecord, uuid.UUID(iid))
        assert row.draft_summary["format_version"] == 2
        archive = next(a for a in row.artifacts if a.source_type == "adaptive_archive")
        source = Path(get_settings().import_storage_dir).resolve() / iid / archive.safe_filename
        queue_import(row, db)
        assert defer_resource(row, row, uploads._memory_pressure_error(), stage="commit")
        db.commit()

    hashes = []
    original = bounded_io.file_hash

    def observed(path, **options):
        if path == source:
            hashes.append(path.stat().st_size)
        return original(path, **options)

    monkeypatch.setattr(bounded_io, "file_hash", observed)
    monkeypatch.setattr(stream_draft, "file_hash", observed)
    assert bounded_client.post(task + "/cancel").status_code == 200
    check_mode(bounded_client, iid, "standard")
    assert hashes == []
    changed = raw[:-1] + bytes([raw[-1] ^ 1])
    source.write_bytes(changed)
    assert bounded_client.post(task + "/retry").status_code == 409
    assert hashes == [len(raw)]
    source.write_bytes(raw)
    hashes.clear()
    for _ in range(2):
        assert bounded_client.post(task + "/retry").json()["status"] == "queued"
    assert hashes == [len(raw)]
    hashes.clear()
    if change_after_queue:
        source.write_bytes(changed)
    with factory() as db:
        assert claim_next_import(db) == uuid.UUID(iid)
        db.commit()
    process_import(uuid.UUID(iid), session_factory=factory)
    record_property("worker_zip_hash_passes", len(hashes))
    assert hashes and all(size == len(raw) for size in hashes)
    assert hashes == [len(raw)]
    assert bounded_client.get(task).json()["status"] == ("failed" if change_after_queue else "committed")
    with factory() as db:
        assert db.query(Conversation).count() == (0 if change_after_queue else 1)
