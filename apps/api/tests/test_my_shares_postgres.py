import hashlib
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy.orm import Session

from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.share import Share
from app.models.user import User
from app.schemas.share import ShareCreate, ShareUpdate
from app.services.ownership import OwnershipScope
from app.services.sharing.share_service import ShareError, create_share, list_owned_shares, revoke_share, share_settings_revision, update_share
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_selective_append_postgres import pg_client  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1", reason="requires disposable PostgreSQL")


def test_concurrent_share_revocation_and_owner_query(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        user = User(normalized_email="share-concurrency@example.test")
        other = User(normalized_email="share-other@example.test")
        db.add_all([user, other]); db.flush()
        source = Conversation(owner_user_id=user.id, title="Synthetic", display_title="Synthetic", source_type="test", source_profile="test", parser_version="test")
        db.add(source); db.flush()
        scope, other_scope = OwnershipScope(user.id), OwnershipScope(other.id)
        share = create_share(db, source.id, ShareCreate(), scope).share
        share_id = share.id
        db.commit()
    barrier = Barrier(2)

    def revoke(_):
        with Session(engine) as db:
            barrier.wait(timeout=10)
            revoked = revoke_share(db, share_id, scope)
            db.commit()
            return revoked.revoked_at

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(revoke, range(2)))
    assert results[0] == results[1]
    with Session(engine) as db:
        assert db.query(Share).filter(Share.revoked_at.is_not(None)).count() == 1
        assert db.query(ConversationEvent).filter(ConversationEvent.event_type == "share_revoked").count() == 1
        assert list_owned_shares(db, scope, status="revoked").total == 1
        assert list_owned_shares(db, other_scope).total == 0
        with pytest.raises(ShareError) as failure:
            update_share(db, share_id, ShareUpdate(title="Cannot revive"), scope)
        assert failure.value.status_code == 410


def test_concurrent_settings_edits_compare_after_row_lock_and_refresh_cached_share(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        user = User(normalized_email="share-settings-concurrency@example.test")
        db.add(user); db.flush()
        source = Conversation(owner_user_id=user.id, title="Synthetic", display_title="Synthetic", source_type="test", source_profile="test", parser_version="test")
        db.add(source); db.flush()
        scope = OwnershipScope(user.id)
        share = create_share(db, source.id, ShareCreate(), scope).share
        share_id, revision = share.id, share_settings_revision(share)
        db.commit()
    barrier = Barrier(2)

    def edit(index):
        with Session(engine) as db:
            cached = db.get(Share, share_id)
            assert cached.title is None
            barrier.wait(timeout=10)
            try:
                result = update_share(db, share_id, ShareUpdate(base_revision=revision, title=f"Writer {index}", include_annotations=bool(index)), scope)
                db.commit()
                return ("saved", result.title, result.include_annotations)
            except ShareError as error:
                db.rollback()
                assert error.status_code == 409 and error.code == "SHARE_SETTINGS_CHANGED"
                return ("conflict", None, None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(edit, range(2)))
    assert sorted(result[0] for result in results) == ["conflict", "saved"]
    saved = next(result for result in results if result[0] == "saved")
    with Session(engine) as db:
        latest = db.get(Share, share_id)
        assert (latest.title, latest.include_annotations) == saved[1:]
        assert db.query(ConversationEvent).filter(ConversationEvent.event_type == "share_updated").count() == 1


def _conversation_with_messages(pg_client, size):
    from sqlalchemy import select, text
    from app.models.message import Message
    from test_selective_append import target

    client, factory = pg_client
    cid = uuid.UUID(target(client))
    with factory() as db:
        # Keep the real opening turn and add independent version rows for later
        # messages. These must be distinct ids, not a repeated-id request.
        db.execute(text("""
            WITH added AS (
                INSERT INTO messages (id, conversation_id, role, order_key, turn_index, created_in_system_at,
                    current_version_id, is_deleted, created_by, source_type, block_count, char_count, is_heavy)
                SELECT gen_random_uuid(), :cid, CASE WHEN n%2=1 THEN 'user' ELSE 'assistant' END,
                    'z' || lpad(n::text, 6, '0'), (n+1)/2 + 1, now(), gen_random_uuid(),
                    false, 'manual', 'manual', 0, 1, false FROM generate_series(1,:extra) n
                RETURNING id, current_version_id
            )
            INSERT INTO message_versions (id,message_id,version_number,plain_text,display_text,blocks,
                edit_type,created_at,created_by,content_hash,normalizer_version,markdown_parser_version,
                block_builder_version,search_document_version)
            SELECT current_version_id,id,1,'x','x','[]','manual',now(),'manual',:digest,
                'legacy-v1','legacy-v1','legacy-v1','legacy-v1' FROM added
        """), {"cid": cid, "extra": size - 2, "digest": hashlib.sha256(b"x").hexdigest()})
        ids = [str(i) for i in db.scalars(select(Message.id).where(
            Message.conversation_id == cid).order_by(Message.order_key))]
        assert len(ids) == size
        conversation = db.get(Conversation, cid)
        conversation.message_count = len(ids)
        conversation.turn_count = (size + 1) // 2
        db.commit()
    return cid, ids


def test_large_share_scope_survives_preview_public_reads_and_attachment_checks(pg_client):
    client, factory = pg_client
    cid, ids = _conversation_with_messages(pg_client, 65537)
    path = f"/api/conversations/{cid}/shares"
    body = {"scope": "selected_messages", "selected_message_ids": ids, "include_annotations": True}
    assert client.put("/api/admin/features", json={"maximum_share_selected_count": 65536}).status_code == 200
    assert client.post(path + "/preview", json=body).status_code == 422
    assert client.put("/api/admin/features", json={"maximum_share_selected_count": len(ids)}).status_code == 200
    preview = client.post(path + "/preview", json=body)
    assert preview.status_code == 200
    assert preview.json()["message_count"] == len(ids)
    assert preview.json()["sampled_turn"] and preview.json()["toc"]["total"] == 0
    created = client.post(path, json=body)
    assert created.status_code == 200
    shared = f"/api/shared/{created.json()['token']}"
    assert client.get(shared).json()["message_count"] == len(ids)
    assert client.get(shared + "/reader-turn", params={"anchor_message_id": ids[0]}).status_code == 200
    assert client.get(shared + "/toc").json()["total"] == 0
    assert client.get(shared + "/annotations").json() == []
    assert client.get(shared + f"/attachments/{uuid.uuid4()}").status_code == 404
    assert client.post(path, json={**body, "selected_message_ids": [*ids[:-1], str(uuid.uuid4())]}).status_code == 400
    with factory() as db:
        assert db.query(Share).count() == 1


def test_selection_does_not_publish_omitted_first_question_or_full_totals(pg_client):
    from sqlalchemy import select
    from app.models.message import Message
    from app.models.share_snapshot import ShareSnapshot
    from test_edit_copy_integrity import _insert

    client, factory = pg_client
    response = client.post("/api/conversations", json={"title": "Synthetic", "messages": [
        {"role": role, "content_markdown": body} for role, body in (
            ("user", "unselected opening"), ("assistant", "not shared"))]})
    assert response.status_code == 201
    cid = uuid.UUID(response.json()["conversation"]["id"])
    with factory() as db:
        end = db.scalar(select(Message.id).where(Message.conversation_id == cid).order_by(Message.order_key.desc()))
    _insert(client, cid, end, ("user", "selected question"), ("assistant", "selected answer"))
    with factory() as db:
        ids = [str(i) for i in db.scalars(select(Message.id).where(
            Message.conversation_id == cid).order_by(Message.order_key))]
        assert db.get(Conversation, cid).first_user_message == "unselected opening"

    def check(response):
        assert response.status_code == 200
        assert "unselected opening" not in response.text
        data = response.json()
        for counts in (data, data["conversation"]):
            assert (counts["message_count"], counts["turn_count"]) == (2, 1)

    path = f"/api/conversations/{cid}/shares"
    for mode in ("live", "frozen"):
        body = {"scope": "selected_messages", "selected_message_ids": ids[2:], "content_mode": mode}
        check(client.post(path + "/preview", json=body))
        created = client.post(path, json=body)
        assert created.status_code == 200
        shared = f"/api/shared/{created.json()['token']}"
        check(client.get(shared))
        assert client.get(shared + f"/messages/{ids[0]}/blocks").status_code == 404
        if mode == "frozen":
            with factory() as db:
                snapshot = db.get(ShareSnapshot, uuid.UUID(created.json()["id"]))
                assert snapshot.conversation["first_user_message"] is None
                snapshot.conversation = {**snapshot.conversation, "first_user_message": "unselected opening",
                                         "message_count": 4, "turn_count": 2}
                db.commit()
            check(client.get(shared))


def test_frozen_share_batches_versions_and_blocks_and_rolls_back_missing_content(pg_client):
    from sqlalchemy import event, select, text
    from app.models.message import Message
    from app.models.share_snapshot import ShareSnapshot

    client, factory = pg_client
    cid, ids = _conversation_with_messages(pg_client, 1025)
    with factory() as db:
        engine = db.get_bind()
        db.execute(text("""
            INSERT INTO render_blocks (id,message_version_id,block_index,block_type,plain_text,data,
                char_count,collapsed_by_default,render_priority)
            SELECT gen_random_uuid(),current_version_id,n,'paragraph',n::text,'{}',1,false,0
            FROM messages CROSS JOIN generate_series(1,0,-1) n
            WHERE conversation_id=:cid AND order_key LIKE 'z%'
        """), {"cid": cid})
        db.execute(text("UPDATE messages SET block_count=2 WHERE conversation_id=:cid AND order_key LIKE 'z%'"),
                   {"cid": cid})
        versions = list(db.scalars(select(Message.current_version_id).where(
            Message.conversation_id == cid).order_by(Message.order_key)))
        db.commit()
    reads = 0

    def count_reads(conn, cursor, statement, parameters, context, executemany):
        nonlocal reads
        if statement.lstrip().upper().startswith("SELECT"):
            reads += 1

    path = f"/api/conversations/{cid}/shares"
    event.listen(engine, "before_cursor_execute", count_reads)
    try:
        created = client.post(path, json={"content_mode": "frozen"})
    finally:
        event.remove(engine, "before_cursor_execute", count_reads)
    assert created.status_code == 200
    with factory() as db:
        snapshot = db.get(ShareSnapshot, uuid.UUID(created.json()["id"]))
        assert (snapshot.message_count, snapshot.turn_count) == (1025, 513)
        assert [item["id"] for item in snapshot.messages] == ids
        assert [item["current_version"]["id"] for item in snapshot.messages] == list(map(str, versions))
        for item in snapshot.messages[2:]:
            assert item["current_version"]["display_text"] == "x"
            assert [(b["block_index"], b["plain_text"]) for b in item["render_blocks"]] == [(0, "0"), (1, "1")]
        db.get(Message, uuid.UUID(ids[-1])).current_version_id = None
        db.commit()
    assert client.post(path, json={"content_mode": "frozen"}).status_code == 409
    with factory() as db:
        assert db.query(Share).count() == db.query(ShareSnapshot).count() == 1
    # Allow policy, access and accounting queries, but no per-message version or block lookups.
    assert reads < 80
