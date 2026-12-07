"""API/worker roundtrip; synthetic data, no production archive involved."""
import io
import json
import zipfile
import hashlib
import uuid
import pytest

from app.models.conversation import Conversation
from app.models.reading_position import ReadingPosition
from app.models.render_block import RenderBlock
from test_merge_history_and_cancellation import _database_session
from app.services.exporting.cr_archive import inspect_cr_archive, CrArchiveError

from test_import_preview_api import client  # noqa: F401
from test_cr_archive import _commit_source, _run_job


def test_cr_archive_preserves_description_through_download_and_restore(client, tmp_path):
    source_id = _commit_source(client)
    description = "## Archive description\n\n中文说明 **keep** and `literal & |`."
    saved = client.patch(f"/api/conversations/{source_id}", json={"description_markdown": description})
    assert saved.status_code == 200, saved.text
    queued = client.post(f"/api/conversations/{source_id}/exports", json={"format": "cr_v2", "include_description": True}, headers={"Idempotency-Key": "description-roundtrip"})
    assert queued.status_code == 202, queued.text
    _run_job(queued.json()["job_id"])
    task = client.get(f"/api/tasks/{queued.json()['job_id']}").json()
    assert task["status"] == "committed", task
    archive = client.get(task["result"]["download_url"])
    assert archive.status_code == 200
    (tmp_path / "synthetic-description.cr").write_bytes(archive.content)
    with zipfile.ZipFile(io.BytesIO(archive.content)) as package:
        assert json.loads(package.read("conversation.json")).get("description_markdown") == description
    preview = client.post("/api/imports/preview", files={"files": ("synthetic-description.cr", archive.content, "application/zip")})
    assert preview.status_code == 200, preview.text
    restored = client.post(f"/api/imports/{preview.json()['import_id']}/commit")
    assert restored.status_code == 200, restored.text
    target_id = restored.json()["conversation_ids"][0]
    assert target_id != source_id
    for conversation_id in [source_id, target_id]:
        assert client.get(f"/api/conversations/{conversation_id}").json()["description_markdown"] == description
    source_messages = client.get(f"/api/conversations/{source_id}/messages").json()
    restored_messages = client.get(f"/api/conversations/{target_id}/messages").json()
    assert [(m["role"], m["current_version"]["display_text"]) for m in source_messages] == [
        (m["role"], m["current_version"]["display_text"]) for m in restored_messages]
    (tmp_path / "roundtrip.json").write_text(json.dumps({
        "fixture": "synthetic-only", "archive_sha256": hashlib.sha256(archive.content).hexdigest(),
        "archive_bytes": len(archive.content), "export_status": task["status"],
        "restore_http": restored.status_code, "messages_equal": len(restored_messages),
        "description_equal": True, "new_conversation": target_id != source_id,
    }, indent=2), encoding="utf-8")


@pytest.mark.parametrize("fault", ["checksum", "duplicate", "unlisted", "missing"])
def test_cr_rejects_same_length_corruption_and_duplicate_members(client, tmp_path, fault):
    source_id = _commit_source(client)
    queued = client.post(f"/api/conversations/{source_id}/exports", headers={"Idempotency-Key": "integrity-roundtrip"})
    _run_job(queued.json()["job_id"])
    task = client.get(f"/api/tasks/{queued.json()['job_id']}").json()
    content = client.get(task["result"]["download_url"]).content
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        members = {name: package.read(name) for name in package.namelist()}
    path = tmp_path / f"synthetic-{fault}.cr"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as package:
        for name, data in members.items():
            if fault == "missing" and name == "attachments.jsonl":
                continue
            if fault == "checksum" and name == "conversation.json":
                changed = data.replace(b"Archive Source", b"Archive Forged")
                assert changed != data and len(changed) == len(data)
                data = changed
            package.writestr(name, data)
        if fault == "duplicate":
            with pytest.warns(UserWarning, match="Duplicate name"):
                package.writestr("conversation.json", members["conversation.json"])
        if fault == "unlisted":
            package.writestr("assets/objects/undeclared", b"undeclared synthetic bytes")
    with pytest.raises(CrArchiveError):
        inspect_cr_archive(path)
    # The public preview must reject too, without changing the source record.
    rejected = client.post("/api/imports/preview", files={"files": (path.name, path.read_bytes(), "application/zip")})
    assert rejected.status_code == 400, rejected.text
    assert len(client.get(f"/api/conversations/{source_id}/messages").json()) == 2


@pytest.mark.parametrize("version", [1, 2])
def test_legacy_cr_manifest_and_optional_metadata_remain_readable(tmp_path, version):
    from test_import_preview_failure_boundaries import archive_bytes
    path = tmp_path / f"synthetic-v{version}.cr"
    path.write_bytes(archive_bytes(version=version))
    assert inspect_cr_archive(path)["version"] == version


@pytest.mark.parametrize("version", [1, 2])
def test_legacy_cr_body_restores_without_attachment_entries(client, version):
    source_id = _commit_source(client)
    queued = client.post(f"/api/conversations/{source_id}/exports", headers={"Idempotency-Key": f"legacy-{version}"})
    _run_job(queued.json()["job_id"])
    task = client.get(f"/api/tasks/{queued.json()['job_id']}").json()
    content = client.get(task["result"]["download_url"]).content
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as source, zipfile.ZipFile(output, "w") as target:
        manifest = json.loads(source.read("manifest.json"))
        manifest["version"] = version
        for name in ["attachments.jsonl", "attachment_refs.jsonl"]:
            manifest["entries"].pop(name)
        for name in manifest["entries"]:
            target.writestr(name, source.read(name))
        target.writestr("manifest.json", json.dumps(manifest))
    preview = client.post("/api/imports/preview", files={"files": (f"legacy-{version}.cr", output.getvalue(), "application/zip")})
    assert preview.status_code == 200, preview.text
    restored = client.post(f"/api/imports/{preview.json()['import_id']}/commit")
    assert restored.status_code == 200, restored.text
    target_id = restored.json()["conversation_ids"][0]
    assert target_id != source_id
    source_rows = client.get(f"/api/conversations/{source_id}/messages").json()
    target_rows = client.get(f"/api/conversations/{target_id}/messages").json()
    assert [(row["role"], row["current_version"]["display_text"]) for row in source_rows] == [
        (row["role"], row["current_version"]["display_text"]) for row in target_rows]


def test_cr_reading_position_uses_owner_and_remaps_anchor_on_restore(client):
    source_id = _commit_source(client)
    message = client.get(f"/api/conversations/{source_id}/messages").json()[1]
    with _database_session() as db:
        owner = db.get(Conversation, uuid.UUID(source_id)).owner_user_id
        subject = str(owner) if owner else "local:default"
        block = db.query(RenderBlock).filter_by(message_version_id=uuid.UUID(message["current_version"]["id"])).order_by(RenderBlock.block_index).first()
        block_id = str(block.id)
        for key, offset in [(subject, 41), ("synthetic-other-subject", 999)]:
            db.add(ReadingPosition(subject_key=key, conversation_id=uuid.UUID(source_id),
                message_id=uuid.UUID(message["id"]), scroll_offset=offset,
                anchor_data={"current_version_id": message["current_version"]["id"],
                    "version_id": message["current_version"]["id"], "block_id": block_id,
                    "message_id": message["id"], "block_index": 0, "reading_label": message["id"]}))
        db.commit()
    queued = client.post(f"/api/conversations/{source_id}/exports", headers={"Idempotency-Key": "position-roundtrip"})
    _run_job(queued.json()["job_id"])
    task = client.get(f"/api/tasks/{queued.json()['job_id']}").json()
    assert task["status"] == "committed", task
    archive = client.get(task["result"]["download_url"])
    with zipfile.ZipFile(io.BytesIO(archive.content)) as package:
        assert json.loads(package.read("conversation.json"))["reading_position"]["scroll_offset"] == 41
    preview = client.post("/api/imports/preview", files={"files": ("synthetic-position.cr", archive.content, "application/zip")})
    assert preview.status_code == 200, preview.text
    result = client.post(f"/api/imports/{preview.json()['import_id']}/commit")
    assert result.status_code == 200, result.text
    target_id = result.json()["conversation_ids"][0]
    restored = client.get(f"/api/conversations/{target_id}/messages").json()[1]
    with _database_session() as db:
        position = db.query(ReadingPosition).filter_by(conversation_id=uuid.UUID(target_id)).one()
        assert position.subject_key == subject
        assert position.scroll_offset == 41
        assert str(position.message_id) == restored["id"]
        assert position.anchor_data["current_version_id"] == restored["current_version"]["id"]
        assert position.anchor_data["version_id"] == restored["current_version"]["id"]
        assert position.anchor_data["message_id"] == restored["id"]
        target_block = db.get(RenderBlock, uuid.UUID(position.anchor_data["block_id"]))
        assert str(target_block.message_version_id) == restored["current_version"]["id"]
        assert position.anchor_data["reading_label"] == message["id"], "Literal text is not an identity to rewrite."
        original = db.query(ReadingPosition).filter_by(conversation_id=uuid.UUID(source_id), subject_key=subject).one()
        assert original.anchor_data["block_id"] == block_id


def test_cr_does_not_export_another_subjects_only_reading_position(client):
    from app.services.exporting.cr_archive import _conversation_payload
    source_id = _commit_source(client)
    with _database_session() as db:
        conversation = db.get(Conversation, uuid.UUID(source_id))
        db.add(ReadingPosition(subject_key="synthetic-other-subject", conversation_id=conversation.id, scroll_offset=999))
        db.commit()
        assert _conversation_payload(db, conversation, subject_key=str(conversation.owner_user_id))["reading_position"] is None
