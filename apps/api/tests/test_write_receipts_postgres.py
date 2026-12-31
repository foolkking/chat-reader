"""The response must describe the committed write even if another device wins next."""
from contextlib import contextmanager
from types import SimpleNamespace
import uuid

from fastapi import HTTPException
import pytest
import sqlalchemy as sa
from starlette.requests import Request

from app.api.routes import messages, reading
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.project import Project
from app.models.reading_position import ReadingPosition
from app.models.recent_item import RecentItem
from app.models.user import User
from app.schemas.editing import (
    MessageEditRequest, MessageMergeRequest, MessageSplitRequest,
    MessageTaskToggleRequest, MessageVersionSelectRequest,
)
from app.schemas.reading import ReadingPositionUpsert, RecentItemCreate
from test_import_profile_postgres import isolated_schema, pytestmark  # noqa: F401
from test_message_markdown_copy_postgres import prepare


@pytest.fixture
def account(isolated_schema, monkeypatch, tmp_path):
    engine, migrate = isolated_schema
    migrate("head")
    factory, case = prepare(engine, monkeypatch, tmp_path)
    return factory, Request({"type": "http"}), uuid.UUID(case["conversation"]), uuid.UUID(case["message"]), case


@contextmanager
def committed_write(factory, next_write=None):
    with factory() as db:
        commits = []

        @sa.event.listens_for(db, "after_commit")
        def on_commit(_):
            commits.append(True)
            if next_write:
                with factory() as other:
                    next_write(other)

        yield db
        assert commits == [True]
        assert not db.in_transaction(), "response opened another transaction after commit"


def test_position_keeps_its_own_anchor_and_revision_across_the_next_write(account):
    factory, request, cid, mid, _ = account

    def write(db, offset):
        return reading.put_position(cid, ReadingPositionUpsert(
            message_id=mid, block_index=0, scroll_offset=offset,
            anchor_data={"progress": offset, "offset": offset},
        ), request, db)

    with committed_write(factory, lambda other: write(other, 23)) as db:
        first = write(db, 11)
        assert (first.revision, first.scroll_offset, first.message_id, first.block_index) == (1, 11, mid, 0)
        assert first.anchor_data == {"progress": 11, "offset": 11}
    with committed_write(factory) as db:
        duplicate = write(db, 23)
        assert (duplicate.id, duplicate.revision, duplicate.scroll_offset) == (first.id, 2, 23)
    with factory() as db:
        assert db.query(ReadingPosition).one().revision == 2
        assert db.query(RecentItem).one().context == {"block_index": 0, "progress": 23}


def test_recent_keeps_its_own_context_summary_and_open_count(account):
    factory, request, cid, mid, _ = account

    def write(db, progress):
        return reading.record_recent(cid, request, RecentItemCreate(
            last_message_id=mid, context={"progress": progress},
        ), db)

    with committed_write(factory, lambda other: write(other, 60)) as db:
        first = write(db, 25)
        assert first.open_count == 1 and first.context == {"progress": 25}
        assert first.conversation.reading_progress == 25 and first.last_message_id == mid
        assert first.last_opened_at == first.conversation.last_read_at
    with factory() as db:
        recent = db.query(RecentItem).one()
        assert (recent.open_count, recent.context) == (2, {"progress": 60})


def test_preloaded_recent_is_refreshed_after_acquiring_the_conversation_lock(account):
    factory, request, cid, _, _ = account
    with factory() as db:
        reading.record_recent(cid, request, db=db)
    with committed_write(factory) as db:
        old = db.get(Conversation, cid)
        assert old.recent_item.open_count == 1
        with factory() as other:
            reading.record_recent(cid, request, RecentItemCreate(context={"progress": 29}), other)
        third = reading.record_recent(cid, request, RecentItemCreate(context={"detail": "third"}), db)
        assert third.open_count == 3 and third.context == {"progress": 29, "detail": "third"}
        assert third.conversation.reading_progress == 29
    with factory() as db:
        assert db.query(RecentItem).one().open_count == 3


def test_unavailable_project_cannot_replace_the_recent_project_or_advance_progress(account):
    factory, request, cid, _, _ = account
    with factory() as db:
        foreign = User(normalized_email="other-reader@example.test")
        db.add(foreign)
        db.flush()
        mine = Project(owner_user_id=db.get(Conversation, cid).owner_user_id, name="Owned")
        other = Project(owner_user_id=foreign.id, name="Foreign")
        db.add_all([mine, other])
        db.flush()
        owned_id, foreign_id = mine.id, other.id
        db.commit()
    with committed_write(factory) as db:
        saved = reading.record_recent(cid, request, RecentItemCreate(project_id=owned_id, context={"progress": 25}), db)
        assert saved.project_id == owned_id
    for project_id in (foreign_id, uuid.uuid4()):
        with factory() as db:
            with pytest.raises(HTTPException) as error:
                reading.record_recent(cid, request, RecentItemCreate(project_id=project_id, context={"progress": 50}), db)
            assert error.value.status_code == 404
    with factory() as db:
        recent = db.query(RecentItem).one()
        assert (recent.project_id, recent.context, recent.open_count) == (owned_id, {"progress": 25}, 1)
        assert db.get(Project, owned_id).last_read_at is not None
        assert db.get(Project, foreign_id).last_read_at is None


def test_attachment_metadata_queries_do_not_grow_per_asset_or_duplicate(account):
    factory, request, _, mid, case = account

    def save(names):
        body = "\n\n".join(f"[{i}](cr-asset://{case[name]})" for i, name in enumerate(names))
        reads = []
        with committed_write(factory) as db:
            @sa.event.listens_for(db, "do_orm_execute")
            def observe(execution):
                if execution.is_relationship_load and execution.lazy_loaded_from is not None:
                    reads.append(execution.lazy_loaded_from.class_.__name__)

            result = messages.update_message(mid, MessageEditRequest(content_markdown=body), request, db)
            assert result.conversation_attachment_summary == {"total": 3, "used": len(set(names)), "missing": 0}
            assert [link.attachment.asset_object.sha256 for link in result.attachment_occurrences] == [
                case[name + "_sha"] for name in names
            ]
            assert result.render_blocks == result.message.render_blocks
            assert all(link.message_version_id == result.current_version_id for link in result.attachment_occurrences)
        return reads

    single = save(["file"])
    many = save(["file", "raster", "svg", "file"])
    assert single.count("Attachment") == many.count("Attachment") == 0


def test_edit_does_not_mix_versions_blocks_or_assets_with_a_later_save(account):
    factory, request, cid, mid, case = account
    body = f"First\n\n![image](cr-asset://{case['raster']})"
    payload = MessageEditRequest(content_markdown=body, operation_id=uuid.uuid4())
    later = []

    def second(other):
        later.append(messages.update_message(mid, MessageEditRequest(content_markdown="Second"), request, other))

    with committed_write(factory, second) as db:
        first = messages.update_message(mid, payload, request, db)
        assert first.current_version_id == first.message.current_version.id == first.message_version.id
        assert first.previous_version_id == uuid.UUID(case["version"])
        assert first.message.current_version.display_text == body
        assert first.render_blocks == first.message.render_blocks and first.render_blocks
        assert [link.attachment.id for link in first.attachment_occurrences] == [uuid.UUID(case["raster"])]
        assert first.derived_status == "queued" and first.derived_job_id
        assert first.conversation_revision < later[0].conversation_revision
    with factory() as db:
        replay = messages.update_message(mid, payload, request, db)
        assert (replay.current_version_id, replay.conversation_revision) == (
            first.current_version_id, first.conversation_revision,
        )
        assert db.get(Message, mid).current_version_id == later[0].current_version_id
        assert db.get(Conversation, cid).offline_revision == later[0].conversation_revision
        assert db.query(MessageVersion).filter_by(message_id=mid).count() == 3
        assert db.get(BackgroundJob, first.derived_job_id) is not None


def test_selected_version_can_be_deleted_by_a_later_writer_without_breaking_response(account):
    factory, request, _, mid, case = account
    with factory() as db:
        saved = messages.update_message(mid, MessageEditRequest(content_markdown="Saved"), request, db)
    initial = uuid.UUID(case["version"])

    def select(db, version):
        return messages.select_message_version_endpoint(mid, MessageVersionSelectRequest(version_id=version), request, db)

    with factory() as db:
        select(db, initial)

    def remove(other):
        select(other, initial)
        deleted = messages.delete_message_version_endpoint(mid, saved.current_version_id, request, other)
        assert deleted.current_version_id == initial

    with committed_write(factory, remove) as db:
        result = select(db, saved.current_version_id)
        assert result.message.current_version.id == saved.current_version_id
        assert result.message_version.display_text == "Saved"
    with factory() as db:
        assert db.get(MessageVersion, saved.current_version_id) is None
        assert db.get(Message, mid).current_version_id == initial


def test_task_version_and_soft_delete_receipts_are_complete_before_session_expiry(account):
    factory, request, _, mid, _ = account
    body = "- [ ] Check state"
    with committed_write(factory) as db:
        saved = messages.update_message(mid, MessageEditRequest(content_markdown=body), request, db)
    with committed_write(factory) as db:
        task = next(iter(messages.extract_markdown_tasks(body)))
        toggled = messages.toggle_message_task(mid, task.task_key, MessageTaskToggleRequest(
            base_version_id=saved.current_version_id, checked=True,
        ), request, db)
        assert toggled.current_version_id == saved.current_version_id
        assert toggled.message.current_version.display_text == "- [x] Check state"
    with committed_write(factory) as db:
        another = messages.update_message(mid, MessageEditRequest(content_markdown="Other"), request, db)
    with committed_write(factory) as db:
        restored = messages.restore_message_version_endpoint(mid, toggled.current_version_id, request, db=db)
        assert restored.message_version.display_text == toggled.message_version.display_text
        assert restored.previous_version_id == another.current_version_id
    with committed_write(factory) as db:
        removed = messages.delete_message_version_endpoint(mid, another.current_version_id, request, db)
        assert removed.message.current_version.id == restored.current_version_id
        assert removed.deleted_version_id == another.current_version_id
    with committed_write(factory) as db:
        deleted = messages.delete_message_endpoint(mid, request, removed.conversation_revision, db)
        assert deleted.deleted and deleted.message.id == mid
    with committed_write(factory) as db:
        undone = messages.restore_deleted_message_endpoint(mid, request, deleted.conversation_revision, db)
        assert not undone.deleted and undone.conversation_revision > deleted.conversation_revision
        assert undone.message.current_version.id == restored.current_version_id


def test_split_and_merge_return_the_exact_created_versions_without_reopening_a_transaction(account):
    factory, request, cid, mid, _ = account
    with factory() as db:
        messages.update_message(mid, MessageEditRequest(content_markdown="Alpha\n\nBeta"), request, db)
    with committed_write(factory) as db:
        parts = messages.split_message_endpoint(mid, MessageSplitRequest(split_offset=5), request, db)
        assert parts.conversation_id == cid and parts.original_message_id == mid
    with factory() as db:
        assert db.get(Message, mid).current_version_id == parts.original_version_id
        assert db.get(Message, parts.new_message_id).current_version_id == parts.new_version_id
    with committed_write(factory) as db:
        merged = messages.merge_messages_endpoint(MessageMergeRequest(
            message_ids=[mid, parts.new_message_id],
        ), request, db)
        assert merged.survivor_message_id == mid and merged.conversation_id == cid
    with factory() as db:
        assert db.get(Message, mid).current_version_id == merged.current_version_id
        assert db.get(MessageVersion, merged.current_version_id).version_number == merged.version_number


@pytest.mark.parametrize("kind", ["position", "recent", "edit"])
def test_failed_commit_and_foreign_scope_cannot_publish_a_write(account, kind):
    factory, request, cid, mid, case = account
    operation = uuid.uuid4()

    def write(db):
        if kind == "position":
            return reading.put_position(cid, ReadingPositionUpsert(scroll_offset=1), request, db)
        if kind == "recent":
            return reading.record_recent(cid, request, db=db)
        return messages.update_message(mid, MessageEditRequest(content_markdown="Must roll back",
                                                               operation_id=operation), request, db)

    with factory() as db:
        @sa.event.listens_for(db, "before_commit")
        def fail(session):
            session.flush()
            session.execute(sa.text("SELECT 1/0"))

        with pytest.raises(sa.exc.DataError):
            write(db)
    request.state.auth = SimpleNamespace(user_id=uuid.uuid4())
    with factory() as db:
        with pytest.raises(HTTPException) as error:
            write(db)
        assert error.value.status_code == 404
    with factory() as db:
        assert not db.query(ReadingPosition).count() and not db.query(RecentItem).count()
        assert db.get(Message, mid).current_version_id == uuid.UUID(case["version"])
        assert db.get(ConversationEvent, operation) is None
        assert not db.query(BackgroundJob).count()
