from fastapi.testclient import TestClient

from test_import_preview_api import client  # noqa: F401
from test_offline_annotations_api import _message_context


def test_resolve_locator_returns_canonical_block_and_offsets(client: TestClient) -> None:
    conversation_id, message, version = _message_context(client)
    current = client.get(f"/api/conversations/{conversation_id}/message-window?include_blocks=true").json()
    target = next(item for item in current["items"] if item["id"] == message["id"])
    block = target["render_blocks"][0]
    quote = (block["plain_text"] or "")[:8]

    response = client.post(
        f"/api/conversations/{conversation_id}/resolve-locator",
        json={
            "message_id": message["id"],
            "message_version_id": version["id"],
            "render_block_id": block["id"],
            "block_index": block["block_index"],
            "quote": quote,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "EXACT"
    assert payload["message_id"] == message["id"]
    assert payload["message_version_id"] == version["id"]
    assert payload["render_block_id"] == block["id"]
    assert payload["start_offset"] == 0
    assert payload["end_offset"] == len(quote)


def test_resolve_locator_reports_missing_attachment_without_guessing(client: TestClient) -> None:
    conversation_id, message, version = _message_context(client)
    response = client.post(
        f"/api/conversations/{conversation_id}/resolve-locator",
        json={
            "message_id": message["id"],
            "message_version_id": version["id"],
            "occurrence_key": "missing-occurrence",
            "attachment_id": "00000000-0000-0000-0000-000000000001",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "NOT_FOUND"
    assert payload["reason"] == "attachment-not-found"
    assert payload["fallback_kind"] == "message"


def test_repeated_quote_respects_unicode_position_context_and_version():
    import uuid
    from app.schemas.message import LocatorTargetRequest
    from app.services.reader_locator import _resolve_offsets

    text = "😀a词😀b词"
    target = LocatorTargetRequest(message_id=uuid.uuid4(), quote="词", canonical_start=5, canonical_end=6)
    assert _resolve_offsets(text, target) == (5, 6)
    assert _resolve_offsets(text, target, remapped=True) == "ambiguous"
    target.prefix = "a"
    assert _resolve_offsets(text, target) == (2, 3)
    assert _resolve_offsets(text, target, remapped=True) == (2, 3)
    target = LocatorTargetRequest(message_id=uuid.uuid4(), quote="aa", canonical_start=1, canonical_end=3)
    assert _resolve_offsets("aaa", target) == (1, 3)
