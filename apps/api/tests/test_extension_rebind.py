"""Ordinary device imports only. Exercise the web decision and the worker separately."""
import uuid

from app.core import auth_middleware
from app.models.conversation import Conversation
from app.models.reader_extension import ExtensionSource
from test_reader_extension import EXT, ROWS, commit, paired, run_queued, submit
from test_auth import auth_client  # noqa: F401


def status(client, headers):
    response = client.post(EXT + "/sources/status", headers=headers, json={
        "source_id": "synthetic-conversation", "binding_details": True,
    })
    assert response.status_code == 200
    return response.json()


def clear_original(cid):
    with auth_middleware.SessionLocal() as db:
        # SQLite's unit-test connection does not install PostgreSQL's FK actions.
        binding = db.query(ExtensionSource).filter_by(conversation_id=uuid.UUID(cid)).one()
        binding.conversation_id = None
        db.query(Conversation).filter_by(id=uuid.UUID(cid)).update({"external_source_id": None})
        db.commit()


def test_rebind_confirmed_cleared_source_and_next_increment(paired):
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    first = commit(c, h, iid, review)
    assert status(c, h)["rebind"] is None
    clear_original(first)
    proof = status(c, h)["rebind"]
    assert len(proof) == 64
    iid, review = submit(c, h, ROWS, partial=True)
    assert review["action"] == "conflict" and review["reason"] == "cleared_target"
    assert review["cleared_generation"] == status(c, h)["cleared_generation"] != proof
    decision = {"receipt": review["receipt"], "rebind": proof}
    url = f"{EXT}/imports/{iid}/commit"
    assert c.post(url, headers=h, json={**decision, "rebind": review["cleared_generation"], "accept_partial": True}).status_code == 409
    assert c.post(url, headers=h, json=decision).status_code == 409
    assert c.post(url, headers=h, json={**decision, "accept_partial": True}).status_code == 202
    run_queued(iid)
    result = c.get(f"{EXT}/imports/{iid}", headers=h).json()
    assert result["status"] == "committed" and result["result"]["completeness"] == "partial"
    second = result["conversation_id"]
    assert second != first and status(c, h)["conversation_id"] == second
    iid, review = submit(c, h, [*ROWS, ("user", "Next")])
    assert review["action"] == "append" and commit(c, h, iid, review) == second
    clear_original(second)
    assert status(c, h)["rebind"] != proof
    iid, review = submit(c, h, [*ROWS, ("user", "Next")])
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={
        "receipt": review["receipt"], "rebind": proof,
    }).status_code == 409


def test_cleared_target_rejects_changed_source_and_ambiguous_copy(paired):
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    cid = commit(c, h, iid, review)
    clear_original(cid)
    proof = status(c, h)["rebind"]
    iid, review = submit(c, h, [("user", "Other branch"), *ROWS[1:]])
    assert review["reason"] == "source_changed"
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={
        "receipt": review["receipt"], "rebind": proof,
    }).status_code == 409
    iid, review = submit(c, h, ROWS)
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={
        "receipt": review["receipt"], "separate": True,
    }).status_code == 202
    run_queued(iid)
    assert status(c, h)["rebind"] is None
    iid, review = submit(c, h, ROWS)
    assert review["reason"] == "other_source_record"
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={
        "receipt": review["receipt"], "rebind": proof,
    }).status_code == 409


def test_deleting_original_after_commit_prevents_queued_append_or_recreation(paired):
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    cid = commit(c, h, iid, review)
    iid, review = submit(c, h, [*ROWS, ("user", "New tail")])
    assert review["action"] == "append"
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={"receipt": review["receipt"]}).status_code == 202
    clear_original(cid)
    run_queued(iid)
    assert c.get(f"{EXT}/imports/{iid}", headers=h).json()["status"] == "failed"
    assert status(c, h)["conversation_id"] is None


def test_two_queued_rebinds_share_one_committed_target(paired):
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    clear_original(commit(c, h, iid, review))
    proof = status(c, h)["rebind"]
    requests = [submit(c, h, ROWS), submit(c, h, ROWS)]
    for iid, review in requests:
        assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={
            "receipt": review["receipt"], "rebind": proof,
        }).status_code == 202
    results = []
    for iid, _ in requests:
        run_queued(iid)
        result = c.get(f"{EXT}/imports/{iid}", headers=h).json()
        assert result["status"] == "committed"
        results.append(result)
    assert [r["result"]["action"] for r in results] == ["created", "unchanged"]
    assert results[0]["conversation_id"] == results[1]["conversation_id"] == status(c, h)["conversation_id"]
