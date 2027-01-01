"""Eligibility is not an execution receipt: process overlap is tested separately."""
import uuid

import pytest

from app.services import worker_supervisor as supervisor
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from test_incremental_derived_index import sample, session
from test_import_preview_api import client  # noqa: F401


@pytest.fixture(autouse=True)
def deterministic_memory(monkeypatch):
    from app.services import extension_parallel
    monkeypatch.setattr(extension_parallel, 'effective_total_memory_bytes', lambda: 640 * 1024**2)
    monkeypatch.setattr(extension_parallel, 'available_memory_bytes', lambda: 520 * 1024**2)


def make_job(db, cid, kind, **payload):
    owner = db.get(Conversation, cid).owner_user_id
    row = BackgroundJob(owner_user_id=owner, job_type=kind, status='queued', phase='queued',
                        payload={'conversation_id': str(cid), **payload})
    db.add(row)
    db.flush()
    return row


def test_other_account_gets_next_turn_without_reordering_its_queue(client):
    from app.models.import_record import ImportRecord
    from app.models.task_execution_control import TaskExecutionControl
    from app.models.user import User
    from app.services.execution_control import SLOT
    from datetime import datetime, timedelta, timezone

    with session() as db:
        first, second = User(), User()
        db.add_all([first, second])
        db.flush()
        jobs = []
        start = datetime.now(timezone.utc) - timedelta(minutes=2)
        for i, owner in enumerate((first, first, first, second, second)):
            job = BackgroundJob(owner_user_id=owner.id, job_type="conversation_export",
                                queued_at=start + timedelta(seconds=i))
            db.add(job)
            db.flush()
            jobs.append(job)
        db.commit()
        for index in (0, 3, 1, 4, 2):
            selected = supervisor.claim(db)
            assert selected and selected[1] == jobs[index].id
            jobs[index].status = "completed"
            db.get(TaskExecutionControl, SLOT).finished_at = datetime.now(timezone.utc)
            db.commit()
        assert supervisor.claim(db) is None

        # Start with two old backlogs, one newer account and a system job.
        # The last completed turn was first. Rotate across both tables and
        # keep the cursor even when the next claim uses a new session.
        third = User()
        db.add(third)
        db.flush()
        owners = sorted([first.id, second.id, third.id])
        pos = owners.index(first.id)
        a, b, c = owners[pos:] + owners[:pos]
        start += timedelta(minutes=1)
        queued = {owner: [] for owner in [*owners, None]}
        for i, owner in enumerate((b, b, b, c, c, c, a, a, None, None)):
            # The two system jobs deliberately share both timestamps. A
            # low-resolution clock must still give stable ordering by ID.
            at = start + timedelta(seconds=min(i, 8))
            if i in (1, 3, 5, 6):
                item = ImportRecord(owner_user_id=owner, status="queued", queued_at=at,
                                    source_profile="synthetic", source_fingerprint=str(uuid.uuid4()))
            else:
                item = BackgroundJob(owner_user_id=owner, job_type="conversation_merge",
                                     queued_at=at, created_at=at)
            db.add(item)
            db.flush()
            queued[owner].append(item.id)
        db.commit()

    queued[None].sort()
    turns = owners[pos + 1:] + [None] + owners[:pos + 1]
    for turn in range(max(map(len, queued.values()))):
        for owner in turns:
            if turn >= len(queued[owner]):
                continue
            with session() as db:
                selected = supervisor.claim(db)
                assert selected and selected[1] == queued[owner][turn]
                model = ImportRecord if selected[0] == "import" else BackgroundJob
                db.get(model, selected[1]).status = "committed"
                db.get(TaskExecutionControl, SLOT).finished_at = datetime.now(timezone.utc)
                db.commit()
    with session() as db:
        assert supervisor.claim(db) is None


def test_aged_automatic_scans_do_not_consume_every_foreground_turn_of_one_account(client):
    from datetime import datetime, timedelta, timezone
    from app.models.import_record import ImportRecord
    from app.models.task_execution_control import TaskExecutionControl
    from app.models.user import User
    from app.services.execution_control import SLOT

    with session() as db:
        users = [User() for _ in range(4)]
        db.add_all(users)
        db.flush()
        owners = sorted(u.id for u in users)
        now = datetime.now(timezone.utc)
        for index, owner in enumerate(owners):
            # All four queues stay deep. Advancing the owner cursor on every
            # automatic scan otherwise serves only owners 1 and 3 up front.
            for turn in range(3):
                db.add(BackgroundJob(owner_user_id=owner, job_type="content_noise_scan",
                       payload={"parent_task_id": str(uuid.uuid4())},
                       queued_at=now - timedelta(minutes=4 - turn) + timedelta(seconds=index)))
                if index % 2:
                    db.add(BackgroundJob(owner_user_id=owner, job_type="conversation_export",
                                         queued_at=now + timedelta(microseconds=turn)))
                else:
                    db.add(ImportRecord(owner_user_id=owner, status="queued", source_profile="synthetic",
                                        source_fingerprint=uuid.uuid4().hex, queued_at=now + timedelta(microseconds=turn)))
        db.commit()

    foreground, scans = [], []
    for _ in range(8):
        with session() as db:
            kind, task_id, _ = supervisor.claim(db)
            row = db.get(ImportRecord if kind == "import" else BackgroundJob, task_id)
            (scans if getattr(row, "job_type", None) == "content_noise_scan" else foreground).append(row.owner_user_id)
            row.status = "committed"
            db.get(TaskExecutionControl, SLOT).finished_at = datetime.now(timezone.utc)
            db.commit()
    assert foreground == owners
    assert scans == owners

    # A delayed foreground request cannot reserve a turn or make the
    # supervisor drain one owner's remaining scans before visiting others.
    with session() as db:
        later = now + timedelta(hours=1)
        db.query(ImportRecord).filter_by(status="queued").update({"next_run_at": later})
        db.query(BackgroundJob).filter_by(status="queued", job_type="conversation_export").update(
            {"next_run_at": later})
        db.commit()
        for owner in owners * 2:
            kind, task_id, _ = supervisor.claim(db)
            assert kind == "job"
            row = db.get(BackgroundJob, task_id)
            assert row.job_type == "content_noise_scan" and row.owner_user_id == owner
            row.status = "committed"
            db.get(TaskExecutionControl, SLOT).finished_at = datetime.now(timezone.utc)
            db.commit()
        assert supervisor.claim(db) is None


def test_system_concurrency_one_cannot_be_bypassed_by_separate_accounts(client):
    from app.models.user import User
    from app.models.support_request import UserLimitOverride
    from app.services.feature_policies import get_feature_policy
    from app.services.background_parallel import policy_allows
    with session() as db:
        first, second = User(), User()
        db.add_all([first, second])
        db.flush()
        db.add(UserLimitOverride(user_id=first.id, background_tasks=2))
        policy = get_feature_policy(db)
        policy.maximum_background_tasks = 1
        db.flush()
        left, right = (uuid.uuid4(), first.id), (uuid.uuid4(), second.id)
        assert not policy_allows(db, left, right)
        assert not policy_allows(db, left, left)
        policy.maximum_background_tasks = 2
        db.flush()
        assert policy_allows(db, left, right)
        assert policy_allows(db, left, left)


def test_generic_export_can_join_unrelated_incremental_index(client, monkeypatch):
    first, second = sample(client, 2), sample(client, 2)
    monkeypatch.setattr(supervisor, 'parallel_backend_available', lambda db: True, raising=False)
    with session() as db:
        a = make_job(db, uuid.UUID(first['conversation']['id']), 'conversation_derived_rebuild', rebuild_versions=False,
                     message_ids=[first['messages'][0]['id']])
        b = make_job(db, uuid.UUID(second['conversation']['id']), 'conversation_export', export_format='context_package')
        db.commit()
        primary = supervisor.claim(db)
        assert primary[1] == a.id
        secondary = supervisor.claim(db, partner=primary[2])
        assert secondary and secondary[1] == b.id


def test_same_target_writer_stays_queued(client, monkeypatch):
    created = sample(client, 2)
    monkeypatch.setattr(supervisor, 'parallel_backend_available', lambda db: True, raising=False)
    with session() as db:
        cid = uuid.UUID(created['conversation']['id'])
        a = make_job(db, cid, 'conversation_derived_rebuild', rebuild_versions=False,
                     message_ids=[created['messages'][0]['id']])
        b = make_job(db, cid, 'toc_refresh', refresh_section_toc=True, section_scope='current_conversation')
        db.commit()
        primary = supervisor.claim(db)
        assert primary[1] == a.id
        assert supervisor.claim(db, partner=primary[2]) is None
        assert db.get(BackgroundJob, b.id).status == 'queued'


def test_same_target_context_export_waits_for_statistics_not_search(client, monkeypatch):
    created = sample(client, 2)
    monkeypatch.setattr(supervisor, 'parallel_backend_available', lambda db: True, raising=False)
    with session() as db:
        cid = uuid.UUID(created['conversation']['id'])
        a = make_job(db, cid, 'conversation_derived_rebuild', rebuild_versions=False,
                     message_ids=[created['messages'][0]['id']])
        b = make_job(db, cid, 'conversation_export', export_format='context_package')
        db.commit()
        primary = supervisor.claim(db)
        assert supervisor.claim(db, partner=primary[2]) is None
        a.phase = 'rebuilding_indexes'
        db.commit()
        assert supervisor.claim(db, partner=primary[2])[1] == b.id


def test_requeued_index_cannot_use_a_previous_attempts_read_only_phase(client, monkeypatch):
    created = sample(client, 2)
    monkeypatch.setattr(supervisor, 'parallel_backend_available', lambda db: True)
    with session() as db:
        cid = uuid.UUID(created['conversation']['id'])
        export = make_job(db, cid, 'conversation_export', export_format='context_package')
        rebuild = make_job(db, cid, 'conversation_derived_rebuild', rebuild_versions=False,
                           message_ids=[created['messages'][0]['id']])
        rebuild.phase = 'rebuilding_indexes'
        db.commit()
        first = supervisor.claim(db)
        assert first[1] == export.id
        assert supervisor.claim(db, partner=first[2]) is None
        assert rebuild.status == 'queued' and rebuild.attempt_count == 0


@pytest.mark.parametrize('reason', ['memory', 'instance', 'account', 'unknown'])
def test_pressure_policy_and_unknown_work_remain_serial(client, monkeypatch, reason):
    from app.models.administration import InstanceFeaturePolicy
    from app.models.support_request import UserLimitOverride
    from app.services import extension_parallel
    created = sample(client, 2)
    with session() as db:
        cid = uuid.UUID(created['conversation']['id'])
        a = make_job(db, cid, 'conversation_export', export_format='context_package')
        b = make_job(db, cid, 'conversation_export', export_format='cr' if reason == 'unknown' else 'context_package')
        if reason == 'instance':
            db.get(InstanceFeaturePolicy, 1).maximum_background_tasks = 1
        if reason == 'account':
            db.add(UserLimitOverride(user_id=a.owner_user_id, background_tasks=1))
        if reason == 'memory':
            monkeypatch.setattr(extension_parallel, 'available_memory_bytes', lambda: 200 * 1024**2)
        monkeypatch.setattr(supervisor, 'parallel_backend_available', lambda db: True)
        db.commit()
        primary = supervisor.claim(db)
        assert supervisor.claim(db, partner=primary[2]) is None
        assert db.get(BackgroundJob, b.id).status == 'queued'


@pytest.mark.parametrize('state', ['processing', 'cancelling', 'committed'])
def test_pressure_yields_without_losing_user_cancel_or_committed_result(client, state):
    from app.models.task_execution_control import TaskExecutionControl
    from app.services.execution_control import SECONDARY
    from app.services.execution_reconciliation import reconcile
    created = sample(client, 2)
    with session() as db:
        job = make_job(db, uuid.UUID(created['conversation']['id']), 'conversation_export', export_format='context_package')
        job.status, job.attempt_count = state, 1
        token = uuid.uuid4()
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        db.add(TaskExecutionControl(slot=SECONDARY, token=token, task_kind='job', task_id=job.id,
            attempt=1, started_at=now - timedelta(seconds=10), progress_at=now, stop_requested_at=now, stop_reason='parallel_resource'))
        identity = job.id
        db.commit()
    assert reconcile('job', identity, token, session)
    with session() as db:
        job = db.get(BackgroundJob, identity)
        assert job.status == {'processing': 'queued', 'cancelling': 'cancelled', 'committed': 'committed'}[state]
        if state == 'processing':
            assert job.payload['parallel_disabled'] and job.next_run_at and job.error_message is None
            assert job.status == "queued" and job.phase == "waiting_resources"
            assert supervisor.claim(db) is None
            response = client.get(f"/api/tasks/{identity}")
            assert response.status_code == 200
            task = response.json()
            assert task["resource_wait"]["reason"] == "TASK_PARALLEL_MEMORY_PRESSURE"
            assert task["cancellable"] is True
            assert datetime.fromisoformat(task["resource_wait"]["next_retry_at"]) > now
            assert datetime.fromisoformat(task["progress_updated_at"]) == now
            assert "waiting_since" not in response.text and "execution_token" not in response.text
            job.next_run_at = now
            db.commit()
            assert supervisor.claim(db)[1] == identity
            assert not db.info["parallel_candidate"]
            running = client.get(f"/api/tasks/{identity}").json()
            assert running["status"] == "processing" and running["resource_wait"] is None
        else:
            assert job.next_run_at is None and not job.payload.get("parallel_disabled")


def test_queued_downloads_cancel_once_before_claim_without_stopping_a_live_unfenced_writer(client):
    from datetime import datetime, timedelta, timezone
    created = sample(client, 2)
    cid = uuid.UUID(created["conversation"]["id"])
    for kind in ("conversation_export", "attachment_batch_download", "offline_package"):
        with session() as db:
            queued = make_job(db, cid, kind)
            if kind == "conversation_export":
                queued.phase = "waiting_resources"
                queued.next_run_at = datetime.now(timezone.utc) + timedelta(seconds=15)
            job_id = queued.id
            live = make_job(db, cid, kind)
            live.status = "processing"
            live_id = live.id
            db.commit()
        path = f"/api/tasks/{job_id}"
        assert client.get(path).json()["cancellable"]
        assert client.post(path + "/cancel", json={"source_disposition": "discard"}).status_code == 409
        for _ in range(2):
            result = client.post(path + "/cancel")
            assert result.status_code == 200 and result.json()["status"] == "cancelled"
            assert not result.json()["cancellable"]
        assert client.post(f"/api/tasks/{live_id}/cancel").status_code == 409
        with session() as db:
            assert db.get(BackgroundJob, live_id).status == "processing"
            assert db.get(BackgroundJob, job_id).attempt_count == 0
            assert db.get(BackgroundJob, job_id).next_run_at is None
            db.get(BackgroundJob, live_id).status = "committed"
            db.commit()
            assert supervisor.claim(db) is None
