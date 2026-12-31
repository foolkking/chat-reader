"""Recovery of explicit source disposal, using task-owned synthetic files only."""
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.main import app
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.import_record import ImportRecord
from app.models.source_artifact import SourceArtifact
from app.models.user import User
from app.services.adaptive_import import service, session_disposal, source_cleanup
from app.services.ownership import OwnershipScope, ownership_scope_from_request
from test_import_analysis_queue import claim, client, database, queue, source, synthetic_headroom  # noqa: F401
from test_import_profile_postgres import isolated_schema  # noqa: F401


def discard_with_failure(client, monkeypatch, tmp_path):
    queued = queue(client, count=1)
    with monkeypatch.context() as patch:
        patch.setattr(session_disposal.shutil, "rmtree", lambda _path: (_ for _ in ()).throw(PermissionError("private path")))
        assert client.delete(f"/api/adaptive-import/sessions/{queued['import_id']}").status_code == 204
    return queued, tmp_path / "storage" / "imports" / queued["import_id"]


def test_pending_cleanup_survives_process_interruption_and_private_binding_is_not_exposed(client, monkeypatch, tmp_path):
    queued = queue(client, count=1)
    path = tmp_path / "storage" / "imports" / queued["import_id"]
    with monkeypatch.context() as patch:
        patch.setattr(source_cleanup, "finish_receipt", lambda *args: None)
        assert client.delete(f"/api/adaptive-import/sessions/{queued['import_id']}").status_code == 204
    response = client.get(f"/api/adaptive-import/sessions/{queued['import_id']}")
    assert response.json()["source_cleanup"]["state"] == "pending"
    assert source_cleanup.KEY not in response.text and "root_digest" not in response.text
    assert path.is_dir()
    assert client.post(f"/api/tasks/{queued['import_id']}/retry").json()["result"]["source_cleanup"]["state"] == "completed"
    assert not path.exists()


def test_regular_import_can_be_abandoned_and_keeps_only_a_minimal_receipt(client, tmp_path):
    response = client.post(
        "/api/imports/preview",
        files={"files": ("source.json", b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[]}', "application/json")},
    )
    assert response.status_code == 200, response.text
    import_id = response.json()["import_id"]
    root = tmp_path / "storage" / "imports"
    source_dir = root / import_id
    assert any(source_dir.iterdir())

    deleted = client.delete(f"/api/imports/{import_id}")

    assert deleted.status_code == 204
    assert not source_dir.exists()
    task = client.get(f"/api/tasks/{import_id}")
    assert task.status_code == 200
    assert task.json()["status"] == "cancelled"
    receipt = task.json()["result"]["source_cleanup"]
    assert receipt["state"] == "completed"
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(import_id))
        assert record.source_profile == "discarded-cleanup"
        assert record.file_count == record.total_bytes == record.total_messages == 0
        assert db.query(SourceArtifact).filter_by(import_id=record.id).count() == 0

    # Repeated abandon is idempotent and leaves the completed receipt intact.
    assert client.delete(f"/api/imports/{import_id}").status_code == 204
    assert client.get(f"/api/tasks/{import_id}").json()["result"]["source_cleanup"] == receipt

    # Active worker/canonical states must not discard their source directory.
    protected_states = (
        ("queued", "READY"),
        ("processing", "READY"),
        ("analyzing", "ANALYZING"),
        ("analyzing", "READY"),  # Status alone must fence stale/inconsistent session state.
        ("committed", "COMPLETED"),
    )
    for index, (protected_status, session_state) in enumerate(protected_states):
        response = client.post(
            "/api/imports/preview",
            files={"files": (f"protected-{index}.json", b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[]}', "application/json")},
        )
        assert response.status_code == 200, response.text
        protected_id = response.json()["import_id"]
        protected_dir = root / protected_id
        assert any(protected_dir.iterdir())
        with database() as db:
            record = db.get(ImportRecord, uuid.UUID(protected_id))
            record.status = protected_status
            record.session_state = session_state
            if protected_status == "committed":
                record.committed_at = datetime.now(timezone.utc)
            db.commit()

        rejected = client.delete(f"/api/imports/{protected_id}")

        assert rejected.status_code == 409, (protected_status, rejected.text)
        assert protected_dir.is_dir() and any(protected_dir.iterdir())


def test_first_committed_snapshot_includes_recoverable_cleanup_even_if_executor_stops(client, monkeypatch, tmp_path):
    from app.services.canonical import persistence

    response = client.post("/api/imports/preview", files={"files": ("source.json", source(), "application/json")})
    assert response.status_code == 200
    identity = uuid.UUID(response.json()["import_id"])
    root = tmp_path / "storage" / "imports"
    snapshots = []

    def stop_before_cleanup(*args, **kwargs):
        with database() as db:
            record = db.get(ImportRecord, identity)
            assert record.status == "committed" and record.committed_at is not None
            assert db.get(Conversation, record.conversation_id) is not None
            snapshots.append(source_cleanup.public_receipt(record))

    monkeypatch.setattr(persistence, "_cleanup_committed_import_sources", stop_before_cleanup)
    response = client.post(f"/api/imports/{identity}/commit")
    assert response.status_code == 200
    assert len(snapshots) == 1 and snapshots[0] and snapshots[0]["state"] == "pending"
    pending = client.get(f"/api/tasks/{identity}").json()["result"]["source_cleanup"]
    assert pending == snapshots[0] and (root / str(identity)).is_dir()
    with database() as db:
        factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
    assert source_cleanup.cleanup_terminal_import_sources(factory, root)["completed"] == 1
    completed = client.get(f"/api/tasks/{identity}").json()["result"]["source_cleanup"]
    assert completed["revision"] == pending["revision"] and completed["state"] == "completed"
    assert not (root / str(identity)).exists()


def test_failed_canonical_commit_keeps_source_and_rolls_back_pending_cleanup(client, monkeypatch, tmp_path):
    from app.services.canonical.persistence import commit_import_preview

    response = client.post("/api/imports/preview", files={"files": ("source.json", source(), "application/json")})
    assert response.status_code == 200
    identity = uuid.UUID(response.json()["import_id"])
    root = tmp_path / "storage" / "imports"
    with database() as db:
        def reject_commit():
            assert source_cleanup.public_receipt(db.get(ImportRecord, identity))["state"] == "pending"
            raise RuntimeError("synthetic commit rejection")

        monkeypatch.setattr(db, "commit", reject_commit)
        with pytest.raises(RuntimeError, match="synthetic commit rejection"):
            commit_import_preview(identity, db)
        db.rollback()
    with database() as reader:
        record = reader.get(ImportRecord, identity)
        assert record.committed_at is None and source_cleanup.public_receipt(record) is None
        assert reader.query(Conversation).count() == 0
        assert reader.query(SourceArtifact).filter_by(import_id=identity).count() == 1
    assert any((root / str(identity)).iterdir())


def test_successful_import_removes_source_but_keeps_canonical_conversation(client, monkeypatch):
    payload = {
        "metadata": {"title": "Cleanup success fixture", "powered_by": "ChatGPT Exporter"},
        "messages": [
            {"role": "Prompt", "say": "Keep canonical data.", "time": "2026-07-01 10:00:00"},
            {"role": "Response", "say": "The uploaded original is temporary.", "time": "2026-07-01 10:01:00"},
        ],
    }
    response = client.post(
        "/api/imports/preview",
        files={"files": ("source.json", json.dumps(payload).encode(), "application/json")},
    )
    assert response.status_code == 200, response.text
    import_id = uuid.UUID(response.json()["import_id"])
    from app.core.config import get_settings
    source_dir = Path(get_settings().import_storage_dir).resolve() / str(import_id)
    assert source_dir.is_dir()
    remove_session_files = service.remove_session_files

    def require_committed_before_removal(target_id, *, storage_root=None):
        with database() as observer:
            committed_record = observer.get(ImportRecord, target_id)
            assert committed_record is not None and committed_record.status == "committed"
            assert committed_record.committed_at is not None
        return remove_session_files(target_id, storage_root=storage_root)

    monkeypatch.setattr(service, "remove_session_files", require_committed_before_removal)

    committed = client.post(f"/api/imports/{import_id}/commit")

    assert committed.status_code == 200, committed.text
    assert committed.json()["status"] == "committed"
    assert not source_dir.exists()
    conversation_id = uuid.UUID(committed.json()["conversation_ids"][0])
    with database() as db:
        record = db.get(ImportRecord, import_id)
        assert record.status == "committed"
        assert db.query(SourceArtifact).filter_by(import_id=import_id).count() == 0
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None and conversation.display_title == "Cleanup success fixture"
        assert db.query(ImportRecord).filter_by(id=import_id).count() == 1


def test_import_source_ttl_is_24_hours_and_active_analysis_is_protected(client, tmp_path):
    from app.core.config import get_settings
    from app.services.adaptive_import.source_cleanup import cleanup_terminal_import_sources
    from sqlalchemy.orm import sessionmaker

    response = client.post(
        "/api/imports/preview",
        files={"files": ("source.json", b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[]}', "application/json")},
    )
    assert response.status_code == 200, response.text
    import_id = uuid.UUID(response.json()["import_id"])
    root = Path(get_settings().import_storage_dir).resolve()
    source_dir = root / str(import_id)
    derived = source_dir / ".normalized-synthetic.json"
    derived.write_text('{"synthetic":true}', encoding="utf-8")
    now = datetime.now(timezone.utc)
    with database() as db:
        record = db.get(ImportRecord, import_id)
        # A long-lived empty session must not shorten the user's retry window:
        # retention begins with the original file's upload/staging timestamp.
        record.created_at = now - timedelta(days=30)
        artifact = db.query(SourceArtifact).filter_by(import_id=import_id).one()
        artifact.created_at = now - timedelta(hours=23)
        factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
        db.commit()

    assert cleanup_terminal_import_sources(factory, root, now=now)["completed"] == 0
    assert derived.is_file()
    with database() as db:
        artifact = db.query(SourceArtifact).filter_by(import_id=import_id).one()
        artifact.created_at = now - timedelta(hours=25)
        active_id = uuid.uuid4()
        active = BackgroundJob(
            id=active_id,
            job_type="adaptive_import_analysis", status="queued", phase="queued",
            payload={"import_id": str(import_id)},
        )
        db.add(active)
        db.commit()
    assert cleanup_terminal_import_sources(factory, root, now=now)["completed"] == 0
    assert derived.is_file()

    with database() as db:
        db.get(BackgroundJob, active_id).status = "failed"
        record = db.get(ImportRecord, import_id)
        # A user-stopped session has no active worker, but its source should
        # still expire on the original upload deadline rather than forever.
        record.status = "paused"
        record.session_state = "PAUSED"
        db.commit()
    assert cleanup_terminal_import_sources(factory, root, now=now)["completed"] == 1
    assert not source_dir.exists()
    with database() as db:
        record = db.get(ImportRecord, import_id)
        assert record.source_profile == "discarded-cleanup"
        assert record.error_message == "IMPORT_SOURCE_EXPIRED"


def test_expired_draft_cleanup_removes_crash_left_indexes_but_keeps_retryable_upload(tmp_path):
    identity = uuid.uuid4()
    root = tmp_path / "imports"
    session = root / str(identity)
    session.mkdir(parents=True)

    retained = [
        session / "original-upload.zip",
        session / "archive-catalog-00000000000000000000000000000000.json",
        session / "unrelated-user-note.txt",
    ]
    for path in retained:
        path.write_text("synthetic retained data", encoding="utf-8")

    derived = [
        session / f".canjson-v2-{uuid.uuid4().hex}.sqlite3",
        session / f".canjson-v2-{uuid.uuid4().hex}.sqlite3-journal",
        session / f".normalized-{'a' * 64}.json",
        session / f"messages-{uuid.uuid4().hex}.jsonl",
        session / f"messages-{uuid.uuid4().hex}.idx",
        session / f"messages-{uuid.uuid4().hex}-text.tmp",
        session / f"canonical-draft-v2-{uuid.uuid4().hex}.json",
        session / f".canonical-draft-v2-{uuid.uuid4().hex}.json.{uuid.uuid4().hex}.tmp",
        session / f".canonical-draft.jsonl.{uuid.uuid4().hex}.tmp",
        session / f".archive-{uuid.uuid4().hex}.json.{uuid.uuid4().hex}.tmp",
        session / f".archive-{uuid.uuid4().hex}-{uuid.uuid4().hex}.json.{uuid.uuid4().hex}.tmp",
        session / f".verified-{uuid.uuid4().hex}-{'a' * 64}.count",
        session / f".verified-context-{uuid.uuid4().hex}-{'b' * 64}.count",
        session / f".asset-progress-{uuid.uuid4().hex}.tmp",
        session / f".heading-counts-{uuid.uuid4().hex}.sqlite-wal",
        session / f".json-index-{uuid.uuid4().hex}.sqlite3-shm",
        session / f".json-markdown-join-{uuid.uuid4().hex}.sqlite3-wal",
        session / f".append-assets-{uuid.uuid4().hex}.sqlite-journal",
        session / f".checkpoint-{uuid.uuid4().hex}.tmp",
        session / f".upload-{uuid.uuid4().hex}.part",
    ]
    for path in derived:
        path.write_text("synthetic derived data", encoding="utf-8")

    commit_scratch = session / ".commit-units-abc_123-xy"
    commit_scratch.mkdir()
    (commit_scratch / "messages.idx").write_text("synthetic offsets", encoding="utf-8")
    (commit_scratch / "headers-00000000000000000000000000000000.jsonl").write_text(
        "synthetic headers", encoding="utf-8",
    )

    source_cleanup.remove_derived_session_files(
        identity,
        storage_root=root,
        protected_filenames={"original-upload.zip"},
    )

    assert all(path.is_file() for path in retained)
    assert all(not path.exists() for path in derived)
    assert not commit_scratch.exists()


def test_expired_draft_cleanup_refuses_commit_scratch_symlink(tmp_path):
    identity = uuid.uuid4()
    root = tmp_path / "imports"
    session = root / str(identity)
    session.mkdir(parents=True)
    external = tmp_path / "external"
    external.mkdir()
    marker = external / "keep.txt"
    marker.write_text("synthetic external data", encoding="utf-8")
    link = session / ".commit-units-synthetic"
    try:
        link.symlink_to(external, target_is_directory=True)
    except OSError:
        if os.name == "nt":
            pytest.skip("Windows user cannot create a test symlink")
        raise

    with pytest.raises(source_cleanup.SourceCleanupBlocked):
        source_cleanup.remove_derived_session_files(
            identity,
            storage_root=root,
            protected_filenames=set(),
        )
    assert marker.read_text(encoding="utf-8") == "synthetic external data"


def test_failed_analysis_retry_does_not_reset_first_upload_deadline(client):
    from app.core.config import get_settings
    from app.services.adaptive_import.source_cleanup import cleanup_terminal_import_sources
    from app.services.background_jobs import process_background_job

    response = client.post(
        "/api/adaptive-import/sessions",
        files=[("files", ("broken.zip", b"not a zip", "application/zip"))],
    )
    assert response.status_code == 201, response.text
    pending = response.json()
    job_id, factory = claim(pending)
    process_background_job(job_id, session_factory=factory)
    assert client.get(f"/api/tasks/{job_id}").json()["status"] == "failed"

    first_upload_at = datetime.now(timezone.utc) - timedelta(hours=25)
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(pending["import_id"]))
        artifact = db.query(SourceArtifact).filter_by(import_id=record.id).one()
        artifact.created_at = first_upload_at
        record.draft_expires_at = datetime.now(timezone.utc) + timedelta(days=1)
        db.commit()

    retried = client.post(f"/api/tasks/{job_id}/retry")
    assert retried.status_code == 200, retried.text
    job_id, retry_factory = claim(pending)
    process_background_job(job_id, session_factory=retry_factory)
    assert client.get(f"/api/tasks/{job_id}").json()["status"] == "failed"

    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(pending["import_id"]))
        artifact = db.query(SourceArtifact).filter_by(import_id=record.id).one()
        assert artifact.created_at.replace(tzinfo=timezone.utc) == first_upload_at
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        db.commit()

    root = Path(get_settings().import_storage_dir).resolve()
    source_dir = root / pending["import_id"]
    assert cleanup_terminal_import_sources(factory, root, now=datetime.now(timezone.utc))["completed"] == 1
    assert not source_dir.exists()
    with database() as db:
        assert db.get(ImportRecord, uuid.UUID(pending["import_id"])).error_message == "IMPORT_SOURCE_EXPIRED"


@pytest.mark.parametrize("commit_happened", [False, True])
def test_unknown_receipt_write_never_restarts_import_and_reconciles_missing_directory(client, tmp_path, monkeypatch, commit_happened):
    queued = queue(client, count=1)
    original_commit = Session.commit

    def commit(db):
        receipt_write = any(isinstance(row, ImportRecord)
            and (row.analysis_summary or {}).get(source_cleanup.KEY, {}).get("state") == "completed" for row in db.dirty)
        if receipt_write:
            if commit_happened:
                original_commit(db)
            raise RuntimeError("private connection details")
        return original_commit(db)

    with monkeypatch.context() as patch:
        patch.setattr(Session, "commit", commit)
        assert client.delete(f"/api/adaptive-import/sessions/{queued['import_id']}").status_code == 204
    assert not (tmp_path / "storage" / "imports" / queued["import_id"]).exists()
    state = client.get(f"/api/tasks/{queued['import_id']}").json()
    # A final receipt commit with an uncertain result remains visibly retryable.
    # The source directory is already absent; reconciliation makes the metadata
    # cleanup durable without ever restarting the import.
    assert state["result"]["source_cleanup"]["state"] == "failed"
    assert client.post(f"/api/tasks/{queued['import_id']}/retry").json()["result"]["source_cleanup"]["state"] == "completed"
    assert client.get(f"/api/tasks/{queued['analysis_task_id']}").json()["status"] == "cancelled"


def test_reconfigured_root_is_not_rebound_to_unrelated_directory(client, tmp_path, monkeypatch):
    queued, original = discard_with_failure(client, monkeypatch, tmp_path)
    other_root = tmp_path / "other-root"
    other_file = other_root / queued["import_id"] / "preserved.txt"
    other_file.parent.mkdir(parents=True)
    other_file.write_bytes(b"unrelated synthetic source")
    with monkeypatch.context() as patch:
        patch.setattr(service.get_settings(), "import_storage_dir", str(other_root))
        assert session_disposal.get_settings().import_storage_dir == str(other_root)
        response = client.post(f"/api/tasks/{queued['import_id']}/retry")
    assert response.status_code == 200
    assert response.json()["result"]["source_cleanup"]["state"] == "blocked"
    assert original.is_dir() and other_file.read_bytes() == b"unrelated synthetic source"
    assert client.post(f"/api/tasks/{queued['import_id']}/retry").json()["result"]["source_cleanup"]["state"] == "completed"
    assert not original.exists() and other_file.is_file()


def test_missing_storage_root_is_unknown_not_proof_of_completed_cleanup(client, tmp_path, monkeypatch):
    queued, original = discard_with_failure(client, monkeypatch, tmp_path)
    retained_root = tmp_path / "temporarily-offline-storage"
    original.parent.rename(retained_root)
    response = client.post(f"/api/tasks/{queued['import_id']}/retry")
    assert response.json()["result"]["source_cleanup"]["state"] == "blocked"
    assert (retained_root / queued["import_id"] / "source-0.json").read_bytes() == source()
    retained_root.rename(original.parent)
    assert client.post(f"/api/tasks/{queued['import_id']}/retry").json()["result"]["source_cleanup"]["state"] == "completed"


@pytest.mark.parametrize("identity", ["../preserved", "/outside", "not-an-import-id"])
def test_session_cleanup_rejects_non_uuid_targets_before_touching_files(tmp_path, identity):
    preserved = tmp_path / "preserved"
    preserved.mkdir()
    marker = preserved / "synthetic.txt"
    marker.write_bytes(b"not a session")
    with pytest.raises(source_cleanup.SourceCleanupBlocked):
        service.remove_session_files(identity, storage_root=tmp_path)
    assert marker.read_bytes() == b"not a session"


@pytest.mark.parametrize("replacement", ["file", "symlink"])
def test_changed_directory_is_protected_not_reported_as_removed(client, tmp_path, monkeypatch, replacement):
    queued, original = discard_with_failure(client, monkeypatch, tmp_path)
    retained = tmp_path / "retained-source"
    original.rename(retained)
    if replacement == "symlink":
        try:
            original.symlink_to(retained, target_is_directory=True)
        except OSError:
            if os.name == "nt":
                pytest.skip("Windows user cannot create a test symlink")
            raise
    else:
        original.write_bytes(b"unrelated replacement")
    response = client.post(f"/api/tasks/{queued['import_id']}/retry")
    assert response.json()["result"]["source_cleanup"]["state"] == "blocked"
    assert (retained / "source-0.json").read_bytes() == source()
    assert original.lstat()


def test_stale_receipt_cannot_delete_sources_or_override_a_new_request(client, tmp_path, monkeypatch):
    queued, path = discard_with_failure(client, monkeypatch, tmp_path)
    identity = uuid.UUID(queued["import_id"])
    with database() as db:
        record = db.get(ImportRecord, identity)
        old = dict(record.analysis_summary[source_cleanup.KEY])
        new_revision = source_cleanup.schedule_receipt(record, path.parent)
        db.commit()
        source_cleanup.finish_receipt(db.get_bind(), identity, path.parent, old["revision"], service.remove_session_files)
        db.expire_all()
        assert db.get(ImportRecord, identity).analysis_summary[source_cleanup.KEY]["revision"] == new_revision
        assert db.get(ImportRecord, identity).analysis_summary[source_cleanup.KEY]["state"] == "pending"
    assert path.is_dir()


def test_other_owner_cannot_see_or_retry_pending_cleanup(client, tmp_path, monkeypatch):
    queued, path = discard_with_failure(client, monkeypatch, tmp_path)
    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, ownership_scope_from_request, lambda: OwnershipScope(uuid.uuid4()))
        assert client.get("/api/tasks/active").json() == []
        assert client.get(f"/api/tasks/{queued['import_id']}").status_code == 404
        assert client.post(f"/api/tasks/{queued['import_id']}/retry").status_code == 404
    assert path.is_dir()


def test_pending_cleanup_has_separate_bounded_window_and_does_not_claim_active_slots(client):
    queued = queue(client, count=1)
    with database() as db:
        owner = db.get(ImportRecord, uuid.UUID(queued["import_id"])).owner_user_id
        for _ in range(25):
            db.add(ImportRecord(owner_user_id=owner, source_profile="synthetic", source_fingerprint=uuid.uuid4().hex,
                status="canceled", session_state="CANCELED", updated_at=datetime.now(timezone.utc) - timedelta(days=3),
                analysis_summary={source_cleanup.KEY: {"version": 1, "state": "failed", "revision": str(uuid.uuid4())}}))
        db.commit()
    rows = client.get("/api/tasks/active").json()
    pending = [row for row in rows if row["result"].get("source_cleanup")]
    assert len(pending) == 20
    assert any(row["job_id"] == queued["analysis_task_id"] and row["status"] == "queued" for row in rows)


@pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1", reason="requires disposable PostgreSQL")
def test_receipt_respects_real_postgres_lock_and_retries_after_release(isolated_schema, tmp_path, monkeypatch):
    engine, migrate = isolated_schema
    migrate("head")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    root = tmp_path / "imports"
    with factory() as db:
        owner = User(normalized_email="cleanup-lock@example.test")
        db.add(owner)
        db.flush()
        record = ImportRecord(owner_user_id=owner.id, source_profile="synthetic", source_fingerprint="c" * 64,
            status="canceled", session_state="CANCELED")
        db.add(record)
        db.flush()
        revision = source_cleanup.schedule_receipt(record, root)
        db.commit()
        identity = record.id
    target = root / str(identity)
    target.mkdir(parents=True)
    (target / "source.txt").write_bytes(b"synthetic retained source")
    with factory() as holder:
        holder.query(ImportRecord).filter_by(id=identity).with_for_update().one()
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(source_cleanup.finish_receipt, engine, identity, root, revision, service.remove_session_files).result(timeout=5)
        assert target.is_dir()
    source_cleanup.finish_receipt(engine, identity, root, revision, service.remove_session_files)
    assert not target.exists()
    with factory() as db:
        assert source_cleanup.public_receipt(db.get(ImportRecord, identity))["state"] == "completed"
