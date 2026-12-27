"""Attachment bundles keep their execution fences while sampling display progress."""
import hashlib
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from sqlalchemy import event

from app.models.attachment import Attachment
from app.models.background_job import BackgroundJob
from app.models.export_artifact import ExportArtifact
from app.services import background_jobs, worker_supervisor
from app.services.exporting import attachment_bundle
from test_attachment_bundle import queue
from test_attachment_bundle_postgres import bundle_state, isolated_schema, pytestmark  # noqa: F401


def _claim(info, fmt):
    job_id = queue(info, fmt)
    with info["factory"]() as db:
        assert worker_supervisor.claim(db)[:2] == ("job", job_id)
        return job_id, db.info["supervised_execution"]


@pytest.mark.parametrize("supervised", [True, False])
@pytest.mark.parametrize("fmt", ["markdown_bundle", "canjson_bundle"])
def test_bundle_progress_keeps_all_checkpoints_and_bounds_transactions(bundle_state, monkeypatch, fmt, supervised):
    info = bundle_state
    factory = info["factory"]
    with factory() as db:
        for i in range(15):
            db.add(Attachment(conversation_id=info["sources"][0], asset_object_id=info["assets"][1],
                              display_name=f"same-{i}.bin", original_filename="same.bin", scan_status="clean"))
        db.commit()
    job_id, execution = _claim(info, fmt)
    attempts, checks = [], []
    clock = SimpleNamespace(value=10.0)
    monkeypatch.setattr(background_jobs, "time", SimpleNamespace(monotonic=lambda: clock.value))
    real_progress = background_jobs.business_progress

    def progress(signature):
        checks.append(signature)
        if signature[0] == "assets" and signature[2] == 1:
            clock.value = 11.0
        real_progress(signature)

    def observe(_connection, _cursor, statement, *_):
        sql = " ".join(statement.lower().split())
        if "from background_jobs" in sql and "for update skip locked" in sql:
            attempts.append(clock.value)

    monkeypatch.setattr(background_jobs, "business_progress", progress)
    engine = factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", observe)
    try:
        background_jobs.process_background_job(job_id, factory, expected_execution=execution if supervised else None)
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    count = 16 if fmt == "markdown_bundle" else 2
    assert {s[2] for s in checks if s[0] == "assets"} >= set(range(1, count + 1))
    assert checks[-2:] == [("publishing", 98, 1, 1), ("publishing", 99, 1, 1)]
    if supervised:
        assert attempts == [10.0, 11.0]
    else:
        assert len(attempts) == len(checks)
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        assert job.status == "committed" and job.processed_items == job.total_items == 1
        artifact = db.query(ExportArtifact).filter_by(job_id=job_id).one()
        with ZipFile(artifact.storage_uri) as z:
            assert z.testzip() is None
            payloads = [z.read(n) for n in z.namelist() if n.startswith(("attachments/", "assets/objects/"))]
            assert sorted(payloads) == [b"A" * 128] + [b"B" * 128] * (count - 1)
        with open(artifact.storage_uri, "rb") as f:
            assert hashlib.file_digest(f, "sha256").hexdigest() == artifact.sha256


@pytest.mark.parametrize("change", ["cancel", "supersede"])
def test_lost_bundle_claim_inside_progress_window_never_publishes(bundle_state, monkeypatch, change):
    info = bundle_state
    factory = info["factory"]
    job_id, execution = _claim(info, "markdown_bundle")
    monkeypatch.setattr(background_jobs, "time", SimpleNamespace(monotonic=lambda: 10.0))
    real_progress = background_jobs.business_progress

    def interrupt(signature):
        real_progress(signature)
        if signature == ("publishing", 98, 1, 1):
            with factory() as db:
                job = db.get(BackgroundJob, job_id)
                if change == "cancel":
                    job.status = "cancelling"
                else:
                    job.payload = {**job.payload, "execution_token": "f" * 32}
                db.commit()

    published = []
    original = attachment_bundle.publish_zip_artifact

    def publish(*args, **kwargs):
        published.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(background_jobs, "business_progress", interrupt)
    monkeypatch.setattr(attachment_bundle, "publish_zip_artifact", publish)
    background_jobs.process_background_job(job_id, factory, expected_execution=execution)
    assert not published
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        assert job.status == ("cancelled" if change == "cancel" else "processing")
        assert not db.query(ExportArtifact).count()
    assert not any(p.is_file() for p in info["root"].rglob("*"))
