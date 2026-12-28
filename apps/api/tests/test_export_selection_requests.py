"""An explicit selection must never silently become a whole conversation."""
import json
import uuid

import pytest

from app.models.background_job import BackgroundJob
from app.models.conversation_event import ConversationEvent
from app.models.message import Message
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
