"""Exporter source charging and first-read fallback. Only the memory samples are synthetic."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import uuid

import pytest

from app.core.config import get_settings
from app.models.import_record import ImportRecord
from app.services import uploads
from app.services.import_pipeline import draft_store, draft_units
from app.services.task_errors import import_failure_from_exception
from test_import_message_units import MIB, constrain, database, legacy_draft, preview, source
import test_import_preview_api

# Register the established isolated client as a fixture in this module only.
client = test_import_preview_api.client


def _disk_draft(record):
    return Path(get_settings().import_storage_dir) / record.draft_storage_uri


def _change_headroom(monkeypatch, initial, on_check):
    """The original semaphore/DB lane, sample comparison and refusal still execute."""
    constrain(monkeypatch)
    sample = [initial]
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: sample[0])
    check = uploads._memory_is_available
    checked = []

    def observe(required):
        sample[0] = on_check(required, sample[0])
        checked.append(required)
        return check(required)

    monkeypatch.setattr(uploads, "_memory_is_available", observe)
    return checked


@pytest.mark.parametrize("window", ["larger_source", "drop_at_slot", "below_bounded_floor"])
def test_spooled_source_and_live_headroom_select_an_admissible_representation(client, monkeypatch, window):
    payload = source() + b" " * (256 << 10)
    previewed = client.post("/api/imports/preview", files={"files": ("padded.json", payload, "application/json")})
    assert previewed.status_code == 200
    # The v1 bulk-to-indexed fallback requires an actual legacy draft. Newly
    # reviewed v2 spools must never take the bulk lane (separate test below).
    ident = legacy_draft(previewed.json()["import_id"])
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(ident))
        path = _disk_draft(record)
        stored = sum(a.byte_size for a in record.artifacts)
        assert any(a.sha256 == hashlib.sha256(payload).hexdigest() and a.byte_size == len(payload)
                   for a in record.artifacts)
    assert stored >= len(payload) > path.stat().st_size
    estimate = uploads._required_analysis_memory_bytes
    small = estimate([path.stat().st_size], get_settings())
    bulk = estimate([stored], get_settings())
    between = (small + bulk) // 2
    assert 400 * MIB < small < between < bulk
    initial = {"larger_source": between, "drop_at_slot": 2 * 1024 * MIB, "below_bounded_floor": 100 * MIB}[window]
    checked = _change_headroom(
        monkeypatch, initial, lambda required, available: 400 * MIB if window == "drop_at_slot" and required == bulk else available,
    )
    reply = client.post(f"/api/imports/{ident}/commit")
    assert 192 * MIB in checked  # 128 MiB reserve + 64 MiB workspace on a 640 MiB worker.
    if window == "below_bounded_floor":
        assert reply.status_code == 429 and reply.json()["detail"]["failure"]["code"] == "UPLOAD_MEMORY_PRESSURE"
        assert client.get("/api/conversations").json() == []
        assert path.is_file()
    else:
        assert (bulk in checked) == (window == "drop_at_slot")
        assert reply.status_code == 200 and reply.json()["message_count"] == 2
        assert len(reply.json()["conversation_ids"]) == len(client.get("/api/conversations").json()) == 1
    assert not list(path.parent.glob(".commit-units-*"))


def test_unqualified_private_content_keeps_first_bulk_refusal_without_replaying(client, monkeypatch):
    ident = preview(client)
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(ident))
        path = _disk_draft(record)
        row = json.loads(path.read_bytes())
        row["annotations"] = [{"preserve": "synthetic annotation"}]
        raw = (json.dumps(row) + "\n").encode()
        path.write_bytes(raw)
        record.draft_sha256 = hashlib.sha256(raw).hexdigest()
        db.commit()
    checked = _change_headroom(monkeypatch, 2 * 1024 * MIB, lambda n, _: 400 * MIB)
    reply = client.post(f"/api/imports/{ident}/commit")
    assert reply.status_code == 429 and reply.json()["detail"]["failure"]["code"] == "UPLOAD_MEMORY_PRESSURE"
    assert len([n for n in checked if n > 400 * MIB]) == 1 and 192 * MIB in checked
    assert path.read_bytes() == raw and client.get("/api/conversations").json() == []


def test_later_conversation_refusal_never_replays_the_already_persisted_prefix(client, monkeypatch):
    from app.services.canonical import persistence
    ident = preview(client)
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(ident))
        path = _disk_draft(record)
        raw = path.read_bytes() * 2
        path.write_bytes(raw)
        record.draft_sha256 = hashlib.sha256(raw).hexdigest()
        record.draft_summary = dict(record.draft_summary, conversation_count=2, message_count=4)
        db.commit()
    persist = persistence._persist_conversation
    calls = []
    constrain(monkeypatch)
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 2 * 1024 * MIB if not calls else 400 * MIB)

    def finish_first(*a, **kw):
        result = persist(*a, **kw)
        calls.append(True)
        return result

    monkeypatch.setattr(persistence, "_persist_conversation", finish_first)
    reply = client.post(f"/api/imports/{ident}/commit")
    assert reply.status_code == 429 and reply.json()["detail"]["failure"]["code"] == "UPLOAD_MEMORY_PRESSURE"
    assert calls == [True] and client.get("/api/conversations").json() == []
    assert path.read_bytes() == raw and not list(path.parent.glob(".commit-units-*"))


def test_later_integrity_error_does_not_inherit_previous_memory_refusal(client, monkeypatch):
    ident = preview(client)
    _change_headroom(monkeypatch, 2 * 1024 * MIB, lambda n, _: 400 * MIB)
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(ident))
        record.draft_sha256 = "0" * 64
        with pytest.raises(draft_store.ImportDraftError, match="integrity") as error:
            next(draft_store.iter_import_draft(record, db=db))
        assert import_failure_from_exception(error.value, stage="commit")["code"] != "UPLOAD_MEMORY_PRESSURE"
        assert not list(_disk_draft(record).parent.glob(".commit-units-*"))


def test_busy_lane_never_switches_readers(client, monkeypatch):
    ident = preview(client)
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 2 * 1024 * MIB)

    @contextmanager
    def busy(db):
        raise uploads.UploadLimitError("UPLOAD_QUEUE_FULL", "Synthetic queue contention", status_code=429)
        yield

    def never(*args, **kw):
        pytest.fail("A busy shared parser lane must not select another reader.")

    monkeypatch.setattr(uploads, "_database_analysis_lane", busy)
    monkeypatch.setattr(draft_units, "indexed_drafts", never)
    reply = client.post(f"/api/imports/{ident}/commit")
    assert reply.status_code == 429 and reply.json()["detail"]["failure"]["code"] == "UPLOAD_QUEUE_FULL"
    assert client.get("/api/conversations").json() == []


def test_outer_append_lane_keeps_its_own_memory_recheck_without_taking_another_slot(client, monkeypatch):
    from app.services.adaptive_import.memory_budget import import_analysis_admission
    ident = preview(client)
    constrain(monkeypatch)
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 2 * 1024 * MIB)

    def never(*args, **kw):
        pytest.fail("The normal append admission is still held by this record.")

    monkeypatch.setattr(draft_units, "indexed_drafts", never)
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(ident))
        with import_analysis_admission(db, record, stage="commit", force_memory_check=True):
            monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 400 * MIB)
            with pytest.raises(draft_store.ImportDraftError) as error:
                next(draft_store.iter_import_draft(record, db=db))
            assert isinstance(error.value.__cause__, uploads.UploadLimitError)
            assert error.value.__cause__.code == "UPLOAD_MEMORY_PRESSURE"


def test_current_exporter_spool_never_charges_entire_source_or_legacy_workspace(client, monkeypatch):
    payload = source() + b" " * (256 << 10)
    previewed = client.post("/api/imports/preview", files={"files": ("padded.json", payload, "application/json")})
    assert previewed.status_code == 200
    ident = previewed.json()["import_id"]
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(ident))
        assert record.draft_summary["format_version"] == 2
        assert sum(a.byte_size for a in record.artifacts) == len(payload)
    checked = _change_headroom(monkeypatch, 160 * MIB, lambda _, available: available)
    result = client.post(f"/api/imports/{ident}/commit")
    assert result.status_code == 200 and result.json()["message_count"] == 2
    assert checked and set(checked) == {128 * MIB}
