from __future__ import annotations

import importlib.util
import hashlib
import json
import uuid
import zipfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import get_settings
from app.services.adaptive_import.archive_sources import inspect_archive
from app.services.feature_policies import scoped_policy
from app.services.processing_quotas import capacity_limits, processing_values
from test_import_preview_api import client  # noqa: F401


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _benchmark_module():
    script = Path(__file__).resolve().parents[3] / "scripts" / "performance" / "run_backend_benchmark.py"
    spec = importlib.util.spec_from_file_location("chat_reader_backend_benchmark", script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load benchmark script at {script}.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_benchmark_stops_on_failed_or_blocked_jobs_and_keeps_public_reasons(monkeypatch):
    from unittest.mock import Mock

    benchmark = _benchmark_module()
    monkeypatch.setattr(benchmark, "time", SimpleNamespace(monotonic=lambda: 1, sleep=Mock()))
    client = Mock()
    for payload, expected in (
        ({"state": "FAILED", "failure": {"code": "ZIP_ENTRY_LIMIT"}, "error_message": "IMPORT_FAILED"},
         "ZIP_ENTRY_LIMIT"),
        ({"state": "ANALYZING", "phase": "waiting_resources",
          "resource_wait": {"reason": "UPLOAD_MEMORY_PRESSURE"}}, "UPLOAD_MEMORY_PRESSURE"),
        ({"state": "NEEDS_GROUPING"}, "NEEDS_GROUPING"),
        ({"status": "processing", "phase": "resource_paused"}, "RESOURCE_PAUSED"),
        ({"status": "cancelled"}, "CANCELLED"),
        ({"status": "committed", "attempt_count": 2}, "RETRIED"),
        ({"status": "failed", "error_message": "private details", "failure": {"code": "private details"}},
         "FAILED"),
    ):
        client.reset_mock()
        response = Mock()
        response.json.return_value = payload
        client.get.side_effect = [response, AssertionError("polled a stopped job")]
        with pytest.raises(RuntimeError) as stopped:
            if "state" in payload:
                benchmark.wait_for_adaptive_preview(client, "private-id")
            else:
                benchmark.wait_for(client, "/private-id", {"committed", "failed"}, {"failed"})
        assert str(stopped.value) == expected
        assert client.get.call_count == 1
    benchmark.time.sleep.assert_not_called()
    for preview in (True, False):
        done = {"state": "READY"} if preview else {"status": "committed", "attempt_count": 1}
        first, second = Mock(), Mock()
        first.json.return_value = {"state": "ANALYZING"} if preview else {"status": "queued"}
        second.json.return_value = done
        client.get.side_effect = [first, second]
        if preview:
            assert benchmark.wait_for_adaptive_preview(client, "private-id") == done
        else:
            assert benchmark.wait_for(client, "/private-id", {"committed", "failed"}, {"failed"}) == done
    assert benchmark.time.sleep.call_count == 2


@pytest.mark.parametrize("compression", ["stored", "deflated"])
def test_attachment_fixture_is_reproducible_and_bounds_large_member_writes(tmp_path, monkeypatch, compression):
    benchmark = _benchmark_module()
    chunk_size = benchmark.ATTACHMENT_CHUNK_BYTES
    size = 2 * chunk_size + 37
    chunks = list(benchmark._attachment_chunks(0, size))
    assert [len(chunk) for chunk in chunks] == [chunk_size, chunk_size, 37]
    assert chunks[0] != chunks[1]
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", chunk_size)
    results = []
    for label in ("first", "second"):
        path = tmp_path / f"{label}.zip"
        spec = benchmark.write_attachment_metadata_fixture(
            path, messages=4, attachment_bytes=size, unique_asset_contents=1, compression=compression,
        )
        with path.open("rb") as source:
            assert hashlib.file_digest(source, "sha256").hexdigest() == spec["source_sha256"]
        with zipfile.ZipFile(path) as archive:
            assert all(entry.date_time == (1980, 1, 1, 0, 0, 0) for entry in archive.infolist())
            for index in range(2):
                member = archive.getinfo(f"assets/attachment-{index:05d}.bin")
                assert member.extract_version >= 45
                with archive.open(member) as payload:
                    assert hashlib.file_digest(payload, "sha256").hexdigest() == spec["attachment_hashes"][index]
        assert spec["zip64"]
        assert spec["attachment_payload_bytes"] == 2 * size
        assert spec["attachment_hashes"] == [hashlib.sha256(b"".join(chunks)).hexdigest()] * 2
        results.append(spec)
    assert results[0] == results[1]


def test_benchmark_closes_partial_fixture_after_generation_failure(tmp_path, monkeypatch):
    benchmark = _benchmark_module()

    def interrupted(*_args, **_kwargs):
        yield b"partial"
        raise OSError("simulated storage interruption")

    monkeypatch.setattr(benchmark, "_attachment_chunks", interrupted)
    args = SimpleNamespace(
        api_pid=None, worker_pid=None, import_root=None, export_root=None, offline_root=None,
        profile="attachment_metadata", fixture_dir=tmp_path, messages=2, attachments=1,
        attachment_bytes=512, unique_asset_contents=1, attachment_compression="stored",
    )
    with pytest.raises(OSError, match="simulated storage interruption"):
        benchmark._run(args, object())
    assert not list(tmp_path.iterdir())


def test_import_and_archive_limits_are_optional_and_have_no_fixed_upper_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import Settings

    for name in (
        "MAX_IMPORT_FILE_SIZE_MB",
        "IMPORT_GATEWAY_FILE_LIMIT_MB",
        "MAX_ADAPTIVE_IMPORT_TOTAL_MB",
        "MAX_ATTACHMENT_FILE_SIZE_MB",
        "BUNDLE_MAX_COMPRESSED_BYTES",
        "BUNDLE_MAX_EXPANDED_BYTES",
        "BUNDLE_MAX_OBJECT_BYTES",
        "BUNDLE_MAX_ENTRIES",
        "BUNDLE_MAX_OBJECTS",
    ):
        monkeypatch.setenv(name, "0")
    defaults = Settings(_env_file=None)
    assert defaults.max_import_file_size_mb == 0
    assert defaults.import_gateway_file_limit_mb == 0
    assert defaults.max_adaptive_import_total_mb == 0
    assert defaults.max_attachment_file_size_mb == 0
    assert defaults.bundle_max_compressed_bytes == 0
    assert defaults.bundle_max_expanded_bytes == 0
    assert defaults.bundle_max_object_bytes == 0
    assert defaults.bundle_max_entries == 0
    assert defaults.bundle_max_objects == 0
    # First-use reads and the persisted policy must agree. A zero byte or
    # count budget must never be rounded up to a one-MiB or one-entry cap.
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.models.administration import InstanceFeaturePolicy
    from app.services.processing_quotas import get_settings as parser_settings

    engine = create_engine("sqlite://")
    InstanceFeaturePolicy.__table__.create(engine)
    with Session(engine) as db:
        preview = scoped_policy(db, initialize=False)
        persisted = scoped_policy(db)
        assert preview == persisted
        for field in ("import_size_mb", "bundle_compressed_mb", "bundle_expanded_mb",
                      "bundle_object_mb", "bundle_entries", "bundle_objects"):
            assert persisted[field] == 0
        with processing_values(persisted):
            assert parser_settings().bundle_max_entries > 15_003
            assert parser_settings().bundle_max_object_bytes > 4 * 1024**3
            assert parser_settings().bundle_max_compression_ratio == defaults.bundle_max_compression_ratio
    engine.dispose()
    four_gib = 4 * 1024**3
    for name, value in (
        ("MAX_IMPORT_FILE_SIZE_MB", "20480"),
        ("IMPORT_GATEWAY_FILE_LIMIT_MB", "24576"),
        ("MAX_ADAPTIVE_IMPORT_TOTAL_MB", "30720"),
        ("MAX_ATTACHMENT_FILE_SIZE_MB", "40960"),
        ("BUNDLE_MAX_COMPRESSED_BYTES", str(20 * 1024**3)),
        ("BUNDLE_MAX_EXPANDED_BYTES", str(20 * 1024**3)),
        ("BUNDLE_MAX_OBJECT_BYTES", str(16 * 1024**3)),
        ("BUNDLE_MAX_ENTRIES", "50003"),
        ("BUNDLE_MAX_OBJECTS", "15000"),
    ):
        monkeypatch.setenv(name, value)
    settings = Settings(_env_file=None)
    assert settings.max_import_file_size_mb == 20480
    assert settings.import_gateway_file_limit_mb == 24576
    assert settings.max_adaptive_import_total_mb == 30720
    assert settings.max_attachment_file_size_mb == 40960
    assert settings.bundle_max_compressed_bytes == 20 * 1024**3 > four_gib
    assert settings.bundle_max_expanded_bytes == 20 * 1024**3 > four_gib
    assert settings.bundle_max_object_bytes == 16 * 1024**3
    assert settings.bundle_max_entries >= 15_003
    assert settings.bundle_max_objects >= 15_000


def test_fifteen_thousand_rounds_and_attachments_fit_archive_catalog(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    benchmark = _benchmark_module()
    import_id = uuid.uuid4()
    monkeypatch.setenv("IMPORT_STORAGE_DIR", str(tmp_path / "imports"))
    get_settings.cache_clear()
    archive_path = tmp_path / "imports" / str(import_id) / "fifteen-thousand.zip"
    spec = benchmark.write_attachment_metadata_fixture(
        archive_path,
        messages=30_000,
        attachment_count=15_000,
        attachment_bytes=1024,
        unique_asset_contents=1,
        compression="stored",
    )

    policy = scoped_policy(SimpleNamespace(get=lambda *_: None), initialize=False)
    capacity_limits(policy)
    with processing_values(policy):
        catalog = inspect_archive(
            SimpleNamespace(id=import_id),
            SimpleNamespace(id=uuid.uuid4(), safe_filename=archive_path.name),
        )
    assert spec["turn_count"] == 15_000
    assert spec["attachment_count"] == 15_000
    assert catalog["manifest_message_count"] == 30_000
    assert catalog["attachment_count"] == 15_000
    assert sum(item["reference_count"] for item in catalog["members"]) == 15_000


def test_attachment_metadata_fixture_is_a_real_importable_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    benchmark = _benchmark_module()
    import_id = uuid.uuid4()
    monkeypatch.setenv("IMPORT_STORAGE_DIR", str(tmp_path / "imports"))
    monkeypatch.setenv("BUNDLE_MAX_ENTRIES", "0")
    get_settings.cache_clear()
    archive_path = tmp_path / "imports" / str(import_id) / "benchmark.zip"
    spec = benchmark.write_attachment_metadata_fixture(
        archive_path,
        messages=6,
        attachment_count=3,
        attachment_bytes=512,
        unique_asset_contents=1,
    )
    artifact_id = uuid.uuid4()

    with zipfile.ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert archive.testzip() is None
        actual_hashes = [
            hashlib.sha256(archive.read(name)).hexdigest()
            for name in sorted(name for name in archive.namelist() if name.startswith("assets/"))
        ]
        markdown = archive.read("conversation.md").decode("utf-8")

    assert spec["turn_count"] == 3
    assert spec["message_count"] == len(manifest["messages"]) == 6
    assert spec["attachment_count"] == len(manifest["assets"]) == 3
    assert spec["expected_attachment_reference_count"] == 3
    assert Counter(actual_hashes) == Counter(spec["attachment_hashes"])
    assert markdown.count("](assets/") == 3

    record = SimpleNamespace(id=import_id)
    artifact = SimpleNamespace(id=artifact_id, safe_filename=archive_path.name)
    catalog = inspect_archive(record, artifact)
    assert catalog["archive_kind"] == "conversation_export"
    assert catalog["manifest_message_count"] == 6
    assert catalog["attachment_count"] == 3
    assert sum(item["reference_count"] for item in catalog["members"]) == 3


def test_attachment_metadata_profile_round_trips_through_api_and_canonical_rows(
    client,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.database import get_db
    from app.main import app
    from app.models.attachment import MessageVersionAttachment
    from app.models.conversation import Conversation
    from app.models.message import Message
    from app.models.message_version import MessageVersion
    from test_adaptive_import_api import _complete_analysis

    benchmark = _benchmark_module()
    monkeypatch.setenv("IMPORT_BOUNDED_ZIP_ENABLED", "true")
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    get_settings.cache_clear()
    archive_path = tmp_path / "attachment-metadata-roundtrip.zip"
    spec = benchmark.write_attachment_metadata_fixture(
        archive_path,
        messages=8,
        attachment_count=4,
        attachment_bytes=384,
        unique_asset_contents=2,
    )

    with archive_path.open("rb") as source:
        response = client.post(
            "/api/adaptive-import/sessions",
            files=[("files", (archive_path.name, source, "application/zip"))],
        )
    assert response.status_code == 201, response.text
    analyzed = _complete_analysis(client, response.json())
    assert analyzed["state"] == "READY", analyzed

    committed = client.post(f"/api/imports/{analyzed['import_id']}/commit")
    assert committed.status_code == 200, committed.text
    assert committed.json()["status"] == "committed"
    assert not (tmp_path / "storage" / "imports" / analyzed["import_id"]).exists()
    conversation_id = uuid.UUID(committed.json()["conversation_ids"][0])

    attachment_response = client.get(f"/api/conversations/{conversation_id}/attachments")
    assert attachment_response.status_code == 200, attachment_response.text
    attachments = attachment_response.json()["items"]
    assert len(attachments) == spec["attachment_count"]
    observed_hashes = []
    for attachment in attachments:
        content_response = client.get(attachment["content_url"])
        assert content_response.status_code == 200, content_response.text
        observed_hashes.append(hashlib.sha256(content_response.content).hexdigest())
        assert len(content_response.content) == spec["attachment_bytes_each"]
    assert Counter(observed_hashes) == Counter(spec["attachment_hashes"])

    generator = app.dependency_overrides[get_db]()
    db = next(generator)
    try:
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        assert conversation.message_count == spec["message_count"]
        assert conversation.turn_count == spec["turn_count"]
        assert (
            db.query(Message)
            .filter(Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
            .count()
            == spec["message_count"]
        )
        assert (
            db.query(MessageVersionAttachment)
            .join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id)
            .join(Message, Message.id == MessageVersion.message_id)
            .filter(Message.conversation_id == conversation_id)
            .count()
            == spec["expected_attachment_reference_count"]
        )
    finally:
        db.close()
        generator.close()


@pytest.mark.parametrize(
    ("messages", "attachment_count", "unique_asset_contents"),
    [
        (0, None, None),
        (4, 3, None),
        (4, 2, 3),
        (4, 0, 1),
    ],
)
def test_attachment_fixture_rejects_invalid_dimensions(
    tmp_path: Path,
    messages: int,
    attachment_count: int | None,
    unique_asset_contents: int | None,
) -> None:
    benchmark = _benchmark_module()
    with pytest.raises(ValueError):
        benchmark.write_attachment_metadata_fixture(
            tmp_path / "invalid.zip",
            messages=messages,
            attachment_count=attachment_count,
            unique_asset_contents=unique_asset_contents,
        )
