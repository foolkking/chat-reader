"""Synthetic edits through the owner Reader and existing live Share routes."""
import uuid

import pytest

from app.core import auth_middleware
from app.core.config import get_settings
from app.models.conversation import Conversation
from app.models.message import Message, STANDALONE_ANSWER
from app.models.message_version import MessageVersion
from app.services.editing.message_edit_service import MessageEditError, restore_soft_deleted_message
from background_job_test_utils import process_queued_jobs
from test_attachment_upload_api import _create_session, _upload
from test_auth import auth_client as auth_client, owner_login
from test_selective_append import ROWS, contents, endpoint, review, run, stage, target


@pytest.fixture
def client(auth_client, tmp_path, monkeypatch):
    for kind in ("IMPORT", "ASSET", "EXPORT", "OFFLINE"):
        monkeypatch.setenv(kind + "_STORAGE_DIR", str(tmp_path / kind))
    monkeypatch.setenv("IMPORT_COMMIT_INLINE", "false")
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()
    assert owner_login(auth_client).status_code == 200
    return auth_client


def _insert(client, cid, anchor, *messages, position="after"):
    response = client.post(f"/api/conversations/{cid}/messages/insert", json={
        "anchor_message_id": str(anchor), "position": position,
        "mode": "pair" if len(messages) == 2 else "single",
        "messages": [{"role": role, "content_markdown": body} for role, body in messages],
    })
    assert response.status_code == 201
    return response.json()["messages"]


def _readers(client, cid):
    owner = f"/api/conversations/{cid}"
    shared = client.post(owner + "/shares", json={"scope": "conversation", "content_mode": "live"})
    assert shared.status_code == 200
    return owner, "/api/shared/" + shared.json()["token"]


def _turn(client, url, anchor):
    response = client.get(url + "/reader-turn", params={"anchor_message_id": str(anchor)})
    assert response.status_code == 200
    return response.json()


def _drain(client):
    for job_id in process_queued_jobs():
        assert client.get(f"/api/tasks/{job_id}").json()["status"] == "committed"


def _split(client, cid, **plan):
    url = f"/api/conversations/{cid}/split-workspace"
    assert client.post(url + "/preview", json=plan).status_code == 200
    result = client.post(url + "/requests", json=plan, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert result.status_code == 200
    return [item["conversation_id"] for item in result.json()["conversations"]]


def _two_answers(client):
    cid = target(client)
    first = contents(cid)[-1].id
    second = _insert(client, cid, first, ("assistant", "Second answer"))[0]["id"]
    session = _create_session(client, cid)
    files = [_upload(client, session["id"], name + ".md", name.encode()) for name in ("alpha", "beta")]
    promoted = client.post(f"/api/conversations/{cid}/attachments", json={
        "upload_item_ids": [item["id"] for item in files],
    })
    assert promoted.status_code == 201
    assets = {item["original_filename"]: item["id"] for item in promoted.json()["items"]}
    return cid, first, second, assets["alpha.md"], assets["beta.md"]


def _occurrences(client, url, anchor):
    return [
        occurrence
        for item in _turn(client, url, anchor)["items"]
        for block in item["render_blocks"]
        for occurrence in block["data"].get("attachmentOccurrences", [])
    ]


def test_organize_preserves_repeated_references_and_version_local_keys(client):
    cid, first, second, a, b = _two_answers(client)
    for mid, ids in [(first, [a, b]), (second, [b, a])]:
        text = " ".join(f"[file](cr-asset://{aid})" for aid in ids)
        if mid == first:
            text = f"```md\n[literal](cr-asset://{b})\n```\n\n" + text
        result = client.patch(f"/api/messages/{mid}", json={
            "content_markdown": text,
            "attachment_occurrences": [
                {"attachment_id": aid, "occurrence_key": f"local-{i}", "display_order": i,
                 "alt_text": f"reference {i}"} for i, aid in enumerate(ids)
            ],
        })
        assert result.status_code == 200
    _drain(client)
    owner, shared = _readers(client, cid)
    before = contents(cid)
    for url in (owner, shared):
        assert [o["attachmentId"] for o in _occurrences(client, url, first)] == [a, b, b, a]
    plan = client.get(owner + "/organize").json()
    result = client.post(owner + "/organize", json={"edition": plan["edition"]})
    assert result.status_code == 200
    _drain(client)
    for url in (owner, shared):
        turn = _turn(client, url, first)
        assert [item["id"] for item in turn["items"]] == [str(before[0].id), str(first)]
        assert turn["items"][1]["current_version"]["display_text"] == "\n\n".join(
            row.display_text for row in before[1:]
        )
        links = _occurrences(client, url, first)
        assert [o["attachmentId"] for o in links] == [a, b, b, a]
        assert [o["displayOrder"] for o in links] == [0, 1, 2, 3]
        assert [o["alt"] for o in links] == ["reference 0", "reference 1"] * 2
        assert len({o["occurrenceKey"] for o in links}) == 4
        assert [client.get(o["contentUrl"]).content for o in links] == [b"alpha", b"beta", b"beta", b"alpha"]
    # The paged fallback must render every reference with the same share scope.
    for block in _turn(client, shared, first)["items"][1]["render_blocks"]:
        page = client.get(f"{shared}/messages/{first}/blocks",
                          params={"start": block["block_index"], "limit": 1})
        assert page.status_code == 200
        assert page.json() == [block]
    assert all(o["contentUrl"].startswith(shared + "/attachments/") for o in _occurrences(client, shared, first))


@pytest.mark.parametrize("unsafe", ["open_fence", "swapped_definitions"])
def test_organize_rolls_back_all_groups_if_reference_sequence_changes(client, unsafe):
    cid, first, second, a, b = _two_answers(client)
    _insert(client, cid, contents(cid)[0].id, ("user", "Earlier question"), position="before")
    if unsafe == "open_fence":
        left = "```python\nprint(1)"
        right = f"Second\n\n[file](cr-asset://{a})"
        expected = [a]
    else:
        # Resolving both messages as one document swaps the two targets without
        # changing the set of attachment IDs or either occurrence count.
        left = f"[one]: cr-asset://{b}\n[two]: cr-asset://{a}"
        right = f"[x][one] [y][two]\n\n[one]: cr-asset://{a}\n[two]: cr-asset://{b}"
        expected = [a, b]
    for mid, text in [(first, left), (second, right)]:
        assert client.patch(f"/api/messages/{mid}", json={"content_markdown": text}).status_code == 200
    _drain(client)
    owner, shared = _readers(client, cid)
    before = contents(cid)
    revision = client.get(owner).json()["offline_revision"]
    with auth_middleware.SessionLocal() as db:
        versions = db.query(MessageVersion).count()
    plan = client.get(owner + "/organize").json()
    assert plan["groups"] == 2
    for url in (owner, shared):
        assert [o["attachmentId"] for o in _occurrences(client, url, second)] == expected
    result = client.post(owner + "/organize", json={"edition": plan["edition"]})
    assert result.status_code == 422
    assert result.json()["detail"]["code"] == "attachment_integrity_invalid"
    assert "order" in result.json()["detail"]["message"].lower()
    assert contents(cid) == before
    assert client.get(owner).json()["offline_revision"] == revision
    assert client.get(owner + "/organize").json() == plan
    assert not process_queued_jobs()
    with auth_middleware.SessionLocal() as db:
        assert db.query(MessageVersion).count() == versions
    for url in (owner, shared):
        assert [o["attachmentId"] for o in _occurrences(client, url, second)] == expected
    download = client.get(f"{shared}/attachments/{a}/content")
    assert download.status_code == 200 and download.content == b"alpha"


@pytest.mark.parametrize("source", ["manual", "range_copy", "opaque"])
def test_undo_restores_exact_order_and_last_turn(client, source):
    cid = target(client)
    _insert(client, cid, contents(cid)[-1].id, ("user", "Second question"), ("assistant", "Second answer"))
    _drain(client)
    if source == "range_copy":
        cid, = _split(client, cid, mode=source, start_message_id=str(contents(cid)[0].id))
    elif source == "opaque":
        with auth_middleware.SessionLocal() as db:
            for i, row in enumerate(contents(cid)):
                db.get(Message, row.id).order_key = f"import-part-{i}-entry"
            db.commit()
    before = contents(cid)
    readers = _readers(client, cid)
    last = before[-1].id
    deleted = client.delete(f"/api/messages/{last}")
    assert deleted.status_code == 200
    restored = client.post(f"/api/messages/{last}/restore", params={
        "expected_offline_revision": deleted.json()["conversation_revision"],
    })
    assert restored.status_code == 200
    _drain(client)
    assert contents(cid) == before
    for url in readers:
        turn = _turn(client, url, last)
        assert [item["id"] for item in turn["items"]] == [str(row.id) for row in before[-2:]]
        assert turn["start_offset"] == 2 and turn["next_anchor_message_id"] is None
        assert [item["turn_index"] for item in turn["items"]] == [2, 2]


def test_undo_rechecks_revision_and_refuses_an_occupied_position(client):
    cid = target(client)
    first, last = contents(cid)
    readers = _readers(client, cid)
    deleted = client.delete(f"/api/messages/{last.id}")
    assert deleted.status_code == 200
    with auth_middleware.SessionLocal() as stale:
        conversation = stale.get(Conversation, uuid.UUID(cid))
        revision = conversation.offline_revision
        inserted = _insert(client, cid, first.id, ("assistant", "Replacement"))[0]
        assert inserted["order_key"] == last.order_key
        with pytest.raises(MessageEditError) as conflict:
            restore_soft_deleted_message(stale, last.id, expected_offline_revision=revision)
        assert conflict.value.status_code == 409
        stale.rollback()
    _drain(client)
    before = contents(cid)
    revision = client.get(readers[0]).json()["offline_revision"]
    restored = client.post(f"/api/messages/{last.id}/restore")
    assert restored.status_code == 409
    assert restored.json()["detail"]["code"] == "message_order_conflict"
    assert contents(cid) == before
    assert client.get(readers[0]).json()["offline_revision"] == revision
    for url in readers:
        turn = _turn(client, url, first.id)
        assert [item["id"] for item in turn["items"]] == [str(first.id), inserted["id"]]


def test_split_copies_standalone_answer_and_named_author(client):
    cid = target(client)
    rows = ROWS + [("user", "Omitted question"), ("assistant", "Independent reply")]
    iid, fields = stage(client, cid, rows)
    chosen = {**fields, "indexes": [0, 4]}
    approved = {**chosen, "receipt": review(client, iid, chosen)["receipt"]}
    assert client.post(endpoint(iid, "confirm"), json=approved).status_code == 202
    run(iid)
    assert client.post(endpoint(iid, "confirm"), json=approved).json()["result"]["added"] == 2
    with auth_middleware.SessionLocal() as db:
        db.get(Message, contents(cid)[-2].id).author_label = "Synthetic author"
        db.commit()
    original = contents(cid)
    question, answer = original[-2:]
    assert answer.author_label == STANDALONE_ANSWER
    for plan in [
        dict(mode="range_copy", start_message_id=str(question.id), end_message_id=str(answer.id)),
        dict(mode="discrete_copy", message_ids=[str(answer.id), str(question.id)]),
        dict(mode="boundary_copy", boundary_message_id=str(original[1].id)),
    ]:
        copy = _split(client, cid, **plan)[-1]
        prompt, reply = contents(copy)
        assert (prompt.author_label, reply.author_label) == ("Synthetic author", STANDALONE_ANSWER)
        for url in _readers(client, copy):
            turn = _turn(client, url, reply.id)
            assert [(m["id"], m["standalone_answer"]) for m in turn["items"]] == [(str(reply.id), True)]
            assert turn["previous_anchor_message_id"] == str(prompt.id)
            assert _turn(client, url, prompt.id)["next_anchor_message_id"] == str(reply.id)
    assert contents(cid) == original

    # Selecting just the two ordinary answers drops both prompts. The Reader
    # then relies on their original turn boundaries, not on the role alone.
    detached = target(client)
    first = contents(detached)[1]
    _, second = _insert(client, detached, first.id, ("user", "Another question"), ("assistant", "Another reply"))
    answers, = _split(client, detached, mode="discrete_copy", message_ids=[str(first.id), second["id"]])
    left, right = contents(answers)
    with auth_middleware.SessionLocal() as db:
        assert db.get(Conversation, uuid.UUID(answers)).turn_count == 2
    for url in _readers(client, answers):
        assert [m["id"] for m in _turn(client, url, left.id)["items"]] == [str(left.id)]
        assert _turn(client, url, right.id)["previous_anchor_message_id"] == str(left.id)
