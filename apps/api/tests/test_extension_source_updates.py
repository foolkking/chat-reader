"""Current-source status and recovery of a deleted binding. Synthetic input only."""
import uuid

from app.core import auth_middleware
from app.models.conversation import Conversation
from app.models.reader_extension import ExtensionSource
from test_auth import auth_client  # noqa: F401
from test_reader_extension import EXT, ROWS, commit, paired, run_queued, submit


def detail(c, h):
    r = c.post(EXT + "/sources/status", headers=h, json={
        "source_id": "synthetic-conversation", "source_details": True,
    })
    assert r.status_code == 200, r.text
    return r.json()


def orphan(c, h, rows=ROWS):
    iid, review = submit(c, h, rows)
    original = commit(c, h, iid, review)
    with auth_middleware.SessionLocal() as db:
        b = db.query(ExtensionSource).filter_by(conversation_id=uuid.UUID(original)).one()
        b.conversation_id = None
        db.get(Conversation, uuid.UUID(original)).external_source_id = None
        db.commit()
    iid, review = submit(c, h, [*rows, ("user", "Later question")])
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={
        "receipt": review["receipt"], "separate": True,
    }).status_code == 202
    run_queued(iid)
    saved = c.get(f"{EXT}/imports/{iid}", headers=h).json()
    return original, saved["conversation_id"], iid


def test_orphan_copy_can_be_explicitly_selected_and_next_update_uses_same_target(paired):
    c, h, _ = paired
    _, cid, _ = orphan(c, h)
    before = detail(c, h)
    assert before["conversation_id"] is None
    assert [t["id"] for t in before["targets"]] == [cid]
    rows = [*ROWS, ("user", "Later question"), ("assistant", "Later answer")]
    bad, _ = submit(c, h, [("user", "Edited old question"), *rows[1:]])
    assert c.post(f"{EXT}/imports/{bad}/target", headers=h, json={
        "target": cid, "proof": before["targets"][0]["proof"],
    }).status_code == 409
    iid, review = submit(c, h, rows)
    assert review["action"] == "conflict"
    chosen = c.post(f"{EXT}/imports/{iid}/target", headers=h, json={
        "target": cid, "proof": before["targets"][0]["proof"],
    })
    assert chosen.status_code == 200, chosen.text
    review = chosen.json()["review"]
    assert review["action"] == "append" and review["previous"] == 4
    # Selection alone neither rebinds nor writes the conversation.
    assert detail(c, h)["conversation_id"] is None
    assert commit(c, h, iid, review) == cid
    current = detail(c, h)
    assert current["conversation_id"] == cid and current["intact"] is True
    assert current["messages"] == 5 and len(current["source_digest"]) == 64
    receipt_url = f"{EXT}/imports/{iid}"
    receipt = c.get(receipt_url, headers=h).json()
    extended = c.get(receipt_url, headers=h, params={"source_details": True})
    assert extended.status_code == 200
    assert extended.json() == {**receipt, "source_digest": current["source_digest"]}
    assert "source_digest" not in receipt
    assert c.get(receipt_url, headers=h, params={"source_details": False}).json() == receipt
    assert c.get(receipt_url, headers={"Origin": h["Origin"]}, params={"source_details": True}).status_code == 401
    # Old clients retain their minimal receipt, not an implicit freshness claim.
    assert c.post(EXT + "/sources/status", headers=h, json={"source_id": "synthetic-conversation"}).json() == {"conversation_id": cid}
    iid, review = submit(c, h, [*rows, ("user", "Next")])
    assert review["action"] == "append" and commit(c, h, iid, review) == cid


def test_target_selection_rejects_stale_deleted_and_other_source_targets(paired):
    from datetime import datetime, timezone
    c, h, _ = paired
    original, cid, saved = orphan(c, h)
    candidate = detail(c, h)["targets"][0]
    iid, _ = submit(c, h, [*ROWS, ("user", "Later question"), ("assistant", "Next")])
    url = f"{EXT}/imports/{iid}/target"
    assert c.post(url, headers=h, json={"target": original, "proof": candidate["proof"]}).status_code == 409
    from app.models.import_record import ImportRecord
    with auth_middleware.SessionLocal() as db:
        record = db.get(ImportRecord, uuid.UUID(saved))
        summary = dict(record.analysis_summary)
        record.analysis_summary = {k: v for k, v in summary.items() if k != "extension_device"}
        db.commit()
    assert detail(c, h)["targets"] == []  # Untrusted imported SourceRefs are not sufficient evidence.
    assert c.post(url, headers=h, json={"target": cid, "proof": candidate["proof"]}).status_code == 409
    with auth_middleware.SessionLocal() as db:
        db.get(ImportRecord, uuid.UUID(saved)).analysis_summary = summary
        db.commit()
    with auth_middleware.SessionLocal() as db:
        db.get(Conversation, uuid.UUID(cid)).deleted_at = datetime.now(timezone.utc)
        db.commit()
    assert c.post(url, headers=h, json={"target": cid, "proof": candidate["proof"]}).status_code == 409
    assert detail(c, h)["targets"] == []


def test_target_deleted_after_selection_cannot_be_recreated_by_commit(paired):
    from datetime import datetime, timezone
    c, h, _ = paired
    _, cid, _ = orphan(c, h)
    candidate = detail(c, h)["targets"][0]
    iid, _ = submit(c, h, [*ROWS, ("user", "Later question"), ("assistant", "Next")])
    selected = c.post(f"{EXT}/imports/{iid}/target", headers=h, json={"target": cid, "proof": candidate["proof"]})
    assert selected.status_code == 200
    review = selected.json()["review"]
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={"receipt": review["receipt"]}).status_code == 202
    with auth_middleware.SessionLocal() as db:
        db.get(Conversation, uuid.UUID(cid)).deleted_at = datetime.now(timezone.utc)
        db.commit()
    run_queued(iid)
    assert c.get(f"{EXT}/imports/{iid}", headers=h).json()["status"] == "failed"
    assert detail(c, h)["conversation_id"] is None


def test_multiple_copies_remain_ambiguous_until_one_is_chosen_without_duplicate_writes(paired):
    c, h, _ = paired
    _, first, _ = orphan(c, h)
    rows = [*ROWS, ("user", "Later question")]
    iid, review = submit(c, h, rows)
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={"receipt": review["receipt"], "separate": True}).status_code == 202
    run_queued(iid)
    second = c.get(f"{EXT}/imports/{iid}", headers=h).json()["conversation_id"]
    status = detail(c, h)
    assert status["conversation_id"] is None and status["matches"] == 2 and {t["id"] for t in status["targets"]} == {first, second}
    choice = next(t for t in status["targets"] if t["id"] == second)
    iid, review = submit(c, h, rows)
    assert review["action"] == "conflict" and len(review["targets"]) == 2
    selected = c.post(f"{EXT}/imports/{iid}/target", headers=h, json={"target": second, "proof": choice["proof"]})
    assert selected.status_code == 200 and selected.json()["review"]["action"] == "unchanged"
    assert commit(c, h, iid, selected.json()["review"]) == second
    assert detail(c, h)["conversation_id"] == second
    with auth_middleware.SessionLocal() as db:
        assert db.get(Conversation, uuid.UUID(first)).message_count == 4
        assert db.get(Conversation, uuid.UUID(second)).message_count == 4


def test_stale_choice_remains_actionable_and_separate_copy_requires_a_new_decision(paired):
    from datetime import datetime, timezone
    c, h, _ = paired
    _, cid, _ = orphan(c, h)
    choice = detail(c, h)["targets"][0]
    iid, _ = submit(c, h, [*ROWS, ("user", "Later question"), ("assistant", "Next")])
    selected = c.post(f"{EXT}/imports/{iid}/target", headers=h, json={"target": cid, "proof": choice["proof"]})
    assert selected.status_code == 200
    old = selected.json()["review"]["receipt"]
    with auth_middleware.SessionLocal() as db:
        db.get(Conversation, uuid.UUID(cid)).deleted_at = datetime.now(timezone.utc)
        db.commit()
    current = c.get(f"{EXT}/imports/{iid}", headers=h)
    assert current.status_code == 200
    review = current.json()["review"]
    assert review["reason"] == "update_target_changed" and review["receipt"] != old
    url = f"{EXT}/imports/{iid}/commit"
    assert c.post(url, headers=h, json={"receipt": old}).status_code == 409
    assert c.post(url, headers=h, json={"receipt": review["receipt"], "separate": True}).status_code == 202
    run_queued(iid)
    result = c.get(f"{EXT}/imports/{iid}", headers=h).json()
    assert result["status"] == "committed" and result["conversation_id"] != cid
    assert result["result"]["action"] == "separate_copy"
