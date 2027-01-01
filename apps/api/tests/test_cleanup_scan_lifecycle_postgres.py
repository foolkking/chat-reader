"""Real chunk/cancel races; cancellation must not publish partial READY output."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy.orm import Session, sessionmaker
from app.models.background_job import BackgroundJob
from app.models.content_cleanup import ContentCleanupScan, ContentCleanupOccurrence
from app.models.message_version import MessageVersion
from app.models.user import User
from app.services import background_jobs
from app.services.content_cleanup import create_scan, apply_scan
from app.services.editing.message_edit_service import create_manual_conversation
from app.services.ownership import OwnershipScope
from app.services.cleanup_scan_state import scan_status
from app.api.routes.tasks import cancel_task
from test_cleanup_postgres import isolated_schema, pytestmark  # noqa: F401


def seed(engine):
    with Session(engine) as db:
        user = User(normalized_email="scan-lifecycle@example.test")
        db.add(user); db.flush()
        scope = OwnershipScope(user.id)
        conversation = create_manual_conversation(db, title="Synthetic scan lifecycle", user_text="Question",
            assistant_text="Before cite turn12search4 after.", ownership_scope=scope)
        scan, job = create_scan(db, source="BATCH", scope_type="CURRENT_CONVERSATION", conversation_ids=[conversation.conversation.id], ownership_scope=scope)
        db.commit()
        return scan.id, job.id, conversation.messages[1].id, scope


@pytest.mark.parametrize("final_chunk", [False, True])
def test_cancellation_wins_chunk_requeue_or_final_publication(isolated_schema, monkeypatch, final_chunk):
    engine, migrate = isolated_schema; migrate("head")
    scan_id, job_id, message_id, scope = seed(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    def claim():
        with Session(engine) as db:
            db.get(BackgroundJob, job_id).status = "processing"; db.commit()
    if final_chunk:
        claim(); background_jobs.process_background_job(job_id, factory)
    claim()
    reached, release = Event(), Event()
    original = background_jobs.process_scan_chunk
    def held(db, scan):
        result = original(db, scan)
        assert result["done"] is final_chunk
        reached.set(); assert release.wait(15)
        return result
    monkeypatch.setattr(background_jobs, "process_scan_chunk", held)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(background_jobs.process_background_job, job_id, factory)
        try:
            assert reached.wait(15)
            with Session(engine) as db:
                assert cancel_task(job_id, db, scope).status == "cancelling"
        finally:
            release.set()
        future.result(timeout=20)
    with Session(engine) as db:
        scan, job = db.get(ContentCleanupScan, scan_id), db.get(BackgroundJob, job_id)
        assert job.status == "cancelled" and scan_status(scan, job) == "CANCELLED"
        assert scan.status != "READY" and scan.processed_messages == (2 if final_chunk else 0)
        assert db.query(ContentCleanupOccurrence).filter_by(scan_id=scan_id, decision="DELETE").count() == 0
        assert db.query(MessageVersion).filter_by(message_id=message_id).count() == 1
        with pytest.raises(ValueError):
            apply_scan(db, scan_id)
    background_jobs.process_background_job(job_id, factory)
    with Session(engine) as db:
        assert db.get(BackgroundJob, job_id).status == "cancelled"


def test_completed_scan_wins_before_cancellation(isolated_schema):
    engine, migrate = isolated_schema; migrate("head")
    scan_id, job_id, message_id, scope = seed(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    for _ in range(2):
        with Session(engine) as db:
            db.get(BackgroundJob, job_id).status = "processing"; db.commit()
        background_jobs.process_background_job(job_id, factory)
    with Session(engine) as db:
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as error:
            cancel_task(job_id, db, scope)
        assert error.value.status_code == 409
        assert db.get(BackgroundJob, job_id).status == "committed"
        assert db.get(ContentCleanupScan, scan_id).status == "READY"
        assert db.query(MessageVersion).filter_by(message_id=message_id).count() == 1


def test_stopped_worker_finishes_cancellation_without_restart(isolated_schema):
    engine, migrate = isolated_schema; migrate("head")
    scan_id, job_id, _, scope = seed(engine)
    with Session(engine) as db:
        job = db.get(BackgroundJob, job_id); job.status = "processing"; db.commit()
        assert cancel_task(job_id, db, scope).status == "cancelling"
        job.heartbeat_at = datetime.now(timezone.utc) - timedelta(hours=1); db.commit()
        assert background_jobs.recover_stale_jobs(db, 60) == 1; db.commit()
        assert job.status == "cancelled" and scan_status(db.get(ContentCleanupScan, scan_id), job) == "CANCELLED"


def _import_scan(engine):
    from app.models.message import Message
    from app.services.content_cleanup import queue_import_scan

    _, _, message_id, scope = seed(engine)
    with Session(engine) as db:
        cid = db.get(Message, message_id).conversation_id
        scan = queue_import_scan(db, [cid], scope)
        db.commit()
        return scan.id, scan.background_job_id, cid, scope


def test_import_scan_finishes_in_one_execution_with_unflushed_hits_and_stale_count(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    scan_id, job_id, _, _ = _import_scan(engine)
    with Session(engine) as db:
        db.get(ContentCleanupScan, scan_id).total_messages = 999
        db.get(BackgroundJob, job_id).status = "processing"
        db.commit()
    background_jobs.process_background_job(job_id, sessionmaker(bind=engine, autoflush=False))
    with Session(engine) as db:
        job = db.get(BackgroundJob, job_id)
        scan = db.get(ContentCleanupScan, scan_id)
        assert job.status == "committed" and job.processed_items == 2
        assert scan.status == "READY" and scan.cursor_message_id is None
        assert job.result["occurrence_count"] == db.query(ContentCleanupOccurrence).filter_by(scan_id=scan_id).count() > 0
        assert all(target.status == "READY" for target in scan.targets)


def test_import_scan_uses_the_live_cursor_not_the_estimate_for_full_pages(isolated_schema):
    from app.services.content_cleanup import process_scan_chunk

    engine, migrate = isolated_schema
    migrate("head")
    scan_id, _, _, _ = _import_scan(engine)
    with Session(engine) as db:
        scan = db.get(ContentCleanupScan, scan_id)
        scan.total_messages = 1
        first = process_scan_chunk(db, scan_id, chunk_size=1)
        assert not first["done"] and first["processed"] == 1
        assert scan.cursor_message_id is not None
        db.commit()
    with Session(engine) as db:
        last = process_scan_chunk(db, scan_id, chunk_size=1)
        assert last["done"] and last["processed"] == 2
        assert db.get(ContentCleanupScan, scan_id).status == "READY"


def test_import_scan_final_page_loses_cancellation_race_atomically(isolated_schema, monkeypatch):
    engine, migrate = isolated_schema
    migrate("head")
    scan_id, job_id, _, scope = _import_scan(engine)
    with Session(engine) as db:
        db.get(BackgroundJob, job_id).status = "processing"
        db.commit()
    original = background_jobs.process_scan_chunk
    observed = []

    def stop_after_final_page(db, scan):
        result = original(db, scan)
        observed.append(result["done"])
        with Session(engine) as other:
            assert cancel_task(job_id, other, scope).status == "cancelling"
        return result

    monkeypatch.setattr(background_jobs, "process_scan_chunk", stop_after_final_page)
    background_jobs.process_background_job(job_id, sessionmaker(bind=engine))
    assert observed == [True]
    with Session(engine) as db:
        assert db.get(BackgroundJob, job_id).status == "cancelled"
        scan = db.get(ContentCleanupScan, scan_id)
        assert scan.status != "READY" and scan.processed_messages == 0
        assert not db.query(ContentCleanupOccurrence).filter_by(scan_id=scan_id).count()


def test_cancelling_scan_accepts_concurrent_foreign_key_reads(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    _, job_id, _, scope = _import_scan(engine)
    with Session(engine) as db:
        db.get(BackgroundJob, job_id).status = "processing"
        db.commit()
    with Session(engine) as reader, Session(engine) as writer:
        reader.get(BackgroundJob, job_id, with_for_update={"read": True, "key_share": True})
        assert cancel_task(job_id, writer, scope).status == "cancelling"
    with Session(engine) as db:
        assert db.get(BackgroundJob, job_id).status == "cancelling"


def test_superseded_scan_cannot_requeue_over_new_execution(isolated_schema, monkeypatch):
    from app.services.content_cleanup import process_scan_chunk

    engine, migrate = isolated_schema
    migrate("head")
    scan_id, job_id, _, _ = _import_scan(engine)
    with Session(engine) as db:
        job = db.get(BackgroundJob, job_id)
        job.status = "processing"
        job.payload = {**job.payload, "execution_token": "first"}
        db.commit()

    def replace_execution(db, scan):
        result = process_scan_chunk(db, scan, chunk_size=1)
        assert not result["done"]
        with Session(engine) as other:
            replacement = other.get(BackgroundJob, job_id)
            replacement.payload = {**replacement.payload, "execution_token": "replacement"}
            other.commit()
        return result

    monkeypatch.setattr(background_jobs, "process_scan_chunk", replace_execution)
    background_jobs.process_background_job(job_id, sessionmaker(bind=engine, autoflush=False))
    with Session(engine) as db:
        current = db.get(BackgroundJob, job_id)
        assert current.status == "processing" and current.payload["execution_token"] == "replacement"
        assert db.get(ContentCleanupScan, scan_id).processed_messages == 0
        assert db.query(ContentCleanupOccurrence).filter_by(scan_id=scan_id).count() == 0


def test_unrelated_scans_do_not_hide_existing_import_or_trigger_per_scan_loads(isolated_schema):
    from sqlalchemy import event
    from app.services.content_cleanup import queue_import_scan

    engine, migrate = isolated_schema
    migrate("head")
    scan_id, job_id, cid, scope = _import_scan(engine)
    with Session(engine) as db:
        original = db.get(ContentCleanupScan, scan_id)
        for index in range(55):
            db.add(ContentCleanupScan(owner_user_id=original.owner_user_id, source="IMPORT",
                scope_type="IMPORT_RESULT", status="QUEUED",
                created_at=original.created_at + timedelta(seconds=index + 1)))
        db.commit()
    with Session(engine) as db:
        loaded = []
        event.listen(db, "loaded_as_persistent", lambda _, row: loaded.append(row.id)
                     if isinstance(row, ContentCleanupScan) else None)
        repeated = queue_import_scan(db, [cid], scope)
        assert loaded == [scan_id]
        assert repeated.id == scan_id and repeated.background_job_id == job_id


def test_old_post_import_scans_share_the_queue_with_fresh_appends_across_restarts(isolated_schema):
    from uuid import uuid4
    from app.models.import_record import ImportRecord
    from app.models.task_execution_control import TaskExecutionControl
    from app.services import worker_supervisor
    from app.services.execution_control import SLOT

    engine, migrate = isolated_schema
    migrate("head")
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        users = [User() for _ in range(5)]
        db.add_all(users)
        db.flush()
        scans, appends = [], []
        for user in users:
            scans.append(BackgroundJob(owner_user_id=user.id, job_type="content_noise_scan",
                queued_at=now - timedelta(minutes=2), payload={"parent_task_id": str(uuid4())}))
            appends.append(ImportRecord(owner_user_id=user.id, status="queued",
                source_profile="native_conversation_append_v1", source_fingerprint=uuid4().hex, queued_at=now))
        db.add_all(scans + appends)
        db.commit()
        expected = {r.id for r in scans + appends}
    seen = set()
    for index in range(10):
        with Session(engine) as db:
            kind, task_id, _ = worker_supervisor.claim(db)
            assert kind == ("job" if index % 2 == 0 else "import")
            assert not db.in_transaction(), "A successful claim must not reload the expired task after commit"
            assert task_id in expected - seen
            seen.add(task_id)
            row = db.get(BackgroundJob if kind == "job" else ImportRecord, task_id)
            assert row.attempt_count == 1
            row.status = "committed"
            db.get(TaskExecutionControl, SLOT).finished_at = datetime.now(timezone.utc)
            db.commit()
    assert seen == expected


def test_import_scan_uses_snapshot_rules_without_reloading_bodies_or_rewriting_targets(isolated_schema):
    from sqlalchemy import event
    from app.models.content_cleanup import ContentCleanupScanRule
    from app.services.content_cleanup import process_scan_chunk

    engine, migrate = isolated_schema
    migrate("head")
    scan_id, _, cid, _ = _import_scan(engine)
    statements = []

    def observe(_conn, _cursor, statement, *_):
        statements.append(" ".join(statement.lower().split()))

    with Session(engine, autoflush=False) as db:
        assert db.query(ContentCleanupScanRule).filter_by(scan_id=scan_id).count() > 1
        event.listen(engine, "before_cursor_execute", observe)
        try:
            result = process_scan_chunk(db, scan_id)
        finally:
            event.remove(engine, "before_cursor_execute", observe)
        assert result["done"] and result["processed"] == 2 and result["occurrences"] > 0
        assert not any(" from content_cleanup_rules " in sql for sql in statements)
        reads = [sql for sql in statements if " from messages " in sql and "message_versions.display_text" in sql]
        assert len(reads) == 2
        assert not any("message_versions.blocks" in sql or "message_versions.plain_text" in sql for sql in reads)
        # One transition into SCANNING per target in the page, one final READY.
        assert sum(sql.startswith("update content_cleanup_scan_targets ") for sql in statements) == 2
        db.commit()
    with Session(engine) as db:
        scan = db.get(ContentCleanupScan, scan_id)
        assert scan.status == "READY" and scan.cursor_message_id is None
        assert [(item.conversation_id, item.status) for item in scan.targets] == [(cid, "READY")]
        assert db.query(ContentCleanupOccurrence).filter_by(scan_id=scan_id).count() == result["occurrences"]
