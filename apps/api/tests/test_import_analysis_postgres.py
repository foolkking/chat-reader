"""Cancellation must not wait for the analysis transaction's ImportRecord lock."""
import gzip
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from app.api.routes.adaptive_imports import cancel_adaptive_import_session
from app.api.routes.tasks import cancel_task
from app.core.config import get_settings
from app.models.administration import InstanceFeaturePolicy
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.import_profile import ImportInputGroup, ImportStructureFamily
from app.models.import_record import ImportRecord
from app.models.user import User
from app.services import uploads
from app.services.adaptive_import import service
from app.services.adaptive_import.resource_wait import defer_resource
from app.services.background_jobs import claim_next_job, process_background_job
from app.services.import_queue import claim_next_import, process_import
from app.services.ownership import OwnershipScope
from test_import_analysis_queue import small_conversation_zip
from test_import_preview_exporter_combo import _json_file, _markdown_file
from test_import_profile_postgres import isolated_schema as _isolated_schema
from test_selective_append_postgres import pg_client as _pg_client

pg_client = _pg_client
isolated_schema = _isolated_schema
pytestmark = pytest.mark.skipif(
    os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
    reason="requires explicitly selected disposable PostgreSQL",
)


@pytest.mark.parametrize("via_tasks", [False, True])
@pytest.mark.parametrize("pause_at", ["before_parse", "before_publish"])
@pytest.mark.parametrize(("bounded_zip", "streaming"), [
    pytest.param(False, False, id="json"),
    pytest.param(True, False, id="small-zip-v1"),
    pytest.param(True, True, id="bounded-zip-v2"),
])
def test_cancellation_during_analysis_rolls_back_before_removing_sources(
    isolated_schema, tmp_path, monkeypatch, via_tasks, pause_at, bounded_zip, streaming,
):
    engine, migrate = isolated_schema
    migrate("head")
    monkeypatch.setenv("IMPORT_STORAGE_DIR", str(tmp_path / "imports"))
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("IMPORT_BOUNDED_ZIP_ENABLED", "true" if streaming else "false")
    # Model a small host consistently: free bytes alone cannot determine the
    # v2 reserve. Do not combine 224 MiB free with the CI runner's real capacity.
    monkeypatch.setattr("app.services.adaptive_import.memory_budget.effective_total_memory_bytes",
                        lambda: 1024**3)
    monkeypatch.setattr("app.services.uploads.available_memory_bytes",
                        lambda: (224 * 1024**2) if bounded_zip else (16 * 1024**3))
    get_settings.cache_clear()
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        owner = User(normalized_email="analysis-queue@example.test")
        db.add(owner)
        db.flush()
        record = service.begin_session(db, 1, owner_user_id=owner.id)
        service.add_session_source_stream(
            db, record, "synthetic.zip" if bounded_zip else "synthetic.json",
            BytesIO(small_conversation_zip() if bounded_zip else
                    b'{"metadata":{"powered_by":"ChatGPT Exporter"},'
                    b'"messages":[{"role":"Prompt","say":"Synthetic input."}]}'),
            max_file_bytes=1024 * 1024,
        )
        job = service.queue_session_analysis(db, record)
        db.commit()
        owner_id, import_id, job_id = owner.id, record.id, job.id
        assert claim_next_job(db, job_type="adaptive_import_analysis") == job_id
        db.commit()

    paused, release = threading.Event(), threading.Event()
    original_analyze = service.analyze_initial_session

    def pause():
        paused.set()
        assert release.wait(timeout=15), "Test did not release the analysis worker."

    def analyze(*args, **kwargs):
        from app.services.adaptive_import.memory_budget import current_budget
        budget = current_budget()
        # All supported source imports now use the disk-indexed message-wise
        # processing lane; ZIP v1 remains budgeted but not streaming.
        assert budget is not None
        assert budget.streaming == (streaming if bounded_zip else True)
        if pause_at == "before_parse":
            pause()
        return original_analyze(*args, **kwargs)

    def before_publish(_connection, _cursor, statement, parameters, _context, _many):
        if pause_at != "before_publish" or not statement.startswith("UPDATE background_jobs"):
            return
        values = parameters.values() if isinstance(parameters, dict) else parameters
        if "committed" in values:
            pause()

    monkeypatch.setattr(service, "analyze_initial_session", analyze)
    event.listen(engine, "before_cursor_execute", before_publish)
    root = tmp_path / "imports" / str(import_id)

    def cancel():
        with factory() as db:
            db.execute(text("SET LOCAL lock_timeout = '3s'"))
            db.execute(text("SET LOCAL statement_timeout = '5s'"))
            scope = OwnershipScope(owner_id)
            if via_tasks:
                result = cancel_task(job_id, db=db, ownership_scope=scope)
                assert result.status == "cancelling"
            else:
                cancel_adaptive_import_session(import_id, db=db, ownership_scope=scope)

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            worker = executor.submit(process_background_job, job_id, session_factory=factory)
            try:
                assert paused.wait(timeout=10)
                # The worker has already flushed imports, holding its row lock.
                # Cancel must update only BackgroundJob and return immediately.
                executor.submit(cancel).result(timeout=7)
                assert root.exists()
                assert (root / ("synthetic.zip" if bounded_zip else "synthetic.json")).is_file()
                with factory() as db:
                    assert db.get(BackgroundJob, job_id).status == "cancelling"
                    assert db.get(ImportRecord, import_id).session_state == "ANALYZING"
            finally:
                release.set()
                worker.result(timeout=20)
        with factory() as db:
            assert db.get(BackgroundJob, job_id).status == "cancelled"
            assert db.get(ImportRecord, import_id).session_state == "CANCELED"
            assert db.query(Conversation).count() == 0
            assert db.query(ImportInputGroup).filter_by(import_id=import_id).count() == 0
            assert db.query(ImportStructureFamily).filter_by(import_id=import_id).count() == 0
        assert not root.exists()
    finally:
        release.set()
        event.remove(engine, "before_cursor_execute", before_publish)
        get_settings.cache_clear()


@pytest.mark.parametrize("streaming", [False, True], ids=["small-zip-v1", "bounded-zip-v2"])
def test_bounded_and_standard_parsers_share_a_transaction_scoped_postgres_lane(
    isolated_schema, tmp_path, monkeypatch, streaming,
):
    from app.services.adaptive_import.memory_budget import import_analysis_admission, current_budget
    from app.services.uploads import UploadLimitError, bounded_analysis_admission_sync
    engine, migrate = isolated_schema
    migrate("head")
    monkeypatch.setenv("IMPORT_STORAGE_DIR", str(tmp_path / "imports"))
    monkeypatch.setenv("UPLOAD_MAX_ACTIVE_ANALYSIS", "2")
    monkeypatch.setenv("IMPORT_BOUNDED_ZIP_ENABLED", "true" if streaming else "false")
    monkeypatch.setattr("app.services.adaptive_import.memory_budget.effective_total_memory_bytes",
                        lambda: 1024**3)
    monkeypatch.setattr("app.services.uploads.available_memory_bytes", lambda: 224 * 1024**2)
    get_settings.cache_clear()
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        with factory() as first, factory() as other:
            owner = User(role="ADMIN", status="ACTIVE")
            first.add(owner)
            first.flush()
            record = service.begin_session(first, 1, owner_user_id=owner.id)
            service.add_session_source_stream(first, record, "synthetic.zip", BytesIO(small_conversation_zip()),
                                             max_file_bytes=1024**2)
            first.commit()
            with import_analysis_admission(first, record, force_memory_check=True):
                assert current_budget() is not None
                assert current_budget().streaming == streaming
                assert current_budget().reserve_bytes == 128 * 1024**2
                # The local semaphore has a second slot, so this assertion
                # reaches the PostgreSQL transaction lane rather than timing
                # out on the in-process slot.
                with pytest.raises(UploadLimitError) as error:
                    with bounded_analysis_admission_sync([1], db=other, force_memory_check=True,
                                                         required_memory_bytes=1):
                        pytest.fail("Another database session entered the held lane.")
                assert error.value.code == "UPLOAD_QUEUE_FULL"
            first.rollback()
            with bounded_analysis_admission_sync([1], db=other, force_memory_check=True,
                                                 required_memory_bytes=1):
                assert other.scalar(text("SELECT 1")) == 1
            other.rollback()
    finally:
        get_settings.cache_clear()


@pytest.fixture
def controlled_analysis(isolated_schema, tmp_path, monkeypatch):
    engine, migrate = isolated_schema
    migrate("head")
    monkeypatch.setenv("IMPORT_STORAGE_DIR", str(tmp_path / "imports"))
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setattr("app.services.uploads.available_memory_bytes", lambda: 16 * 1024**3)
    get_settings.cache_clear()
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        owner = User(normalized_email="execution-fence@example.test")
        db.add(owner)
        db.flush()
        record = service.begin_session(db, 1, owner_user_id=owner.id)
        service.add_session_source_stream(db, record, "synthetic.json", BytesIO(
            b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[{"role":"Prompt","say":"Synthetic"}]}',
        ), max_file_bytes=1024**2)
        job = service.queue_session_analysis(db, record)
        db.commit()
        assert claim_next_job(db, job_type="adaptive_import_analysis") == job.id
        db.commit()
        values = factory, owner.id, record.id, job.id, tmp_path / "imports" / str(record.id)
    try:
        yield values
    finally:
        get_settings.cache_clear()


def test_a_live_analysis_lease_prevents_time_only_orphan_cancellation(controlled_analysis):
    from datetime import datetime, timedelta, timezone
    from app.services.background_jobs import _analysis_execution_lock, recover_stale_jobs
    factory, _, import_id, job_id, root = controlled_analysis
    with factory() as writer, factory() as recovery:
        assert _analysis_execution_lock(writer, job_id)
        job = recovery.get(BackgroundJob, job_id)
        job.status = "cancelling"
        job.payload = {**job.payload, "source_disposition": "retain"}
        job.heartbeat_at = datetime.now(timezone.utc) - timedelta(hours=1)
        recovery.commit()
        assert recover_stale_jobs(recovery, 60) == 0
        recovery.commit()
        recovery.expire_all()
        assert recovery.get(BackgroundJob, job_id).status == "cancelling"
        assert recovery.get(ImportRecord, import_id).session_state == "ANALYZING"
        writer.rollback()  # Models the dead writer's connection releasing its lease.
        assert recover_stale_jobs(recovery, 60) == 1
        recovery.commit()
        assert recovery.get(ImportRecord, import_id).session_state == "PAUSED"
        assert (root / "synthetic.json").is_file()


@pytest.mark.parametrize("fail_after_release", [False, True])
def test_superseded_execution_cannot_publish_or_mark_new_execution_failed(controlled_analysis, monkeypatch, fail_after_release):
    factory, _, import_id, job_id, root = controlled_analysis
    paused, release = threading.Event(), threading.Event()
    original = service.analyze_initial_session

    def analyze(*args, **kwargs):
        paused.set()
        assert release.wait(15)
        if fail_after_release:
            raise RuntimeError("Synthetic obsolete execution failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "analyze_initial_session", analyze)
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker = executor.submit(process_background_job, job_id, session_factory=factory)
        try:
            assert paused.wait(10)
            with factory() as db:
                job = db.get(BackgroundJob, job_id)
                # Simulate another claim identity, including an unchanged
                # timestamp/count. The execution token must still fence it.
                job.payload = {**job.payload, "execution_token": "synthetic-new-execution"}
                job.phase = "new_execution"
                db.commit()
        finally:
            release.set()
            worker.result(20)
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        assert job.status == "processing" and job.phase == "new_execution"
        assert job.payload["execution_token"] == "synthetic-new-execution"
        assert db.query(ImportInputGroup).filter_by(import_id=import_id).count() == 0
        assert db.query(Conversation).count() == 0
    assert (root / "synthetic.json").is_file()


def test_bounded_checkpoint_observes_stop_before_next_parse(controlled_analysis, monkeypatch):
    import time
    from app.schemas.task import TaskCancellationRequest
    from app.services.adaptive_import.memory_budget import checkpoint
    factory, owner_id, import_id, job_id, root = controlled_analysis
    paused, release = threading.Event(), threading.Event()

    def analyze(*_args, **_kwargs):
        paused.set()
        assert release.wait(15)
        # Exercise the real throttled read after its 250-ms interval. No parser,
        # progress callback or terminal publication is needed to observe stop.
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            checkpoint()
            time.sleep(0.01)
        pytest.fail("Bounded checkpoint did not observe the acknowledged stop request.")

    monkeypatch.setattr(service, "analyze_initial_session", analyze)
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker = executor.submit(process_background_job, job_id, session_factory=factory)
        try:
            assert paused.wait(10)
            with factory() as db:
                result = cancel_task(job_id, db=db, ownership_scope=OwnershipScope(owner_id),
                                     payload=TaskCancellationRequest(source_disposition="retain"))
                assert result.status == "cancelling"
                assert result.progress_updated_at is not None
        finally:
            release.set()
            worker.result(15)
    with factory() as db:
        assert db.get(BackgroundJob, job_id).status == "cancelled"
        assert db.get(ImportRecord, import_id).session_state == "PAUSED"
    assert (root / "synthetic.json").is_file()


def test_claim_identity_fences_heartbeat_requeue_and_processor_entry(controlled_analysis):
    from datetime import datetime, timedelta, timezone
    from app.services.task_worker import _requeue_unstarted_task
    from app.services.worker_liveness import refresh_active_task_heartbeat
    factory, _, import_id, job_id, _ = controlled_analysis
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        old = (job.attempt_count, job.started_at, job.payload["execution_token"])
        old_heartbeat = datetime.now(timezone.utc) - timedelta(minutes=2)
        job.payload = {**job.payload, "execution_token": "synthetic-new-claim"}
        job.heartbeat_at = old_heartbeat
        db.commit()
        assert refresh_active_task_heartbeat(db, task_kind="job", task_id=job_id, execution=old) is False
        db.commit()
    _requeue_unstarted_task("job", job_id, factory, execution=old)
    process_background_job(job_id, factory, expected_execution=old)
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        assert job.status == "processing" and job.heartbeat_at == old_heartbeat
        assert job.payload["execution_token"] == "synthetic-new-claim"
        assert db.query(ImportInputGroup).filter_by(import_id=import_id).count() == 0
        assert db.query(Conversation).count() == 0
        current = (job.attempt_count, job.started_at, job.payload["execution_token"])
        assert refresh_active_task_heartbeat(db, task_kind="job", task_id=job_id, execution=current)
        db.commit()


def test_cancellation_between_progress_read_and_write_keeps_cancelling_phase(controlled_analysis):
    from app.services.background_jobs import request_background_job_cancellation
    factory, _, import_id, job_id, root = controlled_analysis
    engine = factory.kw["bind"]
    original_source = (root / "synthetic.json").read_bytes()
    processor_thread = threading.get_ident()
    cancellation_requested = threading.Event()
    intervened = []
    progress_committed = []
    cancellation = None

    def cancel():
        with factory() as cancel_db:
            # This is a competing canonical write, not the independent API
            # stop record. Bound the fixture so a regression cannot hang CI.
            cancel_db.execute(text("SET LOCAL lock_timeout = '5000ms'"))
            cancel_db.execute(text("SET LOCAL statement_timeout = '10000ms'"))
            job = cancel_db.get(BackgroundJob, job_id)
            request_background_job_cancellation(job, source_disposition="retain")
            cancellation_requested.set()
            cancel_db.commit()

    def cancel_before_progress_write(connection, cursor, statement, parameters, context, executemany):
        nonlocal cancellation
        if intervened or not context.isupdate or "UPDATE background_jobs" not in statement:
            return
        intervened.append(True)
        cancellation = executor.submit(cancel)
        assert cancellation_requested.wait(5), "Competing cancellation did not reach its write."
        # persist_report has already locked this row. Waiting for cancellation
        # COMMIT inside before_cursor_execute would deadlock the lock owner.
        assert not cancellation.done()

    def await_cancellation_after_progress_commit(_session):
        if threading.get_ident() != processor_thread or not intervened or progress_committed:
            return
        progress_committed.append(True)
        # Session.after_commit runs after the actual PostgreSQL COMMIT releases
        # the row lock; Engine.commit runs before that and cannot be used here.
        cancellation.result(timeout=10)

    with ThreadPoolExecutor(max_workers=1) as executor:
        event.listen(engine, "before_cursor_execute", cancel_before_progress_write)
        event.listen(factory.class_, "after_commit", await_cancellation_after_progress_commit)
        try:
            process_background_job(job_id, factory)
        finally:
            event.remove(engine, "before_cursor_execute", cancel_before_progress_write)
            event.remove(factory.class_, "after_commit", await_cancellation_after_progress_commit)
        assert intervened and progress_committed
        cancellation.result(timeout=10)
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        assert job.status == "cancelled" and job.phase == "cancelled"
        assert job.result["source_retained"] is True
        assert db.get(ImportRecord, import_id).session_state == "PAUSED"
        assert db.query(Conversation).count() == 0
    assert (root / "synthetic.json").read_bytes() == original_source


def test_old_failed_retry_rechecks_session_after_concurrent_replacement(controlled_analysis):
    from fastapi import HTTPException
    from app.api.routes.tasks import retry_task
    factory, owner_id, import_id, job_id, _ = controlled_analysis
    with factory() as db:
        record, job = db.get(ImportRecord, import_id), db.get(BackgroundJob, job_id)
        record.session_state, record.status = "FAILED", "failed"
        job.status, job.phase = "failed", "analysis_failed"
        db.commit()
    waiting = threading.Event()
    engine = factory.kw["bind"]
    retry_thread = [None]

    def lock_started(connection, cursor, statement, parameters, context, executemany):
        if (threading.get_ident() == retry_thread[0] and "FROM imports" in statement
                and "FOR UPDATE" in statement):
            waiting.set()

    def retry():
        retry_thread[0] = threading.get_ident()
        with factory() as db:
            return retry_task(job_id, db=db, ownership_scope=OwnershipScope(owner_id))

    event.listen(engine, "before_cursor_execute", lock_started)
    try:
        with factory() as replacement, ThreadPoolExecutor(max_workers=1) as executor:
            record = replacement.get(ImportRecord, import_id, with_for_update=True)
            next_job = service.queue_session_analysis(replacement, record)
            next_id = next_job.id
            pending = executor.submit(retry)
            try:
                assert waiting.wait(10), "Retry did not refresh/lock its session before mutating it"
            finally:
                # Publish the new association while the old retry is waiting.
                replacement.commit()
            with pytest.raises(HTTPException) as caught:
                pending.result(10)
            assert caught.value.status_code == 409
    finally:
        event.remove(engine, "before_cursor_execute", lock_started)
    with factory() as db:
        assert db.get(BackgroundJob, job_id).status == "failed"
        assert db.get(BackgroundJob, next_id).status == "queued"
        assert db.get(ImportRecord, import_id).analysis_summary["analysis_task_id"] == str(next_id)
        assert db.query(BackgroundJob).count() == 2
        assert db.query(Conversation).count() == 0


@pytest.mark.parametrize("rollback", [False, True])
def test_source_exclusion_is_atomic_with_cleanup_after_outer_commit(controlled_analysis, rollback):
    from app.models.source_artifact import SourceArtifact
    factory, _, import_id, job_id, root = controlled_analysis
    with factory() as db:
        record = db.get(ImportRecord, import_id)
        record.status, record.session_state, record.phase = "paused", "PAUSED", "paused"
        db.get(BackgroundJob, job_id).status = "cancelled"
        service.add_session_source_stream(db, record, "second.json", BytesIO(
            b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[{"role":"Prompt","say":"Second"}]}'),
            max_file_bytes=1024**2)
        record.file_count = 2
        service._refresh_source_fingerprint(record)
        service.analyze_initial_session(db, record)
        db.commit()
        removed_id = next(item.id for item in record.artifacts if item.filename == "synthetic.json")
        old_draft = root.parent / record.draft_storage_uri
        old_bytes = old_draft.read_bytes()
    with factory() as writer, factory() as reader:
        record = writer.get(ImportRecord, import_id, with_for_update=True)
        with writer.begin_nested():
            service.exclude_session_source(writer, record, writer.get(SourceArtifact, removed_id))
        assert (root / "synthetic.json").is_file()
        assert old_draft.read_bytes() == old_bytes
        assert record.draft_storage_uri != str(old_draft.relative_to(root.parent))
        assert reader.get(SourceArtifact, removed_id) is not None
        assert reader.get(ImportRecord, import_id).file_count == 2
        if rollback:
            writer.rollback()
        else:
            writer.commit()
        reader.expire_all()
        assert (reader.get(SourceArtifact, removed_id) is not None) == rollback
        assert reader.get(ImportRecord, import_id).file_count == (2 if rollback else 1)
        assert (root / "synthetic.json").exists() == rollback
        if rollback:
            assert old_draft.read_bytes() == old_bytes
        else:
            assert not old_draft.exists()
        assert (root / "second.json").is_file()
        assert reader.query(Conversation).count() == 0


def test_zip_asset_batch_rechecks_concurrent_winners_and_keeps_private_references(
    isolated_schema, tmp_path, monkeypatch,
):
    """A separate transaction wins between the locked lookup and bulk INSERT."""
    import hashlib
    from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
    from app.services.assets.asset_store import get_asset_store
    from app.services.canonical.persistence import CommitImportError, commit_import_preview

    engine, migrate = isolated_schema
    migrate("head")
    monkeypatch.setenv("IMPORT_STORAGE_DIR", str(tmp_path / "imports"))
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("IMPORT_BOUNDED_ZIP_ENABLED", "true")
    monkeypatch.setattr("app.services.uploads.available_memory_bytes", lambda: 16 * 1024**3)
    get_settings.cache_clear()
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    store = get_asset_store()
    winners = []
    competing = False

    def win_insert(_connection, _cursor, statement, *_):
        nonlocal competing
        if not competing or not statement.startswith("INSERT INTO asset_objects "):
            return
        competing = False
        body = b"\x89PNG\r\n\x1a\nsynthetic-" + str(len(winners)).encode()
        staged = store.stage(BytesIO(body), max_bytes=len(body))
        key = store.object_key()
        store.promote(staged.path, key)
        with factory() as rival:
            row = AssetObject(sha256=hashlib.sha256(body).hexdigest(), byte_size=len(body),
                              storage_backend="local", storage_key=key, detected_mime_type="image/png",
                              scan_status="clean", status="available" if winners else "quarantined")
            rival.add(row)
            rival.commit()
            winners.append((row.id, key, body))

    def preview(email):
        with factory() as db:
            owner = User(normalized_email=email, status="ACTIVE")
            db.add(owner)
            db.flush()
            record = service.begin_session(db, 1, owner_user_id=owner.id)
            service.add_session_source_stream(db, record, "synthetic.zip", BytesIO(small_conversation_zip()),
                                              max_file_bytes=1024**2)
            job = service.queue_session_analysis(db, record)
            db.commit()
            assert claim_next_job(db, job_type="adaptive_import_analysis") == job.id
            db.commit()
        process_background_job(job.id, session_factory=factory)
        with factory() as db:
            assert db.get(ImportRecord, record.id).session_state == "READY"
        return record.id, owner.id

    event.listen(engine, "before_cursor_execute", win_insert)
    try:
        first, owner = preview("zip-first@example.test")
        competing = True
        with factory() as db:
            with pytest.raises(CommitImportError, match="no conversation was published"):
                commit_import_preview(first, db)
            assert len(winners) == db.query(AssetObject).count() == 1
            assert not db.query(Conversation).count() and not db.query(Attachment).count()
            db.get(AssetObject, winners[0][0]).status = "available"
            db.commit()
        competing = True
        with factory() as db:
            cid, = commit_import_preview(first, db).conversation_ids
            assert len(winners) == 2 and db.get(Conversation, cid).owner_user_id == owner
        second, other = preview("zip-second@example.test")
        with factory() as db:
            other_cid, = commit_import_preview(second, db).conversation_ids
            assert other != owner and db.get(Conversation, other_cid).owner_user_id == other
            assert db.query(AssetObject).count() == 14
            assert db.query(Attachment).count() == 28
            assert db.query(MessageVersionAttachment).count() == 26
            for asset_id, key, body in winners:
                rows = db.query(Attachment).filter_by(asset_object_id=asset_id).all()
                assert {row.conversation_id for row in rows} == {cid, other_cid}
                assert all(row.import_id is None and row.status == "available" for row in rows)
                assert store.resolve_key(key).read_bytes() == body
        assert not list((tmp_path / "assets" / "quarantine").iterdir())
        assert sum(path.is_file() for path in (tmp_path / "assets" / "objects").rglob("*")) == 14
    finally:
        event.remove(engine, "before_cursor_execute", win_insert)
        get_settings.cache_clear()


@pytest.mark.parametrize("profile", ["chatgpt_exporter_json", "chatgpt_exporter_combo",
                                     "chat_reader_canjson_v1", "chat_reader_canjson_v2"])
def test_ordinary_commit_recovers_from_parser_contention(pg_client, tmp_path, profile):
    import json
    from test_canjson_parser import _jsonl, _manifest, _message
    from app.models.message_version import MessageVersion
    from app.services.import_queue import finish_failed_commit

    client, factory = pg_client
    sources = [("ordinary.json", _json_file())]
    expected = ["Content 0", "Content 1"]
    if profile == "chatgpt_exporter_combo":
        sources.append(("ordinary.md", _markdown_file()))
    if profile == "chat_reader_canjson_v1":
        raw = {"format": "chat-reader-canonical-export", "version": 1, "conversation": {"id": "legacy", "title": "Legacy"},
               "messages": [{"id": "first", "order_key": "0001", "role": "assistant",
                             "current_version": {"id": "original", "display_text": "Legacy body"}}]}
        sources = [("ordinary.canonical.json", json.dumps(raw).encode())]
        expected = ["Legacy body"]
    if profile == "chat_reader_canjson_v2":
        data = _jsonl(_manifest(), _message(), {"record_type": "end", "message_count": 1})
        sources = [("ordinary.canonical.jsonl.gz", gzip.compress(data))]
        expected = ["# Heading\n\nBody"]
    preview = client.post("/api/imports/preview", files=[("files", source) for source in sources])
    assert preview.status_code == 200 and preview.json()["can_commit"]
    iid = uuid.UUID(preview.json()["import_id"])
    source_dir = tmp_path / "IMPORT" / str(iid)
    task = f"/api/tasks/{iid}"
    assert client.post(f"/api/imports/{iid}/commit", json={}).status_code == 202
    with factory() as db:
        assert claim_next_import(db) == iid
        record = db.get(ImportRecord, iid)
        assert record.source_profile == profile
        originals = {a.filename: source_dir / a.safe_filename for a in record.artifacts}
        draft = source_dir.parent / record.draft_storage_uri
        first = record.attempt_count, record.started_at
        db.commit()
    with factory() as holder:
        assert uploads.try_analysis_lane(holder, shared=False)
        assert process_import(iid, session_factory=factory) is None
        assert holder.query(Conversation).count() == 0
        waiting = holder.get(ImportRecord, iid)
        assert draft.is_file() and all(originals[name].read_bytes() == content for name, content in sources)
        assert (waiting.status, waiting.phase, waiting.error_message) == ("queued", "waiting_resources", None)
        assert waiting.attempt_count == 0 and waiting.next_run_at
        assert claim_next_import(holder) is None
    receipt = client.get(task).json()
    assert receipt["resource_wait"]["reason"] == "UPLOAD_QUEUE_FULL" and receipt["cancellable"]
    if profile == "chatgpt_exporter_json":
        with factory() as db:
            db.get(ImportRecord, iid).next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
    else:
        assert client.post(task + "/cancel").json()["status"] == "cancelled"
        path, raw = originals[sources[0][0]], sources[0][1]
        path.write_bytes(b"x" + raw[1:])
        mismatch = client.post(task + "/retry")
        assert mismatch.status_code == 409 and mismatch.json()["detail"]["code"] == "PREVIEW_SOURCE_MISMATCH"
        path.write_bytes(raw)
        assert client.post(task + "/retry").json()["status"] == "queued"
    with factory() as db:
        assert claim_next_import(db) == iid
        db.commit()
        assert not finish_failed_commit(db, iid, first, RuntimeError("stale"), worker=True)
    assert process_import(iid, session_factory=factory) is not None
    assert process_import(iid, session_factory=factory) is None
    receipt = client.get(task).json()
    assert receipt["status"] == "committed" and receipt["attempt_count"] == 1
    with factory() as db:
        assert db.query(Conversation).one().id == db.get(ImportRecord, iid).conversation_id
        assert sorted(v.display_text for v in db.query(MessageVersion)) == expected
    assert not draft.exists() and all(not p.exists() for p in originals.values())


def test_running_ordinary_commit_rechecks_policy_and_keeps_its_original_expiry(pg_client):
    client, factory = pg_client
    preview = client.post("/api/imports/preview", files={"files": ("source.json", _json_file())})
    assert preview.status_code == 200
    iid = preview.json()["import_id"]
    assert client.post(f"/api/imports/{iid}/commit", json={}).status_code == 202
    from test_import_reentry import stop_running
    stop_running(client, iid)
    retry = f"/api/tasks/{iid}/retry"
    with factory() as db:
        row = db.get(ImportRecord, uuid.UUID(iid))
        expires = row.draft_expires_at
        policy = db.get(InstanceFeaturePolicy, 1)
        policy.allow_user_import = False
        db.commit()
        denied = client.post(retry)
        assert denied.status_code == 403 and denied.json()["detail"]["code"] == "IMPORT_DISABLED"
        policy.allow_user_import = True
        row.draft_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
        expired = client.post(retry)
        assert expired.status_code == 409 and expired.json()["detail"]["code"] == "IMPORT_SOURCE_EXPIRED"
        row.draft_expires_at = expires
        db.commit()
        assert client.post(retry).json()["status"] == "queued"
        db.refresh(row)
        assert row.draft_expires_at == expires
        assert claim_next_import(db) == row.id
        db.commit()
    assert process_import(uuid.UUID(iid), session_factory=factory) is not None
    assert client.get(f"/api/tasks/{iid}").json()["status"] == "committed"


def test_ordinary_resource_wait_requires_a_live_staged_draft_and_pressure(pg_client):
    client, factory = pg_client
    preview = client.post("/api/imports/preview", files={"files": ("source.json", _json_file())})
    assert preview.status_code == 200
    iid = uuid.UUID(preview.json()["import_id"])
    assert client.post(f"/api/imports/{iid}/commit", json={}).status_code == 202
    with factory() as db:
        assert claim_next_import(db) == iid
        db.commit()
        row = db.get(ImportRecord, iid)
        pressure = uploads._memory_pressure_error()
        from sqlalchemy.exc import OperationalError
        sql_error = OperationalError("select 1", {}, RuntimeError("connection lost"))
        for exc in (sql_error, ValueError("damaged input"), PermissionError(), uploads.UploadLimitError(
                "ACCOUNT_STORAGE_EXCEEDED", "quota", status_code=413)):
            assert not defer_resource(row, row, exc, stage="commit")
        assert not defer_resource(row, row, pressure, stage="analysis")
        for field, value in (
            ("source_profile", "native_conversation_append_v1"),
            ("analysis_summary", {"extension_device": "synthetic"}),
            ("analysis_summary", {"append_only": {"target": "synthetic"}}),
            ("analysis_summary", {"_source_cleanup": {"reason": "abandoned"}}),
            ("draft_expires_at", datetime.now(timezone.utc) - timedelta(seconds=1)),
            ("file_count", 2), ("draft_storage_uri", "absent"), ("draft_sha256", None), ("source_fingerprint", "stale"),
        ):
            previous = getattr(row, field)
            setattr(row, field, value)
            assert not defer_resource(row, row, pressure, stage="commit")
            setattr(row, field, previous)
        artifact = row.artifacts[0]
        source_name = artifact.safe_filename
        for invalid in ("missing.json", "../outside.json"):
            artifact.safe_filename = invalid
            assert not defer_resource(row, row, pressure, stage="commit")
        artifact.safe_filename = source_name
        assert row.status == "processing" and row.attempt_count == 1
        assert defer_resource(row, row, pressure, stage="commit")
        assert row.status == "queued" and row.attempt_count == 0
        assert row.analysis_summary["resource_wait"]["reason"] == "UPLOAD_MEMORY_PRESSURE"
        db.rollback()


@pytest.mark.parametrize("change", ["uploaded", "draft", "disabled"])
def test_ordinary_auto_retry_respects_first_upload_draft_and_revocation(pg_client, tmp_path, change):
    from app.services.adaptive_import.source_cleanup import cleanup_terminal_import_sources

    client, factory = pg_client
    preview = client.post("/api/imports/preview", files={"files": ("source.json", _json_file())})
    assert preview.status_code == 200
    iid = uuid.UUID(preview.json()["import_id"])
    commit = f"/api/imports/{iid}/commit"
    task = f"/api/tasks/{iid}"
    assert client.post(commit, json={}).status_code == 202
    root = tmp_path / "IMPORT"
    with factory() as db:
        assert claim_next_import(db) == iid
        row = db.get(ImportRecord, iid)
        original = root / str(iid) / row.artifacts[0].safe_filename
        draft = root / row.draft_storage_uri
        assert defer_resource(row, row, uploads._memory_pressure_error(), stage="commit")
        now = datetime.now(timezone.utc)
        row.next_run_at = now - timedelta(seconds=1)
        if change == "uploaded":
            row.artifacts[0].created_at = now - timedelta(hours=24, seconds=1)
        elif change == "draft":
            row.draft_expires_at = now - timedelta(seconds=1)
        else:
            db.get(InstanceFeaturePolicy, 1).allow_user_import = False
        db.commit()
        assert claim_next_import(db) == iid
        db.commit()
    assert cleanup_terminal_import_sources(factory, root)["completed"] == 0
    assert process_import(iid, session_factory=factory) is None
    code, status = ("IMPORT_DISABLED", 403) if change == "disabled" else ("IMPORT_SOURCE_EXPIRED", 409)
    response = client.get(task).json()
    assert response["status"] == "failed" and response["failure"]["code"] == code
    assert response["error_message"] == code and response["resource_wait"] is None
    for url in (task + "/retry", commit):
        denied = client.post(url, json={})
        assert denied.status_code == status and denied.json()["detail"]["code"] == code
    with factory() as db:
        assert claim_next_import(db) is None and db.query(Conversation).count() == 0
    assert original.is_file() and draft.is_file()
    if change == "disabled":
        with factory() as db:
            db.get(InstanceFeaturePolicy, 1).allow_user_import = True
            db.commit()
        assert client.post(task + "/retry").json()["status"] == "queued"
        with factory() as db:
            assert claim_next_import(db) == iid
            db.commit()
        assert process_import(iid, session_factory=factory) is not None
    else:
        assert cleanup_terminal_import_sources(factory, root)["completed"] == 1
        assert not draft.exists() and original.exists() == (change == "draft")
