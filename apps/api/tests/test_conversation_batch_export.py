"""Real serializers, jobs, artifact delivery and rollback; synthetic data only."""
import hashlib
import io
import json
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.api.routes.archive_exports import router
from app.core.config import get_settings
from app.core.database import Base, get_db
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.export_artifact import ExportArtifact
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.user import User
from app.services.background_jobs import claim_next_job, process_background_job, BackgroundJobCancelled, request_background_job_cancellation, retry_background_job
from app.services.exporting import conversation_batch as batch
from app.services.exporting.export_service import ExportError
from app.services.export_retention import reclaim_exports, regenerate_export
from app.services.ownership import OwnershipScope


def seed(factory):
    with factory() as db:
        users = [User(normalized_email=f"batch-{i}@example.test") for i in range(2)]
        db.add_all(users)
        db.flush()
        sources = []
        for index, title in enumerate(["合成/甲", "Synthetic B", "Other account"]):
            conversation = Conversation(owner_user_id=users[index // 2].id, title=title, display_title=title,
                source_type="manual", source_profile="test", parser_version="test", message_count=2)
            db.add(conversation)
            db.flush()
            for number, role in enumerate(["user", "assistant"]):
                message = Message(conversation_id=conversation.id, role=role, order_key=f"{number:06}")
                db.add(message)
                db.flush()
                body = f"SYNTHETIC-BEFORE-{index}-{number}"
                version = MessageVersion(message_id=message.id, version_number=1, plain_text=body, display_text=body,
                    edit_type="manual", content_hash=hashlib.sha256(body.encode()).hexdigest())
                db.add(version)
                db.flush()
                message.current_version_id = version.id
            sources.append(conversation.id)
        db.commit()
        return [u.id for u in users], sources


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "exports"
    monkeypatch.setenv("EXPORT_STORAGE_DIR", str(root))
    monkeypatch.setenv("IMPORT_STORAGE_DIR", str(tmp_path / "imports"))
    get_settings.cache_clear()
    engine = create_engine(f"sqlite:///{tmp_path / 'batch.db'}")
    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    owners, sources = seed(factory)
    yield factory, root, owners, sources
    engine.dispose()
    get_settings.cache_clear()


def queue(state, *, ids=None, key="first", owner=0):
    factory, _, owners, sources = state
    with factory() as db:
        job = batch.queue_conversation_batch_export(db, conversation_ids=ids or sources[:2],
            idempotency_key=key, ownership_scope=OwnershipScope(owners[owner]))
        db.commit()
        return job.id


def run(factory, job_id):
    with factory() as db:
        assert claim_next_job(db) == job_id
        db.commit()
    process_background_job(job_id, session_factory=factory)


def test_ordered_zip_persistent_job_and_policy_lifetime(state):
    factory, root, owners, sources = state
    identity = queue(state, ids=sources[1::-1])
    assert queue(state, ids=sources[1::-1]) == identity
    with pytest.raises(ExportError) as error:
        queue(state)
    assert error.value.status_code == 409
    run(factory, identity)
    with factory() as db:
        job = db.get(BackgroundJob, identity)
        assert job.status == "committed", job.error_message
        assert job.processed_items == job.total_items == 2
        artifact = db.scalar(select(ExportArtifact).where(ExportArtifact.job_id == identity))
        assert artifact.retention_seconds == 180 and artifact.release_on_close
        body = Path(artifact.storage_uri).read_bytes()
        assert hashlib.sha256(body).hexdigest() == artifact.sha256
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            assert archive.namelist() == ["001-Synthetic B.canonical.jsonl", "002-合成-甲.canonical.jsonl"]
            for index, name in enumerate(archive.namelist()):
                records = [json.loads(line) for line in archive.read(name).splitlines()]
                assert records[-1]["message_count"] == 2
                assert sum(r["record_type"] == "message" for r in records) == 2
                assert f"SYNTHETIC-BEFORE-{1-index}-0".encode() in archive.read(name)
        assert db.query(ConversationEvent).count() == 2
    assert not list(root.rglob("*.tmp.*"))
    _check_batch_reimport(factory, body)


def _check_batch_reimport(factory, body):
    from app.models.import_record import ImportRecord
    from app.services.adaptive_import import service
    from app.services.adaptive_import.archive_sources import (
        ARCHIVE_SOURCE_TYPE, update_archive_classification, verify_archive_sources,
    )
    from app.services.adaptive_import.contracts import AdaptiveImportError
    from app.services.import_pipeline.draft_store import read_import_draft

    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        entries = [(name, archive.read(name)) for name in archive.namelist()]

    def pack(rows):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for name, raw in rows:
                archive.writestr(name, raw)
        return data.getvalue()

    with factory() as db:
        # Export ordinals survive a renamed ZIP and a different directory order.
        for data in (body, pack(reversed(entries))):
            record = service.create_session(db, [("renamed.zip", data)])
            assert record.session_state == "READY"
            assert record.file_count == 1 and record.total_messages == 4
            drafts = read_import_draft(record)
            assert [draft.title for draft in drafts] == ["Synthetic B", "合成/甲"]
            assert [[message.display_text for message in draft.messages] for draft in drafts] == [
                [f"SYNTHETIC-BEFORE-{index}-{number}" for number in range(2)] for index in (1, 0)
            ]
            assert [draft.source_profile for draft in drafts] == ["chat_reader_canjson_v2"] * 2
            original = next(a for a in record.artifacts if a.source_type == ARCHIVE_SOURCE_TYPE)
            assert original.parsed_summary["archive_kind"] == "canjson_batch"
            with pytest.raises(AdaptiveImportError) as fixed:
                update_archive_classification(db, record, original, expected_version=1, changes=[])
            assert fixed.value.code == "CANJSON_BATCH_CLASSIFICATION_FIXED"
            path = Path(get_settings().import_storage_dir) / str(record.id) / original.safe_filename
            assert path.read_bytes() == data
            path.write_bytes(data + b"changed")
            with pytest.raises(AdaptiveImportError) as changed:
                verify_archive_sources(record, set())
            assert changed.value.code == "ZIP_INVALID"

        for rows in ([entries[1]], [entries[0], ("001-next.canonical.jsonl", entries[1][1])],
                     [*entries, ("readme.txt", b"extra")]):
            with pytest.raises(AdaptiveImportError) as invalid:
                service.create_session(db, [("mixed.zip", pack(rows))])
            assert invalid.value.code == "ZIP_MARKDOWN_REQUIRED"
        damaged = bytearray(pack(entries))
        damaged[damaged.index(entries[1][1])] ^= 1
        with pytest.raises(AdaptiveImportError) as crc:
            service.create_session(db, [("damaged.zip", bytes(damaged))])
        assert crc.value.code == "ZIP_CRC_INVALID"
        for broken in (b'{"messages":[{"role":"user","content":"not CanJSON"}]}',
                       entries[1][1].splitlines()[0] + b"\n{broken\n"):
            before = db.query(ImportRecord).count()
            with pytest.raises(AdaptiveImportError) as failed:
                service.create_session(db, [("bad.zip", pack([entries[0], (entries[1][0], broken)]))])
            assert failed.value.code == "CANJSON_BATCH_INVALID"
            assert db.query(ImportRecord).count() == before
        with pytest.MonkeyPatch.context() as limits:
            limits.setattr(get_settings(), "canjson_max_messages", 1)
            for name, data in (("batch.zip", body), entries[0]):
                with pytest.raises(AdaptiveImportError) as capped:
                    service.create_session(db, [(name, data)])
                assert capped.value.code == "CANJSON_MESSAGE_LIMIT"
        assert db.query(Conversation).count() == 3

        from app.services.canonical.persistence import commit_import_preview
        record = service.create_session(db, [("verified.zip", pack(reversed(entries)))])
        directory = Path(get_settings().import_storage_dir) / str(record.id)
        by_name = {artifact.filename: str(artifact.id) for artifact in record.artifacts}
        result = commit_import_preview(record.id, db)
        assert result.conversation_count == 2 and result.message_count == 4
        assert not directory.exists()
        for cid, (name, data) in zip(result.conversation_ids, entries, strict=True):
            imported = db.query(ConversationEvent).filter_by(conversation_id=cid, event_type="conversation_imported").one()
            assert imported.payload["source_artifact_ids"] == [by_name["verified.zip"], by_name[name]]
            rows = db.query(MessageVersion.display_text).join(Message, Message.current_version_id == MessageVersion.id).filter(
                Message.conversation_id == cid,
            ).order_by(Message.order_key)
            assert [row[0] for row in rows] == [
                item["current_version"]["content_markdown"]
                for item in map(json.loads, data.splitlines()) if item["record_type"] == "message"
            ]
        _check_batch_indexes(db, entries, pack)


def _check_batch_indexes(db, entries, pack):
    from app.models.heading import Heading
    from app.models.search_document import SearchDocument
    from app.services.adaptive_import import service
    from app.services.canonical.persistence import commit_import_preview
    from app.services.search.search_indexer import rebuild_search_and_toc_for_conversation

    rows = list(map(json.loads, entries[0][1].splitlines()))
    message = next(item for item in rows if item["record_type"] == "message")
    message["current_version"]["content_markdown"] = "## Repeat\n\n```py\nprint(1)\n```\n\n## Repeat"
    rows[0]["conversation"]["description_markdown"] = "Synthetic description"
    rows[-1:-1] = [
        {"record_type": "annotation", "id": "note", "message_id": message["id"],
         "version_id": message["current_version"]["id"], "comment_markdown": "Synthetic note"},
        {"record_type": "notebook", "id": "book", "content_markdown": "Notebook text"},
    ]
    rows[-1]["record_count"] = len(rows)
    data = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
    record = service.create_session(db, [("mixed-content.zip", pack([(entries[0][0], data), entries[1]]))])
    rich, plain = commit_import_preview(record.id, db).conversation_ids

    def snapshot(cid):
        return sorted(db.query(SearchDocument.document_type, SearchDocument.search_text).filter_by(conversation_id=cid))

    assert [heading.slug for heading in db.query(Heading).filter_by(conversation_id=rich).order_by(Heading.heading_index)] == [
        "repeat", "repeat-2",
    ]
    assert {kind for kind, _ in snapshot(rich)} == {
        "conversation", "message", "code", "heading", "description", "notebook", "annotation",
    }
    assert {kind for kind, _ in snapshot(plain)} == {"conversation", "message"}
    for cid in (rich, plain):
        initial = snapshot(cid)
        rebuild_search_and_toc_for_conversation(db, cid)
        assert snapshot(cid) == initial


@pytest.mark.parametrize("case", ["foreign", "missing", "disabled", "duplicate", "empty"])
def test_invalid_sources_do_not_queue(state, case):
    factory, root, owners, sources = state
    with factory() as db:
        if case == "disabled":
            db.get(User, owners[0]).status = "DISABLED"
            db.commit()
        ids = {"foreign": [sources[0], sources[2]], "missing": [uuid.uuid4()],
               "disabled": sources[:2], "duplicate": [sources[0]] * 2, "empty": []}[case]
        with pytest.raises(ExportError):
            batch.queue_conversation_batch_export(db, conversation_ids=ids, idempotency_key="same",
                ownership_scope=OwnershipScope(owners[0]))
        assert db.query(BackgroundJob).count() == 0
    assert not root.exists()


@pytest.mark.parametrize("point", ["during_write", "after_rename", "commit", "limit", "mkdir"])
def test_failure_removes_partial_and_final_files(state, monkeypatch, point):
    factory, root, owners, sources = state
    identity = queue(state)
    if point == "during_write":
        original = batch.export_conversation_canjson_v2
        def broken(*args, **kwargs):
            result = original(*args, **kwargs)
            def chunks():
                yield next(iter(result.content))
                raise OSError("synthetic write failure")
            return SimpleNamespace(content=chunks(), message_count=2)
        monkeypatch.setattr(batch, "export_conversation_canjson_v2", broken)
    elif point == "after_rename":
        def broken(*args, **kwargs):
            raise BackgroundJobCancelled("synthetic cancellation")
        monkeypatch.setattr(batch, "_write_export_event", broken)
    elif point == "commit":
        @event.listens_for(factory, "before_commit")
        def fail_publish(db):
            if db.query(ExportArtifact).count():
                raise RuntimeError("synthetic commit failure")
    elif point == "limit":
        from export_budget_fixture import bind_export_budget
        bind_export_budget(monkeypatch)
        monkeypatch.setattr(get_settings(), "bundle_max_expanded_bytes", 10)
    else:
        original = Path.mkdir
        def fail_directory(path, *args, **kwargs):
            if path == root / str(identity):
                raise OSError("synthetic capacity failure")
            return original(path, *args, **kwargs)
        monkeypatch.setattr(Path, "mkdir", fail_directory)
    run(factory, identity)
    with factory() as db:
        job = db.get(BackgroundJob, identity)
        assert job.status == ("cancelled" if point == "after_rename" else "failed")
        assert db.query(ExportArtifact).count() == db.query(ConversationEvent).count() == 0
        if point in {"during_write", "mkdir"}:
            assert job.error_message == "BATCH_EXPORT_STORAGE_UNAVAILABLE"
    assert not [p for p in root.rglob("*") if p.is_file()]


def test_expiry_reclaims_and_regenerates_original_order(state):
    factory, root, owners, sources = state
    identity = queue(state, ids=sources[1::-1])
    run(factory, identity)
    with factory() as db:
        artifact = db.scalar(select(ExportArtifact))
        path, artifact_id = Path(artifact.storage_uri), artifact.id
    assert reclaim_exports(factory, root, now=datetime.now(timezone.utc) + timedelta(minutes=5))["reclaimed"] == 1
    assert not path.exists()
    with factory() as db:
        renewed = regenerate_export(db, db.get(ExportArtifact, artifact_id), OwnershipScope(owners[0]), "again")
        renewed_id = renewed.id
        db.commit()
        assert renewed.payload["conversation_ids"] == list(map(str, sources[1::-1]))
    run(factory, renewed_id)
    with factory() as db:
        assert db.get(BackgroundJob, renewed_id).status == "committed"


def test_http_schema_owner_delivery_and_download_type(state):
    factory, root, owners, sources = state
    app = FastAPI()
    app.include_router(router)
    from app.api.routes.tasks import router as tasks_router
    app.include_router(tasks_router)
    current_owner = [owners[0]]
    @app.middleware("http")
    async def identity(request, call_next):
        request.state.auth = SimpleNamespace(user_id=current_owner[0], principal_id="test")
        return await call_next(request)
    def database():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = database
    with TestClient(app) as client:
        url = "/api/conversations/batch-export"
        payload = {"conversation_ids": list(map(str, sources[:2]))}
        assert client.post(url, json=payload).status_code == 422
        headers = {"Idempotency-Key": "http"}
        response = client.post(url, json=payload, headers=headers)
        assert response.status_code == 202, response.text
        identity = uuid.UUID(response.json()["job_id"])
        assert response.json()["source_label"] == "合成/甲 · Synthetic B"
        assert response.json()["export_format"] == "canjson_batch"
        with factory() as db:
            db.get(Conversation, sources[0]).display_title = "Renamed after submission"
            db.commit()
        assert client.post(url, json=payload, headers=headers).json()["job_id"] == str(identity)
        reloaded = client.get(f"/api/tasks/{identity}").json()
        assert reloaded["source_label"] == "合成/甲 · Synthetic B"
        assert reloaded["export_format"] == "canjson_batch"
        run(factory, identity)
        with factory() as db:
            result = db.get(BackgroundJob, identity).result
        download = client.get(result["download_url"])
        assert download.status_code == 200 and download.headers["content-type"] == "application/zip"
        assert zipfile.is_zipfile(io.BytesIO(download.content))
        current_owner[0] = owners[1]
        assert client.get(f"/api/tasks/{identity}").status_code == 404
        assert str(identity) not in client.get("/api/tasks/active").text
        assert client.get(result["download_url"]).status_code == 404
        assert client.post(url, json=payload, headers=headers).status_code == 404


@pytest.mark.parametrize("limit", ["bundle_max_entries", "bundle_max_compressed_bytes", "bundle_max_expanded_bytes"])
def test_size_limits_fail_whole_job_then_retry_succeeds(state, monkeypatch, limit):
    from export_budget_fixture import bind_export_budget
    bind_export_budget(monkeypatch)
    factory, root, owners, sources = state
    original = getattr(get_settings(), limit)
    monkeypatch.setattr(get_settings(), limit, 1)
    identity = queue(state)
    run(factory, identity)
    with factory() as db:
        job = db.get(BackgroundJob, identity)
        assert job.status == "failed" and job.error_message == "BATCH_EXPORT_LIMIT"
        assert db.query(ExportArtifact).count() == 0
        retry_background_job(job)
        db.commit()
    monkeypatch.setattr(get_settings(), limit, original)
    run(factory, identity)
    with factory() as db:
        assert db.get(BackgroundJob, identity).status == "committed"
        assert db.query(ExportArtifact).count() == 1
    assert len([p for p in root.rglob("*") if p.is_file()]) == 1


def test_queued_cancellation_writes_no_export(state):
    factory, root, owners, sources = state
    identity = queue(state)
    with factory() as db:
        request_background_job_cancellation(db.get(BackgroundJob, identity))
        db.commit()
    process_background_job(identity, session_factory=factory)
    with factory() as db:
        assert db.get(BackgroundJob, identity).status == "cancelled"
        assert db.query(ExportArtifact).count() == 0
    assert not root.exists()
