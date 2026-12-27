"""A selected page keeps its order and provenance without an ORM read per message."""
from collections import Counter
import json
import os
import uuid

import pytest
from sqlalchemy import event

from app.core import auth_middleware
from app.models.append_item import AppendItem
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.heading import Heading
from app.models.search_document import SearchDocument
from app.models.source_message_ref import SourceMessageRef
from app.services.search.search_indexer import rebuild_search_and_toc_for_conversation
from test_append_existing_conversation import ready
from test_append_ranges_postgres import rows
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_reader_extension import auth_client, paired  # noqa: F401
from test_selective_append import contents, endpoint, review, run, stage, target
from test_selective_append_postgres import pg_client  # noqa: F401


def append_client(request):
    if os.environ.get("SETTINGS_POSTGRES_INTEGRATION") == "1":
        return request.getfixturevalue("pg_client")
    return request.getfixturevalue("paired")[0], auth_middleware.SessionLocal


def test_selected_short_and_oversized_messages_use_bounded_writes_and_reads(request):
    client, factory = append_client(request)
    source, destination = target(client), target(client)
    count = 124
    messages = rows(count)
    messages[60] = ("user", "长正文⚡" * 5000)
    original = contents(destination)
    upload, fields = stage(client, source, messages)
    stats = {"inserts": 0, "version_reads": 0}

    def observe(_conn, _cursor, statement, *_):
        sql = " ".join(statement.lower().split())
        stats["inserts"] += int(sql.startswith("insert into messages "))
        stats["version_reads"] += int("from message_versions where message_versions.id =" in sql)

    def commit(iid, body):
        approval = review(client, iid, body)
        assert (approval["add"], approval["skip"]) == (count, 0)
        approved = {**body, "receipt": approval["receipt"]}
        assert client.post(endpoint(iid, "confirm"), json=approved).status_code == 202
        stats.update(inserts=0, version_reads=0)
        engine = factory.kw["bind"]
        event.listen(engine, "before_cursor_execute", observe)
        try:
            run(iid)
        finally:
            event.remove(engine, "before_cursor_execute", observe)
        assert 0 < stats["inserts"] < count // 4
        replay = client.post(endpoint(iid, "confirm"), json=approved)
        assert replay.status_code == 200 and replay.json()["result"]["added"] == count

    commit(upload, {**fields, "ranges": [[0, count]], "selected_count": count})
    before = contents(source)
    assert len(before) == count + 2
    staged, meta = ready(client, destination, source)
    selection = {"target": destination, "edition": meta["edition"], "volume": 0,
                 "ranges": [[2, count + 2]], "selected_count": count}
    commit(staged, selection)
    assert stats["version_reads"] == 1
    copied = contents(destination)
    assert copied[:2] == original and contents(source) == before
    assert len(copied) == count + 2 and len({row.order_key for row in copied}) == count + 2
    assert [row[3] for row in copied[3:-1]] == [body for _, body in messages[1:-1]]
    assert copied[2][3].startswith("Synthetic ranged row 0 ")
    assert copied[-1][3].startswith(f"Synthetic ranged row {count - 1} ")
    with factory() as db:
        destination_id = uuid.UUID(destination)
        assert db.get(Conversation, destination_id).turn_count == count // 2 + 1
        assert db.query(AppendItem).filter_by(conversation_id=destination_id).count() == count
        assert db.query(SourceMessageRef).filter_by(source_profile="native_conversation_append_v1").count() == count
        assert db.query(Attachment).count() == 2 and db.query(AssetObject).count() == 1
        assert db.query(MessageVersionAttachment).count() == 4
    duplicate, meta = ready(client, destination, source)
    again = review(client, duplicate, {**selection, "edition": meta["edition"]})
    assert (again["add"], again["skip"]) == (0, count)


def test_successive_suffixes_match_full_heading_search_and_navigation(request):
    client, factory = append_client(request)
    cid = target(client)
    conversation = uuid.UUID(cid)
    messages = [
        ("user", "Question A"),
        ("assistant", "# Repeated\n\n## 🔥\n\n```python\nprint('first')\n```"),
        ("user", "Question B [report](assets/report.csv)"),
        ("assistant", "# Repeated\n\n## heading-1\n\n" + "长正文" * 3200),
        ("user", "Question C"),
        ("assistant", "## Repeated\n\n```text\nsecond\n```\n\n## 🔥"),
    ]

    def snapshot(db):
        headings = [(h.message_id, h.message_version_id, h.render_block_id, h.heading_index,
                     h.order_key, h.block_index, h.text, h.slug, h.level)
                    for h in db.query(Heading).filter_by(conversation_id=conversation).order_by(Heading.heading_index)]
        documents = Counter((d.message_id, d.message_version_id, d.document_type, d.role, d.title,
                             d.plain_text, d.search_text, d.order_key, d.turn_index,
                             json.dumps(d.metadata_, sort_keys=True))
                            for d in db.query(SearchDocument).filter_by(conversation_id=conversation))
        return headings, documents

    retained = set()
    for start in range(0, len(messages), 2):
        iid, fields = stage(client, cid, messages)
        choice = {**fields, "ranges": [[start, start + 2]], "selected_count": 2}
        approval = review(client, iid, choice)
        assert approval["add"] == 2
        assert client.post(endpoint(iid, "confirm"), json={**choice, "receipt": approval["receipt"]}).status_code == 202
        run(iid)
        with factory() as db:
            before = snapshot(db)
            assert len(before[0]) == start + 2
            current = {h.id for h in db.query(Heading).filter_by(conversation_id=conversation)}
            assert retained <= current
            retained = current
            if start == 4:
                assert [h[7] for h in before[0]] == [
                    "repeated", "heading-1", "repeated-2", "heading-1-2", "repeated-3", "heading-5"]
                assert {"attachment", "code", "heading", "message"} <= {row[2] for row in before[1]}
            rebuild_search_and_toc_for_conversation(db, conversation)
            assert snapshot(db) == before
            db.rollback()


@pytest.mark.parametrize("gap", ["heading", "message", "code", "attachment", "vector"])
def test_append_recovers_partial_index_without_moving_the_reading_anchor(request, gap):
    client, factory = append_client(request)
    created = client.post("/api/conversations", json={
        "title": "Append index fixture", "messages": [
            {"role": "user", "content_markdown": "Firsteverquestion"},
            {"role": "assistant", "content_markdown": "# Repeated\n\n## Earlier\n\n```python\nprint('before')\n```"},
        ],
    })
    assert created.status_code == 201, created.text
    cid = created.json()["conversation"]["id"]
    key = uuid.UUID(cid)
    path = f"/api/conversations/{cid}"

    messages = [("user", "Second question [report](assets/report.csv)"), ("assistant", "# Repeated\n\nanswer"),
                ("user", "Later question"), ("assistant", "# Repeated\n\nnew answer")]

    def add(start):
        iid, fields = stage(client, cid, messages)
        body = {**fields, "indexes": [start, start + 1]}
        approved = review(client, iid, body)
        assert approved["add"] == 2
        confirmed = {**body, "receipt": approved["receipt"]}
        assert client.post(endpoint(iid, "confirm"), json=confirmed).status_code == 202
        run(iid)
        receipt = client.post(endpoint(iid, "confirm"), json=confirmed)
        assert receipt.status_code == 200 and receipt.json()["result"]["added"] == 2

    add(0)
    anchor = client.get(path + "/toc").json()["items"][0]
    assert client.put(path + "/reading-position", json={
        "message_id": anchor["message_id"], "block_index": anchor["block_index"],
        "scroll_offset": 17, "anchor_data": {"turn_index": 0},
    }).status_code == 200
    position = client.get(path + "/reading-position").json()
    with factory() as db:
        assert db.get(Conversation, key).first_user_message.startswith("Firsteverquestion")
        docs = db.query(SearchDocument).filter_by(conversation_id=key)
        assert "Firsteverquestion" in docs.filter_by(document_type="conversation").one().search_text
        if gap == "heading":
            db.delete(db.get(Heading, uuid.UUID(anchor["id"])))
        elif gap == "vector" and db.get_bind().dialect.name == "postgresql":
            docs.filter_by(document_type="message").first().search_tsv = None
        else:
            db.delete(docs.filter_by(document_type="heading" if gap == "vector" else gap).first())
        db.commit()

    add(2)
    assert client.get(path + "/reading-position").json() == position
    toc = client.get(path + "/toc").json()["items"]
    assert [item["slug"] for item in toc] == ["repeated", "earlier", "repeated-2", "repeated-3"]
    for item in toc:
        locator = {k: item[k] for k in ("message_id", "message_version_id", "render_block_id", "block_index")}
        located = client.post(path + "/resolve-locator", json=locator).json()
        assert located["status"] == "EXACT" and all(located[k] == v for k, v in locator.items())
        turn = client.get(path + "/reader-turn", params={"anchor_message_id": item["message_id"]}).json()
        message = next(row for row in turn["items"] if row["id"] == item["message_id"])
        assert item["text"] in message["current_version"]["display_text"]

    def projection(db):
        return Counter((d.document_type, d.message_id, d.message_version_id, d.order_key, d.turn_index,
                        d.plain_text, d.search_text, d.search_tsv, json.dumps(d.metadata_, sort_keys=True))
                       for d in db.query(SearchDocument).filter_by(conversation_id=key))

    with factory() as db:
        current = projection(db)
        rebuild_search_and_toc_for_conversation(db, key)
        assert projection(db) == current
        db.rollback()


def test_first_question_updates_the_search_summary_of_a_standalone_answer(paired):
    from test_append_create import project, selection

    client, device, _ = paired
    iid, body = selection(client, device, project(client))
    body["receipt"] = review(client, iid, body)["receipt"]
    assert client.post(endpoint(iid, "confirm"), json=body).status_code == 202
    run(iid)
    cid = client.post(endpoint(iid, "confirm"), json=body).json()["result"]["target"]
    key = uuid.UUID(cid)
    with auth_middleware.SessionLocal() as db:
        assert not db.get(Conversation, key).first_user_message
    from test_reader_extension import ROWS
    iid, fields = stage(client, cid, ROWS + [("user", "New question"),
                                          ("assistant", "# Next heading\n\n```\n\n```")])
    body = {**fields, "indexes": [len(ROWS), len(ROWS) + 1]}
    approval = review(client, iid, body)
    assert approval["add"] == 2 and approval["skip"] == 0
    body["receipt"] = approval["receipt"]
    assert client.post(endpoint(iid, "confirm"), json=body).status_code == 202
    run(iid)
    assert len(contents(cid)) == 3
    with auth_middleware.SessionLocal() as db:
        assert db.get(Conversation, key).first_user_message.startswith("New question")
        docs = db.query(SearchDocument).filter_by(conversation_id=key, document_type="conversation")
        before = docs.one().search_text
        assert "New question" in before
        rebuild_search_and_toc_for_conversation(db, key)
        assert docs.one().search_text == before
