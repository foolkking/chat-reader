import json
import io
import uuid
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.services import offline_packages
from test_cr_archive import _run_job
from test_import_preview_api import client  # noqa: F401
from test_message_editing_api import commit_edit_sample


def _message_context(client: TestClient) -> tuple[str, dict, dict]:
    sample = commit_edit_sample(client)
    conversation_id = sample["conversation_id"]
    message = client.get(f"/api/conversations/{conversation_id}/messages").json()[0]
    window = client.get(f"/api/conversations/{conversation_id}/message-window").json()
    current = next(item for item in window["items"] if item["id"] == message["id"])
    return conversation_id, message, current["current_version"]


def test_direct_context_update_refreshes_offline_package(client: TestClient):
    import hashlib
    conversation_id, _, _ = _message_context(client)
    before = next(row for row in client.get('/api/offline/catalog').json()['conversations'] if row['id'] == conversation_id)
    response = client.put(f'/api/conversations/{conversation_id}/continuation/files',
        data={'base_generation': '0'}, files={'current': ('current.md', b'# Offline context', 'text/plain'),
                                           'index': ('index.json', b'{"chapters": []}', 'application/json')})
    assert response.status_code == 200, response.text
    after = next(row for row in client.get('/api/offline/catalog').json()['conversations'] if row['id'] == conversation_id)
    assert after['revision'] > before['revision']
    queued = client.post('/api/offline/packages', json={'scope': 'conversation', 'conversation_id': conversation_id,
        'known_revisions': {conversation_id: before['revision']}}, headers={'Idempotency-Key': 'context-offline'})
    assert queued.status_code == 202
    _run_job(queued.json()['job_id'])
    result = client.get(f"/api/offline/packages/{queued.json()['package_id']}/download")
    assert result.status_code == 200
    with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
        payload = json.loads(archive.read('package.json'))
    assert payload['version'] == 3
    saved = payload['conversations'][0]['continuation']
    assert saved['generation'] == 1
    assert saved['members']['current']['text'] == '# Offline context'
    assert saved['members']['current']['sha256'] == hashlib.sha256(b'# Offline context').hexdigest()
    assert saved['members']['index']['text'] == '{"chapters": []}'
    assert 'storage_key' not in json.dumps(saved)


def test_annotations_revision_conflict_sync_idempotency_and_notebook(client: TestClient) -> None:
    conversation_id, message, version = _message_context(client)
    create = client.post(
        f"/api/conversations/{conversation_id}/annotations",
        json={
            "message_id": message["id"],
            "message_version_id": version["id"],
            "annotation_type": "highlight",
            "color": "yellow",
            "start_block_index": 0,
            "start_offset": 0,
            "end_block_index": 0,
            "end_offset": 5,
            "quote": "hello",
        },
    )
    assert create.status_code == 201
    annotation = create.json()
    assert annotation["revision"] == 1

    updated = client.patch(
        f"/api/annotations/{annotation['id']}",
        json={"base_revision": 1, "comment_markdown": "first"},
    )
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2
    conflict = client.patch(
        f"/api/annotations/{annotation['id']}",
        json={"base_revision": 1, "comment_markdown": "stale"},
    )
    assert conflict.status_code == 409

    operation_id = str(uuid.uuid4())
    sync_payload = {
        "operations": [
            {
                "operation_id": operation_id,
                "entity_type": "annotation",
                "entity_id": str(uuid.uuid4()),
                "action": "upsert",
                "conversation_id": conversation_id,
                "base_revision": 0,
                "payload": {
                    "message_id": message["id"],
                    "message_version_id": version["id"],
                    "annotation_type": "highlight",
                    "color": "blue",
                    "start_block_index": 0,
                    "start_offset": 1,
                    "end_block_index": 0,
                    "end_offset": 4,
                    "quote": "ell",
                },
            }
        ]
    }
    applied = client.post("/api/annotations/sync", json=sync_payload)
    assert applied.status_code == 200
    assert applied.json()["results"][0]["status"] == "applied"
    duplicate = client.post("/api/annotations/sync", json=sync_payload)
    assert duplicate.status_code == 200
    assert duplicate.json()["results"][0]["status"] == "duplicate"

    notebook = client.get(f"/api/conversations/{conversation_id}/notebook")
    assert notebook.status_code == 200
    notebook_payload = notebook.json()
    notebook_update = client.put(
        f"/api/conversations/{conversation_id}/notebook",
        json={
            "id": notebook_payload["id"],
            "title": "精选笔记",
            "base_revision": notebook_payload["revision"],
            "blocks": [
                {"id": str(uuid.uuid4()), "type": "annotation_reference", "annotation_id": annotation["id"]},
                {"id": str(uuid.uuid4()), "type": "markdown", "markdown": "说明"},
            ],
        },
    )
    assert notebook_update.status_code == 200
    assert notebook_update.json()["revision"] == 2

    notebook_conflict = client.put(
        f"/api/conversations/{conversation_id}/notebook",
        json={"base_revision": 1, "blocks": []},
    )
    assert notebook_conflict.status_code == 409
    sync_conflict = client.post(
        "/api/annotations/sync",
        json={
            "operations": [
                {
                    "operation_id": str(uuid.uuid4()),
                    "entity_type": "notebook",
                    "entity_id": notebook_payload["id"],
                    "action": "upsert",
                    "conversation_id": conversation_id,
                    "base_revision": 1,
                    "payload": {"title": "离线副本", "blocks": []},
                }
            ]
        },
    )
    assert sync_conflict.status_code == 200
    assert sync_conflict.json()["results"][0]["status"] == "conflict"
    conflicts = client.get(f"/api/conversations/{conversation_id}/notebook/conflicts")
    assert conflicts.status_code == 200
    assert conflicts.json()[0]["is_conflict"] is True

    description = client.patch(
        f"/api/conversations/{conversation_id}",
        json={"description_markdown": "**私有摘要**"},
    )
    assert description.status_code == 200
    assert description.json()["description_markdown"] == "**私有摘要**"

    private_share = client.post(f"/api/conversations/{conversation_id}/shares", json={}).json()
    private_bootstrap = client.get(f"/api/shared/{private_share['token']}").json()
    assert private_bootstrap["description_markdown"] is None
    assert private_bootstrap["capabilities"]["annotations"] is False
    assert client.get(f"/api/shared/{private_share['token']}/annotations").json() == []
    assert client.get(f"/api/shared/{private_share['token']}/notebook").json() is None

    opted_share = client.post(
        f"/api/conversations/{conversation_id}/shares",
        json={"include_description": True, "include_annotations": True, "include_notebook": True},
    ).json()
    opted_bootstrap = client.get(f"/api/shared/{opted_share['token']}").json()
    assert opted_bootstrap["description_markdown"] == "**私有摘要**"
    assert len(client.get(f"/api/shared/{opted_share['token']}/annotations").json()) >= 1
    assert client.get(f"/api/shared/{opted_share['token']}/notebook").json()["title"] == "精选笔记"

    default_export = client.get(f"/api/conversations/{conversation_id}/export?format=canonical_json").json()
    assert "description_markdown" not in default_export["conversation"]
    opted_export = client.get(
        f"/api/conversations/{conversation_id}/export?format=canonical_json&include_description=true&include_annotations=true&include_notebook=true"
    ).json()
    assert opted_export["conversation"]["description_markdown"] == "**私有摘要**"
    assert len(opted_export["annotations"]) >= 1
    assert opted_export["notebook"]["title"] == "精选笔记"


def test_text_annotation_types_create_update_and_export(client: TestClient) -> None:
    conversation_id, message, version = _message_context(client)
    created = []
    for annotation_type in ("highlight", "underline", "strikethrough", "comment"):
        response = client.post(
            f"/api/conversations/{conversation_id}/annotations",
            json={
                "message_id": message["id"],
                "message_version_id": version["id"],
                "annotation_type": annotation_type,
                "color": "blue",
                "start_block_index": 0,
                "start_offset": 0,
                "end_block_index": 0,
                "end_offset": 5,
                "quote": "hello",
                "comment_markdown": "review" if annotation_type == "comment" else "",
            },
        )
        assert response.status_code == 201
        assert response.json()["annotation_type"] == annotation_type
        created.append(response.json())

    updated = client.patch(
        f"/api/annotations/{created[0]['id']}",
        json={"base_revision": created[0]["revision"], "annotation_type": "underline", "color": "pink"},
    )
    assert updated.status_code == 200
    assert updated.json()["annotation_type"] == "underline"
    assert updated.json()["color"] == "pink"

    exported = client.get(
        f"/api/conversations/{conversation_id}/export?format=canonical_json&include_annotations=true"
    ).json()
    assert {item["annotation_type"] for item in exported["annotations"]} >= {
        "underline",
        "strikethrough",
        "comment",
    }


def test_annotation_anchor_relocates_and_marks_stale_after_message_edits(client: TestClient) -> None:
    conversation_id, message, version = _message_context(client)
    created = client.post(
        f"/api/conversations/{conversation_id}/annotations",
        json={
            "message_id": message["id"],
            "message_version_id": version["id"],
            "annotation_type": "highlight",
            "color": "green",
            "start_block_index": 0,
            "start_offset": 0,
            "end_block_index": 0,
            "end_offset": 8,
            "quote": "Original",
            "suffix": " user",
        },
    ).json()

    relocated = client.patch(
        f"/api/messages/{message['id']}",
        json={"display_text": "Prefix Original user question"},
    )
    assert relocated.status_code == 200
    annotation = client.get(f"/api/conversations/{conversation_id}/annotations").json()[0]
    assert annotation["anchor_status"] == "remapped"
    assert annotation["message_version_id"] == relocated.json()["current_version_id"]
    assert annotation["start_offset"] == 7

    removed = client.patch(
        f"/api/messages/{message['id']}",
        json={"display_text": "The quoted text was removed"},
    )
    assert removed.status_code == 200
    annotation = client.get(f"/api/conversations/{conversation_id}/annotations").json()[0]
    assert annotation["anchor_status"] == "orphaned"
    assert annotation["message_version_id"] != removed.json()["current_version_id"]


def test_reading_point_bookmarks_deduplicate_and_remap_without_claiming_missing_source(client: TestClient):
    conversation_id, message, version = _message_context(client)
    endpoint = f"/api/conversations/{conversation_id}/annotations"
    payload = {
        "annotation_type": "bookmark", "message_id": message["id"], "message_version_id": version["id"],
        "start_block_index": 0, "end_block_index": 0, "start_offset": 0, "end_offset": 8,
        "quote": "Original", "suffix": " user", "metadata": {"bookmark_kind": "reading_point"},
    }
    first = client.post(endpoint, json={**payload, "id": str(uuid.uuid4())})
    assert first.status_code == 201, first.text
    duplicate = client.post(endpoint, json={**payload, "id": str(uuid.uuid4())})
    assert duplicate.status_code == 201 and duplicate.json()["id"] == first.json()["id"]
    assert len(client.get(endpoint).json()) == 1
    changed = client.patch(f"/api/messages/{message['id']}", json={"display_text": "Prefix Original user question"})
    assert changed.status_code == 200
    mark = client.get(endpoint).json()[0]
    assert mark["anchor_status"] == "remapped" and mark["start_offset"] == 7
    assert client.patch(f"/api/messages/{message['id']}", json={"display_text": "Replacement source"}).status_code == 200
    mark = client.get(endpoint).json()[0]
    assert mark["anchor_status"] == "orphaned" and mark["quote"] == "Original"
    # A legacy whole-message bookmark still follows its own message.
    legacy = client.post(endpoint, json={"annotation_type": "bookmark", "message_id": message["id"]})
    assert legacy.status_code == 201
    assert client.patch(f"/api/messages/{message['id']}", json={"display_text": "Another source"}).status_code == 200
    assert next(row for row in client.get(endpoint).json() if row["id"] == legacy.json()["id"])["anchor_status"] == "valid"


def test_non_text_reading_points_deduplicate_only_the_same_block_offset(client: TestClient):
    conversation_id, message, version = _message_context(client)
    endpoint = f"/api/conversations/{conversation_id}/annotations"
    payload = {
        "annotation_type": "bookmark", "message_id": message["id"], "message_version_id": version["id"],
        "start_block_index": 0, "end_block_index": 0, "start_offset": None, "end_offset": None,
        "metadata": {"bookmark_kind": "reading_point", "reading_anchor": {"block_offset": 650}},
    }
    first = client.post(endpoint, json=payload)
    assert first.status_code == 201, first.text
    assert client.post(endpoint, json=payload).json()["id"] == first.json()["id"]
    payload["metadata"]["reading_anchor"]["block_offset"] = 20
    second = client.post(endpoint, json=payload)
    assert second.status_code == 201 and second.json()["id"] != first.json()["id"]
    assert len(client.get(endpoint).json()) == 2


def test_cr_v2_optional_private_entries_round_trip(client: TestClient) -> None:
    conversation_id, message, version = _message_context(client)
    client.patch(f"/api/conversations/{conversation_id}", json={"description_markdown": "private description"})
    annotation = client.post(
        f"/api/conversations/{conversation_id}/annotations",
        json={"message_id": message["id"], "annotation_type": "bookmark", "color": "pink", "comment_markdown": "private note"},
    ).json()
    notebook = client.get(f"/api/conversations/{conversation_id}/notebook").json()
    client.put(
        f"/api/conversations/{conversation_id}/notebook",
        json={
            "id": notebook["id"],
            "base_revision": notebook["revision"],
            "blocks": [{"id": str(uuid.uuid4()), "type": "annotation_reference", "annotation_id": annotation["id"]}],
        },
    )
    from test_attachment_operation_semantics import personal_round_trip

    def inspect_bundle(bundle):
        assert {"data/annotations.jsonl", "data/notebooks.jsonl"}.issubset(bundle.namelist())
        entries = [json.loads(line) for line in bundle.read("data/conversations.jsonl").splitlines()]
        assert next(row for row in entries if row["id"] == conversation_id)["description_markdown"] == "private description"

    position = client.put(f"/api/conversations/{conversation_id}/reading-position", json={
        "message_id": message["id"], "block_index": 0, "scroll_offset": 123,
        "anchor_data": {"current_version_id": version["id"]},
    })
    assert position.status_code == 200, position.text
    imported_id = personal_round_trip(client, conversation_id, inspect_bundle)
    restored = client.get(f"/api/conversations/{imported_id}/reading-position").json()["position"]
    copied = client.get(f"/api/conversations/{imported_id}/message-window").json()["items"]
    anchor = next(item for item in copied if item["id"] == restored["message_id"])
    assert anchor["id"] != message["id"] and restored["scroll_offset"] == 123
    assert restored["anchor_data"]["current_version_id"] == anchor["current_version"]["id"]
    assert client.get(f"/api/conversations/{imported_id}").json()["description_markdown"] == "private description"
    assert client.get(f"/api/conversations/{imported_id}/annotations").json()[0]["comment_markdown"] == "private note"
    assert len(client.get(f"/api/conversations/{imported_id}/notebook").json()["blocks"]) == 1


def test_offline_catalog_and_package_are_downloadable(client: TestClient, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OFFLINE_STORAGE_DIR", str(tmp_path / "offline"))
    get_settings.cache_clear()
    conversation_id, message, version = _message_context(client)

    catalog = client.get("/api/offline/catalog")
    assert catalog.status_code == 200
    catalog_payload = catalog.json()
    item = next(item for item in catalog_payload["conversations"] if item["id"] == conversation_id)
    assert item["estimated_bytes"] > 0
    assert catalog_payload["revision"]

    queued = client.post(
        "/api/offline/packages",
        json={"scope": "conversation", "conversation_id": conversation_id},
        headers={"Idempotency-Key": "offline-test-package"},
    )
    assert queued.status_code == 202
    _run_job(queued.json()["job_id"])

    task = client.get(f"/api/tasks/{queued.json()['job_id']}")
    assert task.status_code == 200
    assert task.json()["status"] == "committed"
    phase_durations = task.json()["result"]["phase_durations_ms"]
    assert "packaging_messages" in phase_durations
    assert "publishing" in phase_durations
    assert all(isinstance(value, (int, float)) and value >= 0 for value in phase_durations.values())
    package_id = queued.json()["package_id"]
    metadata = client.get(f"/api/offline/packages/{package_id}")
    assert metadata.status_code == 200
    assert metadata.json()["conversation_count"] == 1

    archive = client.get(f"/api/offline/packages/{package_id}/download")
    assert archive.status_code == 200
    assert archive.content.startswith(b"PK")
    assert Path(metadata.json()["filename"]).name == metadata.json()["filename"]
    with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
        payload = json.loads(bundle.read("package.json"))
    assert payload["format"] == "chat-reader-offline-package"
    assert payload["version"] == 3
    assert payload["asset_mode"] == "all"
    assert payload["update_mode"] == "conversation-delta"
    assert len(payload["conversations"]) == 1
    packaged_conversation = payload["conversations"][0]
    assert packaged_conversation["id"] == conversation_id
    assert packaged_conversation["messages"]
    assert packaged_conversation["messages"][0]["current_version"]
    assert packaged_conversation["messages"][0]["render_blocks"]

    unchanged = client.post(
        "/api/offline/packages",
        json={
            "scope": "conversation",
            "conversation_id": conversation_id,
            "known_revisions": {conversation_id: item["revision"]},
        },
        headers={"Idempotency-Key": "offline-test-package-unchanged"},
    )
    assert unchanged.status_code == 202
    assert unchanged.json()["estimated_bytes"] == 0
    _run_job(unchanged.json()["job_id"])
    unchanged_archive = client.get(f"/api/offline/packages/{unchanged.json()['package_id']}/download")
    with zipfile.ZipFile(io.BytesIO(unchanged_archive.content)) as bundle:
        unchanged_payload = json.loads(bundle.read("package.json"))
    assert unchanged_payload["version"] == 3
    assert unchanged_payload["conversations"] == []
    assert unchanged_payload["base_revisions"] == {conversation_id: item["revision"]}

    annotation = client.post(
        f"/api/conversations/{conversation_id}/annotations",
        json={
            "message_id": message["id"],
            "message_version_id": version["id"],
            "annotation_type": "highlight",
            "color": "yellow",
            "start_block_index": 0,
            "start_offset": 0,
            "end_block_index": 0,
            "end_offset": 1,
            "quote": "h",
        },
    )
    assert annotation.status_code == 201
    changed = client.post(
        "/api/offline/packages",
        json={
            "scope": "conversation",
            "conversation_id": conversation_id,
            "known_revisions": {conversation_id: item["revision"]},
        },
        headers={"Idempotency-Key": "offline-test-package-changed"},
    )
    assert changed.status_code == 202
    assert changed.json()["estimated_bytes"] > 0
    _run_job(changed.json()["job_id"])
    changed_archive = client.get(f"/api/offline/packages/{changed.json()['package_id']}/download")
    with zipfile.ZipFile(io.BytesIO(changed_archive.content)) as bundle:
        changed_payload = json.loads(bundle.read("package.json"))
    assert len(changed_payload["conversations"]) == 1
    assert changed_payload["conversations"][0]["offline_revision"] > item["revision"]


def test_offline_package_reports_store_level_progress(client: TestClient, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OFFLINE_STORAGE_DIR", str(tmp_path / "offline"))
    get_settings.cache_clear()
    conversation_id, _, _ = _message_context(client)
    phases: list[str] = []
    original_report = offline_packages._report

    def capture_report(callback, phase: str, progress: int, processed: int, total: int) -> None:
        phases.append(phase)
        original_report(callback, phase, progress, processed, total)

    monkeypatch.setattr(offline_packages, "_report", capture_report)
    queued = client.post(
        "/api/offline/packages",
        json={"scope": "conversation", "conversation_id": conversation_id, "include_assets": "all"},
    )
    assert queued.status_code == 202
    _run_job(queued.json()["job_id"])

    expected = [
        "packaging_messages",
        "packaging_headings",
        "packaging_search",
        "packaging_annotations",
        "packaging_metadata",
        "packaging_attachments",
        "packaging_conversations",
        "packaging_assets",
        "validating_package",
        "publishing",
    ]
    assert all(phase in phases for phase in expected)
    assert [phases.index(phase) for phase in expected] == sorted(phases.index(phase) for phase in expected)
