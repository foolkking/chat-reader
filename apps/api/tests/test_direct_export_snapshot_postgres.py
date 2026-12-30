"""Concurrent commits must not change an already preparing direct download."""
import gzip
import hashlib
import json
import os
import uuid
from contextlib import closing

import pytest
from sqlalchemy import create_engine, event, func, insert, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.routes.exports import direct_export_response
from app.models.annotation import ConversationNotebook
from app.models.attachment import Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.user import User
from app.schemas.export import ExportOptions
from app.services.exporting import export_service
from test_import_profile_postgres import isolated_schema as _isolated_schema

isolated_schema = _isolated_schema
pytestmark = pytest.mark.skipif(
    os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
    reason="requires disposable PostgreSQL",
)


def add_message(db, conversation_id, index, body):
    message = Message(conversation_id=conversation_id, role="user", order_key=f"{index:06}")
    db.add(message)
    db.flush()
    version = MessageVersion(message_id=message.id, version_number=1, plain_text=body,
                             display_text=body, edit_type="manual", content_hash=hashlib.sha256(body.encode()).hexdigest())
    db.add(version)
    db.flush()
    message.current_version_id = version.id
    return message


def test_authorized_direct_export_uses_one_policy_snapshot_and_only_resolves_referenced_names(isolated_schema):
    from app.models.support_request import UserLimitOverride
    from app.services.exporting.prepared_export import prepare_direct_export
    from app.services.feature_policies import get_feature_policy
    from app.services.ownership import OwnershipScope

    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        user = User()
        db.add(user)
        db.flush()
        owner = user.id
        conversation = Conversation(owner_user_id=owner, title="Synthetic", display_title="Synthetic",
                                    source_type="manual", source_profile="test", parser_version="test",
                                    description_markdown="omitted" * 200_000)
        db.add(conversation)
        db.flush()
        cid = conversation.id
        get_feature_policy(db).maximum_bundle_expanded_mb = 0
        db.add(UserLimitOverride(user_id=owner, bundle_expanded_mb=1))
        add_message(db, cid, 1, "Synthetic text")
        attachment = Attachment(conversation_id=cid, original_filename="a.txt", display_name="附件甲.txt")
        db.add(attachment)
        db.flush()
        aid = attachment.id
        db.commit()

    def export(**kwargs):
        with Session(engine) as db:
            options = ExportOptions(format="markdown_v2", message_ids=[], **kwargs)
            result = prepare_direct_export(db, cid, options, scope=OwnershipScope(owner))
            with closing(result.content):
                data = b"".join(result.content).decode()
            db.commit()
        return data

    with Session(engine) as db:
        for fmt in ("markdown_v2", "canjson_v2"):
            options = ExportOptions(format=fmt, message_ids=[])
            with pytest.raises(export_service.ExportError) as denied:
                prepare_direct_export(db, cid, options, scope=OwnershipScope(uuid.uuid4()))
            assert denied.value.status_code == 404
    with pytest.raises(export_service.ExportError) as oversized:
        export(include_description=True)
    assert oversized.value.status_code == 413

    statements = []

    def capture(_conn, _cursor, sql, *_):
        if sql.startswith("SELECT"):
            statements.append(sql)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        data = export()
        assert "Synthetic text" in data and "message_count: 1\n" in data
        assert len(statements) == 2  # authorized header with live count, then a single bounded batch
        assert sum("FROM conversations " in sql for sql in statements) == 1
        assert not any("description_markdown" in sql or "FROM attachments" in sql for sql in statements)
        with Session(engine) as db:
            add_message(db, cid, 2, f"[file](cr-asset://{aid})\n" * 12)
            db.commit()
        statements.clear()
        assert export().count("附件甲.txt") == 12
        assert sum("FROM attachments" in sql for sql in statements) == 1
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    with Session(engine) as db:
        assert db.query(ConversationEvent).filter_by(conversation_id=cid).count() == 2
        db.get(UserLimitOverride, owner).bundle_expanded_mb = None
        db.commit()
    assert "omitted" * 200_000 in export(include_description=True)


@pytest.mark.parametrize("format,compression", [
    ("markdown", "none"), ("markdown_v2", "none"), ("canjson_v2", "none"),
    ("canjson_v2", "gzip"), ("canonical_json", "none"),
])
def test_concurrent_edit_delete_insert_and_notes_keep_one_snapshot(isolated_schema, monkeypatch, format, compression):
    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        owner = User(normalized_email="snapshot@example.test")
        db.add(owner)
        db.flush()
        conversation = Conversation(owner_user_id=owner.id, title="Before title", display_title="Before title",
                                    source_type="manual", source_profile="test", parser_version="test", message_count=105)
        db.add(conversation)
        db.flush()
        messages = [add_message(db, conversation.id, index, f"BEFORE-{index:03}: " + "synthetic " * 1400) for index in range(105)]
        notebook = ConversationNotebook(conversation_id=conversation.id, subject_key=str(owner.id),
                                        title="Before notebook", blocks=[{"type": "markdown", "markdown": "BEFORE-NOTES"}])
        db.add(notebook)
        db.commit()
        conversation_id, edited_id, deleted_id, notebook_id = conversation.id, messages[-1].id, messages[-2].id, notebook.id
        reordered_id = messages[0].id

    changed = False
    iterator_name = {
        "canonical_json": "_iter_message_payloads", "markdown": "_iter_legacy_message_rows",
    }.get(format, "_current_message_batches")
    original = getattr(export_service, iterator_name)

    def with_concurrent_commit(*args, **kwargs):
        nonlocal changed
        for batch in original(*args, **kwargs):
            yield batch
            if changed:
                continue
            changed = True
            with Session(engine) as editor:
                edited = editor.get(Message, edited_id)
                replacement = MessageVersion(message_id=edited.id, version_number=2, plain_text="AFTER-EDIT",
                    display_text="AFTER-EDIT", edit_type="manual", content_hash=hashlib.sha256(b"AFTER-EDIT").hexdigest())
                editor.add(replacement)
                editor.flush()
                edited.current_version_id = replacement.id
                editor.get(Message, deleted_id).is_deleted = True
                editor.get(Message, reordered_id).order_key = "000200"
                add_message(editor, conversation_id, 106, "AFTER-INSERT")
                editor.get(Conversation, conversation_id).display_title = "AFTER-TITLE"
                editor.get(ConversationNotebook, notebook_id).blocks = [{"type": "markdown", "markdown": "AFTER-NOTES"}]
                editor.commit()

    monkeypatch.setattr(export_service, iterator_name, with_concurrent_commit)
    reads = []
    for name in ("_get_conversation", "_message_count"):
        def observe(*args, fn=getattr(export_service, name), **kwargs):
            reads.append(fn.__name__)
            return fn(*args, **kwargs)
        monkeypatch.setattr(export_service, name, observe)
    options = ExportOptions(format=format, message_ids=[], include_notebook=True, compression=compression)
    reader_engine = create_engine(engine.url, pool_size=1, max_overflow=0, pool_timeout=0.5)
    try:
        with Session(reader_engine) as db:
            # One pool slot must suffice even after the route's ownership lookup.
            db.get(Conversation, conversation_id)
            response = direct_export_response(db, conversation_id, options)
            assert changed
            if format in ("markdown_v2", "canjson_v2"):
                assert reads == ["_get_conversation", "_message_count"]
            assert reader_engine.pool.checkedout() == 0, "Slow download retains a database snapshot"
            chunks = list(response.content)
            assert chunks and max(map(len, chunks)) <= 64 * 1024
            assert response.content.stream.closed
    finally:
        reader_engine.dispose()
    body = b"".join(chunks)
    assert int(response.headers["content-length"]) == len(body)
    if compression == "gzip":
        body = gzip.decompress(body)
    assert b"Before title" in body and b"BEFORE-NOTES" in body
    assert b"AFTER-" not in body
    for index in range(105):
        assert f"BEFORE-{index:03}:".encode() in body
    if format == "canjson_v2":
        records = [json.loads(line) for line in body.splitlines()]
        assert records[0]["selection"]["message_count"] == records[-1]["message_count"] == 105
        assert sum(row["record_type"] == "message" for row in records) == 105
    if format == "canonical_json":
        result = json.loads(body)
        assert result["conversation"]["message_count"] == len(result["messages"]) == 105
    with Session(engine) as db:
        assert db.get(Conversation, conversation_id).display_title == "AFTER-TITLE"
        assert db.get(Message, deleted_id).is_deleted
        assert db.get(Message, reordered_id).order_key == "000200"
        assert db.get(ConversationNotebook, notebook_id).blocks[0]["markdown"] == "AFTER-NOTES"
        event = db.scalar(select(ConversationEvent).where(ConversationEvent.conversation_id == conversation_id))
        assert event.payload["message_count"] == 105


def test_canjson_full_attachment_cursor_bounds_work_and_restores_snapshot(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    cid, count = uuid.uuid4(), 1024
    options = ExportOptions(format="canjson_v2", message_ids=[], compression="gzip")
    models = (Message, MessageVersion, Attachment, MessageVersionAttachment)
    expected = []
    with engine.connect() as connection:
        # Keep autovacuum out of the first-export race while retaining real indexes.
        for model in models:
            table = model.__tablename__
            connection.exec_driver_sql(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL)")
        for start in range(0, 2 * count, 128):
            batch = {model: [] for model in models}
            for i in range(start, start + 128):
                mid, vid = uuid.uuid4(), uuid.uuid4()
                batch[Message].append(dict(id=mid, conversation_id=cid, role="user",
                                           current_version_id=vid, order_key=f"{i:06}"))
                batch[MessageVersion].append(dict(id=vid, message_id=mid, version_number=1,
                    plain_text="body", display_text="body", edit_type="import", content_hash="test"))
                if i % 2 == 0:
                    aid = uuid.uuid4()
                    batch[Attachment].append(dict(id=aid, conversation_id=cid,
                                                  original_filename="a.txt", display_name="a.txt"))
                    batch[MessageVersionAttachment].append(dict(message_version_id=vid, attachment_id=aid))
                    expected.append((vid, mid, aid))
            for model, rows in batch.items():
                connection.execute(insert(model.__table__), rows)
        connection.commit()
        expected.sort()

        for analyze in ((), (Attachment,), (Message, MessageVersion, MessageVersionAttachment)):
            for model in analyze:
                connection.exec_driver_sql(f"ANALYZE pg_temp.{model.__tablename__}")
            connection.commit()
            plans = []

            def capture(conn, cursor, sql, params, *_):
                if not sql.lstrip().startswith("SELECT") or "message_version_attachments" not in sql:
                    return
                assert cursor.name
                assert conn.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
                assert float(conn.exec_driver_sql("SHOW cursor_tuple_fraction").scalar_one()) == 1
                # Plain EXPLAIN SELECT can miss a startup-cost plan chosen at DECLARE.
                plans.append(conn.exec_driver_sql(
                    "EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) DECLARE probe CURSOR FOR " + sql, params,
                ).scalar_one()[0]["Plan"])

            with Session(bind=connection) as db:
                db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                connection.exec_driver_sql("SET LOCAL work_mem = '1MB'")
                connection.exec_driver_sql("SET LOCAL cursor_tuple_fraction = 0.1")
                event.listen(connection, "before_cursor_execute", capture)
                try:
                    actual = [(link.message_version_id, mid, link.attachment_id)
                              for link, mid in export_service._attachment_links(db, cid, options, "owner")]
                finally:
                    event.remove(connection, "before_cursor_execute", capture)
                assert actual == expected
                assert connection.exec_driver_sql("SHOW cursor_tuple_fraction").scalar_one() == "0.1"
                assert len(plans) == 1
                while plans:
                    node = plans.pop()
                    plans.extend(node.get("Plans", []))
                    for metric in ("Actual Rows", "Rows Removed by Join Filter", "Rows Removed by Filter"):
                        assert node.get(metric, 0) * node["Actual Loops"] <= 16 * count, (metric, node)
                connection.exec_driver_sql("SET LOCAL cursor_tuple_fraction = 0.37")
                with closing(export_service._attachment_links(db, cid, options, "owner")) as links:
                    next(links)
                    assert connection.exec_driver_sql("SHOW cursor_tuple_fraction").scalar_one() == "0.37"
                assert connection.exec_driver_sql("SHOW cursor_tuple_fraction").scalar_one() == "0.37"


def test_canjson_cursor_declaration_error_preserves_original_and_outer_transaction(isolated_schema, monkeypatch):
    engine, _ = isolated_schema
    options = ExportOptions(format="canjson_v2", message_ids=[])
    monkeypatch.setattr(export_service, "_attachment_link_statement",
                        lambda *_: select(func.missing_canjson_test_function()))
    with Session(engine) as db:
        connection = db.connection()
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        connection.exec_driver_sql("SET LOCAL cursor_tuple_fraction = 0.37")
        with pytest.raises(DBAPIError) as error:
            next(export_service._attachment_links(db, uuid.uuid4(), options, "owner"))
        assert error.value.orig.sqlstate == "42883"  # undefined_function, not in_failed_sql_transaction
        assert connection.exec_driver_sql("SHOW cursor_tuple_fraction").scalar_one() == "0.37"
        assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"


def test_scoped_exports_require_current_versions_only_in_the_requested_range(isolated_schema):
    from app.services.exporting.prepared_export import prepare_direct_export
    from app.services.ownership import OwnershipScope

    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        user = User()
        db.add(user)
        db.flush()
        scope = OwnershipScope(user.id)
        conversation = Conversation(owner_user_id=user.id, title="Synthetic", display_title="Synthetic",
                                    source_type="manual", source_profile="test", parser_version="test")
        db.add(conversation)
        db.flush()
        cid = conversation.id
        first = add_message(db, cid, 0, "FIRST-BODY")
        second = add_message(db, cid, 1, "SECOND-BODY")
        original = second.current_version_id
        first_id = first.id
        # Simulate committed data corruption, not an uncommitted concurrent edit.
        for pointer in (None, uuid.uuid4(), first.current_version_id):
            second.current_version_id = pointer
            db.commit()
            for fmt in ("markdown_v2", "canjson_v2", "markdown", "canonical_json"):
                with pytest.raises(export_service.ExportError, match="^EXPORT_MESSAGE_INCOMPLETE$") as failure:
                    prepare_direct_export(db, cid, ExportOptions(format=fmt, message_ids=[]), scope=scope)
                assert failure.value.status_code == 409
                assert db.query(ConversationEvent).count() == 0
                part = prepare_direct_export(db, cid, ExportOptions(format=fmt, message_ids=[first_id]), scope=scope)
                with closing(part.content):
                    body = b"".join(part.content)
                assert part.message_count == 1 and b"FIRST-BODY" in body and b"SECOND-BODY" not in body
                db.rollback()
        second.current_version_id = original
        db.commit()
        full = prepare_direct_export(db, cid, ExportOptions(format="markdown_v2", message_ids=[]), scope=scope)
        with closing(full.content):
            body = b"".join(full.content)
        assert full.message_count == 2 and body.index(b"FIRST-BODY") < body.index(b"SECOND-BODY")
