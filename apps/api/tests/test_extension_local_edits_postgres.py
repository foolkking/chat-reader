"""Concurrent source updates with a real database; synthetic disposable content."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import select, text

from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.services.editing.message_edit_service import edit_message, insert_manual_messages
from app.services import extension_append
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_selective_append_postgres import pg_client, blocks  # noqa: F401
from test_reader_extension import EXT, ROWS, commit, paired, run_queued, submit  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
                               reason="explicit disposable PostgreSQL required")


@pytest.fixture
def auth_client(pg_client):
    return pg_client[0]


def test_two_workers_preserve_resource_queue_and_keep_one_suffix(paired, pg_client, monkeypatch):
    c, h, _ = paired
    _, factory = pg_client
    iid, r = submit(c, h, ROWS)
    cid = commit(c, h, iid, r)
    newer = [*ROWS, ("user", "Only one suffix")]
    one, a = submit(c, h, newer)
    two, b = submit(c, h, newer)
    for iid, r in [(one, a), (two, b)]:
        assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={"receipt": r["receipt"]}).status_code == 202
    entered, release = Event(), Event()
    original = extension_append.append

    def pause(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(extension_append, "append", pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run_queued, one)
        try:
            assert entered.wait(10)
            second = pool.submit(run_queued, two)
        finally:
            release.set()
        first.result(timeout=15)
        second.result(timeout=15)
    # The production admission gate can deliberately serialize these jobs.
    # Let its durable retry become eligible; never bypass resource admission.
    waiting = c.get(f"{EXT}/imports/{two}", headers=h).json()
    if waiting["status"] == "queued":
        assert waiting["phase"] == "waiting_resources" and waiting["failure"] is None
        from datetime import datetime, timedelta, timezone
        from app.models.import_record import ImportRecord
        with factory() as db:
            db.get(ImportRecord, uuid.UUID(two)).next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
        run_queued(two)
    receipts = [c.get(f"{EXT}/imports/{i}", headers=h).json() for i in [one, two]]
    assert all(r["status"] == "committed" and r["conversation_id"] == cid for r in receipts), receipts
    assert sorted(r["result"]["added_messages"] for r in receipts) == [0, 1]
    with factory() as db:
        assert db.query(Conversation).count() == 1
        assert db.query(Message).filter_by(conversation_id=uuid.UUID(cid)).count() == 4


def test_edit_lock_finishes_before_source_update_without_overwrite(paired, pg_client, monkeypatch):
    from app.services import extension_import
    c, h, _ = paired
    _, factory = pg_client
    iid, r = submit(c, h, ROWS)
    cid = uuid.UUID(commit(c, h, iid, r))
    iid, r = submit(c, h, [*ROWS, ("user", "New source question")])
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={"receipt": r["receipt"]}).status_code == 202
    entered, pids = Event(), {}
    original = extension_import._inspect

    def observe(db, *args, **kwargs):
        if kwargs.get("lock"):
            pids["worker"] = db.scalar(text("SELECT pg_backend_pid()"))
            entered.set()
        return original(db, *args, **kwargs)

    monkeypatch.setattr(extension_import, "_inspect", observe)
    with factory() as editor, ThreadPoolExecutor(max_workers=1) as pool:
        tail = editor.scalar(select(Message).where(Message.conversation_id == cid)
                             .order_by(Message.order_key.desc()).limit(1))
        mid = tail.id
        pid = editor.scalar(text("SELECT pg_backend_pid()"))
        editor.execute(select(Message.id).where(Message.id == mid).with_for_update(of=Message, key_share=True))
        future = pool.submit(run_queued, iid)
        try:
            assert entered.wait(5)
            assert blocks(factory, pids["worker"], pid, future)
            edit_message(editor, mid, "Keep this local edit")
            editor.commit()
        finally:
            editor.rollback()
        future.result(timeout=15)
    assert c.get(f"{EXT}/imports/{iid}", headers=h).json()["status"] == "committed"
    with factory() as db:
        assert db.get(MessageVersion, db.get(Message, mid).current_version_id).display_text == "Keep this local edit"
        assert db.get(Conversation, cid).message_count == 4


def test_insert_owning_conversation_does_not_deadlock_tail_update(paired, pg_client, monkeypatch):
    from app.services import extension_import
    c, h, _ = paired
    _, factory = pg_client
    iid, r = submit(c, h, ROWS)
    cid = uuid.UUID(commit(c, h, iid, r))
    iid, r = submit(c, h, [*ROWS, ("user", "New source tail")])
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={"receipt": r["receipt"]}).status_code == 202
    retrying, original_sleep = Event(), extension_import.time.sleep

    def sleep(seconds):
        retrying.set()
        original_sleep(seconds)

    monkeypatch.setattr(extension_import.time, "sleep", sleep)
    with factory() as editor, ThreadPoolExecutor(max_workers=1) as pool:
        editor.execute(select(Conversation).where(Conversation.id == cid).with_for_update())
        tail = editor.scalar(select(Message).where(Message.conversation_id == cid)
                             .order_by(Message.order_key.desc()).limit(1))
        future = pool.submit(run_queued, iid)
        try:
            assert retrying.wait(5)
            insert_manual_messages(editor, conversation_id=cid, anchor_message_id=tail.id, position="after",
                                   mode="single", messages=[("user", "Local insertion")])
            editor.commit()
        finally:
            editor.rollback()
        future.result(timeout=15)
    status = c.get(f"{EXT}/imports/{iid}", headers=h).json()
    assert status["status"] == "committed", status
    with factory() as db:
        rows = list(db.scalars(select(MessageVersion.display_text).join(Message, Message.current_version_id == MessageVersion.id)
                              .where(Message.conversation_id == cid).order_by(Message.order_key)))
        assert rows[-2:] == ["Local insertion", "New source tail"]


def test_long_local_writer_defers_original_task_then_resumes_without_new_consent(paired, pg_client):
    from datetime import datetime, timedelta, timezone
    from app.models.import_record import ImportRecord
    c, h, _ = paired
    _, factory = pg_client
    iid, r = submit(c, h, ROWS)
    cid = uuid.UUID(commit(c, h, iid, r))
    iid, r = submit(c, h, [*ROWS, ("user", "After the editor")])
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={"receipt": r["receipt"]}).status_code == 202
    with factory() as editor:
        editor.execute(select(Conversation.id).where(Conversation.id == cid).with_for_update())
        run_queued(iid)
        waiting = c.get(f"{EXT}/imports/{iid}", headers=h).json()
        assert waiting["status"] == "queued" and waiting["phase"] == "waiting_resources" and waiting["failure"] is None
        editor.rollback()
    with factory() as db:
        task = db.get(ImportRecord, uuid.UUID(iid))
        assert task.analysis_summary["extension_decision"]["receipt"] == r["receipt"]
        task.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    run_queued(iid)
    done = c.get(f"{EXT}/imports/{iid}", headers=h).json()
    assert done["status"] == "committed" and done["conversation_id"] == str(cid)
    assert done["result"]["added_messages"] == 1


def test_non_tail_edit_waiting_for_append_recomputes_current_statistics(paired, pg_client, monkeypatch):
    from app.services.canonical import stream_persistence
    from app.services.import_pipeline.canonical_draft import content_hash
    c, h, _ = paired
    _, factory = pg_client
    iid, r = submit(c, h, ROWS)
    cid = uuid.UUID(commit(c, h, iid, r))
    iid, r = submit(c, h, [*ROWS, ("user", "Concurrent source suffix")])
    assert c.post(f"{EXT}/imports/{iid}/commit", headers=h, json={"receipt": r["receipt"]}).status_code == 202
    with factory() as db:
        first = db.scalar(select(Message.id).where(Message.conversation_id == cid).order_by(Message.order_key).limit(1))
    entered, release, pids = Event(), Event(), {}
    original = stream_persistence._persist_one

    def pause(db, *args, **kwargs):
        pids["worker"] = db.scalar(text("SELECT pg_backend_pid()"))
        entered.set()
        assert release.wait(10)
        return original(db, *args, **kwargs)

    def edit():
        with factory() as db:
            pids["editor"] = db.scalar(text("SELECT pg_backend_pid()"))
            edit_message(db, first, "Concurrent local correction")
            db.commit()

    monkeypatch.setattr(stream_persistence, "_persist_one", pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        worker = pool.submit(run_queued, iid)
        try:
            assert entered.wait(10)
            editor = pool.submit(edit)
            import time
            deadline = time.monotonic() + 5
            while "editor" not in pids and time.monotonic() < deadline:
                time.sleep(0.01)
            assert blocks(factory, pids["editor"], pids["worker"], editor)
        finally:
            release.set()
        worker.result(timeout=15)
        editor.result(timeout=15)
    assert c.get(f"{EXT}/imports/{iid}", headers=h).json()["status"] == "committed"
    with factory() as db:
        actual = list(db.scalars(select(MessageVersion.plain_text).join(Message, Message.current_version_id == MessageVersion.id)
                                .where(Message.conversation_id == cid, Message.is_deleted.is_(False)).order_by(Message.order_key)))
        assert actual[0] == "Concurrent local correction" and actual[-1] == "Concurrent source suffix"
        conversation = db.get(Conversation, cid)
        assert conversation.message_count == len(actual) == 4
        assert conversation.content_hash == content_hash("\n".join(actual))
