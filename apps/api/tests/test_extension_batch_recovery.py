"""Additive batch progress/finalization regressions; frozen original tests are unchanged."""
import os
from types import SimpleNamespace
import uuid

import pytest

from app.models.background_job import BackgroundJob
from app.models.task_execution_control import TaskExecutionControl
from app.services import worker_supervisor as supervisor
from app.services.execution_control import SLOT, EXECUTION_LOCK, session_lease
from app.services.extension_results import measured_units
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_supervised_execution_postgres import runtime, queued  # noqa: F401

PRIVATE = "synthetic-private-name.zip /internal/source Bearer synthetic-token traceback"


@pytest.mark.parametrize("availability,expected", [
    ([True], True), ([False, True], True), ([False, False, False], False),
])
def test_terminal_reconciliation_retries_only_the_identical_receipt(monkeypatch, availability, expected):
    from app.services import execution_reconciliation as service
    calls, waits = [], []
    answers = iter(availability)
    def only_finalization(*identity):
        calls.append(identity)
        return next(answers)
    monkeypatch.setattr(service, "reconcile", only_finalization)
    monkeypatch.setattr(service, "sleep", waits.append)
    identity = ("import", object(), object(), object())
    assert service.finish_under_lease(*identity) is expected
    assert calls == [identity] * len(availability)
    assert len(waits) == len(availability) - 1


def test_public_units_are_measured_not_estimated_and_expose_no_source_fields():
    row = SimpleNamespace(status="processing", session_state="IMPORTING",
                          id=uuid.uuid4(), owner_user_id=uuid.uuid4(),
                          processed_messages=3, total_messages=8)
    assert measured_units(None, row) == {"stage": "messages", "done": 3, "total": 8}
    row.attempt_count = 2
    for stage in ("checking_draft", "checking_sources", "saving_attachments"):
        row.phase = stage
        data = {"phase": stage, "attempt": 2, "done": 4, "total": 11, "name": PRIVATE}
        row.draft_summary = {"commit_units": data}
        assert measured_units(None, row) == {"stage": stage, "done": 4, "total": 11}
        for field, invalid in [("phase", "other"), ("attempt", 1), ("done", True), ("total", 3), ("total", 2**53)]:
            row.draft_summary = {"commit_units": {**data, field: invalid}}
            assert measured_units(None, row) is None
    for row.phase in ("parsing", "headings", "search", "committing"):
        assert measured_units(None, row) is None
    row.phase = "search"
    row.draft_summary = {"commit_units": {"phase": "search", "attempt": 2, "done": 41000, "name": PRIVATE}}
    assert measured_units(None, row) == {"stage": "search", "done": 41000}
    row.draft_summary["commit_units"]["total"] = 50000
    assert measured_units(None, row) is None
    row.phase = "persisting"
    for done, total in [(True, 5), (0, 0), (7, 5), (0, 2**53)]:
        row.processed_messages, row.total_messages = done, total
        assert measured_units(None, row) is None
    row.session_state = "ANALYZING"
    row.analysis_summary = {"analysis_task_id": str(uuid.uuid4())}
    units = dict(stage="validation", completed=False, unit_index=2, unit_total=6, name=PRIVATE)
    db = SimpleNamespace(scalar=lambda _query: units)
    assert measured_units(db, row) == {"stage": "validation", "done": 1, "total": 6}
    units["completed"] = True
    assert measured_units(db, row)["done"] == 2
    for field, value in [("stage", PRIVATE), ("stage", []), ("unit_index", -1), ("unit_total", 0),
                         ("completed", 1)]:
        original = units[field]
        units[field] = value
        assert measured_units(db, row) is None
        units[field] = original
    row.status = "committed"
    assert measured_units(None, row) is None


@pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
                    reason="explicit disposable PostgreSQL required")
def test_progress_poll_uses_one_fresh_snapshot_for_only_this_device_and_analysis(isolated_schema):
    from fastapi import HTTPException
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from app.api.routes.reader_extension import import_state
    from app.models.import_record import ImportRecord
    from app.models.user import User

    engine, migrate = isolated_schema
    migrate("head")
    owner, other, device, iid, task = (uuid.uuid4() for _ in range(5))
    auth = SimpleNamespace(user_id=owner, session_id=device)
    request = SimpleNamespace(state=SimpleNamespace(auth=auth))
    summary = dict(analysis_task_id=str(task), extension_device=str(device))
    progress = dict(stage="validation", completed=True, unit_index=2, unit_total=6, name=PRIVATE)
    with Session(engine) as writer:
        writer.add_all([User(id=owner, normalized_email="one@example.test"),
                        User(id=other, normalized_email="two@example.test")])
        writer.flush()
        writer.add(ImportRecord(id=iid, owner_user_id=owner, source_profile="adaptive_json_markdown",
                                source_fingerprint="fixture", session_state="ANALYZING", status="analyzing",
                                phase="queued", analysis_summary=summary))
        writer.add(BackgroundJob(id=task, owner_user_id=owner, job_type="adaptive_import_analysis",
                                 status="queued", payload={"import_id": str(iid)},
                                 result={"analysis_progress": progress}))
        writer.commit()

    statements = []

    def count_sql(*_):
        statements.append(1)

    with Session(engine) as reader, Session(engine) as writer:
        # The worker publishes progress independently of the import transaction.
        # Keep the old ORM identity alive across retries and device changes.
        previous = reader.get(ImportRecord, iid)
        event.listen(reader.connection(), "before_cursor_execute", count_sql)

        def poll():
            statements.clear()
            result = import_state(iid, request, reader)
            assert len(statements) == 1
            assert PRIVATE not in repr(result)
            return result.get("progress_units")

        assert poll() is None
        job = writer.get(BackgroundJob, task)
        job.status = "processing"
        writer.commit()
        units = {"stage": "validation", "done": 2, "total": 6}
        assert poll() == units
        for field, wrong in (("owner_user_id", other), ("payload", {"import_id": str(uuid.uuid4())}),
                             ("job_type", "offline_package"), ("status", "committed")):
            original = getattr(job, field)
            setattr(job, field, wrong)
            writer.commit()
            assert poll() is None
            setattr(job, field, original)
            writer.commit()
            assert poll() == units

        record = writer.get(ImportRecord, iid)
        for stale in (str(uuid.uuid4()), "invalid", {}, None):
            record.analysis_summary = {**summary, "analysis_task_id": stale}
            writer.commit()
            assert poll() is None
        record.analysis_summary = summary
        record.status, record.session_state, record.phase = "processing", "IMPORTING", "checking_draft"
        record.attempt_count = 3
        record.draft_summary = {"commit_units": dict(phase=record.phase, attempt=3, done=3, total=7)}
        writer.commit()
        assert poll() == {"stage": "checking_draft", "done": 3, "total": 7}
        assert previous.session_state == "IMPORTING"
        record.analysis_summary = {**summary, "extension_device": str(uuid.uuid4())}
        writer.commit()
        with pytest.raises(HTTPException) as denied:
            poll()
        assert denied.value.status_code == 404 and len(statements) == 1
        auth.user_id = other
        with pytest.raises(HTTPException) as denied:
            poll()
        assert denied.value.status_code == 404 and len(statements) == 1


@pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
    reason="explicit disposable PostgreSQL required")
def test_terminal_receipt_held_by_supervisor_does_not_reexecute_work(runtime, monkeypatch):
    from app.services import execution_reconciliation as finalizer
    engine, factory = runtime
    task_id = queued(factory)
    with factory() as db:
        identity = supervisor.claim(db)
        row = db.get(BackgroundJob, task_id)
        row.status = row.phase = "completed"
        db.commit()
    with session_lease(engine, EXECUTION_LOCK) as lease, factory() as heartbeat:
        assert lease is not None
        heartbeat.query(TaskExecutionControl).filter_by(token=identity[2]).with_for_update().one()
        # Deterministic old-path failure, no fake time or flaky rendezvous sleep.
        assert finalizer.reconcile(*identity, factory) is False
        waits = []
        def release_heartbeat(delay):
            waits.append(delay)
            heartbeat.commit()
        monkeypatch.setattr(finalizer, "sleep", release_heartbeat)
        assert finalizer.finish_under_lease(*identity, factory)
        assert waits == [.04]
    with factory() as db:
        assert db.get(BackgroundJob, task_id).status == "completed"
        assert db.get(BackgroundJob, task_id).attempt_count == 1
        assert db.get(TaskExecutionControl, SLOT).finished_at is not None
