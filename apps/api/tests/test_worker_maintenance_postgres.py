"""Housekeeping and heartbeat lock boundaries on disposable PostgreSQL only."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.import_record import ImportRecord
from app.models.share import Share
from app.models.share_snapshot import ShareSnapshot
from app.models.user import User
from app.models.worker_runtime_state import WorkerRuntimeState
from app.services.sharing.share_service import reclaim_expired_frozen_snapshots
from app.services.worker_liveness import WorkerHeartbeatReporter, refresh_active_task_heartbeat
from app.services.worker_maintenance import bound_worker_transaction
from test_import_profile_postgres import isolated_schema  # noqa: F401

pytestmark = pytest.mark.skipif(
    os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
    reason="requires explicitly selected disposable PostgreSQL",
)


def test_locked_share_is_skipped_without_blocking_other_expired_snapshots(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    with factory() as db:
        owner = User(normalized_email="maintenance-share@example.test")
        db.add(owner)
        db.flush()
        conversation = Conversation(owner_user_id=owner.id, title="Synthetic", display_title="Synthetic",
            source_type="synthetic", source_profile="synthetic", parser_version="test")
        db.add(conversation)
        db.flush()
        identities = []
        for offset in (-3, -2, 1):
            share = Share(conversation_id=conversation.id, token_hash=uuid.uuid4().hex,
                token_prefix="synthetic", content_mode="frozen", expires_at=now + timedelta(days=offset))
            db.add(share)
            db.flush()
            db.add(ShareSnapshot(share_id=share.id, conversation={}, messages=[],
                toc=[], message_count=0, turn_count=0))
            identities.append(share.id)
        db.commit()

    with factory() as holder:
        holder.scalar(select(Share).where(Share.id == identities[0]).with_for_update())
        with ThreadPoolExecutor(max_workers=1) as executor:
            assert executor.submit(reclaim_expired_frozen_snapshots, factory, now=now, limit=20).result(timeout=5) == 1
        with factory() as reader:
            assert reader.get(ShareSnapshot, identities[0]) is not None
            assert reader.get(ShareSnapshot, identities[1]) is None
            assert reader.get(ShareSnapshot, identities[2]) is not None
            assert reader.query(Share).count() == 3
    assert reclaim_expired_frozen_snapshots(factory, now=now, limit=20) == 1
    assert reclaim_expired_frozen_snapshots(factory, now=now, limit=20) == 0


@pytest.mark.parametrize("finish", ["commit", "rollback"])
def test_worker_deadlines_are_transaction_local_and_do_not_leak(isolated_schema, finish):
    engine, _ = isolated_schema
    factory = sessionmaker(bind=engine)
    with factory() as db:
        previous = tuple(db.scalar(text(f"SHOW {name}")) for name in ("statement_timeout", "lock_timeout"))
        db.commit()
        bound_worker_transaction(db)
        assert db.scalar(text("SHOW statement_timeout")) == "1500ms"
        assert db.scalar(text("SHOW lock_timeout")) == "250ms"
        getattr(db, finish)()
        assert tuple(db.scalar(text(f"SHOW {name}")) for name in ("statement_timeout", "lock_timeout")) == previous


@pytest.mark.parametrize("task_kind,model", [("job", BackgroundJob), ("import", ImportRecord)])
def test_task_row_lock_does_not_suppress_worker_liveness(isolated_schema, task_kind, model):
    engine, migrate = isolated_schema
    migrate("head")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    with factory() as db:
        owner = User(normalized_email="maintenance-heartbeat@example.test")
        db.add(owner)
        db.flush()
        fields = ({"job_type": "conversation_export"} if task_kind == "job"
                  else {"source_profile": "synthetic", "source_fingerprint": uuid.uuid4().hex})
        job = model(owner_user_id=owner.id, status="processing", heartbeat_at=now, **fields)
        db.add(job)
        db.commit()
        identity = job.id
    reporter = WorkerHeartbeatReporter(interval_seconds=30, session_factory=factory)
    assert reporter.set_busy(task_kind, identity)
    with factory() as holder:
        task = holder.scalar(select(model).where(model.id == identity).with_for_update())
        original_heartbeat = task.heartbeat_at
        # A held canonical/task row is expected, not a failed heartbeat.
        # The old UPDATE waits until lock_timeout and raises instead of skipping.
        with factory() as pulse:
            bound_worker_transaction(pulse)
            assert refresh_active_task_heartbeat(
                pulse, task_kind=task_kind, task_id=identity, now=now + timedelta(seconds=1),
            ) is False
            pulse.commit()
        with ThreadPoolExecutor(max_workers=1) as executor:
            assert executor.submit(reporter.pulse, now=now + timedelta(seconds=1)).result(timeout=5)
        assert not reporter._task_failure_active
        assert not reporter._worker_failure_active
        with factory() as reader:
            assert reader.get(WorkerRuntimeState, "primary").heartbeat_at == now + timedelta(seconds=1)
            assert reader.get(model, identity).heartbeat_at == original_heartbeat
            assert reader.get(model, identity).status == "processing"
    assert reporter.pulse(now=now + timedelta(seconds=2))
    assert not reporter._task_failure_active
    with factory() as db:
        assert db.get(model, identity).heartbeat_at == now + timedelta(seconds=2)


@pytest.mark.parametrize("task_kind,model", [("job", BackgroundJob), ("import", ImportRecord)])
def test_heartbeat_uses_one_fenced_update_compatible_with_key_share(isolated_schema, task_kind, model):
    from sqlalchemy import event

    engine, migrate = isolated_schema
    migrate("head")
    factory = sessionmaker(bind=engine)
    now = datetime.now(timezone.utc)
    token = uuid.uuid4().hex if task_kind == "job" else None
    identity = uuid.uuid4()
    with factory() as db:
        owner = User()
        db.add(owner)
        db.flush()
        fields = ({"job_type": "conversation_export", "payload": {"execution_token": token}} if task_kind == "job"
                  else {"source_profile": "synthetic", "source_fingerprint": uuid.uuid4().hex})
        db.add(model(id=identity, owner_user_id=owner.id, status="processing", attempt_count=2,
                     started_at=now, heartbeat_at=now, **fields))
        db.commit()

    def pulse(execution):
        with factory() as db:
            bound_worker_transaction(db)
            statements = []

            def count(*_):
                statements.append(1)

            event.listen(engine, "before_cursor_execute", count)
            try:
                updated = refresh_active_task_heartbeat(db, task_kind=task_kind, task_id=identity,
                                                        now=now + timedelta(seconds=1), execution=execution)
            finally:
                event.remove(engine, "before_cursor_execute", count)
            assert len(statements) == 1
            db.commit()
            return updated

    current = (2, now, token)
    assert not pulse((1, now, token))
    assert not pulse((2, now - timedelta(seconds=1), token))
    if task_kind == "job":
        assert not pulse((2, now, uuid.uuid4().hex))
    with factory() as holder:
        task = holder.get(model, identity, with_for_update=True)
        assert task.heartbeat_at == now
        assert not pulse(current)
    with factory() as reader:
        reader.scalar(select(model.id).where(model.id == identity).with_for_update(read=True, key_share=True))
        assert pulse(current)
    with factory() as db:
        task = db.get(model, identity)
        assert task.heartbeat_at == now + timedelta(seconds=1)
        task.status = "committed"
        db.commit()
    assert not pulse(current)
