"""Two real executors: Context commits while an index transaction is in flight."""
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.background_job import BackgroundJob
from app.models.export_artifact import ExportArtifact
from app.models.import_record import ImportRecord
from app.models.task_execution_control import TaskExecutionControl
from app.models.user import User
from app.services import worker_supervisor as supervisor
from app.services.background_jobs import queue_conversation_derived_rebuild
from app.services.execution_control import SLOT
from app.services.ownership import OwnershipScope
from test_attachment_bundle_postgres import bundle_state, isolated_schema  # noqa: F401
from test_attachment_bundle import queue

pytestmark = pytest.mark.skipif(os.environ.get('SETTINGS_POSTGRES_INTEGRATION') != '1', reason='requires disposable PostgreSQL')


def test_partner_admission_skips_impossible_backlog_and_finds_independent_tail(bundle_state, monkeypatch):
    from sqlalchemy import event, func
    from app.models.support_request import UserLimitOverride
    from app.services import extension_parallel
    from app.services.feature_policies import get_feature_policy

    factory = bundle_state["factory"]
    engine = factory.kw["bind"]
    owner, other = bundle_state["owners"]
    cid, independent, foreign = bundle_state["sources"]
    start = datetime.now(timezone.utc) - timedelta(minutes=10)
    mib = 1024 ** 2

    def refresh(key, who, offset):
        return BackgroundJob(owner_user_id=who, job_type="toc_refresh",
            queued_at=start + timedelta(seconds=offset), payload={"conversation_id": str(key)})

    with factory() as db:
        get_feature_policy(db).maximum_background_tasks = 2
        db.add(UserLimitOverride(user_id=owner, background_tasks=2))
        db.add_all([refresh(cid, owner, index) for index in range(301)])
        db.commit()
        primary = supervisor.claim(db)
    statements = []

    def capture(*_):
        statements.append(1)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        for capacity, available, limit in ((512, 470, 2), (1024, 160, 2), (1024, 820, 1), (1024, 820, 2)):
            monkeypatch.setattr(extension_parallel, "effective_total_memory_bytes", lambda: capacity * mib)
            monkeypatch.setattr(extension_parallel, "available_memory_bytes", lambda: available * mib)
            with factory() as db:
                db.get(UserLimitOverride, owner).background_tasks = limit
                db.commit()
                statements.clear()
                assert supervisor.claim(db, partner=primary[2]) is None
                assert len(statements) <= 24
                assert db.query(func.sum(BackgroundJob.attempt_count)).scalar() == 1
                assert db.query(BackgroundJob).filter_by(status="queued").count() == 300
        with factory() as db:
            own_tail = refresh(independent, owner, 301)
            other_tail = refresh(foreign, other, 302)
            db.add_all([own_tail, other_tail])
            db.get(UserLimitOverride, owner).background_tasks = 1
            db.commit()
            statements.clear()
            assert supervisor.claim(db, partner=primary[2])[1] == other_tail.id
            assert len(statements) <= 32
            db.get(BackgroundJob, other_tail.id).status = "committed"
            db.get(TaskExecutionControl, supervisor.SECONDARY).finished_at = datetime.now(timezone.utc)
            db.commit()
            assert supervisor.claim(db, partner=primary[2]) is None
            assert db.get(BackgroundJob, own_tail.id).attempt_count == 0
            db.get(UserLimitOverride, owner).background_tasks = 2
            db.commit()
            statements.clear()
            assert supervisor.claim(db, partner=primary[2])[1] == own_tail.id
            assert len(statements) <= 32
            assert db.query(func.sum(BackgroundJob.attempt_count)).scalar() == 3
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def test_plugin_partner_skips_conflicting_analyses_without_losing_locks_or_owner_turns(isolated_schema, monkeypatch):
    from sqlalchemy import event, func
    from app.services import background_parallel, extension_parallel
    from app.services.background_jobs import request_background_job_cancellation

    engine, migrate = isolated_schema
    migrate("head")
    monkeypatch.setattr(extension_parallel, "effective_total_memory_bytes", lambda: 1024**3)
    monkeypatch.setattr(extension_parallel, "available_memory_bytes", lambda: 700 * 1024**2)
    start = datetime.now(timezone.utc) - timedelta(minutes=10)
    primary, first, second = sorted(uuid.uuid4() for _ in range(3))
    with Session(engine) as db:
        db.add_all(User(id=key) for key in (primary, first, second))
        db.flush()

        def source(owner, offset, assets, *, queued=False):
            key = uuid.uuid4()
            summary = {"extension_device": "synthetic"}
            if assets is not None:
                summary.update(extension_transfer={"accepted": True},
                               bounded_plugin_source={"source": key.hex, "assets": assets})
            if offset == 2:
                # Valid PostgreSQL JSON, but field extraction would fail on U+0000.
                summary["legacy"] = "before\x00after"
            db.add(ImportRecord(id=key, owner_user_id=owner, status="queued" if queued else "analyzing",
                                queued_at=start + timedelta(seconds=offset), total_bytes=100,
                                source_profile="adaptive_json_markdown", source_fingerprint=key.hex,
                                analysis_summary=summary))
            return key

        def analysis(owner, offset, assets, *, delayed=False):
            key = source(owner, offset, assets)
            ref = key.hex if offset % 2 else str(key)
            if offset == 205:
                ref = "{" + str(key) + "}"  # A legacy UUID spelling accepted by signature().
            task = uuid.uuid4()
            db.add(BackgroundJob(id=task, owner_user_id=owner, job_type="adaptive_import_analysis",
                                 payload={"import_id": ref}, queued_at=start + timedelta(seconds=offset),
                                 next_run_at=start + timedelta(hours=1) if delayed else None))
            return task

        head = analysis(primary, 0, ["shared"])
        same_owner = analysis(primary, 1, [])
        for index in range(198):
            analysis(first, index + 2, ["shared"] if index % 2 else None)
        delayed = analysis(first, 200, [], delayed=True)
        held = analysis(first, 201, [])
        cancelled = analysis(first, 202, [])
        changed = analysis(first, 203, [])
        next_up = analysis(first, 204, [])
        following = analysis(first, 205, [])
        other = analysis(second, 206, [])
        commit = source(second, 207, [], queued=True)
        db.commit()
        kind, task, token = supervisor.claim(db)
        assert (kind, task) == ("job", head) and db.info["bounded_plugin"]

    # Change both a queued task and its source between the speculative proof
    # and the locking read. Neither a stale task nor a stale proof may win.
    original = background_parallel.signature
    seen = set()

    def race(db, kind, row):
        proof = original(db, kind, row)
        if row.id in (cancelled, changed) and row.id not in seen:
            seen.add(row.id)
            with Session(engine) as writer:
                writer.execute(text("SET LOCAL lock_timeout='250ms'"))
                if row.id == cancelled:
                    request_background_job_cancellation(writer.get(BackgroundJob, cancelled), source_disposition="retain")
                else:
                    record = writer.get(ImportRecord, uuid.UUID(row.payload["import_id"]))
                    binding = record.analysis_summary["bounded_plugin_source"]
                    record.analysis_summary = {**record.analysis_summary,
                                               "bounded_plugin_source": {**binding, "assets": ["shared"]}}
                writer.commit()
        return proof

    monkeypatch.setattr(background_parallel, "signature", race)
    statements = []

    def count(*_):
        statements.append(1)

    with Session(engine) as locker:
        locker.get(BackgroundJob, held, with_for_update=True)
        # The other account gets its turn before the older, deeper queue.
        # A fresh session must recover the secondary cursor from the slot.
        for kind, expected in (("job", next_up), ("job", other), ("job", following),
                               ("import", commit), ("job", same_owner)):
            with Session(engine) as db:
                statements.clear()
                event.listen(engine, "before_cursor_execute", count)
                try:
                    selected = supervisor.claim(db, partner=token)
                finally:
                    event.remove(engine, "before_cursor_execute", count)
                assert selected[:2] == (kind, expected)
                assert len(statements) <= 64
                task = db.get(BackgroundJob if kind == "job" else ImportRecord, expected)
                assert task.attempt_count == 1
                task.status = "committed"
                db.get(TaskExecutionControl, supervisor.SECONDARY).finished_at = datetime.now(timezone.utc)
                db.commit()
        with Session(engine) as db:
            assert supervisor.claim(db, partner=token) is None
            assert seen == {cancelled, changed}
            assert db.get(BackgroundJob, cancelled).status == "cancelled"
            assert all(db.get(BackgroundJob, key).status == "queued" for key in (held, delayed, changed))
            assert db.query(func.sum(BackgroundJob.attempt_count)).scalar() == 5
            assert db.query(func.sum(ImportRecord.attempt_count)).scalar() == 1
    with Session(engine) as db:
        assert supervisor.claim(db, partner=token)[:2] == ("job", held)


def test_finished_slots_share_one_probe_but_pending_secondary_still_requires_reconciliation(isolated_schema, monkeypatch):
    from sqlalchemy import event

    engine, migrate = isolated_schema
    migrate("head")
    monkeypatch.setattr(supervisor, "engine", engine)
    now = datetime.now(timezone.utc)

    def factory():
        return Session(engine)

    with factory() as db:
        for slot in (SLOT, supervisor.SECONDARY):
            db.add(TaskExecutionControl(slot=slot, task_kind="job", task_id=uuid.uuid4(), token=uuid.uuid4(),
                                        attempt=1, started_at=now, progress_at=now, finished_at=now))
        db.commit()
    statements = []

    def count(*_):
        statements.append(1)

    event.listen(engine, "before_cursor_execute", count)
    try:
        assert supervisor.reconcile_pending(factory)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(statements) == 2  # Transaction-local deadlines and both slots.
    with factory() as db:
        db.get(TaskExecutionControl, supervisor.SECONDARY).finished_at = None
        db.commit()
    retired = []
    with supervisor.session_lease(engine, supervisor.lock_for(supervisor.SECONDARY)) as lease:
        assert lease is not None
        assert not supervisor.reconcile_pending(factory, retire_idle=lambda: retired.append(True))
        assert retired == [True]
        with factory() as db:
            assert db.get(TaskExecutionControl, supervisor.SECONDARY).stop_reason == "supervisor_replaced"
            assert db.get(TaskExecutionControl, SLOT).stop_requested_at is None


def test_tightening_parallelism_preserves_running_tokens_and_stops_next_claim(bundle_state, monkeypatch):
    from app.models.support_request import UserLimitOverride
    from app.services import background_parallel, extension_parallel
    from app.services.feature_policies import get_feature_policy, scoped_policy

    factory = bundle_state["factory"]
    owner = bundle_state["owners"][0]
    monkeypatch.setattr(extension_parallel, "effective_total_memory_bytes", lambda: 1024**3)
    monkeypatch.setattr(extension_parallel, "available_memory_bytes", lambda: 700 * 1024**2)
    with factory() as db:
        get_feature_policy(db).maximum_background_tasks = 2
        db.add(UserLimitOverride(user_id=owner, background_tasks=2))
        db.commit()
    ids = [queue(bundle_state, "context_package") for _ in range(3)]
    with factory() as db:
        primary = supervisor.claim(db)
        secondary = supervisor.claim(db, partner=primary[2])
        assert [primary[1], secondary[1]] == ids[:2]

    with factory() as settings:
        get_feature_policy(settings).maximum_background_tasks = 1
        settings.commit()
    with factory() as db:
        assert scoped_policy(db, owner)["background_tasks"] == 1
        for slot, claim in ((SLOT, primary), (supervisor.SECONDARY, secondary)):
            active = db.get(TaskExecutionControl, slot)
            assert active.token == claim[2] and active.stop_requested_at is None
            assert db.get(BackgroundJob, claim[1]).status == "processing"
        db.get(BackgroundJob, secondary[1]).status = "committed"
        db.get(TaskExecutionControl, supervisor.SECONDARY).finished_at = datetime.now(timezone.utc)
        db.commit()
    with factory() as db, monkeypatch.context() as patch:
        patch.setattr(background_parallel, "signature", lambda *_: pytest.fail("serial mode scanned work"))
        assert supervisor.claim(db, partner=primary[2]) is None
        assert db.get(BackgroundJob, ids[2]).attempt_count == 0

    with factory() as settings:
        get_feature_policy(settings).maximum_background_tasks = 2
        settings.get(UserLimitOverride, owner).background_tasks = 1
        settings.commit()
    with factory() as db:
        assert supervisor.claim(db, partner=primary[2]) is None
        assert db.get(BackgroundJob, ids[2]).status == "queued"
    with factory() as settings:
        settings.get(UserLimitOverride, owner).background_tasks = None
        settings.commit()
    with factory() as db:
        assert scoped_policy(db, owner)["background_tasks"] == 2
        assert supervisor.claim(db, partner=primary[2])[1] == ids[2]
        assert db.get(BackgroundJob, ids[2]).attempt_count == 1


def test_occupied_preview_lane_leaves_analysis_queued_and_other_accounts_runnable(isolated_schema):
    from app.services.background_jobs import request_background_job_cancellation
    from app.services.uploads import _database_analysis_lane

    engine, migrate = isolated_schema
    migrate("head")
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        first, second = User(), User()
        db.add_all([first, second])
        db.flush()
        cancelled = BackgroundJob(owner_user_id=first.id, job_type="adaptive_import_analysis",
                                  queued_at=now - timedelta(seconds=11), payload={"import_id": str(uuid.uuid4())})
        analysis = BackgroundJob(owner_user_id=first.id, job_type="adaptive_import_analysis",
                                 queued_at=now - timedelta(seconds=10), payload={"import_id": str(uuid.uuid4())})
        work = ImportRecord(owner_user_id=second.id, status="queued", source_profile="adaptive_json_markdown",
                            draft_storage_uri="pending-draft", source_fingerprint=uuid.uuid4().hex,
                            queued_at=now - timedelta(seconds=5))
        export = BackgroundJob(owner_user_id=second.id, job_type="offline_package", queued_at=now)
        db.add_all([cancelled, analysis, work, export])
        db.flush()
        cancelled_id = cancelled.id
        analysis_id, import_id, export_id = analysis.id, work.id, export.id
        db.commit()

    with Session(engine) as preview, _database_analysis_lane(preview):
        with Session(engine) as db:
            assert supervisor.claim(db)[:2] == ("job", export_id)
            assert db.info["parser_blocked"] is False
            db.get(BackgroundJob, export_id).status = "committed"
            db.get(TaskExecutionControl, SLOT).finished_at = now
            db.commit()
        with Session(engine) as db:
            assert supervisor.claim(db) is None
            assert db.info["legacy_recovery_needed"] is False
            assert db.info["parser_blocked"] is True
        with Session(engine) as writer:
            writer.execute(text("SET LOCAL lock_timeout='250ms'"))
            request_background_job_cancellation(writer.get(BackgroundJob, cancelled_id), source_disposition="retain")
            writer.commit()
        with Session(engine) as reader:
            job = reader.get(BackgroundJob, analysis_id)
            for row in (job, reader.get(ImportRecord, import_id)):
                assert row.status == "queued" and row.attempt_count == 0
                assert row.started_at is None and row.next_run_at is None
            assert "execution_token" not in job.payload
            assert reader.get(TaskExecutionControl, SLOT).task_id == export_id
    with Session(engine) as db:
        assert supervisor.claim(db)[:2] == ("job", analysis_id)
        assert db.info["parser_blocked"] is False
        stopped = db.get(BackgroundJob, cancelled_id)
        assert stopped.status == "cancelled" and stopped.attempt_count == 0 and stopped.started_at is None
        assert "execution_token" not in stopped.payload
        assert db.get(BackgroundJob, analysis_id).attempt_count == 1
        db.get(BackgroundJob, analysis_id).status = "committed"
        db.get(TaskExecutionControl, SLOT).finished_at = now
        db.commit()
        assert supervisor.claim(db)[:2] == ("import", import_id)


def test_parser_reservation_bridges_short_races_and_preserves_exclusivity(isolated_schema, monkeypatch):
    from types import SimpleNamespace
    from app.services import execution_control, uploads

    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as first, Session(engine) as other, Session(engine) as observer:
        assert uploads.try_analysis_lane(first, shared=False)
        waits = []

        def finish_preview(seconds):
            waits.append(seconds)
            first.commit()

        monkeypatch.setattr(uploads, "time", SimpleNamespace(sleep=finish_preview))
        monkeypatch.setattr(execution_control, "shared_parser_allowed", lambda: True)
        uploads.reserve_analysis_before_writes(other)
        assert len(waits) == 1
        assert uploads.try_analysis_lane(observer, shared=True)
        assert not uploads.try_analysis_lane(first, shared=False)
        monkeypatch.setattr(execution_control, "shared_parser_allowed", lambda: False)
        monkeypatch.setattr(uploads, "time", SimpleNamespace(sleep=waits.append))
        with pytest.raises(uploads.UploadLimitError) as error:
            uploads.reserve_analysis_before_writes(first)
        assert error.value.code == "UPLOAD_QUEUE_FULL"
        assert 0 < sum(waits[1:]) <= 1.1
        other.rollback()
        assert not uploads.try_analysis_lane(first, shared=False)
        observer.rollback()
        uploads.reserve_analysis_before_writes(first)
        assert not uploads.try_analysis_lane(other, shared=True)


def test_waiting_scan_joins_rotation_then_yields_again_after_one_chunk(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        users = [User(), User()]
        db.add_all(users)
        db.flush()
        first, second = sorted(u.id for u in users)
        work = ImportRecord(owner_user_id=first, status="queued", source_profile="synthetic",
                            source_fingerprint=uuid.uuid4().hex, queued_at=now - timedelta(minutes=4))
        scan = BackgroundJob(owner_user_id=second, job_type="content_noise_scan",
                             queued_at=now - timedelta(minutes=3))
        normal = BackgroundJob(owner_user_id=first, job_type="conversation_merge", queued_at=now)
        db.add_all([work, scan, normal])
        db.flush()
        expected = [work.id, scan.id, normal.id, scan.id]
        db.commit()

    # Drop the connection between turns. Only the durable cursor and queue
    # timestamps may decide the next owner, including after a worker restart.
    for index, task_id in enumerate(expected):
        engine.dispose()
        with Session(engine) as db:
            if index == 1:
                assert supervisor.claim(db, offline_only=True) is None
                assert db.info["needs_regular_child"]
                db.rollback()
                assert db.get(BackgroundJob, task_id).attempt_count == 0
            kind, selected, token = supervisor.claim(db)
            assert selected == task_id
            control = db.get(TaskExecutionControl, SLOT)
            assert control.token == token and control.task_id == task_id
            row = db.get(ImportRecord if kind == "import" else BackgroundJob, task_id)
            if index == 1:
                # A new chunk gets its own wait, even though creation was old.
                row.status, row.phase = "queued", "scanning"
                row.queued_at = datetime.now(timezone.utc)
                row.started_at = None
                row.attempt_count = 0
            else:
                row.status = "committed"
            control.finished_at = datetime.now(timezone.utc)
            db.commit()


def test_scan_age_never_overrides_row_lock_or_retry_eligibility(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        user = User()
        db.add(user)
        db.flush()
        locked, delayed, waiting, fresh = [
            BackgroundJob(owner_user_id=user.id, job_type="content_noise_scan",
                          queued_at=now - timedelta(seconds=seconds))
            for seconds in (300, 240, 120, 10)
        ]
        delayed.next_run_at = now + timedelta(hours=1)
        normal = ImportRecord(owner_user_id=user.id, status="queued", source_profile="synthetic",
                              source_fingerprint=uuid.uuid4().hex, queued_at=now)
        db.add_all([locked, delayed, waiting, fresh, normal])
        db.flush()
        locked_id, delayed_id, waiting_id, normal_id = locked.id, delayed.id, waiting.id, normal.id
        db.commit()
    with Session(engine) as locker, Session(engine) as db:
        locker.get(BackgroundJob, locked_id, with_for_update=True)
        assert supervisor.claim(db)[:2] == ("job", waiting_id)
        db.get(BackgroundJob, waiting_id).status = "committed"
        db.get(TaskExecutionControl, SLOT).finished_at = datetime.now(timezone.utc)
        db.commit()
        assert supervisor.claim(db)[:2] == ("import", normal_id)
        assert db.get(BackgroundJob, delayed_id).attempt_count == 0
        assert db.get(BackgroundJob, locked_id).attempt_count == 0


def test_counted_scan_gets_a_normal_final_check_without_publishing_or_skipping_older_work(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        user = User()
        db.add(user)
        db.flush()
        partial, empty, counted = [
            BackgroundJob(owner_user_id=user.id, job_type="content_noise_scan", phase="scanning",
                          queued_at=now - timedelta(seconds=age), processed_items=done, total_items=total)
            for age, done, total in ((25, 250, 300), (20, 0, 0), (10, 2, 2))
        ]
        older, newer = [
            BackgroundJob(owner_user_id=user.id, job_type="conversation_merge",
                          queued_at=now - timedelta(seconds=age))
            for age in (15, 5)
        ]
        db.add_all([partial, empty, counted, older, newer])
        db.commit()
        for job in (older, counted, newer, partial, empty):
            assert supervisor.claim(db)[:2] == ("job", job.id)
            assert job.status == "processing" and job.completed_at is None
            job.status = "committed"
            db.get(TaskExecutionControl, SLOT).finished_at = datetime.now(timezone.utc)
            db.commit()


def test_cold_offline_hint_matches_rotation_without_claiming_or_overriding_a_new_arrival(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        users = [User(), User()]
        db.add_all(users)
        db.flush()
        first, second = sorted(u.id for u in users)
        packages = [
            BackgroundJob(owner_user_id=first, job_type="offline_package",
                          queued_at=now - timedelta(seconds=age)) for age in (30, 20)
        ]
        scan = BackgroundJob(owner_user_id=second, job_type="content_noise_scan", queued_at=now)
        db.add_all([*packages, scan])
        db.commit()
        assert supervisor._offline_next(db)
        assert db.get(TaskExecutionControl, SLOT) is None
        assert supervisor.claim(db, offline_only=True)[1] == packages[0].id
        packages[0].status = "committed"
        db.get(TaskExecutionControl, SLOT).finished_at = datetime.now(timezone.utc)
        db.commit()
        assert supervisor._offline_next(db)
        scan.queued_at = now - timedelta(minutes=2)
        db.commit()
        assert not supervisor._offline_next(db)
        scan.next_run_at = now + timedelta(hours=1)
        db.commit()
        assert supervisor._offline_next(db)
        incoming = ImportRecord(owner_user_id=second, status="queued", source_profile="synthetic",
                                source_fingerprint=uuid.uuid4().hex, queued_at=now)
        db.add(incoming)
        db.commit()
        assert not supervisor._offline_next(db)
        assert supervisor.claim(db, offline_only=True) is None
        db.rollback()
        assert all(row.attempt_count == 0 for row in (packages[1], scan, incoming))
        assert supervisor.claim(db)[:2] == ("import", incoming.id)


def test_edit_queue_does_not_upgrade_against_active_index_deletion_fence(bundle_state):
    info = bundle_state
    cid = info['sources'][0]
    with info['factory']() as indexing, info['factory']() as editing:
        indexing.execute(text('SELECT id FROM conversations WHERE id=:id FOR KEY SHARE'), {'id': cid})
        editing.execute(text('SET LOCAL lock_timeout=1500'))
        editing.execute(text("UPDATE conversations SET display_title='Synthetic edited' WHERE id=:id"), {'id': cid})
        job = queue_conversation_derived_rebuild(editing, conversation_id=cid,
            idempotency_key='edit-while-indexing', rebuild_versions=False,
            message_ids=[info['messages'][0]], ownership_scope=OwnershipScope(info['owners'][0]))
        assert job.status == 'queued'
        editing.commit()
        # The worker may finish its statistics update after the edit releases
        # its writer lock; neither side needed a FOR UPDATE lock upgrade.
        indexing.execute(text('UPDATE conversations SET turn_count=turn_count WHERE id=:id'), {'id': cid})
        indexing.commit()


def test_context_serialization_commits_before_active_index_finishes(bundle_state, monkeypatch):
    info = bundle_state
    factory = info['factory']
    engine = factory.kw['bind']
    monkeypatch.setenv('DATABASE_URL', engine.url.render_as_string(hide_password=False))
    monkeypatch.setattr(supervisor, 'engine', engine)
    with factory() as db:
        index = queue_conversation_derived_rebuild(db, conversation_id=info['sources'][0], rebuild_versions=False,
            ownership_scope=OwnershipScope(info['owners'][0]), message_ids=[info['messages'][0]], idempotency_key='synthetic-index')
        index_id = index.id
        db.execute(text('CREATE FUNCTION gate_index() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_advisory_xact_lock(731207); RETURN NEW; END $$'))
        db.execute(text('CREATE TRIGGER gate_index BEFORE INSERT ON search_documents FOR EACH ROW EXECUTE FUNCTION gate_index()'))
        db.commit()
    export_id = queue(info, 'context_package')
    children = []
    gate = engine.connect()
    try:
        gate.execute(text('SELECT pg_advisory_lock(731207)')); gate.commit()
        with factory() as db:
            primary = supervisor.claim(db)
            assert primary[1] == index_id
        first = supervisor.spawn(*primary); children.append(first)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            with engine.connect() as check:
                waiting = check.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event='advisory' AND query ILIKE '%INSERT INTO search_documents%'"))
            if waiting:
                break
            assert first.poll() is None, 'Index executor exited before the instrumented write'
            time.sleep(.1)
        assert waiting, 'No actual index transaction reached the barrier'
        with factory() as db:
            assert db.get(BackgroundJob, index_id).phase == 'rebuilding_indexes'
            secondary = supervisor.claim(db, partner=primary[2])
            assert secondary and secondary[1] == export_id
        second = supervisor.spawn(*secondary); children.append(second)
        assert second.wait(timeout=45) == 0
        with factory() as db:
            assert db.get(BackgroundJob, index_id).status == 'processing'
            exported = db.get(BackgroundJob, export_id)
            assert exported.status == 'committed', exported.error_message
            assert db.query(ExportArtifact).filter_by(job_id=export_id).count() == 1
            exported_at = exported.completed_at
        gate.execute(text('SELECT pg_advisory_unlock(731207)')); gate.commit()
        assert first.wait(timeout=45) == 0
        with factory() as db:
            indexed = db.get(BackgroundJob, index_id)
            assert indexed.status == 'committed', indexed.error_message
            assert indexed.started_at < exported_at < indexed.completed_at
            print('Real child overlap, index start / export commit / index commit:', indexed.started_at.isoformat(), exported_at.isoformat(), indexed.completed_at.isoformat())
    finally:
        gate.execute(text('SELECT pg_advisory_unlock_all()')); gate.commit(); gate.close()
        for child in children:
            if child.poll() is None:
                child.terminate(); child.wait(timeout=5)


def test_version_rebuild_yields_and_resumes_only_the_same_revision(bundle_state, monkeypatch):
    from app.models.conversation import Conversation
    from app.models.conversation_event import ConversationEvent
    from app.models.message import Message
    from app.models.message_version import MessageVersion
    from app.services import derived_rebuild
    from app.services.background_jobs import claim_next_job, process_background_job, retry_background_job
    from app.services.editing.message_edit_service import edit_message

    factory = bundle_state["factory"]
    owner, other = bundle_state["owners"]
    cid, _, foreign = bundle_state["sources"]
    with factory() as db:
        for n in range(104):
            msg = Message(id=uuid.uuid4(), conversation_id=cid, role="assistant", order_key=f"z{n:04d}")
            db.add(msg)
            db.flush()
            version = MessageVersion(id=uuid.uuid4(), message_id=msg.id, version_number=1,
                                     display_text=f"sample {n}", plain_text=f"sample {n}",
                                     edit_type="manual", content_hash="pending")
            db.add(version)
            db.flush()
            msg.current_version_id = version.id
        db.commit()
        ordered = [v for (v,) in db.query(MessageVersion.id).join(Message, MessageVersion.message_id == Message.id)
                   .filter(Message.conversation_id == cid).order_by(Message.order_key, MessageVersion.version_number)]

    def queue_pair():
        with factory() as db:
            large = queue_conversation_derived_rebuild(db, conversation_id=cid, idempotency_key=None,
                                                       ownership_scope=OwnershipScope(owner))
            small = BackgroundJob(job_type="toc_refresh", owner_user_id=other,
                                  payload={"conversation_id": str(foreign), "refresh_section_toc": False},
                                  queued_at=large.queued_at + timedelta(microseconds=1))
            db.add(small)
            db.commit()
            return large.id, small.id

    def run_next(expected):
        with factory() as db:
            assert claim_next_job(db) == expected
            execution = db.info["claimed_background_execution"]
            db.commit()
        process_background_job(expected, session_factory=factory, expected_execution=execution)

    # Force the cooperative time slice to end at the first complete batch.
    # Real clock and process measurements are independent of this race test.
    monkeypatch.setattr(derived_rebuild, "YIELD_SECONDS", 0, raising=False)
    visits = []
    sync = derived_rebuild._sync_blocks

    def track(db, projections):
        visits.extend(vid for vid, _ in projections)
        sync(db, projections)

    monkeypatch.setattr(derived_rebuild, "_sync_blocks", track)
    for changed in (False, True):
        visits.clear()
        large, small = queue_pair()
        run_next(large)
        with factory() as db:
            job = db.get(BackgroundJob, large)
            assert job.status == "queued" and job.phase == "rebuilding_versions"
            assert 0 < job.processed_items == len(visits) < len(ordered)
            assert job.total_items == len(ordered) and job.attempt_count == 0
            assert set(visits) == set(ordered[:len(visits)])
            assert not job.result.get("conversation_ids")
            assert db.query(ConversationEvent).filter_by(conversation_id=cid, event_type="derived_data_rebuilt").count() == int(changed)
            assert db.get(BackgroundJob, small).attempt_count == 0
        run_next(small)
        with factory() as db:
            assert db.get(BackgroundJob, small).status == "committed"
            if changed:
                edit_message(db, db.get(MessageVersion, ordered[0]).message_id, "Changed between slices",
                             rebuild_derived=False)
                db.commit()
                visits.clear()
            else:
                # A later executor can fail between slices. The original
                # checkpoint remains the only published cursor on retry.
                with monkeypatch.context() as patch:
                    def fail(*_):
                        raise RuntimeError("synthetic restart")
                    patch.setattr(derived_rebuild, "_sync_blocks", fail)
                    run_next(large)
                job = db.get(BackgroundJob, large)
                assert job.status == "failed"
                retry_background_job(job)
                db.commit()
        run_next(large)
        with factory() as db:
            job = db.get(BackgroundJob, large)
            assert job.status == "committed" and job.progress == 100
            assert job.result["rebuilt_versions"] == len(ordered) + int(changed)
            assert len(visits) == len(set(visits)) == job.result["rebuilt_versions"]
            assert set(ordered).issubset(visits)
            assert job.result["indexed_messages"] == db.get(Conversation, cid).message_count
            assert "version_checkpoint" not in job.payload
            assert db.query(ConversationEvent).filter_by(conversation_id=cid, event_type="derived_data_rebuilt").count() == 1 + int(changed)

    # A hot conversation changes between EVERY slice, with another owner
    # always waiting. An invalidated cursor must not replay page one forever.
    large, small = queue_pair()
    offsets = []
    def update_control(db, projections):
        if not visits:
            with factory() as control:
                control.execute(text("SET LOCAL lock_timeout = '1500ms'"))
                row = control.get(BackgroundJob, large)
                row.payload = {**row.payload, "parallel_disabled": True, "control_revision": turn}
                control.commit()
        track(db, projections)

    monkeypatch.setattr(derived_rebuild, "_sync_blocks", update_control)
    for turn in range(3):
        visits.clear()
        with factory() as db:
            current = [v for (v,) in db.query(MessageVersion.id).join(Message, MessageVersion.message_id == Message.id)
                       .filter(Message.conversation_id == cid).order_by(Message.order_key, MessageVersion.version_number)]
        run_next(large)
        with factory() as db:
            row = db.get(BackgroundJob, large)
            offsets.append(len(visits))
            assert visits == current[:len(visits)]
            assert row.payload["parallel_disabled"] is True and row.payload["control_revision"] == turn
            if turn == 2:
                assert row.status == "committed" and row.attempt_count == 1
                assert len(visits) == row.result["rebuilt_versions"] == len(ordered) + 3
                assert db.query(ConversationEvent).filter_by(
                    conversation_id=cid, event_type="derived_data_rebuilt").count() == 3
                assert "version_checkpoint" not in row.payload
            else:
                assert row.status == "queued" and row.attempt_count == 0
                assert row.payload["version_checkpoint"]["done"] == len(visits)
        run_next(small)
        if turn != 2:
            with factory() as db:
                edit_message(db, db.get(MessageVersion, ordered[0]).message_id, f"Another edit {turn}",
                             rebuild_derived=False)
                pending = BackgroundJob(job_type="toc_refresh", owner_user_id=other,
                                        payload={"conversation_id": str(foreign), "refresh_section_toc": False})
                db.add(pending)
                db.commit()
                small = pending.id
    assert offsets == [50, 100, len(ordered) + 3]


def test_long_history_full_vs_single_message_indexes(bundle_state):
    """Synthetic 920-message comparison, not a production timing claim."""
    from app.models.message import Message
    from app.models.message_version import MessageVersion
    from app.models.render_block import RenderBlock
    from app.models.heading import Heading
    from app.models.search_document import SearchDocument
    from app.services.canonical.block_builder import build_basic_render_blocks
    from app.services.derived_rebuild import rebuild_conversation_derived_data
    factory = bundle_state['factory']
    cid = bundle_state['sources'][0]
    body = '# Synthetic heading\n\n' + 'synthetic words ' * 900 + '\n\n## Synthetic detail\n\n```py\nprint(1)\n```'
    blocks = build_basic_render_blocks(body)
    with factory() as db:
        start = db.query(Message).filter_by(conversation_id=cid).count()
        for i in range(start, 920):
            mid, vid = uuid.uuid4(), uuid.uuid4()
            db.add(Message(id=mid, conversation_id=cid, role='assistant' if i % 2 else 'user',
                order_key=f'{i:08d}', char_count=len(body), block_count=len(blocks)))
            db.flush()
            db.add(MessageVersion(id=vid, message_id=mid, version_number=1, display_text=body, plain_text=body, content_hash=f'{i:064x}', edit_type='manual'))
            db.flush()
            db.get(Message, mid).current_version_id = vid
            db.add_all([RenderBlock(message_version_id=vid, block_index=n, block_type=b.block_type,
                plain_text=b.plain_text, data=b.data, char_count=b.char_count,
                collapsed_by_default=b.collapsed_by_default, render_priority=b.render_priority) for n, b in enumerate(blocks)])
        db.commit()
        full_start = time.perf_counter()
        full = rebuild_conversation_derived_data(db, cid, rebuild_versions=False)
        db.commit()
        full_seconds = time.perf_counter() - full_start
        untouched = {h.id for h in db.query(Heading).filter(Heading.conversation_id == cid, Heading.message_id != mid)}
        documents = {d.id for d in db.query(SearchDocument).filter(SearchDocument.conversation_id == cid, SearchDocument.message_id != mid)}
        local_start = time.perf_counter()
        local = rebuild_conversation_derived_data(db, cid, rebuild_versions=False, message_ids=[mid])
        db.commit()
        local_seconds = time.perf_counter() - local_start
        assert full.indexed_messages == 920 and local.indexed_messages == 1
        assert untouched == {h.id for h in db.query(Heading).filter(Heading.conversation_id == cid, Heading.message_id != mid)}
        assert documents == {d.id for d in db.query(SearchDocument).filter(SearchDocument.conversation_id == cid, SearchDocument.message_id != mid)}
        print('Synthetic 920 messages; full/index-one seconds:', round(full_seconds, 3), round(local_seconds, 3),
              '; stage ms:', full.stage_ms, local.stage_ms, '; unrelated heading/doc identities retained:', len(untouched), len(documents))
