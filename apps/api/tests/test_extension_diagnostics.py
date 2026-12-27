"""Finite device diagnostics, real worker failures, and no invalid-artifact replay."""
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import uuid
import zipfile

import pytest

from app.core import auth_middleware
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.import_record import ImportRecord
from app.models.message import Message
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.extension_results import public_failure
from app.services.task_errors import import_failure_from_exception, public_task_error
from test_auth import auth_client, owner_login  # noqa: F401
from test_reader_extension import paired, package, ROWS, EXT, drive_analysis, submit, commit  # noqa: F401
from test_extension_transfer import transfer, send_chunk


PRIVATE = "synthetic-private-name.zip /internal/source Bearer synthetic-token traceback"
INVALID = {"code": "READER_PACKAGE_INVALID", "stage": "archive", "recovery": "system_support"}
OLD_RECEIPT_KEYS = {
    "id", "state", "status", "phase", "progress", "review", "wait", "conversation_id", "title", "result",
}


def failed(value=None, **changes):
    return SimpleNamespace(**{
        "status": "failed", "phase": "analysis_failed", "error_message": PRIVATE,
        "analysis_summary": {"failure": value}, **changes,
    })


@pytest.mark.parametrize("stage", ["analysis", "commit"])
def test_reader_package_category_survives_exception_wrappers_without_text(stage):
    inner = AdaptiveImportError("READER_PACKAGE_INVALID", PRIVATE, layer="archive")
    outer = RuntimeError(PRIVATE)
    outer.__cause__ = inner
    assert import_failure_from_exception(outer, stage=stage) == {
        "code": "READER_PACKAGE_INVALID", "stage": "commit" if stage == "commit" else "archive",
        "retryable": False,
    }
    assert public_task_error("READER_PACKAGE_INVALID") == "READER_PACKAGE_INVALID"
    assert public_task_error("READER_PACKAGE_INVALID " + PRIVATE) == "TASK_FAILED"


@pytest.mark.parametrize("code,recovery", [
    ("READER_PACKAGE_INVALID", "system_support"),
    ("ZIP_CRC_INVALID", "system_support"),
    ("SOURCE_CHANGED", "system_support"),
    ("SOURCE_PATH_INVALID", "system_support"),
    ("IMPORT_STORAGE_FULL", "free_storage"),
    ("UPLOAD_MEMORY_PRESSURE", "retry_existing"),
    ("SMALL_IMPORT_BUDGET_EXCEEDED", "retry_existing"),
    ("UPLOAD_QUEUE_FULL", "retry_existing"),
    ("UPLOAD_QUEUE_TIMEOUT", "retry_existing"),
    ("IMPORT_RESOURCE_WAIT_EXPIRED", "retry_existing"),
    ("NO_MESSAGE_STRUCTURE", "review_in_reader"),
    ("DOCUMENT_NOT_TRANSCRIPT", "review_in_reader"),
    ("IMPORT_PLAN_INVALID", "review_in_reader"),
    ("SOURCE_MISSING", "review_in_reader"),
    ("TASK_FAILED", "system_support"),
])
def test_recovery_is_derived_from_code_not_untrusted_hints(code, recovery):
    value = {"code": code, "stage": "archive", "retryable": True, "recovery": "retry_existing",
             "message": PRIVATE, "details": {"path": PRIVATE}, "traceback": PRIVATE}
    result = public_failure(failed(value))
    assert result == {"code": code, "stage": "archive", "recovery": recovery}
    assert set(result) == {"code", "stage", "recovery"}
    assert PRIVATE not in json.dumps(result)


@pytest.mark.parametrize("value", [
    None, [], PRIVATE, {"code": []}, {"code": PRIVATE, "stage": PRIVATE},
    {"code": "TASK_FAILED", "stage": {"path": PRIVATE}, "recovery": PRIVATE},
])
def test_legacy_and_malformed_metadata_fail_closed(value):
    assert public_failure(failed(value)) == {
        "code": "TASK_FAILED", "stage": "analysis", "recovery": "system_support",
    }


def test_legacy_commit_fallback_and_safe_memory_message():
    assert public_failure(failed(phase="failed")) == {
        "code": "TASK_FAILED", "stage": "commit", "recovery": "system_support",
    }
    assert public_failure(failed(error_message="UPLOAD_MEMORY_PRESSURE")) == {
        "code": "UPLOAD_MEMORY_PRESSURE", "stage": "analysis", "recovery": "retry_existing",
    }
    assert public_failure(failed(analysis_summary={
        "append_only": {"device": "synthetic"},
        "failure": {"code": "UPLOAD_MEMORY_PRESSURE", "stage": "analysis"},
    }))["recovery"] == "review_in_reader"
    for invalid in (True, -1, 2**53, None, 7, PRIVATE):
        result = public_failure(failed({
            "code": "ACCOUNT_STORAGE_EXCEEDED", "stage": "commit",
            "details": {"used_bytes": 47, "added_bytes": 9, "limit_bytes": 50, "shortage_bytes": invalid},
        }))
        assert result == {"code": "ACCOUNT_STORAGE_EXCEEDED", "stage": "commit", "recovery": "retry_existing"}


@pytest.mark.parametrize("cause", ["account", "disk", "memory"])
def test_device_commit_pressure_keeps_one_import_and_the_correct_recovery(paired, monkeypatch, cause):
    from app.services.account_storage import StorageExceeded
    from app.services.assets.asset_store import LocalAssetStore
    from app.services.import_queue import claim_next_import, process_import
    from app.services.uploads import UploadLimitError

    c, h, _ = paired
    iid, review = submit(c, h, ROWS)
    path = f"{EXT}/imports/{iid}"
    assert c.post(path + "/commit", json={"receipt": review["receipt"]}, headers=h).status_code in (200, 202)
    factory = auth_middleware.SessionLocal
    with factory() as db:
        assert claim_next_import(db) == uuid.UUID(iid)
        db.commit()

    errors = {
        "account": StorageExceeded(47, 9, 50),
        "disk": UploadLimitError("APPEND_STORAGE_FULL", PRIVATE, status_code=507),
        "memory": UploadLimitError("UPLOAD_MEMORY_PRESSURE", PRIVATE, status_code=429),
    }
    errors["account"].details["path"] = PRIVATE
    def fail_stage(*args, **kwargs):
        raise errors[cause]

    with monkeypatch.context() as patch:
        patch.setattr(LocalAssetStore, "stage", fail_stage)
        process_import(uuid.UUID(iid), session_factory=factory)
    state = c.get(path, headers=h).json()
    assert state["id"] == iid and state["conversation_id"] is None
    assert PRIVATE not in json.dumps(state)
    with factory() as db:
        record = db.get(ImportRecord, uuid.UUID(iid))
        assert record.artifacts and db.query(Conversation).count() == 0
        if cause == "memory":
            assert state["status"] == "queued" and state["phase"] == "waiting_resources"
            assert state["wait"]["reason"] == "UPLOAD_MEMORY_PRESSURE"
            assert state["wait"]["next_retry_at"] and state["failure"] is None
            record.next_run_at = None
            db.commit()
            assert claim_next_import(db) == uuid.UUID(iid)
            db.commit()
    if cause == "memory":
        process_import(uuid.UUID(iid), session_factory=factory)
    else:
        expected = ({"code": "ACCOUNT_STORAGE_EXCEEDED", "stage": "commit", "recovery": "retry_existing",
                     "space": {"remaining_bytes": 3, "shortage_bytes": 6}}
                    if cause == "account" else
                    {"code": "IMPORT_STORAGE_FULL", "stage": "commit", "recovery": "free_storage"})
        assert state["status"] == "failed" and state["failure"] == expected
        assert c.post(path + "/retry", headers=h).status_code == 202
        drive_analysis()
        commit(c, h, iid, c.get(path, headers=h).json()["review"])
    final = c.get(path, headers=h).json()
    assert final["status"] == "committed" and final["conversation_id"]
    assert final["failure"] is None and final["wait"] is None
    with factory() as db:
        assert db.query(Conversation).count() == 1 and db.query(ImportRecord).count() == 1


@pytest.mark.parametrize("status", ["receiving", "analyzing", "previewed", "queued", "processing", "committed", "paused"])
def test_nonfailed_receipts_never_expose_stale_failure(status):
    assert public_failure(failed(INVALID, status=status)) is None


@pytest.mark.parametrize("state,excerpt", [("FAILED", False), ("PAUSED", False), ("FAILED", True)])
def test_device_source_deadline_before_and_after_retirement(paired, state, excerpt):
    from app.core.config import get_settings
    from app.services.adaptive_import.source_cleanup import cleanup_terminal_import_sources
    from test_extension_retry import stage, stop_analysis

    c, h, grant = paired
    iid, _ = stage(c, h)
    jid = stop_analysis(iid, state)
    path = f"{EXT}/imports/{iid}"
    factory = auth_middleware.SessionLocal
    root = Path(get_settings().import_storage_dir).resolve()
    source = root / iid
    now = datetime.now(timezone.utc)
    with factory() as db:
        record = db.get(ImportRecord, uuid.UUID(iid))
        if excerpt:
            record.analysis_summary = {**record.analysis_summary, "append_only": {"device": grant["device_id"]}}
        for artifact in record.artifacts:
            artifact.created_at = now - timedelta(hours=23)
        db.commit()
    assert cleanup_terminal_import_sources(factory, root, now=now)["completed"] == 0
    assert source.is_dir()
    assert (c.get(path, headers=h).json()["failure"] or {}).get("code") != "IMPORT_SOURCE_EXPIRED"
    with factory() as db:
        for artifact in db.get(ImportRecord, uuid.UUID(iid)).artifacts:
            artifact.created_at = now - timedelta(hours=24)
        db.commit()
    expected = {"code": "IMPORT_SOURCE_EXPIRED", "stage": "file", "recovery": "check_source"}
    for retired in (False, True):
        if retired:
            assert cleanup_terminal_import_sources(factory, root, now=now)["completed"] == 1
        assert source.is_dir() is not retired
        receipt = c.get(path, headers=h).json()
        assert receipt["failure"] == expected and receipt["id"] == iid
        assert (receipt.get("mode") == "selective_append") is excerpt
        assert not receipt.get("review") and not receipt.get("conversation_id")
        assert not receipt.get("user_paused")
        denied = c.post(path + "/retry", headers=h)
        assert denied.status_code == 409 and denied.json()["detail"] == expected
        with factory() as db:
            assert db.get(BackgroundJob, jid).status == ("failed" if state == "FAILED" else "cancelled")
            assert db.query(Conversation).count() == 0 and db.query(ImportRecord).count() == 1


def damaged_package(kind):
    raw = package(ROWS, corrupt=kind == "offset")
    if kind == "offset":
        return raw
    target = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(target, "w") as output:
        for name in source.namelist():
            data = source.read(name)
            if name == "manifest.json":
                data = json.dumps({**json.loads(data), "source_manifest": PRIVATE}).encode()
            output.writestr(name, data)
    return target.getvalue()


@pytest.mark.parametrize("kind", ["offset", "extra_header"])
def test_real_upload_worker_failure_is_sanitized_and_cannot_requeue_same_package(paired, kind):
    c, h, grant = paired
    data = damaged_package(kind)
    key, path, binding, _ = transfer(c, h, data)
    assert send_chunk(c, h, path, data, 0).status_code == 200
    accepted = c.post(path + "/finish", headers=h)
    assert accepted.status_code == 200
    iid = accepted.json()["id"]
    route = f"{EXT}/imports/{iid}"
    before = c.get(route, headers=h).json()
    assert before["failure"] is None
    assert set(before) == OLD_RECEIPT_KEYS | {"failure"}
    drive_analysis()  # Real validator and worker error projection; no mocked exception.
    response = c.get(route, headers=h)
    assert response.status_code == 200
    state = response.json()
    assert state["status"] == "failed" and state["state"] == "FAILED"
    assert state["phase"] == "analysis_failed"
    assert state["failure"] == INVALID
    assert state["conversation_id"] is None and state["result"] is None and state["review"] is None
    assert set(state) == OLD_RECEIPT_KEYS | {"failure"}
    assert PRIVATE not in response.text and "traceback" not in response.text
    with auth_middleware.SessionLocal() as db:
        record = db.get(ImportRecord, uuid.UUID(iid))
        job = db.get(BackgroundJob, uuid.UUID(record.analysis_summary["analysis_task_id"]))
        assert record.analysis_summary["failure"] == job.result["failure"] == {
            "code": "READER_PACKAGE_INVALID", "stage": "archive", "retryable": False,
        }
        snapshot = (job.id, job.attempt_count, job.status, job.queued_at, record.attempt_count, record.source_fingerprint)
        # Even legacy or injected retry hints cannot override immutable integrity.
        record.error_message = PRIVATE
        record.analysis_summary = {**record.analysis_summary, "failure": {
            **record.analysis_summary["failure"], "retryable": True, "recovery": "retry_existing",
            "details": {"path": PRIVATE}, "message": PRIVATE,
        }}
        db.commit()
    for _ in range(2):
        retry = c.post(route + "/retry", headers=h)
        assert retry.status_code == 409 and retry.json() == {"detail": INVALID}
        assert c.post(path + "/finish", headers=h).json()["id"] == iid
        assert c.post(path, headers=h, json=binding).json()["id"] == iid
        assert c.get(f"{EXT}/requests/{key}", headers=h).json()["id"] == iid
    assert c.get(route, headers=h).json()["failure"] == INVALID
    assert c.get(route, headers={"Origin": h["Origin"]}).status_code == 401
    assert c.get(route, headers={**h, "Origin": "https://example.invalid"}).status_code == 403
    with auth_middleware.SessionLocal() as db:
        record = db.get(ImportRecord, uuid.UUID(iid))
        job = db.query(BackgroundJob).one()
        assert (job.id, job.attempt_count, job.status, job.queued_at, record.attempt_count, record.source_fingerprint) == snapshot
        assert db.query(ImportRecord).count() == 1
        assert db.query(Conversation).count() == db.query(Message).count() == 0
        record.analysis_summary = {**record.analysis_summary, "extension_device": str(uuid.uuid4())}
        db.commit()
    assert c.get(route, headers=h).status_code == c.post(route + "/retry", headers=h).status_code == 404


def test_success_and_selective_receipts_keep_existing_fields_and_null_failure(paired):
    c, h, _ = paired
    caps = c.get(EXT + "/capabilities", headers=h).json()
    assert caps["protocol"] == 1 and caps["import_profile"] == "reader-chat-v1"
    assert caps["import_diagnostics"] is caps["import_retry"] is caps["resumable_capture"] is True
    iid, review = submit(c, h, ROWS)
    path = f"{EXT}/imports/{iid}"
    state = c.get(path, headers=h).json()
    assert set(state) == OLD_RECEIPT_KEYS | {"failure"} and state["failure"] is None
    cid = commit(c, h, iid, review)
    state = c.get(path, headers=h).json()
    assert set(state) == OLD_RECEIPT_KEYS | {"failure"} and state["failure"] is None
    assert state["conversation_id"] == cid and state["result"]["completeness"] == "complete"
    # Only check the additive projection, not selective append's admission/selection policy.
    with auth_middleware.SessionLocal() as db:
        record = db.get(ImportRecord, uuid.UUID(iid))
        record.analysis_summary = {**record.analysis_summary, "append_only": {"device": "synthetic"}}
        db.commit()
    assert c.get(path, headers=h).json() == {
        "id": iid, "state": "COMPLETED", "status": "committed", "mode": "selective_append", "failure": None,
        "phase": "completed", "progress": 100, "wait": None, "result": None,
    }
