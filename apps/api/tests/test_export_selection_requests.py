"""An explicit selection must never silently become a whole conversation."""
import json
import uuid

import pytest
from sqlalchemy import event

from app.models.annotation import ConversationAnnotation, ConversationNotebook
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.heading import Heading
from app.models.message import Message
from app.services.toc.toc_builder import rebuild_headings_for_conversation
from test_import_analysis_queue import database
from test_import_preview_api import client  # noqa: F401
from test_message_editing_api import assistant_message, commit_edit_sample


@pytest.mark.parametrize("path", ["export", "exports/markdown", "exports/canjson"])
def test_query_selection_is_complete_or_rejected(client, path):
    sample = commit_edit_sample(client)
    url = f"/api/conversations/{sample['conversation_id']}/{path}"
    selected = assistant_message(sample)["id"]
    for value in ("", "  ", ",", f",{selected}", f"{selected},", f"{selected}, ,{uuid.uuid4()}"):
        assert client.get(url, params={"message_ids": value}).status_code == 400
    assert client.get(url, params=[("message_ids", str(uuid.uuid4())), ("message_ids", selected)]).status_code == 400
    assert client.get(url, params={"message_ids": f"{selected},{selected}"}).status_code == 400
    with database() as db:
        assert not db.query(ConversationEvent).filter_by(event_type="conversation_exported").count()
    assert client.get(url).status_code == 200


@pytest.mark.parametrize("background", [False, True])
def test_body_selection_rejects_empty_foreign_and_stale_ids_before_publication(client, background):
    sample = commit_edit_sample(client)
    cid = uuid.UUID(sample["conversation_id"])
    url = f"/api/conversations/{cid}/exports"
    selected = assistant_message(sample)["id"]
    with database() as db:
        other = db.query(Message).filter(Message.conversation_id == cid, Message.id != uuid.UUID(selected)).first()
        other.is_deleted = True
        deleted = str(other.id)
        db.commit()
    key = str(uuid.uuid4())

    def submit(options, **query):
        return client.post(url, json=options, params={"background": background, **query},
                           headers={"Idempotency-Key": key})

    for fmt in ("markdown_v2", "canjson_v2", "markdown_bundle", "canjson_bundle", "context_package"):
        assert submit({"format": fmt, "message_ids": []}).status_code == 422
    options = {"format": "canjson_v2", "version_scope": "all"}
    assert submit(options, message_ids=selected).status_code == 422
    assert submit({**options, "message_ids": None}).status_code == 422
    assert submit({**options, "message_ids": [selected, selected]}).status_code == 422
    for invalid in (deleted, str(uuid.uuid4())):
        assert submit({**options, "message_ids": [selected, invalid]}).status_code == 400
    with database() as db:
        assert not db.query(BackgroundJob).filter_by(job_type="conversation_export").count()
        assert not db.query(ConversationEvent).filter_by(event_type="conversation_exported").count()
    valid = {**options, "message_ids": [selected]}
    result = submit(valid)
    if background:
        assert result.status_code == 202
        assert submit(valid).json()["job_id"] == result.json()["job_id"]
        assert submit(options).status_code == 409
    else:
        assert result.status_code == 200
        rows = [json.loads(line) for line in result.content.splitlines()]
        assert rows[0]["selection"] == {"scope": "selected_messages", "message_count": 1}
        assert [row["id"] for row in rows if row["record_type"] == "message"] == [selected]


def test_legacy_history_blocks_and_late_heading_stay_with_the_selected_message(client):
    sample = commit_edit_sample(client)
    cid = uuid.UUID(sample["conversation_id"])
    message = assistant_message(sample)
    mid = uuid.UUID(message["id"])
    previous = message["current_version"]
    edited = client.patch(f"/api/messages/{mid}", json={"display_text": "# New heading\n\n```py\nprint(42)\n```"})
    assert edited.status_code == 200
    with database() as db:
        engine = db.get_bind()
        rebuild_headings_for_conversation(db, cid)
        heading = db.query(Heading).filter_by(message_id=mid).one()
        heading.heading_index = 501
        db.add(Heading(conversation_id=cid, message_id=mid, message_version_id=uuid.UUID(previous["id"]),
                       block_index=0, heading_index=500, level=1, text="Obsolete heading", slug="obsolete",
                       order_key=heading.order_key))
        db.commit()

    url = f"/api/conversations/{cid}/export"
    params = {"message_ids": str(mid), "include_versions": True}
    assert previous["display_text"] not in client.get(url).text
    block_reads = []

    def count_blocks(_conn, _cursor, sql, *_args):
        if "render_blocks" in sql.lower():
            block_reads.append(sql)

    event.listen(engine, "before_cursor_execute", count_blocks)
    try:
        full = client.get(url)
        assert full.status_code == 200 and "Original user question" in full.text
        assert len(block_reads) == 1
    finally:
        event.remove(engine, "before_cursor_execute", count_blocks)
    for path in ("export", "exports/markdown"):
        response = client.get(f"/api/conversations/{cid}/{path}", params={**params, "toc_mode": "bounded_headings"})
        assert response.status_code == 200
        assert "- New heading" in response.text and "Obsolete heading" not in response.text
        assert "print(42)" in response.text and previous["display_text"] in response.text
        assert "Original user question" not in response.text
    canonical = client.get(url, params={**params, "format": "canonical_json"}).json()
    assert [row["heading_index"] for row in canonical["toc"]] == [501]
    item, = canonical["messages"]
    assert item["id"] == str(mid)
    old, current = item["versions"]
    assert old["id"] == previous["id"] and old["blocks"][0]["plain_text"] == previous["display_text"]
    assert current == item["current_version"]
    assert [block["block_type"] for block in current["blocks"]] == ["heading", "code"]


def test_notebook_references_respect_selection_and_annotation_opt_in_in_all_formats(client):
    sample = commit_edit_sample(client)
    cid = uuid.UUID(sample["conversation_id"])
    mid = uuid.UUID(assistant_message(sample)["id"])
    with database() as db:
        owner = str(db.get(Conversation, cid).owner_user_id)
        other = db.query(Message).filter(Message.conversation_id == cid, Message.id != mid).one()
        blocks = [{"id": "notes", "type": "markdown", "markdown": "Kept notes"}]
        for quote, target, subject, deleted in (
            ("Kept quote", mid, owner, False), ("Outside quote", other.id, owner, False),
            ("Deleted quote", mid, owner, True), ("Private quote", mid, "other-owner", False),
        ):
            aid = uuid.uuid4()
            db.add(ConversationAnnotation(id=aid, conversation_id=cid, subject_key=subject,
                                          message_id=target, quote=quote, is_deleted=deleted))
            blocks.append({"id": str(uuid.uuid4()), "type": "annotation_reference", "annotation_id": str(aid)})
        blocks.append({"type": "annotation_reference", "annotation_id": "invalid"})
        db.add(ConversationNotebook(conversation_id=cid, subject_key=owner, blocks=blocks))
        db.commit()

    for path, fmt in (("export", "markdown"), ("exports/markdown", "markdown_v2"),
                      ("export", "canonical_json"), ("exports/canjson", "canjson_v2")):
        for enabled in (True, False):
            params = {"message_ids": str(mid), "include_annotations": enabled, "include_notebook": True}
            if path == "export":
                params["format"] = fmt
            response = client.get(f"/api/conversations/{cid}/{path}", params=params)
            assert response.status_code == 200
            assert "Kept notes" in response.text
            assert not any(text in response.text for text in ["Private quote", "Deleted quote", "Outside quote"])
            if fmt.startswith("markdown"):
                assert response.text.count("Kept quote") == (2 if enabled else 0)
            else:
                notebook = (response.json()["notebook"] if path == "export" else
                            next(row for row in map(json.loads, response.content.splitlines()) if row["record_type"] == "notebook"))
                assert notebook["blocks"] == blocks[:2 if enabled else 1]


def test_direct_routes_refuse_incomplete_versions_without_recording_success(client):
    sample = commit_edit_sample(client)
    cid = uuid.UUID(sample["conversation_id"])
    url = f"/api/conversations/{cid}"
    with database() as db:
        target = db.get(Message, uuid.UUID(assistant_message(sample)["id"]))
        target.current_version_id = db.query(Message.current_version_id).filter(
            Message.conversation_id == cid, Message.id != target.id,
        ).first()[0]
        db.commit()
    responses = [
        client.get(f"{url}/export", params={"format": "markdown"}),
        client.get(f"{url}/export", params={"format": "canonical_json"}),
        client.get(f"{url}/exports/markdown"),
        client.get(f"{url}/exports/canjson"),
        client.post(f"{url}/exports", json={"format": "canjson_v2", "compression": "gzip"}),
        client.post(f"{url}/exports", json={"format": "markdown_v2"}),
    ]
    for response in responses:
        assert response.status_code == 409
        assert response.json()["detail"] == "EXPORT_MESSAGE_INCOMPLETE"
        assert "content-disposition" not in response.headers
    with database() as db:
        assert db.query(ConversationEvent).filter_by(event_type="conversation_exported").count() == 0
