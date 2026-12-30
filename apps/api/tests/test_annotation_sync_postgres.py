"""Concurrent sync receipt and notebook writes under real PostgreSQL locks/FKs."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.annotation import AnnotationSyncReceipt, ConversationNotebook
from app.models.conversation import Conversation
from app.models.user import User
from app.schemas.annotation import AnnotationSyncRequest, NotebookPut
from app.services.annotations import AnnotationError, get_notebook, put_notebook, sync_annotations
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_selective_append import target
from test_selective_append_postgres import pg_client  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1", reason="requires disposable PostgreSQL")


def seed(engine, email="sync-test@example.test"):
    with Session(engine) as db:
        user = User(normalized_email=email)
        db.add(user)
        db.flush()
        conversation = Conversation(owner_user_id=user.id, title="Synthetic", display_title="Synthetic",
            source_type="test", source_profile="test", parser_version="test")
        db.add(conversation)
        db.flush()
        subject = str(user.id)
        notebook = get_notebook(db, conversation.id, subject_key=subject)
        db.commit()
        return subject, conversation.id, notebook.id


def operation(conversation_id, notebook_id, title="Synthetic draft"):
    return {"operation_id": str(uuid.uuid4()), "entity_type": "notebook", "entity_id": str(notebook_id),
        "action": "upsert", "conversation_id": str(conversation_id), "base_revision": 1,
        "payload": {"title": title, "blocks": []}}


def test_concurrent_retry_applies_once_and_preserves_receipt(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    subject, conversation_id, notebook_id = seed(engine)
    request = AnnotationSyncRequest.model_validate({"operations": [operation(conversation_id, notebook_id)]})
    barrier = Barrier(2)

    def run(_):
        with Session(engine) as db:
            barrier.wait(timeout=10)
            result = sync_annotations(db, request, subject_key=subject).results[0]
            db.commit()
            return result.status, result.revision

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, range(2)))
    assert sorted(results) == [("applied", 2), ("duplicate", 2)]
    with Session(engine) as db:
        assert db.query(AnnotationSyncReceipt).count() == 1
        assert db.query(ConversationNotebook).count() == 1
        assert db.get(ConversationNotebook, notebook_id).title == "Synthetic draft"
        assert db.get(ConversationNotebook, notebook_id).revision == 2


def test_concurrent_distinct_edits_retain_the_losing_draft_once(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    subject, conversation_id, notebook_id = seed(engine)
    requests = [AnnotationSyncRequest.model_validate({"operations": [operation(conversation_id, notebook_id, f"Draft {i}")]}) for i in range(2)]
    barrier = Barrier(2)

    def run(request):
        with Session(engine) as db:
            # Simulate an entity already loaded before a competing write.
            db.get(ConversationNotebook, notebook_id)
            barrier.wait(timeout=10)
            result = sync_annotations(db, request, subject_key=subject).results[0]
            db.commit()
            return result.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, requests))
    assert sorted(results) == ["applied", "conflict"]
    with Session(engine) as db:
        assert {item.title for item in db.query(ConversationNotebook)} == {"Draft 0", "Draft 1"}
        assert db.query(ConversationNotebook).filter_by(is_conflict=True).count() == 1
        for request in requests:
            assert sync_annotations(db, request, subject_key=subject).results[0].status == "duplicate"
        db.commit()
        assert db.query(ConversationNotebook).count() == 2
        assert db.query(AnnotationSyncReceipt).count() == 2


def test_online_bootstrap_cannot_overwrite_concurrent_edit_with_zero_revision(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    subject, conversation_id, notebook_id = seed(engine)
    barrier = Barrier(2)

    def run(index):
        with Session(engine) as db:
            db.get(ConversationNotebook, notebook_id)
            barrier.wait(timeout=10)
            try:
                result = put_notebook(db, conversation_id, NotebookPut(base_revision=0, title=f"Draft {index}", blocks=[]), subject_key=subject)
                db.commit()
                return result.revision
            except AnnotationError as error:
                db.rollback()
                return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, range(2)))
    assert sorted(results) == [2, 409]
    with Session(engine) as db:
        assert db.get(ConversationNotebook, notebook_id).revision == 2
        assert db.query(ConversationNotebook).count() == 1


@pytest.mark.parametrize("choice", ["local", "server", "merge"])
def test_conflict_resolution_concurrent_retry_and_owner_isolation(isolated_schema, choice):
    engine, migrate = isolated_schema
    migrate("head")
    subject, conversation_id, notebook_id = seed(engine)
    with Session(engine) as db:
        put_notebook(db, conversation_id, NotebookPut(base_revision=1, title="Server", blocks=[]), subject_key=subject)
        conflict = sync_annotations(db, AnnotationSyncRequest.model_validate({"operations": [operation(conversation_id, notebook_id, "Local")]}), subject_key=subject).results[0]
        db.commit()
    op = {"operation_id": str(uuid.uuid4()), "entity_type": "notebook", "entity_id": str(notebook_id),
        "action": "resolve", "conversation_id": str(conversation_id), "base_revision": 2,
        "payload": {"conflict_copy_id": str(conflict.conflict_copy_id), "conflict_revision": 1, "choice": choice,
            "notebook": {"title": "Merged" if choice == "merge" else "Local", "blocks": []}}}
    request = AnnotationSyncRequest.model_validate({"operations": [op]})
    with Session(engine) as db:
        with pytest.raises(AnnotationError) as error:
            sync_annotations(db, request, subject_key=str(uuid.uuid4()))
        assert error.value.status_code == 404
        db.rollback()
        stale = AnnotationSyncRequest.model_validate({"operations": [{**op, "base_revision": 1}]})
        with pytest.raises(AnnotationError) as error:
            sync_annotations(db, stale, subject_key=subject)
        assert error.value.status_code == 409
        db.rollback()
        assert db.get(ConversationNotebook, conflict.conflict_copy_id) is not None
    barrier = Barrier(2)

    def run(_):
        with Session(engine) as db:
            barrier.wait(timeout=10)
            result = sync_annotations(db, request, subject_key=subject).results[0]
            db.commit()
            return result.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(run, range(2))) == ["applied", "duplicate"]
    with Session(engine) as db:
        note = db.get(ConversationNotebook, notebook_id)
        assert note.title == {"local": "Local", "server": "Server", "merge": "Merged"}[choice]
        assert note.revision == (2 if choice == "server" else 3)
        assert db.query(ConversationNotebook).count() == 1
        assert db.query(AnnotationSyncReceipt).count() == 2
        expected = {"local": "Local", "server": "Server", "merge": "Merged"}[choice]
        documents = db.execute(text(
            "SELECT plain_text, search_tsv @@ plainto_tsquery('simple', :needle) AS matches "
            "FROM search_documents WHERE conversation_id = :id AND document_type = 'notebook'"
        ), {"id": conversation_id, "needle": expected}).all()
        assert len(documents) == 1 and documents[0].plain_text == expected and documents[0].matches


def test_new_installation_uses_capacity_without_replacing_existing_limits(isolated_schema):
    from app.models.administration import InstanceFeaturePolicy
    from app.services.feature_policies import seed_new_installation_policy

    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        seed_new_installation_policy(db)
        db.commit()
        policy = db.get(InstanceFeaturePolicy, 1)
        assert policy.storage_quota_enabled
        assert policy.maximum_annotation_chars == policy.maximum_notebook_block_chars == 0
        assert policy.maximum_notebook_blocks == policy.maximum_share_selected_count == 0
        assert policy.maximum_batch_action_count == policy.maximum_message_edit_chars == 0
        assert policy.maximum_merge_message_count == policy.maximum_content_request_mb == 0
        assert policy.maximum_background_tasks == 1
        policy.maximum_annotation_chars = 20_000
        policy.maximum_notebook_block_chars = 50_000
        db.commit()
        seed_new_installation_policy(db)
        db.commit()
        assert policy.maximum_annotation_chars == 20_000 and policy.maximum_notebook_block_chars == 50_000


@pytest.mark.parametrize("kind", ["annotation", "notebook"])
def test_annotation_and_note_sync_limits_rollback_retry_and_old_content(pg_client, kind):
    from app.models.message import Message

    client, factory = pg_client
    cid = target(client)
    with factory() as db:
        answer = db.query(Message).filter_by(conversation_id=uuid.UUID(cid), role="assistant").one()
        anchor = {"message_id": str(answer.id), "message_version_id": str(answer.current_version_id),
                  "annotation_type": "bookmark"}
    length = 20_001 if kind == "annotation" else 50_001
    text_value = "中" * (length - 1) + "完"
    root = f"/api/conversations/{cid}"
    direct = root + ("/annotations" if kind == "annotation" else "/notebook")
    sync = "/api/annotations/sync"

    def configure(count):
        resp = client.put("/api/admin/features", json={
            "maximum_annotation_chars": count, "maximum_notebook_block_chars": count,
        })
        assert resp.status_code == 200

    def saved():
        response = client.get(direct)
        assert response.status_code == 200
        return response.json()

    def check_value():
        result = saved()
        if kind == "annotation":
            assert len(result) == 1 and result[0]["comment_markdown"] == text_value
            return result[0]
        assert result["blocks"][0]["markdown"] == text_value
        return result

    data = ({**anchor, "comment_markdown": text_value} if kind == "annotation" else {
        "blocks": [{"type": "markdown", "id": str(uuid.uuid4()), "markdown": text_value}]})
    write = client.post if kind == "annotation" else client.put
    configure(length - 1)
    assert write(direct, json=data).status_code == 422
    configure(length)
    assert write(direct, json=data).status_code == (201 if kind == "annotation" else 200)
    original = check_value()
    before = {"entity_type": "annotation", "action": "delete", "operation_id": str(uuid.uuid4()),
              "conversation_id": cid, "entity_id": str(uuid.uuid4())}
    operation_data = {"entity_type": kind, "action": "upsert", "operation_id": str(uuid.uuid4()),
                      "conversation_id": cid, "entity_id": original["id"],
                      "base_revision": original["revision"], "payload": data}
    payload = {"operations": [before, operation_data]}
    configure(length - 1)
    refused = client.post(sync, json=payload)
    assert refused.status_code == 422
    assert text_value not in refused.text
    assert refused.json()["detail"]["code"] == "SYNC_CONTENT_INVALID"
    assert refused.json()["detail"]["operation_index"] == 1
    assert operation_data["entity_id"] not in refused.text
    assert check_value()["revision"] == original["revision"]
    with factory() as db:
        assert db.query(AnnotationSyncReceipt).count() == 0
    configure(0)
    applied = client.post(sync, json=payload)
    assert applied.status_code == 200
    assert [r["status"] for r in applied.json()["results"]] == ["applied", "applied"]
    configure(1)
    replay = client.post(sync, json=payload)
    assert replay.status_code == 200
    assert [r["status"] for r in replay.json()["results"]] == ["duplicate", "duplicate"]
    assert check_value()["revision"] == original["revision"] + 1
    with factory() as db:
        assert db.query(AnnotationSyncReceipt).count() == 2


def test_large_notebook_reference_set_preserves_order_and_rejects_unrelated_notes(pg_client):
    from app.models.message import Message

    client, factory = pg_client
    cid, other = target(client), target(client)
    assert client.put("/api/admin/features", json={"maximum_notebook_blocks": 0}).status_code == 200

    def bookmark(conversation_id):
        with factory() as db:
            answer = db.query(Message).filter_by(conversation_id=uuid.UUID(conversation_id), role="assistant").one()
            data = {"message_id": str(answer.id), "message_version_id": str(answer.current_version_id),
                    "annotation_type": "bookmark"}
        response = client.post(f"/api/conversations/{conversation_id}/annotations", json=data)
        assert response.status_code == 201
        return response.json()["id"]

    aid, other_aid = bookmark(cid), bookmark(other)
    path = f"/api/conversations/{cid}/notebook"
    blocks = [{"type": "annotation_reference", "annotation_id": aid,
               "id": str(uuid.UUID(int=i))} for i in range(1, 65_538)]
    payload = {"blocks": blocks, "base_revision": 0}
    response = client.put(path, json=payload)
    assert response.status_code == 200
    payload["base_revision"] = response.json()["revision"]
    blocks[-1]["annotation_id"] = other_aid
    assert client.put(path, json=payload).status_code == 404
    read = client.get(path)
    assert read.status_code == 200
    saved = read.json()
    assert saved["revision"] == payload["base_revision"]
    assert [block["id"] for block in saved["blocks"]] == [block["id"] for block in blocks]
    assert all(block["annotation_id"] == aid for block in saved["blocks"])


def test_lowered_quota_keeps_existing_bookmark_editable_and_movable(pg_client):
    from app.models.message import Message

    client, factory = pg_client
    cid = target(client)
    with factory() as db:
        answer = db.query(Message).filter_by(conversation_id=uuid.UUID(cid), role="assistant").one()
        data = {"message_id": str(answer.id), "message_version_id": str(answer.current_version_id),
                "annotation_type": "bookmark", "comment_markdown": "An earlier comment"}
    created = client.post(f"/api/conversations/{cid}/annotations", json=data)
    assert created.status_code == 201
    path = f"/api/annotations/{created.json()['id']}"
    assert client.put("/api/admin/features", json={"maximum_annotation_chars": 1}).status_code == 200
    assert client.patch(path, json={"base_revision": 1, "comment_markdown": "xx"}).status_code == 422
    saved = client.patch(path, json={"base_revision": 1, "color": "pink"})
    assert saved.status_code == 200 and saved.json()["comment_markdown"] == data["comment_markdown"]
    assert saved.json()["revision"] == 2 and saved.json()["color"] == "pink"
    change = client.patch(f"/api/messages/{data['message_id']}", json={"display_text": "Updated answer"})
    assert change.status_code == 200
    notes = client.get(f"/api/conversations/{cid}/annotations").json()
    assert len(notes) == 1 and notes[0]["comment_markdown"] == data["comment_markdown"]
    assert notes[0]["message_version_id"] == change.json()["message"]["current_version"]["id"]


def test_notebook_sync_rejects_other_conversation_reference_on_current_revision(pg_client):
    from app.models.message import Message

    client, factory = pg_client
    cid, other = target(client), target(client)
    with factory() as db:
        answer = db.query(Message).filter_by(conversation_id=uuid.UUID(other), role="assistant").one()
        data = {"message_id": str(answer.id), "message_version_id": str(answer.current_version_id),
                "annotation_type": "bookmark"}
    saved = client.post(f"/api/conversations/{other}/annotations", json=data)
    assert saved.status_code == 201
    url = f"/api/conversations/{cid}/notebook"
    old = client.get(url).json()
    write = operation(cid, old["id"])
    write["payload"]["blocks"].append({"type": "annotation_reference", "id": str(uuid.uuid4()),
                                       "annotation_id": saved.json()["id"]})
    result = client.post("/api/annotations/sync", json={"operations": [write]})
    assert result.status_code == 404
    assert client.get(url).json() == old
    with factory() as db:
        assert db.query(AnnotationSyncReceipt).count() == 0


def test_large_sync_replay_uses_bounded_locks_and_receipt_reads(pg_client):
    from sqlalchemy import event
    from app.services.annotations import _operation_hash
    from app.schemas.annotation import SyncOperation

    client, factory = pg_client
    cid = target(client)
    ops = [{"operation_id": str(uuid.uuid4()), "entity_type": "annotation", "action": "delete",
            "entity_id": str(uuid.uuid4()), "conversation_id": cid} for _ in range(15_001)]
    assert client.put("/api/admin/features", json={"maximum_batch_action_count": 0}).status_code == 200
    with factory() as db:
        engine = db.get_bind()
        subject = str(db.get(Conversation, uuid.UUID(cid)).owner_user_id)
        for start in range(0, len(ops), 500):
            db.execute(AnnotationSyncReceipt.__table__.insert(), [
                dict(operation_id=uuid.UUID(op["operation_id"]), subject_key=subject, entity_type="annotation",
                     entity_id=uuid.UUID(op["entity_id"]), request_hash=_operation_hash(SyncOperation.model_validate(op)),
                     response={k: op[k] for k in ("operation_id", "entity_type", "entity_id")} |
                              {"status": "applied", "revision": 1}) for op in ops[start:start + 500]
            ])
        db.commit()
    calls = 0

    def count_sql(*args):
        nonlocal calls
        calls += 1

    event.listen(engine, "before_cursor_execute", count_sql)
    try:
        result = client.post("/api/annotations/sync", json={"operations": ops})
    finally:
        event.remove(engine, "before_cursor_execute", count_sql)
    assert result.status_code == 200, (result.status_code, calls)
    rows = result.json()["results"]
    assert [row["operation_id"] for row in rows] == [op["operation_id"] for op in ops]
    assert all(row["status"] == "duplicate" and row["revision"] == 1 for row in rows)
    assert calls < 150


def test_receipt_collision_between_owners_rolls_back_the_losing_write(isolated_schema, monkeypatch):
    from app.services import annotations

    engine, migrate = isolated_schema
    migrate("head")
    left, right = seed(engine, "first-sync-owner@example.test"), seed(engine)
    barrier = Barrier(2)
    publish = annotations._publish_receipts

    def publish_together(*args):
        barrier.wait(timeout=10)
        publish(*args)

    monkeypatch.setattr(annotations, "_publish_receipts", publish_together)
    key = str(uuid.uuid4())

    def submit(row):
        subject, cid, nid = row
        change = {**operation(cid, nid), "operation_id": key}
        batch = AnnotationSyncRequest.model_validate({"operations": [change, change]})
        with Session(engine) as db:
            try:
                result = sync_annotations(db, batch, subject_key=subject)
                db.commit()
                assert [r.status for r in result.results] == ["applied", "duplicate"]
                return 200
            except AnnotationError as exc:
                db.rollback()
                return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, (left, right)))
    assert sorted(results) == [200, 404]
    with Session(engine) as db:
        assert db.query(AnnotationSyncReceipt).count() == 1
        assert db.get(AnnotationSyncReceipt, uuid.UUID(key)).subject_key == (left, right)[results.index(200)][0]
        for status, (_, _, nid) in zip(results, (left, right)):
            note = db.get(ConversationNotebook, nid)
            assert note.revision == (2 if status == 200 else 1)
            assert note.title == ("Synthetic draft" if status == 200 else None)
