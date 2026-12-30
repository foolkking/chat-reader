"""Requires the existing disposable PostgreSQL test harness, never production."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.user import User
from app.services.background_jobs import queue_conversation_merge
from app.services.editing.message_edit_service import MessageEditError, create_manual_conversation
from app.services.ownership import OwnershipScope
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_selective_append import target
from test_selective_append_postgres import pg_client  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1", reason="requires disposable PostgreSQL")


@pytest.mark.parametrize("changed_payload", [False, True])
def test_concurrent_key_admission_is_serial_and_payload_bound(isolated_schema, changed_payload):
    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        user = User(normalized_email="synthetic-merge-admission@example.test")
        db.add(user)
        db.flush()
        owner = user.id
        ids = []
        for title in ("Synthetic first", "Synthetic second"):
            created = create_manual_conversation(
                db, title=title, user_text="Synthetic question", assistant_text="Synthetic answer",
                ownership_scope=OwnershipScope(owner),
            )
            ids.append(created.conversation.id)
        db.commit()
    key, barrier = str(uuid.uuid4()), Barrier(2)

    def admit(index):
        with Session(engine) as db:
            barrier.wait(timeout=10)
            try:
                job = queue_conversation_merge(
                    db, conversation_ids=ids, title=f"Synthetic merge {index if changed_payload else 0}",
                    project_id=None, idempotency_key=key, ownership_scope=OwnershipScope(owner),
                )
                db.commit()
                return "accepted", job.id
            except MessageEditError as error:
                db.rollback()
                return error.code, None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(admit, range(2)))
    if changed_payload:
        assert sorted(result[0] for result in results) == ["MERGE_REQUEST_CONFLICT", "accepted"]
    else:
        assert results[0] == results[1]
    with Session(engine) as db:
        assert db.query(BackgroundJob).filter_by(owner_user_id=owner, job_type="conversation_merge", idempotency_key=key).count() == 1


def _adjacent_answers(pg_client):
    from test_edit_copy_integrity import _insert

    client, factory = pg_client
    cid = uuid.UUID(target(client))
    with factory() as db:
        answer = db.scalar(sa.select(Message.id).where(Message.conversation_id == cid, Message.role == "assistant"))
    inserted = _insert(client, cid, answer, ("assistant", "Second answer"))
    return cid, [str(answer), inserted[0]["id"]]


def test_message_merge_checks_effective_limit_before_writing_and_preserves_history(pg_client):
    from app.models.support_request import UserLimitOverride
    from app.services.background_jobs import claim_next_job, process_background_job

    client, factory = pg_client
    cid, ids = _adjacent_answers(pg_client)
    assert client.put("/api/admin/features", json={"maximum_merge_message_count": 1}).status_code == 200
    organize = f"/api/conversations/{cid}/organize"
    plan = client.get(organize).json()
    assert (plan["groups"], plan["absorbed"], plan["merge_message_limit"]) == (1, 1, 1)
    refused = client.post(organize, json={"edition": plan["edition"]})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "MERGE_MESSAGE_LIMIT"
    body = {"message_ids": ids[::-1]}
    denied = client.post("/api/messages/merge", json=body)
    assert denied.status_code == 422 and denied.json()["detail"]["code"] == "MERGE_MESSAGE_LIMIT"
    with factory() as db:
        source = db.get(Conversation, cid)
        assert source.message_count == 3
        db.add(UserLimitOverride(user_id=source.owner_user_id, merge_message_count=2))
        db.commit()
    assert "merge_message_limit" not in client.get(organize).json()
    accepted = client.post("/api/messages/merge", json=body)
    assert accepted.status_code == 200
    assert accepted.json()["merged_message_ids"] == ids
    with factory() as db:
        source = db.get(Conversation, cid)
        assert source.message_count == 2
        assert list(db.scalars(sa.select(MessageVersion.display_text).where(
            MessageVersion.message_id == uuid.UUID(ids[0])).order_by(MessageVersion.version_number))) == [
                "Original end", "Original end\n\nSecond answer"]
        db.get(UserLimitOverride, source.owner_user_id).merge_message_count = 0
        db.commit()
    other_cid, other = _adjacent_answers(pg_client)
    assert client.post("/api/messages/merge", json={"message_ids": other}).status_code == 200
    path = "/api/conversations/merge"
    request = {"conversation_ids": [str(cid), str(other_cid)]}
    keys = [{"Idempotency-Key": str(uuid.uuid4())} for _ in range(2)]
    jobs = []
    for limit, key in ((0, keys[0]), (3, keys[1]), (4, keys[1])):
        with factory() as db:
            db.get(UserLimitOverride, db.get(Conversation, cid).owner_user_id).merge_message_count = limit
            db.commit()
        response = client.post(path, json=request, headers=key)
        if limit == 3:
            assert response.status_code == 422 and response.json()["detail"]["code"] == "MERGE_MESSAGE_LIMIT"
            replay = client.post(path, json=request, headers=keys[0])
            assert replay.status_code == 202 and replay.json()["job_id"] == str(jobs[0])
            continue
        assert response.status_code == 202
        jobs.append(uuid.UUID(response.json()["job_id"]))
        with factory() as db:
            assert db.get(BackgroundJob, jobs[-1]).payload["accepted_message_limit"] == (limit or None)
    assert len(set(jobs)) == 2
    with factory() as db:
        assert db.query(BackgroundJob).filter_by(job_type="conversation_merge").count() == 2
        db.get(UserLimitOverride, db.get(Conversation, cid).owner_user_id).merge_message_count = 1
        db.commit()
    for _ in range(2):
        with factory() as db:
            job_id = claim_next_job(db, job_type="conversation_merge")
            assert job_id in jobs
            jobs.remove(job_id)
            db.commit()
        process_background_job(job_id, factory)
        task = client.get(f"/api/tasks/{job_id}").json()
        assert task["status"] == "committed"
        with factory() as db:
            merged = db.get(Conversation, uuid.UUID(task["result"]["conversation_id"]))
            assert merged.message_count == 4
            assert list(db.scalars(sa.select(MessageVersion.display_text).join(
                Message, Message.current_version_id == MessageVersion.id
            ).where(Message.conversation_id == merged.id, Message.is_deleted.is_(False))
                .order_by(Message.order_key))) == ["First question", "Original end\n\nSecond answer"] * 2


def test_manual_merge_preserves_partial_share_boundaries_and_remaps_full_selection(pg_client):
    from app.models.share import Share

    client, factory = pg_client
    cid, ids = _adjacent_answers(pg_client)
    path = f"/api/conversations/{cid}/shares"
    selected = {"scope": "selected_messages", "selected_message_ids": ids}
    full = client.post(path, json=selected).json()
    partial = client.post(path, json={**selected, "selected_message_ids": ids[:1]}).json()
    frozen = client.post(path, json={**selected, "selected_message_ids": ids[:1], "content_mode": "frozen"}).json()
    rejected = client.post("/api/messages/merge", json={"message_ids": ids})
    assert rejected.status_code == 409 and rejected.json()["detail"]["code"] == "MERGE_SHARE_SCOPE_CONFLICT"
    assert client.get(f"/api/shared/{full['token']}").json()["message_count"] == 2
    def read_turn(share):
        turn = client.get(f"/api/shared/{share['token']}/reader-turn")
        assert turn.status_code == 200 and "Original end" in turn.text
        return turn.text

    assert "Second answer" not in read_turn(partial)
    assert client.post(f"/api/shares/{partial['id']}/revoke").status_code == 200
    assert client.post("/api/messages/merge", json={"message_ids": ids}).status_code == 200
    with factory() as db:
        assert db.get(Share, uuid.UUID(full["id"])).selected_message_ids == ids[:1]
    assert "Second answer" in read_turn(full)
    assert "Second answer" not in read_turn(frozen)


def test_merge_requires_owned_messages_and_preserves_absorbed_bookmarks(pg_client):
    from app.models.annotation import ConversationAnnotation

    client, factory = pg_client
    cid, ids = _adjacent_answers(pg_client)
    other, foreign = _adjacent_answers(pg_client)
    with factory() as db:
        user = User(normalized_email="other-merge-scope@example.test")
        db.add(user)
        db.flush()
        db.get(Conversation, other).owner_user_id = user.id
        version = db.get(Message, uuid.UUID(ids[1])).current_version_id
        db.commit()
    saved = client.post(f"/api/conversations/{cid}/annotations", json={
        "message_id": ids[1], "message_version_id": str(version), "annotation_type": "bookmark",
        "comment_markdown": "Keep the second answer",
    })
    assert saved.status_code == 201
    for selection in ([ids[0], foreign[0]], foreign):
        assert client.post("/api/messages/merge", json={"message_ids": selection}).status_code == 404
    merged = client.post("/api/messages/merge", json={"message_ids": ids})
    assert merged.status_code == 200
    with factory() as db:
        note = db.get(ConversationAnnotation, uuid.UUID(saved.json()["id"]))
        assert str(note.message_id) == ids[0] and note.start_block_index == 1
        assert str(note.message_version_id) == merged.json()["current_version_id"]
        assert note.anchor_status == "remapped"
        assert db.get(Conversation, other).message_count == 3


def test_large_adjacent_merge_uses_batched_reads_in_source_order(pg_client):
    from app.models.render_block import RenderBlock
    from app.services.import_pipeline.canonical_draft import content_hash

    client, factory = pg_client
    cid = uuid.UUID(target(client))
    assert client.put("/api/admin/features", json={
        "maximum_merge_message_count": 3001, "maximum_message_edit_chars": 0,
    }).status_code == 200
    with factory() as db:
        engine = db.get_bind()
        first = db.scalar(sa.select(Message).where(Message.conversation_id == cid, Message.role == "assistant"))
        ids, texts = [str(first.id)], ["Original end"]
        for start in range(0, 3000, 250):
            messages, versions, blocks = [], [], []
            for index in range(start, start + 250):
                mid, vid = uuid.uuid4(), uuid.uuid4()
                body = f"fragment {index:04d}"
                ids.append(str(mid))
                texts.append(body)
                digest = content_hash(body, "assistant")
                messages.append(dict(id=mid, conversation_id=cid, order_key=f"z{index:06d}", role="assistant",
                                     current_version_id=vid, content_hash=digest, char_count=len(body), block_count=1))
                versions.append(dict(id=vid, message_id=mid, version_number=1, plain_text=body, display_text=body,
                                     edit_type="manual", content_hash=digest))
                blocks.append(dict(message_version_id=vid, block_index=0, block_type="paragraph",
                                   plain_text=body, char_count=len(body)))
            db.execute(sa.insert(Message.__table__), messages)
            db.execute(sa.insert(MessageVersion.__table__), versions)
            db.execute(sa.insert(RenderBlock.__table__), blocks)
        db.get(Conversation, cid).message_count = len(ids) + 1
        db.commit()
    reads = 0

    def count_reads(conn, cursor, statement, parameters, context, executemany):
        nonlocal reads
        if statement.lstrip().upper().startswith("SELECT"):
            reads += 1

    sa.event.listen(engine, "before_cursor_execute", count_reads)
    try:
        merged = client.post("/api/messages/merge", json={"message_ids": ids[::-1], "separator": " | "})
    finally:
        sa.event.remove(engine, "before_cursor_execute", count_reads)
    assert merged.status_code == 200
    assert merged.json()["merged_message_ids"] == ids
    with factory() as db:
        result = db.get(MessageVersion, uuid.UUID(merged.json()["current_version_id"]))
        assert result.display_text == " | ".join(texts)
        assert db.query(Message).filter_by(conversation_id=cid, is_deleted=True).count() == 3000
        assert db.query(MessageVersion).join(Message).filter(Message.conversation_id == cid).count() == 3003
        assert db.get(Conversation, cid).message_count == 2
    # The source attachment graph is still checked in 50-version batches.
    assert reads < 600


def test_large_detach_after_merge_checks_current_references_and_preserves_history(pg_client):
    from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
    from app.models.attachment_public_link import AttachmentPublicLink

    client, factory = pg_client
    cid, answers = _adjacent_answers(pg_client)
    merged = client.post("/api/messages/merge", json={"message_ids": answers})
    assert merged.status_code == 200
    ids = [uuid.uuid4() for _ in range(65_537)]
    with factory() as db:
        obj = AssetObject(sha256="f" * 64, byte_size=1, detected_mime_type="text/plain",
                          storage_key="synthetic-attachment", status="available", scan_status="clean")
        db.add(obj)
        db.flush()
        for start in range(0, len(ids), 500):
            db.execute(sa.insert(Attachment.__table__), [
                dict(id=key, conversation_id=cid, asset_object_id=obj.id, display_name="a.txt",
                     original_filename="a.txt") for key in ids[start:start + 500]
            ])
        db.add(AttachmentPublicLink(attachment_id=ids[0], source_asset_object_id=obj.id))
        question = db.query(Message).filter_by(conversation_id=cid, role="user").one()
        ref = MessageVersionAttachment(message_version_id=question.current_version_id, attachment_id=ids[-1],
                                       placement="after_message")
        db.add(ref)
        db.commit()
        ref_id = ref.id
    path = f"/api/messages/{answers[0]}"
    actions = [{"attachment_id": str(aid), "action": "detach_from_conversation"} for aid in ids]
    payload = {"display_text": "Edited after merge", "removed_attachment_actions": actions,
               "base_version_id": merged.json()["current_version_id"], "operation_id": str(uuid.uuid4())}
    assert client.patch(path, json=payload).status_code == 409
    with factory() as db:
        assert db.query(Attachment).filter_by(status="detached").count() == 0
        assert db.query(AttachmentPublicLink).count() == 1
        assert str(db.get(Message, uuid.UUID(answers[0])).current_version_id) == payload["base_version_id"]
        previous = db.query(MessageVersion).filter_by(message_id=uuid.UUID(answers[0]), version_number=1).one()
        db.get(MessageVersionAttachment, ref_id).message_version_id = previous.id
        db.commit()
    actions[-1]["attachment_id"] = str(uuid.uuid4())
    assert client.patch(path, json=payload).status_code == 422
    actions[-1]["attachment_id"] = str(ids[-1])
    result = client.patch(path, json=payload)
    assert result.status_code == 200
    replay = client.patch(path, json=payload)
    assert replay.status_code == 200 and replay.json()["operation_id"] == payload["operation_id"]
    for key in ("message_id", "previous_version_id", "current_version_id", "version_number", "conversation_revision"):
        assert replay.json()[key] == result.json()[key]
    assert replay.json()["content_hash"] == result.json()["message_version"]["content_hash"]
    with factory() as db:
        assert db.query(Attachment).filter_by(status="detached").count() == len(ids)
        assert db.query(AttachmentPublicLink).count() == 0
        assert db.get(MessageVersionAttachment, ref_id).attachment_id == ids[-1]
        assert db.query(AssetObject).count() == 1
        assert db.query(MessageVersion).filter_by(message_id=uuid.UUID(answers[0])).count() == 3
