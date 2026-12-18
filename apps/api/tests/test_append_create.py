"""Project selection uses the authenticated append page and its existing worker."""
import re
import uuid

import pytest
from sqlalchemy import select

from app.core import auth_middleware
from app.models.attachment import MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.import_record import ImportRecord
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.models.user import User
from test_auth import auth_client, owner_login  # noqa: F401
from test_reader_extension import EXT, ROWS, paired  # noqa: F401
from test_selective_append import contents, endpoint, review, run, stage, target


def project(c, name="Selected messages"):
    response = c.post("/api/projects", json={"name": name})
    assert response.status_code == 201
    return response.json()["id"]


def selection(c, grant, pid, *, partial=False):
    iid, fields = stage(c, None, ROWS, device=grant, partial=partial)
    assert c.get("/api/append-imports/" + iid).json()["can_create"] is True
    return iid, {"new_project_id": pid, "edition": fields["edition"], "volume": 0, "indexes": [1]}


def count():
    with auth_middleware.SessionLocal() as db:
        return db.query(Conversation).count()


def test_new_conversation_is_atomic_independent_and_idempotent(paired):
    c, grant, _ = paired
    original = target(c)
    before = contents(original)
    pid = project(c)
    iid, body = selection(c, grant, pid)
    preview = review(c, iid, body)
    assert preview["new_project_id"] == pid and preview["project_name"] == "Selected messages"
    assert preview["tail"] is None and not preview["live_share"]
    assert preview["add"] == 1 and preview["skip"] == 0 and ROWS[0][1] not in preview["title"]
    assert count() == 1
    confirm = endpoint(iid, "confirm")
    approved = {**body, "receipt": preview["receipt"]}
    for mismatch in [{**approved, "new_project_id": project(c, "Other")}, {**approved, "indexes": [0]},
                     {**{k: v for k, v in approved.items() if k != "new_project_id"}, "target": original}]:
        assert c.post(confirm, json=mismatch).status_code == 409
    assert c.post(EXT + "/imports/" + iid + "/commit", headers=grant,
                  json={"receipt": preview["receipt"]}).status_code == 409
    for _ in range(2):
        queued = c.post(confirm, json=approved)
        assert queued.status_code == 202 and queued.json()["submitted_selection"] == body
    assert c.post(confirm, json={**approved, "indexes": [0]}).status_code == 409
    assert count() == 1
    run(iid)
    result = c.post(confirm, json=approved)
    assert result.status_code == 200
    cid = result.json()["result"]["target"]
    assert result.json()["result"] == {"created": True, "added": 1, "partial": False, "skipped": 0, "target": cid}
    assert cid != original and contents(original) == before and count() == 2
    rows = contents(cid)
    assert len(rows) == 1 and "report" in rows[0][3] and rows[0][4] == "reader:standalone-answer"
    assert c.get(f"/api/conversations/{cid}/reader-turn").json()["items"][0]["standalone_answer"]
    with auth_middleware.SessionLocal() as db:
        conv = db.get(Conversation, uuid.UUID(cid))
        assert conv.external_source_id is None and conv.turn_count == conv.message_count == 1
        assert conv.display_title == preview["title"] and not conv.first_user_message
        assert str(db.scalar(select(ProjectConversation.project_id).filter_by(conversation_id=conv.id))) == pid
        assert db.query(MessageVersionAttachment).count() == 1
        summary = db.get(ImportRecord, uuid.UUID(iid)).analysis_summary
        assert "append_create_decision" not in summary and "append_decision" not in summary
        assert re.fullmatch(r"[0-9a-f]{64}", summary["_append_decision_digest"])
        assert "analysis_task_id" in summary
    repeated = c.post(confirm, json=approved)
    assert repeated.status_code == 200
    assert repeated.json()["result"] == result.json()["result"]
    device = c.get(EXT + "/imports/" + iid, headers=grant).json()
    assert device["result"] == {"created": True, "added": 1, "skipped": 0, "partial": False}
    assert all(value not in str(device) for value in (pid, cid, preview["receipt"], preview["title"]))


def test_explicit_project_only_for_device_excerpt_and_owner(paired):
    c, grant, _ = paired
    pid = project(c)
    original = target(c)
    fixed, fields = stage(c, original, ROWS)
    assert not c.get("/api/append-imports/" + fixed).json()["can_create"]
    body = {"new_project_id": pid, "edition": fields["edition"], "volume": 0, "indexes": [0]}
    assert c.post(endpoint(fixed, "review"), json=body).status_code == 409
    iid, body = selection(c, grant, pid)
    for bad in [{**body, "target": original}, {**body, "new_project_id": None},
                {**body, "indexes": []}, {**body, "owner_user_id": str(uuid.uuid4())}]:
        assert c.post(endpoint(iid, "review"), json=bad).status_code == 422
    with auth_middleware.SessionLocal() as db:
        other = User(id=uuid.uuid4())
        db.add(other)
        db.flush()
        foreign = Project(id=uuid.uuid4(), owner_user_id=other.id, name="Other user")
        db.add(foreign)
        foreign_id = str(foreign.id)
        db.commit()
    for unknown in (foreign_id, str(uuid.uuid4())):
        rejected = c.post(endpoint(iid, "review"), json={**body, "new_project_id": unknown})
        assert rejected.status_code == 409 and rejected.json()["detail"]["code"] == "APPEND_PROJECT_UNAVAILABLE"
    approved = {**body, "receipt": review(c, iid, body)["receipt"]}
    c.cookies.clear()
    assert c.post(endpoint(iid, "confirm"), headers=grant, json=approved).status_code in (401, 403)
    assert count() == 1


def test_stale_project_reopens_same_ranges_without_replaying_consent(paired):
    c, grant, _ = paired
    pid = project(c)
    inbox = next(p for p in c.get("/api/projects").json() if p["is_default"])
    iid, body = selection(c, grant, pid, partial=True)
    body.pop("indexes")
    body.update(ranges=[[0, 1], [2, 3]], selected_count=2)
    confirm = endpoint(iid, "confirm")
    preview = review(c, iid, body)
    assert preview["partial"] and preview["add"] == 2
    approved = {**body, "receipt": preview["receipt"]}
    assert c.post(confirm, json=approved).status_code == 409
    approved["allow_partial"] = True
    assert c.patch("/api/projects/" + pid, json={"name": "Renamed"}).status_code == 200
    stale = c.post(confirm, json=approved)
    assert stale.status_code == 409 and stale.json()["detail"]["review"]["project_name"] == "Renamed"
    approved["receipt"] = review(c, iid, body)["receipt"]
    assert c.post(confirm, json=approved).status_code == 202
    assert c.patch("/api/projects/" + pid, json={"is_archived": True}).status_code == 200
    run(iid)
    status = c.get("/api/append-imports/" + iid).json()
    assert status["status"] == "failed" and status["failure"]["recovery"] == "review_in_reader"
    assert status["submitted_selection"] == body and count() == 0
    assert c.post(endpoint(iid, "review"), json=body).status_code == 409
    body["new_project_id"] = inbox["id"]
    preview = review(c, iid, body)
    assert preview["project_name"] is None
    assert c.post(confirm, json={**body, "receipt": preview["receipt"], "allow_partial": True}).status_code == 202
    run(iid)
    result = c.get("/api/append-imports/" + iid).json()["result"]
    assert count() == 1 and result["partial"] and result["created"]
    assert [row[3] for row in contents(result["target"])] == [ROWS[0][1], ROWS[2][1]]
    with auth_middleware.SessionLocal() as db:
        assert db.query(MessageVersionAttachment).count() == 0
        assert str(db.query(ProjectConversation).one().project_id) == inbox["id"]


@pytest.mark.parametrize("failure", ["revoked", "write"])
def test_failed_new_chat_never_leaves_an_empty_conversation(paired, monkeypatch, failure):
    c, grant, device = paired
    iid, body = selection(c, grant, project(c))
    approved = {**body, "receipt": review(c, iid, body)["receipt"]}
    assert c.post(endpoint(iid, "confirm"), json=approved).status_code == 202
    attempted = []
    if failure == "revoked":
        assert c.delete("/api/extension-devices/" + device["device_id"]).status_code == 204
    else:
        def refuse(db, cid, **kwargs):
            attempted.append(cid)
            raise RuntimeError("Synthetic index failure")
        monkeypatch.setattr("app.services.search.search_indexer.rebuild_search_and_toc_for_conversation", refuse)
    run(iid)
    if failure == "write":
        assert len(attempted) == 1
    with auth_middleware.SessionLocal() as db:
        assert db.get(ImportRecord, uuid.UUID(iid)).status == "failed"
        assert db.query(Conversation).count() == db.query(ProjectConversation).count() == 0
        assert db.query(MessageVersionAttachment).count() == 0
