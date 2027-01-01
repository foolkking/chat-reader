"""Batch drafts release completed conversations before loading the next one."""
import gc
import json
import sys
import uuid
import weakref
import hashlib
import io
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import StatementError
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.models.import_record import ImportRecord
from app.services.canonical import persistence
from app.services.canonical.persistence import commit_import_preview
from app.services.import_queue import claim_next_import, process_import
from app.services.import_pipeline import draft_store
from app.services import uploads
from app.services.import_pipeline.exporter_aligner import align_exporter_sources
from app.services.import_pipeline.exporter_json_parser import parse_exporter_json
from test_import_preview_api import client as _preview_client
from test_adaptive_import_api import _complete_analysis
from test_import_analysis_queue import database

client = _preview_client


@pytest.fixture(autouse=True)
def synthetic_headroom(monkeypatch):
    # These kilobyte fixtures test protocol/lifecycle behavior, not host capacity.
    # Negative cases override this probe explicitly; never bypass admission.
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 16 * 1024 * 1024 * 1024)


def source() -> bytes:
    return json.dumps({
        "metadata": {"powered_by": "ChatGPT Exporter", "title": "Synthetic stream"},
        "messages": [{"role": "Prompt", "say": "Retained synthetic source."}],
    }).encode()


def test_draft_writer_consumes_a_generator_without_retaining_previous_conversations(tmp_path, monkeypatch):
    monkeypatch.setattr(draft_store, "get_settings", lambda: SimpleNamespace(
        import_storage_dir=tmp_path, import_draft_ttl_hours=24, max_import_file_size_mb=1,
    ))
    refs = []

    def conversations():
        for index in range(20):
            # A dead weak reference already proves release. Only collect when
            # a live reference may be an unreachable cycle; keep the same
            # zero-retention assertion after that collection.
            if refs and refs[-1]() is not None:
                gc.collect()
            assert not refs or refs[-1]() is None, "The writer retained the previous full conversation."
            item = align_exporter_sources(parse_exporter_json(source()), None).conversation
            item = replace(item, title=f"Synthetic {index}")
            refs.append(weakref.ref(item))
            yield item
            del item

    storage_uri, digest, summary, expires = draft_store.write_import_draft(uuid.uuid4(), conversations())
    assert summary == {"conversation_count": 20, "message_count": 20}
    record = SimpleNamespace(
        draft_storage_uri=storage_uri, draft_sha256=digest, draft_summary=summary, draft_expires_at=expires,
    )
    assert [item.title for item in draft_store.read_import_draft(record)] == [
        f"Synthetic {index}" for index in range(20)
    ]
    assert all(ref() is None for ref in refs)


def test_draft_retention_probe_does_not_collect_already_released_conversations(tmp_path, monkeypatch):
    collections = []
    original_collect = gc.collect

    def collect(*args, **kwargs):
        collections.append(True)
        return original_collect(*args, **kwargs)

    monkeypatch.setattr(gc, "collect", collect)
    test_draft_writer_consumes_a_generator_without_retaining_previous_conversations(tmp_path, monkeypatch)
    assert collections == [], "Already dead weak references do not need another full-heap scan."


def test_draft_retention_probe_collects_an_unreachable_cycle_before_the_same_strict_check(
    tmp_path, monkeypatch,
):
    collections = []
    original_collect, original_replace = gc.collect, replace
    replaced = 0

    def cyclic_first_conversation(*args, **kwargs):
        nonlocal replaced
        item = original_replace(*args, **kwargs)
        if replaced == 0:
            # Extra runtime-only state is not a dataclass field or draft byte.
            object.__setattr__(item, "_synthetic_unreachable_cycle", item)
        replaced += 1
        return item

    def collect(*args, **kwargs):
        collections.append(True)
        return original_collect(*args, **kwargs)

    monkeypatch.setattr(gc, "collect", collect)
    monkeypatch.setattr(sys.modules[__name__], "replace", cyclic_first_conversation)
    enabled = gc.isenabled()
    gc.disable()
    try:
        test_draft_writer_consumes_a_generator_without_retaining_previous_conversations(tmp_path, monkeypatch)
    finally:
        if enabled:
            gc.enable()
    assert collections == [True]
    assert replaced == 20


def test_draft_retention_probe_still_rejects_a_writer_retaining_the_previous_conversation(
    tmp_path, monkeypatch,
):
    retained = []
    original = draft_store.write_import_draft

    def retaining_writer(import_id, conversations):
        def retaining_stream():
            for item in conversations:
                retained.append(item)
                yield item

        return original(import_id, retaining_stream())

    monkeypatch.setattr(draft_store, "write_import_draft", retaining_writer)
    with pytest.raises(AssertionError, match="The writer retained the previous full conversation"):
        test_draft_writer_consumes_a_generator_without_retaining_previous_conversations(tmp_path, monkeypatch)
    assert len(retained) == 1, "The unchanged boundary assertion must reject at the second unit."


def test_late_invalid_stream_rolls_back_all_canonical_conversations(client):
    response = client.post("/api/adaptive-import/sessions", files=[
        ("files", ("one.json", source(), "application/json")),
        ("files", ("two.json", source(), "application/json")),
    ])
    assert response.status_code == 201, response.text
    session = _complete_analysis(client, response.json())
    assert session["conversation_count"] == 2 and session["state"] == "READY"
    draft_directory = Path(get_settings().import_storage_dir) / session["import_id"]
    manifests = list(draft_directory.glob("canonical-draft-v2-*.json"))
    assert len(manifests) == 1
    path = manifests[0]
    with path.open("ab") as handle:
        handle.write(b"invalid trailing draft\n")
    result = client.post(f"/api/imports/{session['import_id']}/commit")
    assert result.status_code == 400, result.text
    assert client.get("/api/conversations").json() == []


def test_incremental_writer_preserves_original_draft_bytes_and_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(draft_store, "get_settings", lambda: SimpleNamespace(
        import_storage_dir=tmp_path, import_draft_ttl_hours=24, max_import_file_size_mb=1,
    ))
    conversation = align_exporter_sources(parse_exporter_json(source()), None).conversation
    legacy_payload = asdict(conversation)
    # v2's runtime-only spool pointer is not part of the original v1 format.
    # Compare against the pre-v2 payload, not the expanded in-memory dataclass.
    assert legacy_payload.pop("stream_records") is None
    expected = (json.dumps(legacy_payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    storage_uri, digest, _, _ = draft_store.write_import_draft(uuid.uuid4(), [conversation])
    assert (tmp_path / storage_uri).read_bytes() == expected
    assert b'"stream_records"' not in expected
    assert digest == hashlib.sha256(expected).hexdigest()


@pytest.mark.parametrize("source_count", [1, 1200])
def test_superseded_stream_draft_cleanup_includes_indexes_and_text_sidecars(tmp_path, monkeypatch, source_count):
    from app.services.adaptive_import.stream_markdown import decode_message
    from app.services.import_pipeline.record_spool import MappedSequence, RecordSpool
    from app.services.import_pipeline.stream_draft import attach_stream_draft, owned_stream_draft_paths

    monkeypatch.setattr(draft_store, "get_settings", lambda: SimpleNamespace(
        import_storage_dir=tmp_path, import_draft_ttl_hours=24, max_import_file_size_mb=1,
    ))
    import app.services.import_pipeline.stream_draft as stream_draft
    monkeypatch.setattr(stream_draft, "get_settings", lambda: SimpleNamespace(
        import_storage_dir=tmp_path, import_draft_ttl_hours=24, max_import_file_size_mb=1,
    ))

    conversation = align_exporter_sources(parse_exporter_json(source()), None).conversation
    body = "x" * (300 * 1024)
    message = replace(conversation.messages[0], plain_text=body, display_text=body)
    record = SimpleNamespace(
        id=uuid.uuid4(), owner_user_id=None, source_fingerprint=",".join(hashlib.sha256(str(i).encode()).hexdigest() for i in range(source_count)),
        artifacts=[],
    )
    directory = tmp_path / str(record.id)
    spool = RecordSpool.write(directory, [{
        "message": message, "source_refs": [], "attachments": [], "annotations": [],
    }], prefix="messages", spill_text=True)
    conversation = replace(
        conversation,
        messages=MappedSequence(spool, lambda raw: decode_message(raw["message"])),
        stream_records=spool,
    )
    attach_stream_draft(record, [conversation])
    manifest = tmp_path / record.draft_storage_uri
    assert manifest.stat().st_size < 65536
    assert len(list(stream_draft.iter_stream_draft(record))) == 1
    fingerprint = record.source_fingerprint
    record.source_fingerprint = fingerprint + ",different"
    with pytest.raises(draft_store.ImportDraftError, match="source changed"):
        list(stream_draft.iter_stream_draft(record))
    record.source_fingerprint = fingerprint
    paths = owned_stream_draft_paths(
        manifest,
        expected_sha256=record.draft_sha256,
        owner=str(record.owner_user_id),
        source_fingerprint=record.source_fingerprint,
        summary=record.draft_summary,
    )
    assert manifest in paths
    assert spool.path in paths and spool.path.with_suffix(".idx") in paths
    assert any(path.name.startswith("messages-") and "-text-" in path.name for path in paths)
    assert all(path.is_file() for path in paths)
    unrelated = directory / "unrelated.jsonl"
    assert unrelated not in paths


def test_commit_admission_refuses_low_memory_before_materializing_a_draft(monkeypatch):
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 0)
    requested = []

    class Source(io.BytesIO):
        def read(self, size=-1):
            requested.append(size)
            raise AssertionError("The full draft was read before memory admission.")

    with pytest.raises(draft_store.ImportDraftError, match="memory pressure"):
        list(draft_store._admitted_draft_lines(Source(b'{"synthetic":"body"}\n'), 1024))
    assert requested == []


def test_draft_size_is_checked_before_any_full_record_read():
    class Source(io.BytesIO):
        def read(self, size=-1):
            raise AssertionError("An oversized draft was materialized.")

        def readline(self, size=-1):
            assert 0 < size <= 129
            return super().readline(size)

    with pytest.raises(draft_store.ImportDraftError, match="configured size limit"):
        list(draft_store._admitted_draft_lines(Source(b"x" * 256), 128))


def test_draft_admission_is_per_conversation_and_released_when_closed(monkeypatch):
    from contextlib import contextmanager
    active, sizes = [], []

    @contextmanager
    def admitted(sources, *, force_memory_check):
        assert force_memory_check and not active
        sizes.append(sources)
        active.append(True)
        try:
            yield
        finally:
            active.pop()

    monkeypatch.setattr(draft_store, "bounded_analysis_admission_sync", admitted)
    lines = draft_store._admitted_draft_lines(io.BytesIO(b"first\nsecond\n"), 128)
    assert next(lines) == b"first\n" and active
    assert next(lines) == b"second\n" and active
    lines.close()
    assert not active and sizes == [[6], [7]]


def test_persistence_failure_releases_admission_even_when_traceback_is_retained(client, monkeypatch):
    from contextlib import contextmanager

    monkeypatch.setenv("IMPORT_COMMIT_INLINE", "true")
    get_settings.cache_clear()
    preview = client.post("/api/imports/preview",
        files={"files": ("synthetic.json", source(), "application/json")})
    assert preview.status_code == 200, preview.text
    active, retained_errors, admissions = [], [], []

    @contextmanager
    def admitted(*_, **__):
        assert not active
        admissions.append(True)
        active.append(True)
        try:
            yield
        finally:
            active.pop()

    def fail_persistence(*_, **__):
        error = ValueError("Synthetic persistence failure")
        retained_errors.append(error)
        raise error

    monkeypatch.setattr(draft_store, "bounded_analysis_admission_sync", admitted)
    monkeypatch.setattr(uploads, "bounded_analysis_admission_sync", admitted)
    monkeypatch.setattr(persistence, "_persist_conversation", fail_persistence)
    response = client.post(f"/api/imports/{preview.json()['import_id']}/commit")
    assert response.status_code == 400, response.text
    assert retained_errors[0].__traceback__ is not None
    assert admissions, "The actual persistence admission path must be exercised."
    assert active == [], "A retained exception must not retain the admission slot."
    assert client.get("/api/conversations").json() == []


@pytest.mark.parametrize("available", [0, None])
def test_commit_memory_failure_is_visible_retryable_and_preserves_sources(client, tmp_path, monkeypatch, available):
    monkeypatch.setenv("IMPORT_COMMIT_INLINE", "false")
    get_settings.cache_clear()
    preview = client.post("/api/imports/preview",
        files={"files": ("synthetic.json", source(), "application/json")})
    assert preview.status_code == 200, preview.text
    import_id = preview.json()["import_id"]
    root = tmp_path / "storage" / "imports" / import_id
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    assert client.post(f"/api/imports/{import_id}/commit").status_code == 202
    with database() as db:
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        claimed = claim_next_import(db)
        db.commit()
    with monkeypatch.context() as patch:
        patch.setattr(uploads, "available_memory_bytes", lambda: available)
        assert process_import(claimed, session_factory=factory) is None
    failed = client.get(f"/api/tasks/{import_id}").json()
    assert failed["status"] == "failed" and failed["error_message"] == "UPLOAD_MEMORY_PRESSURE"
    assert failed["failure"] == {"code": "UPLOAD_MEMORY_PRESSURE", "stage": "commit", "retryable": True}
    assert client.get("/api/conversations").json() == []
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before
    retry = client.post(f"/api/tasks/{import_id}/retry")
    assert retry.status_code == 200 and retry.json()["job_id"] == import_id
    with database() as db:
        assert claim_next_import(db) == claimed
        db.commit()
        result = commit_import_preview(claimed, db)
        assert result.conversation_count == 1
        assert db.get(ImportRecord, claimed).status == "committed"


@pytest.mark.parametrize("failure", ["runtime", "sql"])
def test_canonical_import_worker_does_not_expose_persistence_exception_text(
    client, tmp_path, monkeypatch, caplog, failure,
):
    monkeypatch.setenv("IMPORT_COMMIT_INLINE", "false")
    get_settings.cache_clear()
    preview = client.post("/api/imports/preview", files={
        "files": ("synthetic.json", source(), "application/json"),
    })
    assert preview.status_code == 200, preview.text
    import_id = preview.json()["import_id"]
    assert client.post(f"/api/imports/{import_id}/commit").status_code == 202
    with database() as db:
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        claimed = claim_next_import(db)
        db.commit()

    private_detail = "private synthetic source /srv/private-source.json; SELECT secret FROM users"

    def fail_persist(*_args, **_kwargs):
        if failure == "sql":
            raise StatementError(
                private_detail,
                "INSERT INTO private_messages(secret) VALUES (:secret)",
                {"secret": "synthetic-secret"},
                RuntimeError("database://private-synthetic-url"),
            )
        raise RuntimeError(private_detail)

    monkeypatch.setattr(persistence, "_persist_conversation", fail_persist)
    assert process_import(claimed, session_factory=factory) is None
    task = client.get(f"/api/tasks/{import_id}")
    status = client.get(f"/api/imports/{import_id}/status")
    assert task.status_code == status.status_code == 200
    assert task.json()["status"] == status.json()["status"] == "failed"
    assert task.json()["error_message"] == status.json()["error_message"] == "IMPORT_COMMIT_FAILED"
    assert private_detail not in task.text + status.text + caplog.text
    assert client.get("/api/conversations").json() == []
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(import_id))
        draft = Path(get_settings().import_storage_dir) / record.draft_storage_uri
        assert draft.is_file()
        assert record.draft_summary["format_version"] == 2


@pytest.mark.parametrize("corruption", ["count", "unknown-field", "duplicate-key"])
def test_stream_draft_fully_validates_manifest_before_canonical_write(
    client, monkeypatch, corruption,
):
    preview = client.post(
        "/api/imports/preview",
        files={"files": ("synthetic.json", source(), "application/json")},
    )
    assert preview.status_code == 200, preview.text
    import_id = preview.json()["import_id"]
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(import_id))
        path = Path(get_settings().import_storage_dir) / record.draft_storage_uri
        raw = path.read_bytes()
        if corruption == "count":
            manifest = json.loads(raw)
            manifest["message_count"] += 1
            raw = json.dumps(manifest, separators=(",", ":")).encode()
        elif corruption == "unknown-field":
            manifest = json.loads(raw)
            manifest["annotations"] = [{"preserve": "synthetic private content"}]
            raw = json.dumps(manifest, separators=(",", ":")).encode()
        else:
            needle = b'"message_count":'
            position = raw.index(needle)
            raw = raw[:position] + b'"message_count":2,"message_count":' + raw[position + len(needle):]
        path.write_bytes(raw)
        record.draft_sha256 = hashlib.sha256(raw).hexdigest()
        db.commit()

    called = []
    monkeypatch.setattr(persistence, "_persist_conversation", lambda *args, **kwargs: called.append(True))
    response = client.post(f"/api/imports/{import_id}/commit")
    assert response.status_code == 400, response.text
    assert not called
    assert client.get("/api/conversations").json() == []


def test_positive_but_insufficient_headroom_resumes_the_same_ordinary_commit(client, monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setenv("IMPORT_COMMIT_INLINE", "false")
    get_settings.cache_clear()
    response = client.post("/api/imports/preview", files={"files": ("synthetic.json", source(), "application/json")})
    assert response.status_code == 200
    iid = uuid.UUID(response.json()["import_id"])
    root = tmp_path / "storage" / "imports" / str(iid)
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    assert before and client.post(f"/api/imports/{iid}/commit").status_code == 202
    with database() as db:
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        assert claim_next_import(db) == iid
        db.commit()
    with monkeypatch.context() as patch:
        patch.setattr(uploads, "available_memory_bytes", lambda: 16 * 1024**2)
        assert process_import(iid, session_factory=factory) is None
    receipt = client.get(f"/api/tasks/{iid}").json()
    assert receipt["status"] == "queued" and receipt["resource_wait"]["reason"] == "UPLOAD_MEMORY_PRESSURE"
    assert receipt["cancellable"] and not receipt["failure"]
    assert client.get("/api/conversations").json() == []
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before
    with database() as db:
        assert claim_next_import(db) is None
        row = db.get(ImportRecord, iid)
        assert row.attempt_count == 0 and row.next_run_at is not None
        row.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
        assert claim_next_import(db) == iid
        db.commit()
    assert process_import(iid, session_factory=factory).conversation_count == 1
    assert len(client.get("/api/conversations").json()) == 1
