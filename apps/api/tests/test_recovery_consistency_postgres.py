import builtins
import hashlib
import io
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.attachment import AssetObject, Attachment
from app.models.background_job import BackgroundJob
from app.models.export_artifact import ExportArtifact
from app.models.user_feature_entry import UserFeatureEntry
from app.models.user_preference import UserPreference
from app.services import background_jobs, worker_supervisor
from app.services.background_jobs import queue_attachment_download
from app.services.editing.message_edit_service import MessageEditError
from app.services.exporting import attachment_download as downloads
from app.services.exporting.archive_user_features import personal_collection_capacity, require_collection_capacity
from app.services.exporting.personal_restore import _restore_assets
from app.services.exporting.system_archive import SystemArchiveError
from app.services.ownership import OwnershipScope
from app.services.user_feature_entries import write_entry
from test_attachment_renderer_contract import _promote
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_selective_append_postgres import pg_client, target  # noqa: F401
from test_system_archive_integrity import seed_archive_source

pytestmark = pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1", reason="requires disposable PostgreSQL")


def test_archive_object_locks_are_bounded_and_released_on_rollback(isolated_schema, tmp_path, monkeypatch):
    engine, migrate = isolated_schema
    migrate("head")
    root = tmp_path / "assets"
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(root))
    get_settings.cache_clear()
    bodies = {str(i): (b"GIF89a" if i % 2 else b"%PDF-1.7") + str(i).encode() for i in range(128)}
    rows = [{"id": name, "archive_path": name, "sha256": hashlib.sha256(data).hexdigest(),
             "byte_size": len(data)} for name, data in bodies.items()]
    archive = SimpleNamespace(rows=lambda _: iter(rows), counts={"asset_objects": len(rows)},
                              archive=SimpleNamespace(open=lambda name: io.BytesIO(bodies[name])))
    lock_count = text("SELECT count(*) FROM pg_locks WHERE pid = pg_backend_pid() AND locktype = 'advisory'")
    original_import = builtins.__import__
    probes = []

    def unavailable_magic(name, *args, **kwargs):
        if name == "magic":
            probes.append(name)
            raise ImportError("Native MIME library unavailable")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", unavailable_magic)
    try:
        with Session(engine) as writer, Session(engine) as other:
            first, missing = _restore_assets(writer, archive, None)
            assert not missing and len(set(first.values())) == len(rows)
            assert writer.scalar(lock_count) == 1
            assert probes == ["magic"]
            assert writer.query(AssetObject).filter_by(detected_mime_type="image/gif").count() == 64
            assert writer.query(AssetObject).filter_by(detected_mime_type="application/pdf").count() == 64
            other.execute(text("SET LOCAL lock_timeout = '250ms'"))
            with pytest.raises(OperationalError) as failure:
                _restore_assets(other, archive, None)
            assert failure.value.orig.sqlstate == "55P03"
            other.rollback()
            writer.rollback()
            assert writer.scalar(lock_count) == 0
            assert not any(item.is_file() for item in root.rglob("*"))
            second, missing = _restore_assets(other, archive, None)
            assert not missing and len(second) == len(rows)
            assert probes == ["magic", "magic"]
            other.commit()
            assert _restore_assets(writer, archive, None) == (second, set())
            assert probes == ["magic", "magic"]
            assert writer.query(AssetObject).count() == len(rows)
            writer.rollback()
            assert sum(item.is_file() for item in root.rglob("*")) == len(rows)
    finally:
        get_settings.cache_clear()


def test_postgres_download_intent_is_serialized_and_payload_bound(isolated_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    get_settings.cache_clear()
    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        users, conversations, _, asset = seed_archive_source(db)
        asset.scan_status = "clean"
        first = db.query(Attachment).filter_by(conversation_id=conversations[0].id).one()
        first.status, first.deleted_at, first.scan_status = "available", None, "clean"
        second = Attachment(conversation_id=conversations[0].id, asset_object_id=asset.id,
            original_filename="second.txt", display_name="Synthetic", status="available", scan_status="clean")
        db.add(second); db.commit()
        owner, source, first_id, second_id = users[0].id, conversations[0].id, first.id, second.id
    barrier = Barrier(2)
    def enqueue(index, *, different=False):
        with Session(engine) as db:
            barrier.wait(timeout=15)
            try:
                job = queue_attachment_download(db, conversation_id=source,
                    attachment_ids=[second_id if different and index else first_id],
                    idempotency_key="different" if different else "same", ownership_scope=OwnershipScope(owner))
                identity = job.id; db.commit(); return identity
            except MessageEditError as exc:
                db.rollback(); return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        same = list(pool.map(enqueue, range(2)))
    assert same[0] == same[1]
    with ThreadPoolExecutor(max_workers=2) as pool:
        different = list(pool.map(lambda index: enqueue(index, different=True), range(2)))
    assert sum(value == 409 for value in different) == 1
    with Session(engine) as db:
        assert db.query(BackgroundJob).filter_by(job_type="attachment_batch_download").count() == 2
    get_settings.cache_clear()


def test_postgres_capacity_rechecks_against_concurrent_collection_write(isolated_schema):
    from app.models.user import User
    engine, migrate = isolated_schema; migrate("head")
    with Session(engine) as db:
        owner = User(normalized_email="synthetic-capacity@example.test")
        db.add(owner); db.flush(); identity = owner.id
        db.add(UserPreference(subject_key=str(identity))); db.flush()
        db.add_all([UserFeatureEntry(subject_key=str(identity), collection="saved-search",
            value={"name": f"Existing {i}", "q": "synthetic"}) for i in range(19)])
        db.commit()
    barrier = Barrier(2)
    def restore_feature(index):
        with Session(engine) as db:
            barrier.wait(timeout=15)
            try:
                require_collection_capacity(personal_collection_capacity(db, identity, {"saved-search": 1}, f"synthetic-{index}", lock=True))
                write_entry(db, str(identity), "saved-search", uuid.uuid4(), 0,
                    {"name": f"Restored {index}", "q": "synthetic"}, OwnershipScope(identity))
                db.commit(); return "saved"
            except SystemArchiveError as exc:
                db.rollback(); return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(restore_feature, range(2)))
    assert results.count("saved") == 1 and results.count(409) == 1
    with Session(engine) as db:
        assert db.query(UserFeatureEntry).filter_by(subject_key=str(identity), collection="saved-search").count() == 20


SHARED_BYTES = b"synthetic shared content"


def test_zip_names_reserve_literal_suffixes_and_keep_input_case():
    asset = SimpleNamespace(sha256="abcdef" + "0" * 58)
    names = ["Pic.txt", "pic.txt", "Pic--abcdef-2.txt", "PIC.TXT", "pic.txt", "pic--abcdef-4.txt"]
    rows = [(SimpleNamespace(display_name=name), asset, None) for name in names]
    assert downloads._entry_names(rows) == [
        "Pic.txt", "pic--abcdef.txt", "Pic--abcdef-2.txt", "PIC--abcdef-3.TXT",
        "pic--abcdef-4.txt", "pic--abcdef-4--abcdef.txt",
    ]


def _seed_download(client, factory, count):
    cid = target(client)
    first = _promote(client, cid, "shared.txt", SHARED_BYTES)
    ids = [first["id"]]
    with factory() as db:
        oid = db.get(Attachment, uuid.UUID(ids[0])).asset_object_id
        for _ in range(count - 1):
            identity = uuid.uuid4()
            ids.append(str(identity))
            db.add(Attachment(
                id=identity, conversation_id=uuid.UUID(cid), asset_object_id=oid,
                original_filename="shared.txt", display_name="shared.txt",
                status="available", scan_status="clean", source_type="upload",
                source_attachment_id=identity.hex, resolution_status="resolved",
            ))
        db.commit()
    return f"/api/conversations/{cid}/attachment-downloads", ids, oid


def _enqueue_download(client, factory, url, ids):
    key = {"Idempotency-Key": uuid.uuid4().hex}
    response = client.post(url, json={"attachment_ids": ids}, headers=key)
    assert response.status_code == 202
    job_id = uuid.UUID(response.json()["job_id"])
    with factory() as db:
        assert worker_supervisor.claim(db)[:2] == ("job", job_id)
        execution = db.info["supervised_execution"]
    return job_id, execution, key


def test_supervised_batch_checks_every_file_and_bounds_progress_writes(pg_client, monkeypatch):
    client, factory = pg_client
    url, ids, _ = _seed_download(client, factory, 501)
    # Deliberately cross the query batch boundary in non-canonical order.
    ids.sort(reverse=True)
    assert client.put("/api/admin/features", json={"maximum_attachment_batch_count": 500}).status_code == 200
    assert client.post(url, json={"attachment_ids": ids}).status_code == 422
    assert client.put("/api/admin/features", json={
        "storage_quota_enabled": True, "maximum_storage_bytes": 0,
    }).status_code == 200
    job_id, execution, key = _enqueue_download(client, factory, url, ids)
    clock = SimpleNamespace(value=10.0)
    monkeypatch.setattr(background_jobs, "time", SimpleNamespace(monotonic=lambda: clock.value))
    checkpoints, publications, reads = [], [], []
    original_progress = background_jobs.business_progress

    def progress(signature):
        checkpoints.append(signature)
        if signature[2] == 250:
            clock.value += 1
        original_progress(signature)

    def observe(_conn, _cursor, statement, params, _context, _many):
        sql = " ".join(statement.lower().split())
        if sql.startswith("update background_jobs set") and params.get("phase") == "assets":
            publications.append(params["processed_items"])
        if sql.startswith("select ") and ("from attachments " in sql or "from asset_objects " in sql):
            reads.append(sql)

    monkeypatch.setattr(background_jobs, "business_progress", progress)
    engine = factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", observe)
    try:
        background_jobs.process_background_job(job_id, factory, expected_execution=execution)
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        assert (job.status, job.progress, job.processed_items, job.total_items) == ("committed", 100, 501, 501)
        assert job.payload["attachment_ids"] == ids
        download = job.result["download_url"]
    assert [s[2] for s in checkpoints if s[0] == "assets"] == list(range(1, 502))
    assert publications == [250]
    # One current attachment/object read per member, plus bounded admission
    # and pre-publication queries across the 500-bind boundary.
    assert 501 <= len(reads) <= 510
    retry = client.post(url, json={"attachment_ids": ids}, headers=key)
    assert retry.status_code == 202 and retry.json()["job_id"] == str(job_id)
    reordered = client.post(url, json={"attachment_ids": ids[::-1]}, headers=key)
    assert reordered.status_code == 202 and reordered.json()["job_id"] == str(job_id)
    with factory() as db:
        assert db.get(BackgroundJob, job_id).payload["attachment_ids"] == ids
    response = client.get(download)
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        prefix = "shared--" + hashlib.sha256(SHARED_BYTES).hexdigest()[:6]
        assert archive.namelist() == ["shared.txt", prefix + ".txt"] + [
            f"{prefix}-{i}.txt" for i in range(2, 501)
        ]
        assert len(set(archive.namelist())) == 501
        assert all(archive.read(entry) == SHARED_BYTES for entry in archive.infolist())


@pytest.mark.parametrize("change", ["scan", "detach", "cancel"])
def test_change_during_replay_cannot_publish(pg_client, monkeypatch, change):
    client, factory = pg_client
    url, ids, oid = _seed_download(client, factory, 3)
    job_id, execution, _ = _enqueue_download(client, factory, url, ids)
    original = downloads._write_entry
    written = []

    def write(*args):
        original(*args)
        written.append(args[1])
        if len(written) == 1:
            with factory() as db:
                if change == "scan":
                    db.get(AssetObject, oid).scan_status = "infected"
                elif change == "detach":
                    db.get(Attachment, uuid.UUID(ids[1])).status = "detached"
                else:
                    db.get(BackgroundJob, job_id).status = "cancelling"
                db.commit()

    monkeypatch.setattr(downloads, "_write_entry", write)
    background_jobs.process_background_job(job_id, factory, expected_execution=execution)
    assert written
    if change != "cancel":
        assert len(written) == 1
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        assert job.status == ("cancelled" if change == "cancel" else "failed")
        assert "download_url" not in job.result
        assert not db.query(ExportArtifact).filter_by(job_id=job_id).count()
    directory = Path(get_settings().export_storage_dir) / str(job_id)
    assert not any(p.is_file() for p in directory.rglob("*"))
