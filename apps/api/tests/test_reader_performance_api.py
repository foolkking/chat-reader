import json
import uuid

from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.config import get_settings
from app.main import app
from app.models.attachment import MessageVersionAttachment
from app.models.message import Message
from test_attachment_upload_api import _conversation_with_message, _create_session, _upload
from test_import_preview_api import client  # noqa: F401


def test_message_window_paginates_and_includes_current_page_blocks(client: TestClient) -> None:
    messages = [
        {"role": "Prompt", "say": "first"},
        {"role": "Response", "say": "# Heading\n\nbody"},
        {"role": "Prompt", "say": "second"},
        {"role": "Response", "say": "done"},
    ]
    preview = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "window.json",
                json.dumps(
                    {
                        "metadata": {"title": "Window Sample", "powered_by": "ChatGPT Exporter"},
                        "messages": messages,
                    }
                ).encode(),
                "application/json",
            )
        },
    )
    conversation_id = client.post(f"/api/imports/{preview.json()['import_id']}/commit").json()["conversation_ids"][0]

    first_page = client.get(f"/api/conversations/{conversation_id}/message-window?limit=2&offset=0&include_blocks=true")
    assert first_page.status_code == 200
    payload = first_page.json()
    assert payload["total"] == 4
    assert payload["has_more"] is True
    assert len(payload["items"]) == 2
    assert payload["items"][1]["render_blocks"]

    second_page = client.get(f"/api/conversations/{conversation_id}/message-window?limit=2&offset=2")
    assert second_page.status_code == 200
    assert second_page.json()["has_more"] is False


def test_reader_turn_returns_a_complete_turn_and_all_blocks(client: TestClient) -> None:
    from sqlalchemy import event
    long_text = "# Deep answer\n\n" + ("A long line with **formatting**.\n\n" * 700)
    preview = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "reader-turn.json",
                json.dumps(
                    {
                        "metadata": {"title": "Reader turns", "powered_by": "ChatGPT Exporter"},
                        "messages": [
                            {"role": "Prompt", "say": "first"},
                            {"role": "Response", "say": "first answer"},
                            {"role": "Prompt", "say": "second"},
                            {"role": "Response", "say": long_text},
                        ],
                    }
                ).encode(),
                "application/json",
            )
        },
    )
    conversation_id = client.post(f"/api/imports/{preview.json()['import_id']}/commit").json()["conversation_ids"][0]
    messages = client.get(f"/api/conversations/{conversation_id}/messages", params={"limit": 20}).json()

    statements = []
    with next(app.dependency_overrides[get_db]()) as db:
        engine = db.get_bind()

    def capture(_conn, _cursor, sql, *_):
        if "FROM messages" in sql:
            statements.append(sql)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        initial = client.get(f"/api/conversations/{conversation_id}/reader-turn")
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert initial.status_code == 200
    assert len(statements) == 1 and "LIMIT" in statements[0]
    assert initial.json() == client.get(
        f"/api/conversations/{conversation_id}/reader-turn", params={"anchor_message_id": messages[0]["id"]},
    ).json()
    assert initial.json()["next_anchor_message_id"] == messages[2]["id"]

    response = client.get(
        f"/api/conversations/{conversation_id}/reader-turn",
        params={"anchor_message_id": messages[-1]["id"]},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["start_offset"] == 2
    assert payload["end_offset"] == 4
    assert payload["total_messages"] == 4
    assert [item["id"] for item in payload["items"]] == [messages[2]["id"], messages[3]["id"]]
    assert payload["previous_anchor_message_id"] == messages[0]["id"]
    assert payload["next_anchor_message_id"] is None
    assert all(item["content_truncated"] is False for item in payload["items"])
    assert all(len(item["render_blocks"]) == item["block_count"] for item in payload["items"])
    assert all(item["current_version"]["has_other_versions"] is False for item in payload["items"])

    # A selected v1 is not proof that v2 never existed. Keep forward
    # navigation available after switching back to the original text.
    first, second = payload["items"]
    original_id = first["current_version"]["id"]
    edit = client.patch(f"/api/messages/{first['id']}", json={
        "content_markdown": "Revised question", "base_version_id": original_id,
    })
    assert edit.status_code == 200
    selected = client.put(f"/api/messages/{first['id']}/current-version", json={"version_id": original_id})
    assert selected.status_code == 200
    reread = client.get(f"/api/conversations/{conversation_id}/reader-turn", params={"anchor_message_id": first["id"]})
    assert reread.status_code == 200
    restored, unchanged = reread.json()["items"]
    assert restored["current_version"]["id"] == original_id
    assert restored["current_version"]["display_text"] == first["current_version"]["display_text"]
    assert restored["current_version"]["has_other_versions"] is True
    assert unchanged == second


def test_reader_turn_fast_path_handles_a_middle_turn_with_next_boundary(client: TestClient) -> None:
    preview = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "reader-turn-middle.json",
                json.dumps(
                    {
                        "metadata": {"title": "Reader turns", "powered_by": "ChatGPT Exporter"},
                        "messages": [
                            {"role": "Prompt", "say": "first"},
                            {"role": "Response", "say": "first answer"},
                            {"role": "Prompt", "say": "second"},
                            {"role": "Response", "say": "second answer"},
                        ],
                    }
                ).encode(),
                "application/json",
            )
        },
    )
    conversation_id = client.post(f"/api/imports/{preview.json()['import_id']}/commit").json()["conversation_ids"][0]
    messages = client.get(f"/api/conversations/{conversation_id}/messages", params={"limit": 20}).json()

    response = client.get(
        f"/api/conversations/{conversation_id}/reader-turn",
        params={"anchor_message_id": messages[1]["id"]},
    )
    assert response.status_code == 200
    payload = response.json()
    assert [item["id"] for item in payload["items"]] == [messages[0]["id"], messages[1]["id"]]
    assert payload["previous_anchor_message_id"] is None
    assert payload["next_anchor_message_id"] == messages[2]["id"]


def test_reader_turn_embeds_current_attachment_metadata_without_storage_paths(client: TestClient, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()
    try:
        conversation_id, message = _conversation_with_message(client)
        session = _create_session(client, conversation_id, message)
        upload = _upload(client, session["id"], "reader-attachment.md", b"# Reader attachment\n")
        finalized = client.post(
            f"/api/conversations/{conversation_id}/attachments",
            json={"upload_item_ids": [upload["id"]]},
        )
        assert finalized.status_code == 201, finalized.text
        attachment_id = finalized.json()["items"][0]["id"]
        saved = client.patch(
            f"/api/messages/{message['id']}",
            json={
                "content_markdown": f"{message['current_version']['display_text']}\n\n[Reader attachment](cr-asset://{attachment_id})",
                "base_version_id": message["current_version"]["id"],
            },
        )
        assert saved.status_code == 200, saved.text

        db = next(app.dependency_overrides[get_db]())
        try:
            current_message = db.get(Message, uuid.UUID(message["id"]))
            assert current_message is not None
            first_occurrence = (
                db.query(MessageVersionAttachment)
                .filter(MessageVersionAttachment.message_version_id == current_message.current_version_id)
                .one()
            )
            first_occurrence_key = first_occurrence.occurrence_key
            db.add(MessageVersionAttachment(
                message_version_id=first_occurrence.message_version_id,
                attachment_id=first_occurrence.attachment_id,
                occurrence_key="same-block-second-occurrence",
                placement=first_occurrence.placement,
                relation_type=first_occurrence.relation_type,
                display_order=first_occurrence.display_order + 1,
                block_index=first_occurrence.block_index,
                display_mode=first_occurrence.display_mode,
                alt_text=first_occurrence.alt_text,
                caption=first_occurrence.caption,
            ))
            db.commit()
        finally:
            db.close()

        response = client.get(f"/api/conversations/{conversation_id}/reader-turn")
        assert response.status_code == 200, response.text
        assert response.json()["items"][0]["current_version"]["has_other_versions"] is True
        attachment_block = next(
            block
            for block in response.json()["items"][0]["render_blocks"]
            if block["data"].get("attachmentId") == attachment_id
        )
        embedded = attachment_block["data"]["attachment"]
        assert embedded["id"] == attachment_id
        assert embedded["display_name"] == "reader-attachment.md"
        assert embedded["content_url"].endswith("?disposition=inline")
        assert embedded["download_url"].endswith("?disposition=attachment")
        assert "storage_key" not in json.dumps(embedded)
        assert "temporary_storage_key" not in json.dumps(embedded)
        occurrence_keys = [item["occurrenceKey"] for item in attachment_block["data"]["attachmentOccurrences"]]
        assert occurrence_keys == [first_occurrence_key, "same-block-second-occurrence"]

        created_share = client.post(f"/api/conversations/{conversation_id}/shares", json={})
        assert created_share.status_code == 200, created_share.text
        token = created_share.json()["token"]
        shared_response = client.get(f"/api/shared/{token}/reader-turn")
        assert shared_response.status_code == 200, shared_response.text
        assert all("has_other_versions" not in item["current_version"] for item in shared_response.json()["items"])
        shared_block = next(
            block
            for block in shared_response.json()["items"][0]["render_blocks"]
            if block["data"].get("attachmentId") == attachment_id
        )
        shared_attachment = shared_block["data"]["attachment"]
        assert shared_attachment["content_url"].startswith(f"/api/shared/{token}/attachments/{attachment_id}/content")
        assert shared_attachment["download_url"].startswith(f"/api/shared/{token}/attachments/{attachment_id}/content")
        assert [
            item["occurrenceKey"]
            for item in shared_block["data"]["attachmentOccurrences"]
        ] == occurrence_keys
    finally:
        get_settings.cache_clear()


def test_reader_turn_rejects_an_incomplete_block_set(client: TestClient) -> None:
    preview = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "incomplete-reader-turn.json",
                json.dumps(
                    {
                        "metadata": {"title": "Incomplete turn", "powered_by": "ChatGPT Exporter"},
                        "messages": [{"role": "Prompt", "say": "question"}],
                    }
                ).encode(),
                "application/json",
            )
        },
    )
    conversation_id = client.post(f"/api/imports/{preview.json()['import_id']}/commit").json()["conversation_ids"][0]
    db = next(app.dependency_overrides[get_db]())
    try:
        message = db.query(Message).filter(Message.conversation_id == uuid.UUID(conversation_id)).one()
        message.block_count += 1
        db.commit()
    finally:
        db.close()

    response = client.get(f"/api/conversations/{conversation_id}/reader-turn")
    assert response.status_code == 409
    assert "hydration is incomplete" in response.json()["detail"]


def test_message_blocks_endpoint_sorts_and_caps_limit(client: TestClient) -> None:
    preview = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "blocks.json",
                json.dumps(
                    {
                        "metadata": {"title": "Blocks Sample", "powered_by": "ChatGPT Exporter"},
                        "messages": [{"role": "Response", "say": "# A\n\n```text\ncode\n```"}],
                    }
                ).encode(),
                "application/json",
            )
        },
    )
    conversation_id = client.post(f"/api/imports/{preview.json()['import_id']}/commit").json()["conversation_ids"][0]
    message_id = client.get(f"/api/conversations/{conversation_id}/messages").json()[0]["id"]

    blocks = client.get(f"/api/messages/{message_id}/blocks?start=0&limit=200")
    assert blocks.status_code == 200
    payload = blocks.json()
    assert [block["block_index"] for block in payload] == sorted(block["block_index"] for block in payload)

    too_large = client.get(f"/api/messages/{message_id}/blocks?start=0&limit=201")
    assert too_large.status_code == 422


def test_dialogue_index_is_lightweight_and_preview_window_truncates_heavy_text(client: TestClient) -> None:
    long_text = (
        "# Large heading\n\n"
        "**important** [documentation](https://example.com)\n\n"
        "[![Architecture preview](https://example.com/image.png)](https://example.com/details)\n\n"
        "```ts title=\"sample\"\nconst value = 1\n```\n\n"
        + ("content line\n" * 1100)
    )
    preview = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "light-index.json",
                json.dumps(
                    {
                        "metadata": {"title": "Light Index", "powered_by": "ChatGPT Exporter"},
                        "messages": [
                            {"role": "Prompt", "say": "short question"},
                            {"role": "Response", "say": long_text},
                        ],
                    }
                ).encode(),
                "application/json",
            )
        },
    )
    conversation_id = client.post(f"/api/imports/{preview.json()['import_id']}/commit").json()["conversation_ids"][0]

    index = client.get(f"/api/conversations/{conversation_id}/dialogue-index")
    assert index.status_code == 200
    assert index.json()["message_count"] == 2
    assert [item["role_number"] for item in index.json()["items"]] == [1, 1]
    assert all(len(item["preview"]) <= 160 for item in index.json()["items"])
    assert "current_version" not in index.json()["items"][1]
    assert index.json()["items"][1]["preview"].startswith(
        "Large heading important documentation Architecture preview const value = 1"
    )
    assert not any(marker in index.json()["items"][1]["preview"] for marker in ("#", "**", "```", "]("))

    window = client.get(
        f"/api/conversations/{conversation_id}/message-window",
        params={"limit": 30, "include_blocks": False, "content_mode": "preview"},
    )
    assert window.status_code == 200
    heavy = window.json()["items"][1]
    assert heavy["is_heavy"] is True
    assert heavy["content_truncated"] is True
    assert len(heavy["current_version"]["display_text"]) <= 500
    assert len(heavy["current_version"]["plain_text"]) <= 500
    assert heavy["current_version"]["blocks"] == []
    assert len(window.content) < 20_000


def test_dialogue_index_centers_a_far_anchor_without_returning_every_message(client: TestClient) -> None:
    messages = [
        {"role": "Prompt" if index % 2 == 0 else "Response", "say": f"message {index}"}
        for index in range(120)
    ]
    preview = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "index-anchor.json",
                json.dumps(
                    {
                        "metadata": {"title": "Index Anchor", "powered_by": "ChatGPT Exporter"},
                        "messages": messages,
                    }
                ).encode(),
                "application/json",
            )
        },
    )
    conversation_id = client.post(f"/api/imports/{preview.json()['import_id']}/commit").json()["conversation_ids"][0]
    all_messages = client.get(f"/api/conversations/{conversation_id}/messages", params={"limit": 200}).json()
    anchor_id = all_messages[100]["id"]

    index = client.get(
        f"/api/conversations/{conversation_id}/dialogue-index",
        params={"limit": 20, "anchor_message_id": anchor_id},
    )
    assert index.status_code == 200
    payload = index.json()
    assert payload["total"] == 120
    assert len(payload["items"]) == 20
    assert payload["has_previous"] is True
    assert payload["has_more"] is True
    assert anchor_id in {item["message_id"] for item in payload["items"]}

    window_cases = (
        (0, 0, False, True),
        (60, 48, True, True),
        (119, 90, True, False),
    )
    for anchor_index, expected_offset, has_previous, has_more in window_cases:
        window = client.get(
            f"/api/conversations/{conversation_id}/message-window",
            params={
                "limit": 30,
                "anchor_message_id": all_messages[anchor_index]["id"],
                "anchor_before": 12,
                "content_mode": "preview",
            },
        )
        assert window.status_code == 200
        window_payload = window.json()
        assert window_payload["offset"] == expected_offset
        assert window_payload["has_previous"] is has_previous
        assert window_payload["has_more"] is has_more
        assert all_messages[anchor_index]["id"] in {item["id"] for item in window_payload["items"]}

    invalid_anchor_before = client.get(
        f"/api/conversations/{conversation_id}/message-window",
        params={"limit": 30, "anchor_message_id": anchor_id, "anchor_before": 30},
    )
    assert invalid_anchor_before.status_code == 422
