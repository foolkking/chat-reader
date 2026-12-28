"""Exercise the same index COPY and conversation cascade that run in production."""
import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from queue import Queue
from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select, text

from app.models.attachment import AssetObject, AssetObjectLease, Attachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.message import Message
from app.models.search_document import SearchDocument
from app.services.assets.asset_store import get_asset_store
from app.services.assets.lifecycle import cleanup_deleted_assets
from app.services.background_jobs import claim_next_job, process_background_job
from app.services.derived_rebuild import rebuild_conversation_derived_data
from app.services.search import search_indexer
from background_job_test_utils import process_queued_jobs
from test_import_profile_postgres import isolated_schema, pytestmark  # noqa: F401
from test_selective_append import contents, endpoint, review, run
from test_selective_append_postgres import editable_tail, pg_client, selection  # noqa: F401


def create_conversation(client):
    created = client.post("/api/conversations", json={
        "title": "Synthetic rebuild and deletion",
        "messages": [{"role": "user", "content_markdown": "Synthetic question"},
                     {"role": "assistant", "content_markdown": "Synthetic answer"}],
    })
    assert created.status_code == 201
    return created.json()


def test_undated_append_uses_arrival_time_across_edits_and_full_rebuild(pg_client):
    client, factory = pg_client
    cid = create_conversation(client)["conversation"]["id"]
    iid, selected = selection(client, cid)
    receipt = review(client, iid, selected)["receipt"]
    assert client.post(endpoint(iid, "confirm"), json={**selected, "receipt": receipt}).status_code == 202
    run(iid)
    question, answer = contents(cid)[-2:]
    with factory() as db:
        original = datetime(2018, 1, 1, tzinfo=timezone.utc)
        arrival = datetime(2023, 2, 1, tzinfo=timezone.utc)
        db.get(Message, question.id).created_at = original
        for mid in (question.id, answer.id):
            db.get(Message, mid).created_in_system_at = arrival
        db.query(SearchDocument).filter_by(message_id=question.id).update({"created_at": original})
        assert db.get(Message, answer.id).created_at is None
        db.commit()

    def hits(date, grouped=False):
        response = client.get("/api/search/conversations" if grouped else "/api/search", params={
            "q": "selected", "document_type": "message",
            "date_from": date.isoformat(), "date_to": (date + timedelta(days=1)).isoformat(),
        })
        assert response.status_code == 200
        page = response.json()
        assert page["total"] == len(page["items"])
        return [row["message_id"] for row in page["items"]]

    def verify():
        for grouped in (False, True):
            assert hits(original, grouped) == [str(question.id)]
            assert hits(arrival, grouped) == [str(answer.id)]
            assert hits(arrival + timedelta(days=1), grouped) == []

    verify()
    editable_tail(client, cid, "# Synthetic selected text after editing")
    process_queued_jobs()
    verify()
    assert client.post("/api/search/reindex", json={"conversation_id": cid}).status_code == 200
    verify()
    assert client.delete(f"/api/messages/{answer.id}").status_code == 200
    process_queued_jobs()
    assert hits(arrival) == hits(arrival, True) == []
    assert hits(original) == [str(question.id)]


def test_delete_retries_storage_and_preserves_protected_objects(pg_client, monkeypatch):
    client, factory = pg_client
    cid = UUID(create_conversation(client)["conversation"]["id"])
    other = UUID(create_conversation(client)["conversation"]["id"])
    store = get_asset_store()
    paths, ids = {}, {}
    with factory() as db:
        for kind in ("busy", "ready", "shared", "leased", "quarantined", "infected"):
            data = kind.encode()
            key = store.object_key()
            path = store.resolve_key(key, must_exist=False)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            paths[kind] = path
            asset = AssetObject(id=uuid4(), storage_backend="local", storage_key=key,
                                sha256=hashlib.sha256(data).hexdigest(), byte_size=len(data),
                                detected_mime_type="text/plain",
                                status="quarantined" if kind == "quarantined" else "available",
                                scan_status="infected" if kind == "infected" else "clean")
            db.add(asset)
            db.flush()
            ids[kind] = asset.id
            for owner in ([cid, other] if kind == "shared" else [cid]):
                db.add(Attachment(conversation_id=owner, asset_object_id=asset.id,
                                  original_filename=kind, display_name=kind))
            if kind == "leased":
                db.add(AssetObjectLease(asset_object_id=asset.id, holder_type="import", holder_id="synthetic",
                                        expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        db.commit()

    original = type(store).delete_key

    def busy(self, key):
        if self.resolve_key(key, must_exist=False) == paths["busy"]:
            raise PermissionError("synthetic lock")
        original(self, key)

    with monkeypatch.context() as patch:
        patch.setattr(type(store), "delete_key", busy)
        assert client.delete(f"/api/conversations/{cid}").status_code == 204
        assert not paths["ready"].exists() and paths["busy"].exists()
        with factory() as db:
            assert db.get(Conversation, cid) is None
            assert db.get(AssetObject, ids["busy"]).storage_deleted_at is None
            assert db.get(AssetObject, ids["ready"]).storage_deleted_at is not None
            assert cleanup_deleted_assets(db) == 0
    with factory() as db:
        assert cleanup_deleted_assets(db) == 1
        assert cleanup_deleted_assets(db) == 0
        assert not paths["busy"].exists()
        for kind in ("shared", "leased", "quarantined", "infected"):
            assert paths[kind].read_bytes() == kind.encode()
            assert db.get(AssetObject, ids[kind]).deleted_at is None
    assert client.delete(f"/api/conversations/{other}").status_code == 204
    assert not paths["shared"].exists()


def test_batch_delete_large_invalid_selection_is_bounded_and_atomic(pg_client):
    client, factory = pg_client
    cid = create_conversation(client)["conversation"]["id"]
    request = {"conversation_ids": [cid] + [str(uuid4()) for _ in range(65536)]}
    headers = {"Idempotency-Key": "large-invalid"}
    assert client.put("/api/admin/features", json={"maximum_batch_action_count": 65536}).status_code == 200
    refused = client.post("/api/conversations/batch-delete", headers=headers, json=request)
    assert refused.status_code == 422 and "batch_action_count" in refused.text
    assert client.put("/api/admin/features", json={"maximum_batch_action_count": 0}).status_code == 200
    with factory() as db:
        engine = db.get_bind()
    sizes = []

    def observe(_connection, _cursor, statement, parameters, _context, _many):
        if "conversations.id IN (" in statement:
            sizes.append(len(parameters))

    event.listen(engine, "before_cursor_execute", observe)
    try:
        response = client.post("/api/conversations/batch-delete", headers=headers, json=request)
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert response.status_code == 404
    assert sizes and max(sizes) < 1000
    with factory() as db:
        assert not db.query(BackgroundJob).filter_by(idempotency_key="large-invalid").count()
        assert db.get(Conversation, UUID(cid)).deleted_at is None


def test_delete_during_worker_search_publication(pg_client, monkeypatch):
    client, factory = pg_client
    created = create_conversation(client)
    cid = UUID(created["conversation"]["id"])
    inserted = client.post(f"/api/conversations/{cid}/messages/insert", json={
        "anchor_message_id": created["messages"][-1]["id"],
        "position": "after", "mode": "single",
        "messages": [{"role": "user", "content_markdown": "Synthetic inserted text"}],
    })
    assert inserted.status_code == 201
    with factory() as db:
        job_id = claim_next_job(db, job_type="conversation_derived_rebuild")
        assert job_id is not None
        assert db.get(BackgroundJob, job_id).payload["conversation_id"] == str(cid)
        db.commit()

    # Pause with the old search rows already removed, immediately before the
    # real COPY takes foreign-key locks on the parent and message versions.
    ready = Queue()
    resume = Event()
    copy_errors = []
    insert_rows = search_indexer.insert_rows

    def pause_copy(db, model, rows):
        if model is SearchDocument and not resume.is_set():
            ready.put(db.scalar(text("SELECT pg_backend_pid()")))
            assert resume.wait(20), "Delete never reached its competing transaction"
        try:
            return insert_rows(db, model, rows)
        except Exception as exc:
            copy_errors.append(exc)
            raise

    monkeypatch.setattr(search_indexer, "insert_rows", pause_copy)
    with ThreadPoolExecutor(max_workers=2) as pool:
        worker = pool.submit(process_background_job, job_id, session_factory=factory)
        try:
            worker_pid = ready.get(timeout=20)
            deletion = pool.submit(client.delete, f"/api/conversations/{cid}")
            deadline = time.monotonic() + 10
            while True:
                with factory() as observer:
                    blocked = observer.scalar(text("""
                        SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                            WHERE datname = current_database()
                              AND :worker = ANY(pg_blocking_pids(pid)))
                    """), {"worker": worker_pid})
                if blocked:
                    break
                assert time.monotonic() < deadline, "Delete and index publication did not overlap"
                time.sleep(0.02)
        finally:
            resume.set()
        assert deletion.result(timeout=15).status_code == 204
        worker.result(timeout=15)

    assert not copy_errors
    with factory() as db:
        assert db.get(BackgroundJob, job_id).status == "cancelled"
        assert db.get(Conversation, cid) is None
        assert db.scalar(select(SearchDocument.id).where(SearchDocument.conversation_id == cid)) is None


@pytest.mark.parametrize("boundary", ["rebuilding_versions", "rebuilding_indexes"])
def test_tombstone_between_committed_phases_stops_rebuild(pg_client, boundary):
    client, factory = pg_client
    cid = UUID(create_conversation(client)["conversation"]["id"])

    def publish_tombstone(phase, *_):
        if phase == boundary:
            with factory() as writer:
                writer.execute(text(
                    "UPDATE conversations SET status='deleted', deleted_at=now() WHERE id=:cid"
                ), {"cid": cid})
                writer.commit()

    with factory() as db:
        with pytest.raises(ValueError, match="Conversation not found"):
            rebuild_conversation_derived_data(
                db, cid, commit_batches=True, progress_callback=publish_tombstone,
            )
        db.rollback()
        assert db.get(Conversation, cid).deleted_at is not None
        assert db.scalar(select(ConversationEvent.id).where(
            ConversationEvent.conversation_id == cid,
            ConversationEvent.event_type == "derived_data_rebuilt",
        )) is None
