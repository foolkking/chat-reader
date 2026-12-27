import json
import uuid
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.core.database import get_db
from app.main import app
from app.models.attachment import Attachment, AssetObject, AttachmentUploadItem, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.search_document import SearchDocument
from app.services import uploads
from test_import_preview_api import client  # noqa: F401


def _attachment_rename_snapshot(conversation_id: str, attachment_id: str) -> tuple:
    generator = app.dependency_overrides[get_db]()
    db = next(generator)
    try:
        conversation = db.get(Conversation, uuid.UUID(conversation_id))
        attachment = db.get(Attachment, uuid.UUID(attachment_id))
        assert conversation is not None and attachment is not None
        documents = db.query(SearchDocument).filter(
            SearchDocument.conversation_id == conversation.id,
        ).all()
        return (attachment.display_name, conversation.offline_revision,
                sorted((str(document.id), document.search_text) for document in documents))
    finally:
        db.close()
        generator.close()


@pytest.mark.parametrize("placed", [False, True])
def test_attachment_rename_refreshes_search_and_offline_revision_atomically(client, tmp_path: Path, monkeypatch, placed) -> None:
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()
    conversation_id, message = _conversation_with_message(client)
    item = _upload(client, _create_session(client, conversation_id)["id"], "original.md")
    finalized = client.post(f"/api/conversations/{conversation_id}/attachments", json={"upload_item_ids": [item["id"]]})
    assert finalized.status_code == 201, finalized.text
    attachment_id = finalized.json()["items"][0]["id"]
    if placed:
        saved = client.patch(f"/api/messages/{message['id']}", json={
            "content_markdown": message["current_version"]["display_text"] + f"\n\n[File](cr-asset://{attachment_id})",
            "base_version_id": message["current_version"]["id"],
        })
        assert saved.status_code == 200, saved.text
    endpoint = f"/api/conversations/{conversation_id}/attachments/{attachment_id}"
    assert client.patch(endpoint, json={"display_name": "prioruniqueneedle.md"}).status_code == 200
    before = _attachment_rename_snapshot(conversation_id, attachment_id)
    response = client.patch(endpoint, json={"display_name": "renameduniqueneedle.md"})
    assert response.status_code == 200, response.text
    after = _attachment_rename_snapshot(conversation_id, attachment_id)
    assert after[0] == "renameduniqueneedle.md"
    assert after[1] == before[1] + 1
    assert not any("prioruniqueneedle" in text for _, text in after[2])
    result = client.get("/api/search", params={
        "q": "renameduniqueneedle", "document_type": "attachment", "conversation_id": conversation_id,
    })
    assert result.status_code == 200, result.text
    assert result.json()["total"] == (1 if placed else 0)
    catalog = client.get("/api/offline/catalog")
    assert catalog.status_code == 200, catalog.text
    assert next(row for row in catalog.json()["conversations"] if row["id"] == conversation_id)["revision"] == after[1]

    from app.services.search.search_indexer import rebuild_search_documents_for_conversation

    def fail_rebuild(*args, **kwargs):
        # Fail after DELETE/flush/INSERT so rollback must restore index rows too.
        rebuild_search_documents_for_conversation(*args, **kwargs)
        raise RuntimeError("Synthetic index failure")

    monkeypatch.setattr("app.services.search.search_indexer.rebuild_search_documents_for_conversation", fail_rebuild)
    # Normalized same-name requests must not rebuild the index or bump delta.
    assert client.patch(endpoint, json={"display_name": "  renameduniqueneedle.md  "}).status_code == 200
    assert _attachment_rename_snapshot(conversation_id, attachment_id) == after
    failed_rename = client.patch(endpoint, json={"display_name": "rollbackuniqueneedle.md"})
    # The app's request boundary projects handler exceptions into HTTP 500
    # responses; the transaction must still roll back the name, index and delta.
    assert failed_rename.status_code == 500
    assert _attachment_rename_snapshot(conversation_id, attachment_id) == after


def _conversation_with_message(client) -> tuple[str, dict]:
    preview = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "upload.json",
                json.dumps({
                    "metadata": {"title": "Upload test", "powered_by": "ChatGPT Exporter"},
                    "messages": [{"role": "Prompt", "say": "Attach evidence here."}],
                }).encode(),
                "application/json",
            )
        },
    )
    assert preview.status_code == 200, preview.text
    commit = client.post(f"/api/imports/{preview.json()['import_id']}/commit")
    assert commit.status_code == 200, commit.text
    conversation_id = commit.json()["conversation_ids"][0]
    window = client.get(
        f"/api/conversations/{conversation_id}/message-window",
        params={"limit": 10, "include_blocks": True},
    )
    assert window.status_code == 200, window.text
    return conversation_id, window.json()["items"][0]


def _create_session(client, conversation_id: str, message: dict | None = None) -> dict:
    payload = {}
    if message is not None:
        payload = {
            "target_message_id": message["id"],
            "base_message_version_id": message["current_version"]["id"],
        }
    response = client.post(
        f"/api/conversations/{conversation_id}/attachment-upload-sessions",
        json=payload,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, session_id: str, name: str = "evidence.md", body: bytes = b"# Evidence\n\nUpload body.\n") -> dict:
    response = client.post(
        f"/api/attachment-upload-sessions/{session_id}/items",
        files={"file": (name, body, "text/markdown")},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.parametrize("busy", [False, True])
def test_new_manual_image_gets_fit_once_without_publishing_or_changing_original(client, tmp_path, monkeypatch, busy):
    from test_message_markdown_copy import png
    from app.services.assets import image_display
    from app.models.attachment_public_link import AttachmentPublicLink
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    monkeypatch.setattr("app.core.memory.available_memory_bytes", lambda: 1024 ** 3)
    get_settings.cache_clear()
    conversation_id, _ = _conversation_with_message(client)
    original = png(size=(600, 400), color=(20, 100, 50, 100))
    item = _upload(client, _create_session(client, conversation_id)["id"], "diagram.png", original)
    if busy:
        assert image_display.conversion_slot.acquire(blocking=False)
    try:
        response = client.post(f"/api/conversations/{conversation_id}/attachments",
            json={"upload_item_ids": [item["id"]], "image_lane_width": 300})
        assert response.status_code == 201, response.text
    finally:
        if busy:
            image_display.conversion_slot.release()
    attachment = response.json()["items"][0]
    if busy:
        assert "image_display_v1" not in attachment["metadata"]
        assert "original retained" in attachment["metadata"]["image_fit_warning"]
    else:
        display = attachment["metadata"]["image_display_v1"]
        assert (display["scale_percent"], display["width"], display["height"]) == (50, 300, 200)
        assert display["origin"] == "upload_fit"
    retry = client.post(f"/api/conversations/{conversation_id}/attachments",
        json={"upload_item_ids": [item["id"]], "image_lane_width": 150})
    assert retry.status_code == 201, retry.text
    assert retry.json()["items"][0]["metadata"] == attachment["metadata"]
    assert client.get(f"/api/attachments/{attachment['id']}/content").content == original
    generator = app.dependency_overrides[get_db]()
    db = next(generator)
    try:
        assert db.query(AttachmentPublicLink).filter_by(attachment_id=uuid.UUID(attachment["id"])).count() == 0
    finally:
        db.close()
        generator.close()


@pytest.mark.parametrize("lane", [True, 43, 8193, 500.5, "500"])
def test_upload_fit_rejects_unbounded_or_noninteger_lanes(lane):
    from pydantic import ValidationError
    from app.schemas.attachment import AttachmentFinalizeRequest
    with pytest.raises(ValidationError):
        AttachmentFinalizeRequest(upload_item_ids=[uuid.uuid4()], image_lane_width=lane)


def _canonical_entity_counts() -> dict[str, int]:
    override = app.dependency_overrides[get_db]
    generator = override()
    db = next(generator)
    try:
        return {
            "conversations": db.query(Conversation).count(),
            "messages": db.query(Message).count(),
            "versions": db.query(MessageVersion).count(),
            "occurrences": db.query(MessageVersionAttachment).count(),
        }
    finally:
        db.close()
        generator.close()


def _message_persistence_snapshot(conversation_id: str, message_id: str) -> dict[str, str | int]:
    override = app.dependency_overrides[get_db]
    generator = override()
    db = next(generator)
    try:
        conversation = db.get(Conversation, uuid.UUID(conversation_id))
        message = db.get(Message, uuid.UUID(message_id))
        assert conversation is not None
        assert message is not None
        assert message.current_version_id is not None
        version = db.get(MessageVersion, message.current_version_id)
        assert version is not None
        return {
            "conversation_revision": conversation.offline_revision,
            "conversation_message_count": conversation.message_count,
            "message_row_count": db.query(Message).filter(Message.conversation_id == conversation.id).count(),
            "current_version_id": str(message.current_version_id),
            "current_source": version.display_text,
            "version_count": db.query(MessageVersion).filter(MessageVersion.message_id == message.id).count(),
            "occurrence_count": (
                db.query(MessageVersionAttachment)
                .filter(MessageVersionAttachment.message_version_id == message.current_version_id)
                .count()
            ),
        }
    finally:
        db.close()
        generator.close()


def _assert_transient_reference_error(response, *, line_number: int) -> None:
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "transient_upload_reference",
        "message": f"Line {line_number} contains an unresolved attachment upload.",
        "line_number": line_number,
    }


def test_large_attachment_returns_retryable_queue_capacity_response(client, monkeypatch) -> None:
    monkeypatch.setenv("UPLOAD_HEAVY_THRESHOLD_MB", "1")
    monkeypatch.setenv("UPLOAD_QUEUE_MAX_SIZE", "1")
    get_settings.cache_clear()
    conversation_id, message = _conversation_with_message(client)
    session = _create_session(client, conversation_id, message)
    uploads._queued_heavy_requests = 1
    try:
        response = client.post(
            f"/api/attachment-upload-sessions/{session['id']}/items",
            files={"file": ("large.md", b"x" * (1024 * 1024 + 1), "text/markdown")},
        )
    finally:
        uploads._queued_heavy_requests = 0
        get_settings.cache_clear()

    assert response.status_code == 429
    assert response.headers["retry-after"] == "15"
    assert response.json()["detail"]["code"] == "UPLOAD_QUEUE_FULL"


def test_large_attachment_disk_staging_does_not_require_parser_memory_reserve(
    client,
    tmp_path: Path,
    monkeypatch,
) -> None:
    conversation_id, message = _conversation_with_message(client)
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    monkeypatch.setenv("UPLOAD_HEAVY_THRESHOLD_MB", "1")
    monkeypatch.setenv("UPLOAD_MEMORY_RESERVE_MB", "512")
    get_settings.cache_clear()
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 1)
    uploads._analysis_slots = None
    uploads._analysis_slot_count = None
    uploads._queued_heavy_requests = 0

    try:
        session = _create_session(client, conversation_id, message)
        upload_size = 33 * 1024 * 1024
        response = client.post(
            f"/api/attachment-upload-sessions/{session['id']}/items",
            files={"file": ("large.zip", b"x" * upload_size, "application/zip")},
        )
    finally:
        uploads._queued_heavy_requests = 0
        get_settings.cache_clear()

    assert response.status_code == 201, response.text
    assert response.json()["byte_size"] == upload_size


def test_attachment_upload_enforces_its_own_configured_limit_and_cleans_rejected_stage(
    client,
    tmp_path: Path,
    monkeypatch,
) -> None:
    conversation_id, message = _conversation_with_message(client)
    storage_dir = tmp_path / "assets"
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    monkeypatch.setenv("MAX_ATTACHMENT_FILE_SIZE_MB", "1")
    get_settings.cache_clear()
    from app.services.feature_policies import get_feature_policy
    generator = app.dependency_overrides[get_db]()
    with next(generator) as db:
        get_feature_policy(db).maximum_attachment_size_mb = 1
        db.commit()
    generator.close()
    session = _create_session(client, conversation_id, message)

    try:
        response = client.post(
            f"/api/attachment-upload-sessions/{session['id']}/items",
            files={"file": ("too-large.bin", b"x" * (1024 * 1024 + 1), "application/octet-stream")},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 413
    assert list((storage_dir / "quarantine").glob("*.part")) == []


def test_csv_preview_reuses_bytes_but_keeps_plain_text_headers_and_scan_policy(client, tmp_path, monkeypatch):
    from test_cr_archive import _run_job

    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()
    cid, _ = _conversation_with_message(client)
    data = b"column,count\nentry,42\n"
    upload = _upload(client, _create_session(client, cid)["id"], "report.csv", data)
    finalized = client.post(f"/api/conversations/{cid}/attachments", json={"upload_item_ids": [upload["id"]]})
    assert finalized.status_code == 201
    fid = finalized.json()["items"][0]["id"]
    route = f"/api/attachments/{fid}/derivatives/text_extract"
    generator = app.dependency_overrides[get_db]()
    db = next(generator)
    try:
        asset = db.get(Attachment, uuid.UUID(fid)).asset_object
        asset.detected_mime_type = "application/vnd.ms-excel"
        db.commit()
        queued = client.post(route, headers={"Idempotency-Key": "csv-preview"})
        assert queued.status_code == 202
        _run_job(queued.json()["job_id"])
        assert client.get("/api/tasks/" + queued.json()["job_id"]).json()["status"] == "committed"
        content = route + "/content"
        for method in ("HEAD", "GET"):
            response = client.request(method, content)
            assert response.status_code == 200
            assert response.headers["content-type"].split(";")[0] == "text/plain"
            assert int(response.headers["content-length"]) == len(data)
            assert response.content == (data if method == "GET" else b"")
        partial = client.get(content, headers={"Range": "bytes=0-5"})
        assert partial.status_code == 206 and partial.content == b"column"
        db.refresh(asset)
        assert asset.detected_mime_type == "application/vnd.ms-excel"
        assert db.query(AssetObject).filter_by(sha256=asset.sha256).count() == 1
        asset.scan_status = "infected"
        db.commit()
        assert client.get(content).status_code == 423
        assert client.head(content).status_code == 423
    finally:
        db.close()
        generator.close()
        get_settings.cache_clear()


def test_disabled_scanner_upload_finalize_then_fast_message_save_and_unplaced_file(client, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()

    capabilities = client.get("/api/capabilities")
    assert capabilities.status_code == 200
    attachment_capabilities = capabilities.json()["attachments"]
    assert attachment_capabilities["scanner_provider"] == "disabled"
    assert attachment_capabilities["scanner_enabled"] is False
    assert attachment_capabilities["allow_unscanned_attachments"] is True
    assert attachment_capabilities["unscanned_status"] == "scanner_disabled"

    conversation_id, message = _conversation_with_message(client)
    session = _create_session(client, conversation_id, message)
    item = _upload(client, session["id"])
    assert item["validation_status"] == "ready"
    assert item["scan_status"] == "scanner_disabled"

    promoted = client.post(
        f"/api/conversations/{conversation_id}/attachments",
        json={"upload_item_ids": [item["id"]]},
    )
    assert promoted.status_code == 201, promoted.text
    attachment_id = promoted.json()["items"][0]["id"]
    replayed_finalize = client.post(
        f"/api/conversations/{conversation_id}/attachments",
        json={"upload_item_ids": [item["id"]]},
    )
    assert replayed_finalize.status_code == 201, replayed_finalize.text
    assert replayed_finalize.json()["items"][0]["id"] == attachment_id
    updated_text = message["current_version"]["display_text"] + f"\n\n[Attachment](cr-asset://{attachment_id})"
    saved = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "content_markdown": updated_text,
            "base_version_id": message["current_version"]["id"],
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["version_number"] == 2
    saved_text = saved.json()["message"]["current_version"]["display_text"]
    assert "cr-upload://" not in saved_text
    assert f"cr-asset://{attachment_id}" in saved_text
    assert saved.json()["message_version"]["id"] == saved.json()["current_version_id"]
    assert saved.json()["render_blocks"]
    assert len(saved.json()["attachment_occurrences"]) == 1
    assert saved.json()["conversation_attachment_summary"]["used"] == 1

    attachments = client.get(f"/api/conversations/{conversation_id}/attachments")
    assert attachments.status_code == 200
    used = attachments.json()["items"]
    assert len(used) == 1
    assert used[0]["scan_status"] == "scanner_disabled"
    assert used[0]["is_used"] is True
    assert used[0]["occurrence_count"] == 1

    unplaced_session = _create_session(client, conversation_id)
    unplaced_item = _upload(client, unplaced_session["id"], "later.txt", b"later attachment\n")
    finalized = client.post(
        f"/api/conversations/{conversation_id}/attachments",
        json={"upload_item_ids": [unplaced_item["id"]]},
    )
    assert finalized.status_code == 201, finalized.text
    assert finalized.json()["items"][0]["is_used"] is False
    assert finalized.json()["items"][0]["current_occurrence_count"] == 0
    all_files = client.get(f"/api/conversations/{conversation_id}/attachments").json()["items"]
    assert len(all_files) == 2
    assert sum(item["is_used"] for item in all_files) == 1

    cancel_session = _create_session(client, conversation_id)
    cancel_item = _upload(client, cancel_session["id"], "cancel.txt", b"cancel me")
    cancelled = client.delete(
        f"/api/attachment-upload-sessions/{cancel_session['id']}/items/{cancel_item['id']}"
    )
    assert cancelled.status_code == 204
    assert client.get(f"/api/attachment-upload-sessions/{cancel_session['id']}").json()["items"] == []


def test_upload_rolls_back_when_base_version_is_stale(client, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()
    conversation_id, message = _conversation_with_message(client)
    stale_session = _create_session(client, conversation_id, message)
    stale_item = _upload(client, stale_session["id"], "stale.txt", b"stale")
    finalized = client.post(
        f"/api/conversations/{conversation_id}/attachments",
        json={"upload_item_ids": [stale_item["id"]]},
    )
    assert finalized.status_code == 201, finalized.text
    attachment_id = finalized.json()["items"][0]["id"]

    concurrent = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "display_text": message["current_version"]["display_text"] + "\n\nConcurrent edit.",
            "base_version_id": message["current_version"]["id"],
        },
    )
    assert concurrent.status_code == 200, concurrent.text
    stale = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "content_markdown": f"[Stale](cr-asset://{attachment_id})",
            "base_version_id": message["current_version"]["id"],
        },
    )
    assert stale.status_code == 409, stale.text

    session_state = client.get(f"/api/attachment-upload-sessions/{stale_session['id']}").json()
    assert session_state["status"] == "committed"
    assert session_state["items"][0]["validation_status"] == "committed"
    attachments = client.get(f"/api/conversations/{conversation_id}/attachments").json()["items"]
    assert len(attachments) == 1
    assert attachments[0]["is_used"] is False

    override = app.dependency_overrides[get_db]
    generator = override()
    db = next(generator)
    try:
        assert db.query(Attachment).filter(Attachment.conversation_id == uuid.UUID(conversation_id)).count() == 1
        assert db.query(MessageVersionAttachment).count() == 0
        item = db.get(AttachmentUploadItem, uuid.UUID(stale_item["id"]))
        assert item is not None and item.validation_status == "committed"
    finally:
        db.close()
        generator.close()


def test_message_save_rejects_unresolved_upload_references_with_line_number(
    client, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()

    conversation_id, message = _conversation_with_message(client)
    session = _create_session(client, conversation_id, message)
    item = _upload(client, session["id"], "pending.txt", b"pending\n")
    before = _message_persistence_snapshot(conversation_id, message["id"])

    missing_item = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "display_text": f"First line.\n\n[Attachment](cr-upload://{item['id']})",
            "base_version_id": message["current_version"]["id"],
            "upload_item_ids": [],
        },
    )
    _assert_transient_reference_error(missing_item, line_number=3)

    draft_token = f"draft-{uuid.uuid4()}"
    draft_marker = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "display_text": f"First line.\n\n[Uploading](cr-upload://{draft_token})",
            "base_version_id": message["current_version"]["id"],
            "upload_item_ids": [],
        },
    )
    _assert_transient_reference_error(draft_marker, line_number=3)
    assert _message_persistence_snapshot(conversation_id, message["id"]) == before

    session_state = client.get(f"/api/attachment-upload-sessions/{session['id']}").json()
    assert session_state["status"] == "open"
    assert session_state["items"][0]["validation_status"] == "ready"
    assert client.get(f"/api/conversations/{conversation_id}/attachments").json()["items"] == []


def test_manual_conversation_create_rejects_active_transient_reference_without_writes(client) -> None:
    before = _canonical_entity_counts()
    token = f"draft-{uuid.uuid4()}"

    response = client.post(
        "/api/conversations",
        json={
            "title": "Rejected transient reference",
            "messages": [
                {"role": "user", "content_markdown": f"Question\n\n[Uploading](cr-upload://{token})"},
                {"role": "assistant", "content_markdown": "Answer"},
            ],
        },
    )

    _assert_transient_reference_error(response, line_number=3)
    assert _canonical_entity_counts() == before


def test_manual_message_insert_rejects_active_transient_reference_without_writes(client) -> None:
    created = client.post(
        "/api/conversations",
        json={
            "title": "Insert guard conversation",
            "messages": [
                {"role": "user", "content_markdown": "Question"},
                {"role": "assistant", "content_markdown": "Answer"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    conversation_id = payload["conversation"]["id"]
    anchor = payload["messages"][1]
    before = _message_persistence_snapshot(conversation_id, anchor["id"])
    before_counts = _canonical_entity_counts()
    token = f"draft-{uuid.uuid4()}"

    response = client.post(
        f"/api/conversations/{conversation_id}/messages/insert",
        json={
            "anchor_message_id": anchor["id"],
            "position": "after",
            "mode": "single",
            "messages": [{"content_markdown": f"Follow-up\n\n[Uploading](cr-upload://{token})"}],
            "expected_offline_revision": payload["conversation"]["offline_revision"],
        },
    )

    _assert_transient_reference_error(response, line_number=3)
    assert _canonical_entity_counts() == before_counts
    assert _message_persistence_snapshot(conversation_id, anchor["id"]) == before


def test_message_save_allows_inline_code_fenced_code_and_bare_transient_uri_literals(client) -> None:
    conversation_id, message = _conversation_with_message(client)
    inline_token = f"draft-{uuid.uuid4()}"
    fenced_token = f"draft-{uuid.uuid4()}"
    indented_token = f"draft-{uuid.uuid4()}"
    bare_token = f"draft-{uuid.uuid4()}"
    source = (
        f"Inline literal: `[Uploading](cr-upload://{inline_token})`.\n\n"
        "```markdown\n"
        f"[Uploading](cr-upload://{fenced_token})\n"
        "```\n\n"
        f"    [Uploading](cr-upload://{indented_token})\n\n"
        f"Bare literal: cr-upload://{bare_token}"
    )

    response = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "content_markdown": source,
            "base_version_id": message["current_version"]["id"],
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"]["current_version"]["display_text"] == source
    assert response.json()["attachment_occurrences"] == []


def test_message_save_rejects_legacy_implicit_upload_finalize(client, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()

    conversation_id, message = _conversation_with_message(client)
    session = _create_session(client, conversation_id, message)
    item = _upload(client, session["id"], "legacy.txt", b"legacy upload\n")
    response = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "content_markdown": f"[Attachment](cr-upload://{item['id']})",
            "base_version_id": message["current_version"]["id"],
            "upload_item_ids": [item["id"]],
        },
    )
    assert response.status_code == 409, response.text
    assert "finalized before saving" in response.json()["detail"]
    assert client.get(f"/api/conversations/{conversation_id}/attachments").json()["items"] == []


def test_message_save_occurrence_contract_detach_and_lightweight_rebuild(
    client, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()

    conversation_id, message = _conversation_with_message(client)
    session = _create_session(client, conversation_id, message)
    item = _upload(client, session["id"], "twice.png", b"not-real-image-bytes")
    promoted = client.post(
        f"/api/conversations/{conversation_id}/attachments",
        json={"upload_item_ids": [item["id"]]},
    )
    assert promoted.status_code == 201, promoted.text
    attachment = promoted.json()["items"][0]
    attachment_id = attachment["id"]
    markdown = (
        f"First\n\n![copy one](cr-asset://{attachment_id})\n\n"
        f"Second\n\n![copy two](cr-asset://{attachment_id})"
    )
    saved = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "content_markdown": markdown,
            "base_version_id": message["current_version"]["id"],
            "attachment_occurrences": [
                {
                    "occurrence_key": "draft-one",
                    "attachment_id": attachment_id,
                    "placement": "inline",
                    "display_order": 0,
                    "alt_text": "copy one",
                },
                {
                    "occurrence_key": "draft-two",
                    "attachment_id": attachment_id,
                    "placement": "inline",
                    "display_order": 1,
                    "alt_text": "copy two",
                },
            ],
        },
    )
    assert saved.status_code == 200, saved.text
    payload = saved.json()
    assert [row["occurrence_key"] for row in payload["attachment_occurrences"]] == ["draft-one", "draft-two"]
    assert payload["conversation_attachment_summary"] == {"total": 1, "used": 1, "missing": 0}

    listed = client.get(f"/api/conversations/{conversation_id}/attachments")
    assert listed.status_code == 200, listed.text
    listed_attachment = listed.json()["items"][0]
    assert listed_attachment["occurrence_count"] == 2
    assert listed_attachment["message_count"] == 1
    assert {row["message_role"] for row in listed_attachment["occurrences"]} == {"user"}
    assert {row["version_number"] for row in listed_attachment["occurrences"]} == {2}
    assert all(row["message_preview"] for row in listed_attachment["occurrences"])

    mismatch = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "content_markdown": markdown + "\n\nMismatch.",
            "base_version_id": payload["current_version_id"],
            "attachment_occurrences": [{
                "occurrence_key": "only-one",
                "attachment_id": attachment_id,
                "placement": "inline",
                "display_order": 0,
            }],
        },
    )
    assert mismatch.status_code == 422, mismatch.text

    kept = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "content_markdown": "References removed, file retained.",
            "base_version_id": payload["current_version_id"],
            "removed_attachment_actions": [{
                "attachment_id": attachment_id,
                "action": "keep_in_conversation",
            }],
        },
    )
    assert kept.status_code == 200, kept.text
    retained = client.get(f"/api/conversations/{conversation_id}/attachments").json()["items"]
    assert len(retained) == 1
    assert retained[0]["is_used"] is False
    assert retained[0]["occurrence_count"] == 2
    assert retained[0]["current_occurrence_count"] == 0

    detached = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "content_markdown": "References removed, file detached.",
            "base_version_id": kept.json()["current_version_id"],
            "removed_attachment_actions": [{
                "attachment_id": attachment_id,
                "action": "detach_from_conversation",
            }],
        },
    )
    assert detached.status_code == 200, detached.text
    assert client.get(f"/api/conversations/{conversation_id}/attachments").json()["items"] == []
    assert client.get(f"/api/attachments/{attachment_id}/content").status_code == 200
    # Detach preserves historical owner access but cannot put a removed file
    # back into the current conversation's bulk-download selection.
    assert client.post(f"/api/conversations/{conversation_id}/attachment-downloads",
        json={"attachment_ids": [attachment_id]}).status_code == 422

    override = app.dependency_overrides[get_db]
    generator = override()
    db = next(generator)
    try:
        stored = db.get(Attachment, uuid.UUID(attachment_id))
        assert stored is not None and stored.status == "detached" and stored.deleted_at is None
        assert db.query(MessageVersion).filter(MessageVersion.message_id == uuid.UUID(message["id"])).count() == 4
        jobs = db.query(BackgroundJob).filter(BackgroundJob.job_type == "conversation_derived_rebuild").all()
        assert jobs
        assert any(job.payload.get("rebuild_versions") is False for job in jobs)
    finally:
        db.close()
        generator.close()


def test_hard_delete_preserves_asset_object_shared_by_another_conversation(
    client, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()

    conversation_ids: list[str] = []
    attachment_ids: list[str] = []
    for _ in range(2):
        conversation_id, _message = _conversation_with_message(client)
        session = _create_session(client, conversation_id)
        item = _upload(client, session["id"], "shared.txt", b"same physical bytes\n")
        finalized = client.post(
            f"/api/conversations/{conversation_id}/attachments",
            json={"upload_item_ids": [item["id"]]},
        )
        assert finalized.status_code == 201, finalized.text
        conversation_ids.append(conversation_id)
        attachment_ids.append(finalized.json()["items"][0]["id"])

    override = app.dependency_overrides[get_db]
    generator = override()
    db = next(generator)
    try:
        attachments = db.query(Attachment).filter(Attachment.id.in_([uuid.UUID(item) for item in attachment_ids])).all()
        assert len(attachments) == 2
        assert len({item.asset_object_id for item in attachments}) == 1
        assert db.query(AssetObject).filter(AssetObject.id == attachments[0].asset_object_id).count() == 1
    finally:
        db.close()
        generator.close()

    assert client.delete(f"/api/conversations/{conversation_ids[0]}").status_code == 204
    remaining = client.get(f"/api/attachments/{attachment_ids[1]}/content")
    assert remaining.status_code == 200
    assert remaining.content == b"same physical bytes\n"
