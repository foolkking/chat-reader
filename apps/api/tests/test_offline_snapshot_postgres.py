"""An offline package must not mix source states across concurrent edits."""
import hashlib
import json
import uuid
from zipfile import ZipFile

import pytest
from sqlalchemy import event, insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.services.editing.message_edit_service import edit_message
from app.services.offline_packages import _asset_rows, _offline_asset_query, build_offline_package, estimate_catalog_bytes
from app.services.ownership import OwnershipScope
from app.services.search.search_indexer import _attachment_rows
from test_cleanup_postgres import isolated_schema as _isolated_schema, pytestmark as _pytestmark, seed

isolated_schema = _isolated_schema
pytestmark = _pytestmark


@pytest.mark.parametrize("save_mode", ["create_version", "replace_current"])
@pytest.mark.parametrize("commit_progress", [False, True])
def test_offline_package_uses_one_source_snapshot(isolated_schema, tmp_path, monkeypatch, save_mode, commit_progress):
    engine, migrate = isolated_schema
    migrate("head")
    _, message_id = seed(engine)
    monkeypatch.setenv("OFFLINE_STORAGE_DIR", str(tmp_path / "offline"))
    get_settings.cache_clear()
    try:
        with Session(engine) as db:
            edit_message(db, message_id, "Synthetic editable source before download.")
            db.commit()
            message = db.get(Message, message_id)
            conversation_id = message.conversation_id
            conversation = db.get(Conversation, conversation_id)
            owner = conversation.owner_user_id
            before_revision = conversation.offline_revision
            before_body = db.get(MessageVersion, message.current_version_id).display_text
            before_version_id = message.current_version_id
            before_content_hash = hashlib.sha256(before_body.encode("utf-8")).hexdigest()
            job = BackgroundJob(job_type="offline_package", owner_user_id=owner)
            db.add(job)
            db.commit()
            job_id = job.id
        edited = False

        def progress(phase, percent, processed, total):
            nonlocal edited
            if phase == "packaging_messages" and not edited:
                edited = True
                if commit_progress:
                    db.commit()  # Worker progress must not reset the read snapshot.
                with Session(engine) as writer:
                    edit_message(writer, message_id, "Synthetic replacement during download.",
                        save_mode=save_mode, base_version_id=before_version_id,
                        base_content_hash=before_content_hash)
                    writer.commit()

        with Session(engine) as db:
            artifact = build_offline_package(db, job_id=job_id, package_id=uuid.uuid4(),
                scope="conversation", conversation_id=conversation_id, project_id=None,
                include_assets="none", subject_key=str(owner), ownership_scope=OwnershipScope(owner),
                progress_callback=progress)
            db.commit()
            with ZipFile(artifact.storage_uri) as package:
                exported = json.loads(package.read("package.json"))["conversations"][0]
        assert edited
        with Session(engine) as db:
            assert db.get(Conversation, conversation_id).offline_revision > before_revision
        assert exported["offline_revision"] == before_revision
        saved = next(row for row in exported["messages"] if row["id"] == str(message_id))
        assert saved["current_version"]["display_text"] == before_body
        indexed = next(row for row in exported["search_documents"] if row["message_id"] == str(message_id))
        assert indexed["plain_text"] == before_body
    finally:
        get_settings.cache_clear()


def test_first_catalog_and_asset_preflight_do_not_rescan_fresh_import_per_object(isolated_schema):
    """Use real indexes before ANALYZE. Count work, not wall time or a particular plan type."""
    engine, migrate = isolated_schema
    migrate("head")
    n, size = 1024, 8192
    conversation = Conversation(id=uuid.uuid4(), message_count=2 * n)
    cid = conversation.id
    with Session(engine) as db:
        connection = db.connection()
        connection.exec_driver_sql("SET LOCAL work_mem = '1MB'")
        # Autovacuum cannot race the first request on session-local copies.
        for model in (Message, MessageVersion, MessageVersionAttachment, Attachment, AssetObject):
            table = model.__tablename__
            connection.exec_driver_sql(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL)")
        expected = []
        for start in range(0, n, 64):
            records = {model: [] for model in (Message, MessageVersion, MessageVersionAttachment, Attachment, AssetObject)}
            for i in range(start, start + 64):
                oid, aid = uuid.uuid4(), uuid.uuid4()
                records[AssetObject].append(dict(id=oid, byte_size=size, sha256=f"{i:064x}", storage_key=f"synthetic/{i}",
                    detected_mime_type="application/octet-stream", status="available", scan_status="clean"))
                records[Attachment].append(dict(id=aid, asset_object_id=oid, conversation_id=cid,
                    original_filename=f"{i}.bin", display_name=f"{i}.bin"))
                for j, role in enumerate(("user", "assistant")):
                    mid, vid = uuid.uuid4(), uuid.uuid4()
                    records[Message].append(dict(id=mid, conversation_id=cid, current_version_id=vid,
                        role=role, order_key=f"{2 * i + j:08}"))
                    records[MessageVersion].append(dict(id=vid, message_id=mid, version_number=1, plain_text="body",
                        display_text="body", edit_type="import", content_hash="synthetic"))
                    if not j:
                        expected.append((mid, vid, aid))
                        records[MessageVersionAttachment].append(dict(message_version_id=vid, attachment_id=aid))
            for model, rows in records.items():
                db.execute(insert(model.__table__), rows)

        statements = []

        def capture(_conn, _cursor, statement, parameters, *_):
            if "asset_objects" in statement:
                statements.append((statement, parameters))

        event.listen(connection, "before_cursor_execute", capture)
        try:
            assert estimate_catalog_bytes(db, [conversation])[cid] == n * size + 2 * n * 180 + 1500
            assert sum(1 for _ in _asset_rows(db, _offline_asset_query([conversation], "all"))) == n
            assert len(statements) == 2
            assert [(r.message_id, r.message_version_id, r.attachment_id)
                    for r in _attachment_rows(db, cid)] == expected
        finally:
            event.remove(connection, "before_cursor_execute", capture)
        assert len(statements) == 3
        for sql, parameters in statements:
            plan = connection.exec_driver_sql(
                "EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) " + sql, parameters,
            ).scalar_one()[0]["Plan"]
            pending = [plan]
            while pending:
                node = pending.pop()
                pending.extend(node.get("Plans", []))
                # Both a join-filter cross product and repeated full scans are
                # regressions, even though each can be a single SQL statement.
                for metric in ("Actual Rows", "Rows Removed by Join Filter", "Rows Removed by Filter"):
                    assert node.get(metric, 0) * node["Actual Loops"] <= 16 * n, (metric, node)

        # A logical pointer to a sibling's version must not inherit its links.
        # Sharing the same physical object never grants access to another
        # conversation's attachment metadata. Exercise the partial index path too.
        first, second, third = expected[:3]
        db.query(Message).filter(Message.id == second[0]).update(
            {Message.current_version_id: first[1]}, synchronize_session=False,
        )
        foreign = uuid.uuid4()
        db.execute(insert(Attachment.__table__), [dict(id=foreign, asset_object_id=oid,
            conversation_id=uuid.uuid4(), original_filename="foreign", display_name="foreign")])
        db.execute(insert(MessageVersionAttachment.__table__), [
            dict(message_version_id=first[1], attachment_id=foreign, display_order=1),
            dict(message_version_id=first[1], attachment_id=third[2], display_order=2),
            dict(message_version_id=first[1], attachment_id=first[2], display_order=3),
        ])
        selected = _attachment_rows(db, cid).filter(Message.id.in_([second[0], first[0]]))
        assert [(r.message_id, r.message_version_id, r.attachment_id) for r in selected] == [
            first, (first[0], first[1], third[2]), first,
        ]


def test_offline_build_rejects_incomplete_versions_and_preserves_last_package(isolated_schema, tmp_path, monkeypatch):
    from sqlalchemy import select
    from app.models.offline_package_artifact import OfflinePackageArtifact
    from app.models.reading_position import ReadingPosition
    from app.services.offline_packages import OfflinePackageError
    from app.services.task_errors import public_task_error

    engine, migrate = isolated_schema
    migrate("head")
    _, target = seed(engine)
    directory = tmp_path / "offline"
    monkeypatch.setenv("OFFLINE_STORAGE_DIR", str(directory))
    get_settings.cache_clear()
    try:
        with Session(engine) as db:
            message = db.get(Message, target)
            cid, original = message.conversation_id, message.current_version_id
            owner = db.get(Conversation, cid).owner_user_id
            other = db.scalar(select(Message.current_version_id).where(
                Message.conversation_id == cid, Message.id != target,
            ))
            assert original and other and original != other
            db.add_all([
                ReadingPosition(subject_key=str(owner), conversation_id=cid, message_id=target,
                                revision=7, block_index=0, scroll_offset=123, anchor_data={"fraction": 0.25}),
                ReadingPosition(subject_key="synthetic-other-reader", conversation_id=cid,
                                scroll_offset=987, anchor_data={"private": "DO-NOT-INCLUDE"}),
            ])

            def generate():
                job = BackgroundJob(id=uuid.uuid4(), job_type="offline_package", owner_user_id=owner)
                db.add(job)
                db.commit()
                return build_offline_package(
                    db, job_id=job.id, package_id=uuid.uuid4(), scope="conversation", conversation_id=cid,
                    project_id=None, include_assets="none", subject_key=str(owner), ownership_scope=OwnershipScope(owner),
                )

            previous = generate()
            db.commit()
            saved = {path: path.read_bytes() for path in directory.rglob("*") if path.is_file()}
            assert len(saved) == 1
            for pointer in (None, other, uuid.uuid4()):
                message.current_version_id = pointer
                with pytest.raises(OfflinePackageError) as failure:
                    generate()
                assert public_task_error(str(failure.value)) == "OFFLINE_MESSAGE_INCOMPLETE"
                db.rollback()
                assert db.query(OfflinePackageArtifact).one().id == previous.id
                assert {path: path.read_bytes() for path in directory.rglob("*") if path.is_file()} == saved
            message.current_version_id = original
            rebuilt = generate()
            db.commit()
            with ZipFile(rebuilt.storage_uri) as archive:
                assert archive.testzip() is None
                raw = archive.read("package.json")
                assert b"DO-NOT-INCLUDE" not in raw
                exported, = json.loads(raw)["conversations"]
                position = exported["reading_position"]
                assert position["conversation_id"] == str(cid) and position["message_id"] == str(target)
                assert position["revision"] == 7 and position["block_index"] == 0
                assert position["scroll_offset"] == 123 and position["anchor_data"] == {"fraction": 0.25}
                messages = exported["messages"]
                row = next(row for row in messages if row["id"] == str(target))
                assert row["current_version"]["id"] == str(original)
    finally:
        get_settings.cache_clear()
