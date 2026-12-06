"""Keep the actual Reader edition; advance only the independent source cursor."""
import uuid

import pytest
from sqlalchemy import select

from app.core import auth_middleware
from app.models.attachment import Attachment
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.reader_extension import ExtensionSource
from app.services.editing.message_edit_service import (
    edit_message, insert_manual_messages, soft_delete_message, split_message,
)
from test_reader_extension import EXT, ROWS, auth_client, paired, submit, commit  # noqa: F401


def edition(db, cid):
    return list(db.execute(select(Message.id, Message.order_key, Message.current_version_id,
        Message.is_deleted, MessageVersion.display_text).join(MessageVersion,
        Message.current_version_id == MessageVersion.id).where(Message.conversation_id == cid)
        .order_by(Message.order_key)))


@pytest.mark.parametrize("operation", ["edit", "delete", "delete-tail", "delete-all", "split", "insert", "organize"])
def test_local_edition_survives_tail_update_and_repeat(paired, operation):
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    cid = uuid.UUID(commit(c, h, iid, review))
    with auth_middleware.SessionLocal() as db:
        rows = db.scalars(select(Message).where(Message.conversation_id == cid).order_by(Message.order_key)).all()
        if operation == "edit":
            edit_message(db, rows[0].id, "My corrected question")
        elif operation == "delete":
            soft_delete_message(db, rows[0].id)
        elif operation == "delete-tail":
            soft_delete_message(db, rows[-1].id)
        elif operation == "delete-all":
            for row in rows:
                soft_delete_message(db, row.id)
        elif operation == "split":
            split_message(db, rows[0].id, 2)
        elif operation == "insert":
            insert_manual_messages(db, conversation_id=cid, anchor_message_id=rows[-1].id,
                position="after", mode="single", messages=[("assistant", "My extra local paragraph")])
        else:
            from app.services.editing.organize_conversation import organize
            from app.services.ownership import OwnershipScope
            scope = OwnershipScope(owner_user_id=db.get(Conversation, cid).owner_user_id)
            preview = organize(db, cid, scope)
            organize(db, cid, scope, preview["edition"])
        db.commit()
        before = edition(db, cid)
        source_before = db.query(ExtensionSource).filter_by(conversation_id=cid).one().source_digest

    state = c.post(EXT + "/sources/status", headers=h, json={
        "source_id": "synthetic-conversation", "source_details": True}).json()
    assert state["can_update"] is True and state["intact"] is False
    assert state["source_digest"] == source_before
    iid, review = submit(c, h, ROWS)
    assert review["action"] == "unchanged"
    assert commit(c, h, iid, review) == str(cid)
    newer = [*ROWS, ("user", "New source question"), ("assistant", "New source answer")]
    iid, review = submit(c, h, newer)
    assert review["action"] == "append", review
    assert commit(c, h, iid, review) == str(cid)
    result = c.get(f"{EXT}/imports/{iid}", headers=h).json()["result"]
    assert result["added_messages"] == 2
    with auth_middleware.SessionLocal() as db:
        after = edition(db, cid)
        assert {r[0]: tuple(r) for r in after if r[0] in {b[0] for b in before}} == {r[0]: tuple(r) for r in before}
        active = [r for r in after if not r.is_deleted]
        assert [r.display_text for r in active[-2:]] == ["New source question", "New source answer"]
        assert db.get(Conversation, cid).message_count == len(active)
        assert db.query(ExtensionSource).filter_by(conversation_id=cid).one().message_count == len(newer)
        assert db.query(Conversation).count() == 1
        assert db.query(Attachment).filter_by(conversation_id=cid).count() == 1
    iid, review = submit(c, h, newer)
    assert review["action"] == "unchanged"
    assert commit(c, h, iid, review) == str(cid)
    with auth_middleware.SessionLocal() as db:
        assert edition(db, cid) == after


def test_local_edit_between_preview_and_commit_does_not_overwrite_or_copy(paired):
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    cid = uuid.UUID(commit(c, h, iid, review))
    iid, review = submit(c, h, [*ROWS, ("user", "Continue")])
    with auth_middleware.SessionLocal() as db:
        first = db.scalars(select(Message).where(Message.conversation_id == cid).order_by(Message.order_key)).first()
        edit_message(db, first.id, "Edited after preview")
        db.commit()
        before = edition(db, cid)
    assert commit(c, h, iid, review) == str(cid)
    with auth_middleware.SessionLocal() as db:
        assert edition(db, cid)[:len(before)] == before


def test_source_edit_is_still_a_conflict_even_when_reader_is_edited(paired):
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    cid = uuid.UUID(commit(c, h, iid, review))
    with auth_middleware.SessionLocal() as db:
        first = db.scalars(select(Message).where(Message.conversation_id == cid).order_by(Message.order_key)).first()
        edit_message(db, first.id, "Keep my local version")
        db.commit()
    _, review = submit(c, h, [("user", "Different source question"), *ROWS[1:], ("user", "Continue")])
    assert review["action"] == "conflict" and review["reason"] == "source_changed"


@pytest.mark.parametrize("remove", [False, True])
def test_selectively_appended_suffix_is_not_duplicated_or_resurrected(paired, remove):
    from test_selective_append import stage, review as selection_review, endpoint, run
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    cid = commit(c, h, iid, review)
    newer = [*ROWS, ("user", "Already selected question"), ("assistant", "Already selected answer")]
    selected, fields = stage(c, cid, newer, device=h)
    fields["indexes"] = [3, 4]
    decision = selection_review(c, selected, fields)
    assert c.post(endpoint(selected, "confirm"), json={**fields, "receipt": decision["receipt"]}).status_code == 202
    run(selected)
    with auth_middleware.SessionLocal() as db:
        last = db.scalars(select(Message).where(Message.conversation_id == uuid.UUID(cid))
                          .order_by(Message.order_key.desc())).first()
        if remove:
            soft_delete_message(db, last.id)
        else:
            edit_message(db, last.id, "Locally edited selected answer")
        db.commit()
        before = edition(db, uuid.UUID(cid))
    iid, review = submit(c, h, newer)
    assert review["action"] == "append"
    assert commit(c, h, iid, review) == cid
    result = c.get(f"{EXT}/imports/{iid}", headers=h).json()["result"]
    assert result["added_messages"] == 0 and result["action"] == "unchanged"
    with auth_middleware.SessionLocal() as db:
        assert edition(db, uuid.UUID(cid)) == before
        assert db.query(ExtensionSource).filter_by(conversation_id=uuid.UUID(cid)).one().message_count == 5
    iid, review = submit(c, h, [*newer, ("user", "Next source question")])
    assert commit(c, h, iid, review) == cid
    assert c.get(f"{EXT}/imports/{iid}", headers=h).json()["result"]["added_messages"] == 1


@pytest.mark.parametrize("operation", ["rename", "delete", "replace"])
def test_new_source_links_do_not_use_a_local_asset_replacement(paired, operation):
    from datetime import datetime, timezone
    from app.models.attachment import AssetObject, MessageVersionAttachment
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    cid = uuid.UUID(commit(c, h, iid, review))
    with auth_middleware.SessionLocal() as db:
        attachment = db.query(Attachment).filter_by(conversation_id=cid).one()
        old_id, original_asset = attachment.id, attachment.asset_object_id
        attachment.display_name = "My local name"
        if operation == "delete":
            attachment.deleted_at = datetime.now(timezone.utc)
        if operation == "replace":
            local = AssetObject(sha256="f" * 64, byte_size=10, detected_mime_type="text/plain",
                                storage_backend="local", storage_key="synthetic-local-replacement",
                                status="available", scan_status="clean")
            db.add(local)
            db.flush()
            attachment.asset_object_id = local.id
        db.commit()
        local_asset, local_deleted = attachment.asset_object_id, attachment.deleted_at
    iid, review = submit(c, h, [*ROWS, ("user", "Use the original [report](assets/report.csv)")])
    assert review["action"] == "append"
    assert commit(c, h, iid, review) == str(cid)
    with auth_middleware.SessionLocal() as db:
        old = db.get(Attachment, old_id)
        assert old.display_name == "My local name" and old.asset_object_id == local_asset and old.deleted_at == local_deleted
        last = db.scalar(select(Message).where(Message.conversation_id == cid).order_by(Message.order_key.desc()).limit(1))
        link = db.query(MessageVersionAttachment).filter_by(message_version_id=last.current_version_id).one()
        current = db.get(Attachment, link.attachment_id)
        assert current.asset_object_id == original_asset and current.deleted_at is None
        assert (link.attachment_id == old_id) == (operation == "rename")


def test_answer_after_unrelated_local_question_is_a_standalone_turn(paired):
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    cid = uuid.UUID(commit(c, h, iid, review))
    with auth_middleware.SessionLocal() as db:
        last = db.scalar(select(Message).where(Message.conversation_id == cid).order_by(Message.order_key.desc()).limit(1))
        insert_manual_messages(db, conversation_id=cid, anchor_message_id=last.id, position="after",
                               mode="single", messages=[("user", "Unrelated local question")])
        db.commit()
    iid, review = submit(c, h, [*ROWS, ("assistant", "Answer to the original source question")])
    assert commit(c, h, iid, review) == str(cid)
    with auth_middleware.SessionLocal() as db:
        last = db.scalar(select(Message).where(Message.conversation_id == cid).order_by(Message.order_key.desc()).limit(1))
        assert last.standalone_answer
        last_id = str(last.id)
    turn = c.get(f"/api/conversations/{cid}/reader-turn", params={"anchor_message_id": last_id})
    assert turn.status_code == 200 and [row["id"] for row in turn.json()["items"]] == [last_id]


def test_two_queued_updates_preserve_one_copy_of_new_messages(paired):
    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    cid = commit(c, h, iid, review)
    newer = [*ROWS, ("user", "One new question")]
    first, a = submit(c, h, newer)
    second, b = submit(c, h, newer)
    # Confirm both against the same source generation before either worker runs.
    for iid, decision in [(first, a), (second, b)]:
        assert c.post(f"{EXT}/imports/{iid}/commit", headers=h,
                      json={"receipt": decision["receipt"]}).status_code == 202
    from test_reader_extension import run_queued
    run_queued(first)
    run_queued(second)
    results = [c.get(f"{EXT}/imports/{iid}", headers=h).json() for iid in [first, second]]
    assert all(r["status"] == "committed" and r["conversation_id"] == cid for r in results)
    assert [r["result"]["added_messages"] for r in results] == [1, 0]
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 1 and db.query(Message).filter_by(conversation_id=uuid.UUID(cid)).count() == 4
