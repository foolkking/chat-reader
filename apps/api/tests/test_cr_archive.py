import io
import json
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.database import get_db
from app.main import app
from app.models.attachment import Attachment
from app.models.conversation_event import ConversationEvent
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.services.background_jobs import claim_next_job, process_background_job
from app.services.exporting.personal_archive import create_personal_archive
from app.services.exporting.system_archive import _read_jsonl
from app.services.import_pipeline.canonical_draft import NORMALIZER_VERSION
from test_import_preview_api import client  # noqa: F401
from test_system_archive_integrity import archive_db, seed_archive_source  # noqa: F401


def _commit_source(client: TestClient) -> str:
    preview = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "archive-source.json",
                json.dumps(
                    {
                        "metadata": {"title": "Archive Source", "powered_by": "ChatGPT Exporter"},
                        "messages": [
                            {"role": "Prompt", "say": "archive question"},
                            {"role": "Response", "say": "# Archive heading\n\narchive answer\n\n```ts\nconst ok = true\n```"},
                        ],
                    }
                ).encode(),
                "application/json",
            )
        },
    )
    commit = client.post(f"/api/imports/{preview.json()['import_id']}/commit")
    assert commit.status_code == 200, commit.text
    return commit.json()["conversation_ids"][0]


def _run_job(job_id: str) -> None:
    override = app.dependency_overrides[get_db]
    override_generator = override()
    fixture_db = next(override_generator)
    testing_session_local = sessionmaker(bind=fixture_db.get_bind(), autoflush=False, autocommit=False)
    fixture_db.close()
    override_generator.close()
    target_id = uuid.UUID(job_id)
    for _ in range(10):
        with testing_session_local() as db:
            claimed = claim_next_job(db)
            assert claimed is not None
            db.commit()
        process_background_job(claimed, testing_session_local)
        if claimed == target_id:
            return
    raise AssertionError(f"Target background job was not claimed: {target_id}")


def test_default_conversation_export_is_context_package_and_legacy_cr_is_rejected(client: TestClient) -> None:
    source_id = _commit_source(client)
    queued = client.post(
        f"/api/conversations/{source_id}/exports",
        headers={"Idempotency-Key": "context-export-not-cr"},
    )
    assert queued.status_code == 202
    _run_job(queued.json()["job_id"])

    task = client.get(f"/api/tasks/{queued.json()['job_id']}").json()
    assert task["status"] == "committed"
    assert task["result"]["filename"].endswith(".context.zip")
    assert task["result"]["context_delivery"]
    archive = client.get(task["result"]["download_url"])
    assert archive.status_code == 200
    with zipfile.ZipFile(io.BytesIO(archive.content)) as package:
        assert {"manifest.json", "conversation.canjsonl"} <= set(package.namelist())

    rejected = client.post(
        "/api/imports/preview",
        files={"files": ("archive.cr", archive.content, "application/vnd.chat-reader.archive+zip")},
    )
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "LEGACY_CONVERSATION_ARCHIVE_UNSUPPORTED"
    assert "personal or system archive" in rejected.json()["detail"]["message"]


def test_personal_archive_includes_active_unreferenced_attachment(archive_db) -> None:
    users, conversations, job, asset = seed_archive_source(archive_db)
    attachment = Attachment(
        conversation_id=conversations[0].id,
        asset_object_id=asset.id,
        original_filename="active-unreferenced.txt",
        display_name="Active unreferenced attachment",
        status="available",
        scan_status="clean",
    )
    archive_db.add(attachment)
    archive_db.commit()

    artifact = create_personal_archive(
        archive_db, job_id=job.id, owner_user_id=users[0].id, include_archived=True,
    )
    archive_db.commit()
    with zipfile.ZipFile(artifact.storage_uri) as package:
        attachment_rows = list(_read_jsonl(package, "data/attachments.jsonl"))
        occurrence_rows = list(_read_jsonl(package, "data/attachment_occurrences.jsonl"))
        archived = next(row for row in attachment_rows if row["id"] == str(attachment.id))
        assert archived["status"] == "available" and archived["deleted_at"] is None
        assert all(row["attachment_id"] != str(attachment.id) for row in occurrence_rows)
        asset_row = next(
            row for row in _read_jsonl(package, "data/asset_objects.jsonl")
            if row["id"] == str(asset.id)
        )
        assert package.read(asset_row["archive_path"]) == b"synthetic attachment"


def test_personal_archive_retains_detached_attachment_referenced_by_history(archive_db) -> None:
    users, _, job, asset = seed_archive_source(archive_db)
    artifact = create_personal_archive(
        archive_db, job_id=job.id, owner_user_id=users[0].id, include_archived=True,
    )
    archive_db.commit()
    with zipfile.ZipFile(artifact.storage_uri) as package:
        attachment = next(_read_jsonl(package, "data/attachments.jsonl"))
        occurrences = list(_read_jsonl(package, "data/attachment_occurrences.jsonl"))
        assert attachment["status"] == "detached" and attachment["deleted_at"] is not None
        assert any(row["attachment_id"] == attachment["id"] for row in occurrences)
        asset_row = next(
            row for row in _read_jsonl(package, "data/asset_objects.jsonl")
            if row["id"] == str(asset.id)
        )
        assert package.read(asset_row["archive_path"]) == b"synthetic attachment"


def test_legacy_auto_clean_job_preserves_source_and_history(client: TestClient) -> None:
    conversation_id = _commit_source(client)
    window = client.get(f"/api/conversations/{conversation_id}/message-window").json()
    assistant = window["items"][1]
    edited = client.patch(
        f"/api/messages/{assistant['id']}",
        json={
            "display_text": "搜索 TypeScript 文档\n- https://example.com/docs\n思考了 7s\n\n# Final\n\nKept answer",
            "base_version_id": assistant["current_version"]["id"],
        },
    )
    assert edited.status_code == 200

    queued = client.post(
        f"/api/conversations/{conversation_id}/auto-clean",
        headers={"Idempotency-Key": "auto-clean-test"},
    )
    assert queued.status_code == 202
    _run_job(queued.json()["job_id"])
    task = client.get(f"/api/tasks/{queued.json()['job_id']}").json()
    assert task["status"] == "committed"
    assert task["result"]["cleaned_messages"] == 0

    refreshed = client.get(f"/api/conversations/{conversation_id}/message-window").json()["items"][1]
    assert refreshed["current_version"]["display_text"] == "搜索 TypeScript 文档\n- https://example.com/docs\n思考了 7s\n\n# Final\n\nKept answer"
    assert refreshed["current_version"]["id"] == edited.json()["current_version_id"]
    versions = client.get(f"/api/messages/{assistant['id']}/versions").json()
    assert len(versions["items"]) == 2
    assert versions["items"][0]["edit_type"] != "auto_clean"


def test_derived_rebuild_job_upgrades_legacy_versions_without_migration_rewrite(client: TestClient) -> None:
    conversation_id = _commit_source(client)
    revision_before_rebuild = client.get(f"/api/conversations/{conversation_id}").json()["offline_revision"]
    override = app.dependency_overrides[get_db]
    override_generator = override()
    db = next(override_generator)
    try:
        versions = (
            db.query(MessageVersion)
            .join(Message, Message.id == MessageVersion.message_id)
            .filter(Message.conversation_id == uuid.UUID(conversation_id))
            .all()
        )
        for version in versions:
            version.normalizer_version = "legacy-v1"
            version.markdown_parser_version = "legacy-v1"
            version.block_builder_version = "legacy-v1"
            version.search_document_version = "legacy-v1"
            version.content_hash = "legacy-hash"
        db.commit()
    finally:
        db.close()
        override_generator.close()

    queued = client.post(
        f"/api/conversations/{conversation_id}/derived-rebuild",
        headers={"Idempotency-Key": "derived-rebuild-test"},
    )
    assert queued.status_code == 202
    _run_job(queued.json()["job_id"])
    task = client.get(f"/api/tasks/{queued.json()['job_id']}").json()
    assert task["status"] == "committed"
    assert task["result"]["rebuilt_versions"] == 2
    # Derived maintenance is asynchronous and must not invalidate the
    # canonical revision handed back by the user mutation that queued it.
    assert client.get(f"/api/conversations/{conversation_id}").json()["offline_revision"] == revision_before_rebuild

    override_generator = override()
    db = next(override_generator)
    try:
        versions = (
            db.query(MessageVersion)
            .join(Message, Message.id == MessageVersion.message_id)
            .filter(Message.conversation_id == uuid.UUID(conversation_id))
            .all()
        )
        assert all(version.normalizer_version == NORMALIZER_VERSION for version in versions)
        assert all(version.content_hash != "legacy-hash" for version in versions)
        event = (
            db.query(ConversationEvent)
            .filter(
                ConversationEvent.conversation_id == uuid.UUID(conversation_id),
                ConversationEvent.event_type == "derived_data_rebuilt",
            )
            .one()
        )
        assert event.payload["rebuilt_versions"] == 2
    finally:
        db.close()
        override_generator.close()
