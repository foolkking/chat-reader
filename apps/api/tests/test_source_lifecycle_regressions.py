"""Import source deadlines, preview recovery and unfinished upload leases."""
import hashlib
import io
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import sessionmaker

from app.core import auth_middleware
from app.core.config import get_settings
from app.models.background_job import BackgroundJob
from app.models.import_record import ImportRecord
from app.services import extension_transfer as tx
from app.services.adaptive_import import service, session_disposal, source_cleanup as cleanup
from app.services.adaptive_import.web_upload_cleanup import expire_incomplete
from test_adaptive_import_api import _complete_analysis, _create
from test_auth import auth_client  # noqa: F401
from test_extension_transfer import send_chunk, transfer
from test_extension_transfer_postgres import transfers  # noqa: F401
from test_import_analysis_queue import client, database, source  # noqa: F401
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_reader_extension import EXT, ROWS, package, paired  # noqa: F401
from test_web_import_chunks import manifest, part, web_client  # noqa: F401


@pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1", reason="requires disposable PostgreSQL")
def test_postgres_first_upload_milliseconds_expire_at_exact_deadline(transfers):
    factory, identities = transfers
    root = Path(get_settings().import_storage_dir).resolve()
    now = datetime.now(timezone.utc).replace(microsecond=123000)
    cutoff_ms = int((now - timedelta(hours=24)).timestamp() * 1000)
    assert cutoff_ms > 2**31
    due, fresh = uuid.uuid4(), uuid.uuid4()
    with factory() as db:
        for identity, stamp in ((due, cutoff_ms), (fresh, cutoff_ms + 1)):
            db.add(ImportRecord(
                id=identity, owner_user_id=identities[0][0].owner_user_id, source_profile="adaptive_json_markdown",
                source_fingerprint="synthetic", status="failed", session_state="FAILED",
                analysis_summary={cleanup.SOURCE_RETENTION_KEY: {"version": 1, "first_uploaded_at_ms": stamp}},
            ))
            (root / str(identity)).mkdir(parents=True)
        db.commit()
    assert cleanup.cleanup_terminal_import_sources(factory, root, now=now) == {
        "completed": 1, "failed": 0, "deferred": 0,
    }
    assert not (root / str(due)).exists()
    assert (root / str(fresh)).is_dir()
    with factory() as db:
        assert db.get(ImportRecord, due).phase == "source_expired"
        assert cleanup.SOURCE_RETENTION_KEY not in db.get(ImportRecord, due).analysis_summary
    assert cleanup.cleanup_terminal_import_sources(factory, root, now=now)["completed"] == 0
    assert cleanup.cleanup_terminal_import_sources(factory, root, now=now + timedelta(milliseconds=1))["completed"] == 1


@pytest.mark.parametrize("retry_cleanup", [True, False])
def test_expired_append_preview_preserves_bindings_and_first_upload_through_rebuild(client, monkeypatch, retry_cleanup):
    before = _create(client, [
        ("z.json", source(), "application/json"),
        ("a.json", source().replace(b"retained", b"other"), "application/json"),
    ])
    identity = uuid.UUID(before["import_id"])
    base = f"/api/adaptive-import/sessions/{identity}"
    root = Path(get_settings().import_storage_dir).resolve()
    directory = root / str(identity)
    now = datetime.now(timezone.utc)
    project = str(uuid.uuid4())
    expected = {
        "append_only": {"target": str(uuid.uuid4())},
        "target_project_id": project,
        "commit_options": {"project_id": project, "image_lane_width": 640},
        "source_order": [a["artifact_id"] for a in before["sources"]],
        cleanup.SOURCE_RETENTION_KEY: {
            "version": 1, "first_uploaded_at_ms": int((now - timedelta(hours=23)).timestamp() * 1000),
        },
    }

    def assert_bound(record):
        assert {key: record.analysis_summary.get(key) for key in expected} == expected
        assert "append_decision" not in record.analysis_summary
        assert record.conversation_id is None and record.committed_at is None
        assert len(record.artifacts) == 2

    with database() as db:
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        record = db.get(ImportRecord, identity)
        record.analysis_summary = {**record.analysis_summary, **expected}
        service.analyze_session(db, record)
        assert_bound(record)
        assert len(record.draft_summary["append_choices"]) == 2
        record.analysis_summary = {**record.analysis_summary, "append_decision": {"stale": True}}
        record.draft_expires_at = now - timedelta(minutes=1)
        db.commit()
    pages = list(directory.glob("choices-*.json"))
    assert pages
    running = []

    def fail_once(*args, **kwargs):
        with factory() as db:
            record = db.get(ImportRecord, identity)
            assert_bound(record)
            running.append(cleanup.public_receipt(record)["state"])
        raise PermissionError("temporary file lock")

    with monkeypatch.context() as patch:
        patch.setattr(cleanup, "remove_derived_session_files", fail_once)
        assert cleanup.cleanup_terminal_import_sources(factory, root, now=now)["failed"] == 1
    assert running == ["running"]
    with factory() as db:
        record = db.get(ImportRecord, identity)
        assert_bound(record)
        assert cleanup.public_receipt(record)["state"] == "failed"
    if retry_cleanup:
        assert cleanup.cleanup_terminal_import_sources(factory, root, now=now)["completed"] == 1
        assert not any(page.exists() for page in pages)
        with factory() as db:
            record = db.get(ImportRecord, identity)
            assert_bound(record)
            assert record.draft_storage_uri is None and record.draft_summary == {}
    detail = client.get(base).json()
    assert detail["draft_status"] == "expired" and detail["source_available"]
    assert detail["target_project_id"] == project
    assert "rebuild_preview" in detail["allowed_actions"]
    assert cleanup.SOURCE_RETENTION_KEY not in detail["analysis_summary"]
    queued = client.post(base + "/rebuild-preview", json={"expected_updated_at": detail["updated_at"]})
    assert queued.status_code == 202, queued.text
    rebuilt = _complete_analysis(client, queued.json())
    assert rebuilt["draft_status"] == "ready" and rebuilt["order_basis"] == "selection"
    assert [s["filename"] for s in rebuilt["sources"]] == ["z.json", "a.json"]
    assert cleanup.cleanup_terminal_import_sources(factory, root, now=now)["completed"] == 0
    with factory() as db:
        record = db.get(ImportRecord, identity)
        assert_bound(record)
        assert len(record.draft_summary["append_choices"]) == 2
        assert cleanup.KEY not in record.analysis_summary
    assert cleanup.cleanup_terminal_import_sources(factory, root, now=now + timedelta(hours=1))["completed"] == 1
    assert not directory.exists()
    with factory() as db:
        assert db.get(ImportRecord, identity).phase == "source_expired"


def test_extension_partial_expiry_releases_slot_and_retries_unlink_without_losing_receipt(paired, monkeypatch):
    c, headers, grant = paired
    data = b"x" * (tx.CHUNK_BYTES + 1)
    key, url, binding, _ = transfer(c, headers, data)
    assert send_chunk(c, headers, url, data, 0).json()["offset"] == tx.CHUNK_BYTES
    factory = auth_middleware.SessionLocal
    identity = tx._identity(grant["device_id"], key)
    with factory() as db:
        record = db.get(ImportRecord, identity)
        path = tx._part(record)
        assert path.stat().st_size == tx.CHUNK_BYTES and not record.artifacts
        record.created_at = datetime.now(timezone.utc) - timedelta(days=2)
        record.updated_at = datetime.now(timezone.utc) - timedelta(hours=23)
        db.commit()
    expire_incomplete(factory, lambda: True)
    pending = c.post(EXT + "/transfers/" + str(uuid.uuid4()), headers=headers, json=binding)
    assert pending.status_code == 409 and pending.json()["detail"]["code"] == "READER_TRANSFER_PENDING"
    assert path.exists()
    with factory() as db:
        db.get(ImportRecord, identity).updated_at = datetime.now(timezone.utc) - timedelta(hours=25)
        db.commit()

    def busy(*args, **kwargs):
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(session_disposal, "remove_session_files", busy)
        expire_incomplete(factory, lambda: True)
    assert path.exists()
    with factory() as db:
        record = db.get(ImportRecord, identity)
        assert record.session_state == "CANCELED"
        assert cleanup.public_receipt(record)["state"] == "failed"
    receipt = EXT + "/requests/" + key
    assert c.get(receipt, headers=headers).json() == {"id": None, "status": "canceled"}
    _, fresh_url, _, _ = transfer(c, headers, package(ROWS))
    assert cleanup.cleanup_terminal_import_sources(factory, path.parent.parent)["completed"] == 1
    assert not path.parent.exists()
    assert c.get(receipt, headers=headers).json() == {"id": None, "status": "canceled"}
    replay = c.post(url, headers=headers, json=binding)
    assert replay.status_code == 409 and replay.json()["detail"]["code"] == "READER_TRANSFER_CANCELED"
    assert c.post(fresh_url + "/finish", headers=headers).status_code == 409


@pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1", reason="requires disposable PostgreSQL")
def test_postgres_sweeper_skips_locked_chunks_and_accepted_transfers(transfers, monkeypatch):
    factory, identities = transfers
    scope, device = identities[0]
    data = b"synthetic extension upload"
    digest = hashlib.sha256(data).hexdigest()
    now = datetime.now(timezone.utc)
    key, next_key = uuid.uuid4(), uuid.uuid4()
    with factory() as db:
        tx.begin(db, scope, device, key, len(data), digest, None, False)
        tx.chunk(db, scope, device, key, 0, digest, UploadFile(io.BytesIO(data), size=len(data)))
        row = tx._record(db, scope, device, key)
        path = tx._part(row)
        row.updated_at = now - timedelta(hours=24)
        db.commit()
    with factory() as holder:
        tx._record(holder, scope, device, key)
        expire_incomplete(factory, lambda: True, now=now)
        assert path.read_bytes() == data
    # A replacement that rolls back must not destroy the previous file.
    with factory() as db, monkeypatch.context() as patch:
        def fail_start(*args, **kwargs):
            raise RuntimeError("replacement failed")
        patch.setattr(tx, "begin_session", fail_start)
        with pytest.raises(RuntimeError, match="replacement failed"):
            tx.begin(db, scope, device, next_key, len(data), digest, None, False)
        db.rollback()
        assert path.read_bytes() == data
    with factory() as observer:
        cached = observer.get(ImportRecord, tx._identity(device, key))
        assert cached.phase == "receiving"
        expire_incomplete(factory, lambda: True, now=now)
        assert not path.parent.exists()
        with pytest.raises(HTTPException) as error:
            tx.begin(observer, scope, device, key, len(data), digest, None, False)
        assert error.value.detail == {"code": "READER_TRANSFER_CANCELED"}
    with factory() as db:
        tx.begin(db, scope, device, next_key, len(data), digest, None, False)
        tx.chunk(db, scope, device, next_key, 0, digest, UploadFile(io.BytesIO(data), size=len(data)))
        accepted = tx.finish(db, scope, device, next_key)
        row = db.get(ImportRecord, accepted["id"])
        row.updated_at = now - timedelta(hours=25)
        path = tx._part(row)
        db.commit()
    expire_incomplete(factory, lambda: True, now=now)
    assert path.read_bytes() == data
    with factory() as db:
        assert db.get(ImportRecord, accepted["id"]).session_state == "ANALYZING"
        assert db.query(BackgroundJob).filter_by(status="queued").count() == 1


def test_sweeper_honors_budget_batch_limit_and_inconsistent_acceptance_markers(client):
    now = datetime.now(timezone.utc)
    root = Path(get_settings().import_storage_dir)
    protected, stale = [], []
    with database() as db:
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        for reason in ["accepted", "queued", "processing", "cancelling"] + ["expired"] * 6:
            identity = uuid.uuid4()
            transfer_info = {"size": 10, "sha256": "a" * 64, "project": None, "excerpt": False}
            if reason == "accepted":
                transfer_info["accepted"] = True
            elif reason != "expired":
                db.add(BackgroundJob(job_type="adaptive_import_analysis", status=reason,
                                     payload={"import_id": str(identity)}))
            db.add(ImportRecord(
                id=identity, source_profile="adaptive_json_markdown", source_fingerprint="pending",
                session_state="COLLECTING", status="analyzing", phase="receiving",
                updated_at=now - timedelta(days=2),
                analysis_summary={"extension_device": str(uuid.uuid4()), "extension_transfer": transfer_info},
            ))
            path = root / str(identity) / "reader.zip"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"partial")
            (stale if reason == "expired" else protected).append(path)
        db.commit()
    expire_incomplete(factory, lambda: False, now=now)
    assert all(p.exists() for p in stale + protected)
    expire_incomplete(factory, lambda: True, now=now)
    assert sum(p.exists() for p in stale) == 1
    expire_incomplete(factory, lambda: True, now=now)
    assert not any(p.exists() for p in stale)
    assert all(p.exists() for p in protected)


def test_active_web_batch_with_old_first_artifact_survives_both_sweepers(web_client):
    url = f"/api/adaptive-import/requests/{uuid.uuid4()}/chunks"
    spec = manifest([("first.json", source()), ("second.json", source())])
    assert web_client.put(url, json=spec).status_code == 200
    assert part(web_client, url, 0, source()).status_code == 200
    now = datetime.now(timezone.utc)
    with database() as db:
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        row = db.query(ImportRecord).filter_by(status="receiving").one()
        row.artifacts[0].created_at = now - timedelta(hours=25)
        db.commit()
    root = Path(get_settings().import_storage_dir)
    assert cleanup.cleanup_terminal_import_sources(factory, root, now=now)["completed"] == 0
    expire_incomplete(factory, lambda: True, now=now)
    response = part(web_client, url, len(source()), source())
    assert response.status_code == 200 and response.json()["session"]["phase"] == "queued"
