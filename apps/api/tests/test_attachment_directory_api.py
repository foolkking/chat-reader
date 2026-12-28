import uuid

from fastapi.testclient import TestClient
from sqlalchemy import event

from app.core.database import get_db
from app.core.config import get_settings
from app.main import app
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.models.user import User
from test_attachment_upload_api import _conversation_with_message, _create_session, _upload
from test_import_analysis_queue import database
from test_import_preview_api import client  # noqa: F401


def test_attachment_directory_lists_owned_files_and_current_usage(client: TestClient, tmp_path) -> None:
    get_settings.cache_clear()
    conversation_id, message = _conversation_with_message(client)
    session = _create_session(client, conversation_id)
    item = _upload(client, session["id"], "directory-note.md", b"directory body")
    finalized = client.post(
        f"/api/conversations/{conversation_id}/attachments",
        json={"upload_item_ids": [item["id"]]},
    )
    assert finalized.status_code == 201, finalized.text
    attachment_id = finalized.json()["items"][0]["id"]

    placed = client.patch(
        f"/api/messages/{message['id']}",
        json={
            "content_markdown": message["current_version"]["display_text"]
            + f"\n\n[Directory note](cr-asset://{attachment_id})",
            "base_version_id": message["current_version"]["id"],
        },
    )
    assert placed.status_code == 200, placed.text

    response = client.get("/api/attachments/directory", params={"q": "directory-note"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 1
    assert payload["has_more"] is False
    item_payload = payload["items"][0]
    assert item_payload["id"] == attachment_id
    assert item_payload["conversation_id"] == conversation_id
    assert item_payload["conversation_display_title"]
    assert item_payload["is_used"] is True
    assert item_payload["current_occurrence_count"] == 1
    assert item_payload["occurrence_count"] >= 1

    unused = client.get("/api/attachments/directory", params={"used": "unused"})
    assert unused.status_code == 200
    assert attachment_id not in {row["id"] for row in unused.json()["items"]}

    by_mime = client.get("/api/attachments/directory", params={"mime_type": "text/markdown"})
    assert by_mime.status_code == 200
    assert attachment_id in {row["id"] for row in by_mime.json()["items"]}


def test_directory_scopes_project_names_filters_and_usage_to_the_owning_conversation(client):
    cid, _ = _conversation_with_message(client)
    session = _create_session(client, cid)
    item = _upload(client, session["id"], "scope.md")
    result = client.post(f"/api/conversations/{cid}/attachments", json={"upload_item_ids": [item["id"]]})
    assert result.status_code == 201
    aid = result.json()["items"][0]["id"]
    _, other_message = _conversation_with_message(client)
    project_id = uuid.uuid4()
    with database() as db:
        conversation = db.get(Conversation, uuid.UUID(cid))
        owner_id = conversation.owner_user_id
        other = User(role="USER", status="ACTIVE")
        db.add(other)
        db.flush()
        db.add(Project(id=project_id, owner_user_id=other.id, name="Other account private project"))
        db.flush()
        # Simulate stale links from a previous restore. Both referenced rows
        # exist, but neither belongs to the attachment's conversation.
        link = db.query(ProjectConversation).filter_by(conversation_id=conversation.id).one_or_none()
        if link:
            link.project_id = project_id
        else:
            db.add(ProjectConversation(project_id=project_id, conversation_id=conversation.id))
        db.add(MessageVersionAttachment(attachment_id=uuid.UUID(aid),
                                       message_version_id=uuid.UUID(other_message["current_version"]["id"])))
        db.commit()

    def directory(**params):
        response = client.get("/api/attachments/directory", params={"q": "scope.md", **params})
        assert response.status_code == 200
        return response.json()

    row, = directory()["items"]
    assert row["id"] == aid
    assert row["project_id"] is None and row["project_name"] is None
    assert directory(project_id=str(project_id))["total"] == 0
    assert row["is_used"] is False
    assert row["occurrence_count"] == row["current_occurrence_count"] == row["message_count"] == 0
    assert directory(used="used")["total"] == 0
    assert directory(used="unused")["total"] == 1
    with database() as db:
        project = db.get(Project, project_id)
        project.owner_user_id = owner_id
        project.name = "My project"
        db.commit()
    row, = directory(project_id=str(project_id))["items"]
    assert row["project_id"] == str(project_id) and row["project_name"] == "My project"


def test_directory_filters_treat_filename_punctuation_as_literal(client):
    cid, _ = _conversation_with_message(client)
    session = _create_session(client, cid)
    items = [_upload(client, session["id"], name, name.encode()) for name in ("test_1.md", "test-1.md", "100%.md")]
    result = client.post(f"/api/conversations/{cid}/attachments", json={"upload_item_ids": [i["id"] for i in items]})
    assert result.status_code == 201
    for term, filename in (("TEST_1", "test_1.md"), ("%", "100%.md")):
        response = client.get("/api/attachments/directory", params={"q": term})
        assert response.status_code == 200
        assert [row["original_filename"] for row in response.json()["items"]] == [filename]


def test_conversation_attachment_list_loads_asset_objects_in_one_batch(client: TestClient) -> None:
    conversation_id, _ = _conversation_with_message(client)
    generator = app.dependency_overrides[get_db]()
    db = next(generator)
    try:
        engine = db.get_bind()
        assets = [
            AssetObject(
                id=uuid.uuid4(),
                sha256=f"{index:064x}",
                byte_size=index + 1,
                detected_mime_type="application/octet-stream",
                detected_extension="bin",
                storage_backend="local",
                storage_key=f"objects/{index:02x}/{index:032x}",
                scan_status="scanner_disabled",
                status="available",
            )
            for index in range(12)
        ]
        db.add_all(assets)
        db.flush()
        db.add_all([
            Attachment(
                conversation_id=uuid.UUID(conversation_id),
                asset_object_id=asset.id,
                original_filename=f"synthetic-{index}.bin",
                display_name=f"Synthetic {index}",
                detected_mime_type="application/octet-stream",
                status="available",
                scan_status="scanner_disabled",
                source_type="test",
                resolution_status="resolved",
            )
            for index, asset in enumerate(assets)
        ])
        db.commit()
    finally:
        db.close()
        generator.close()

    asset_queries = []

    def observe_assets(_connection, _cursor, statement, _parameters, _context, _many):
        if "FROM asset_objects" in statement:
            asset_queries.append(statement)

    event.listen(engine, "before_cursor_execute", observe_assets)
    try:
        response = client.get(f"/api/conversations/{conversation_id}/attachments")
    finally:
        event.remove(engine, "before_cursor_execute", observe_assets)

    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == 12
    assert len(asset_queries) == 1, "Asset metadata must be batched, not loaded once per attachment."
