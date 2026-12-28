"""Real merge publication, including PostgreSQL FTS and the transaction boundary."""
import uuid

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.attachment import Attachment, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.heading import Heading
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.models.render_block import RenderBlock
from app.models.search_document import SearchDocument
from app.services import background_jobs
from app.services.editing.message_edit_service import MessageEditError, edit_message, merge_conversations
from app.services.import_pipeline.canonical_draft import content_hash, normalize_text
from app.services.ownership import LEGACY_OWNER_USER_ID
from app.services.projects.project_service import archive_project
from test_import_profile_postgres import isolated_schema, pytestmark  # noqa: F401


def sources(db, sizes, *, rich=False):
    ids = []
    offset = 0
    for part, size in enumerate(sizes):
        c = Conversation(owner_user_id=LEGACY_OWNER_USER_ID, title="Synthetic", display_title="Synthetic",
                         source_type="test", source_profile="test", parser_version="test", message_count=size)
        db.add(c)
        db.flush()
        ids.append(c.id)
        heading_number = 0
        for index in range(size):
            m = Message(conversation_id=c.id, role=("user", "assistant")[index % 2], order_key=f"{index:06}")
            db.add(m)
            db.flush()
            body = f"marker{part}x{index} " + ("synthetic paragraph for the search index. " * 60)
            v = MessageVersion(message_id=m.id, version_number=1, plain_text=body, display_text=body,
                               edit_type="import", content_hash=f"{part}-{index}")
            db.add(v)
            db.flush()
            m.current_version_id = v.id
            if rich:
                # Synthetic text; production counts only, never a corpus export.
                n = offset + index
                for i in range(3 + (n < 443)):  # 3,005 headings across both sources.
                    title = f"Section {index}.{i}"
                    db.add(Heading(conversation_id=c.id, message_id=m.id, message_version_id=v.id,
                                   heading_index=heading_number, level=2, block_index=i, text=title,
                                   slug=f"section-{heading_number}", order_key=m.order_key))
                    heading_number += 1
                for i in range(2 + (n < 145)):  # 1,853 searchable code blocks.
                    db.add(RenderBlock(message_version_id=v.id, block_index=5 + i, block_type="code",
                                       plain_text=f"code{n}x{i}", data={"language": "text"}))
        db.flush()
        offset += size
    db.commit()
    return ids


def test_854_message_job_indexes_once_with_measured_checkpoints(isolated_schema, monkeypatch):
    engine, migrate = isolated_schema
    migrate("head")
    factory = sessionmaker(engine)
    with factory() as db:
        ids = sources(db, (760, 94), rich=True)
        job = background_jobs.queue_conversation_merge(db, conversation_ids=ids, title="Synthetic merged",
                                                      project_id=None, idempotency_key=str(uuid.uuid4()))
        job_id = job.id
        # 0.1.14 retained the failed request, its sources and no target receipt.
        job.status = job.phase = "failed"
        job.progress, job.processed_items = 88, 854
        job.error_message = "TASK_STALLED"
        db.commit()
        assert background_jobs.retry_background_job(job).id == job_id
        db.commit()
        assert background_jobs.claim_next_job(db, job_type="conversation_merge") == job_id
        db.commit()

    sweeps, counts = [], []

    def inspect(conn, cursor, statement, params, ctx, many):
        sql = " ".join(statement.lower().split())
        if sql.startswith("update search_documents") and "to_tsvector" in sql and "document_type" not in sql and "where id" not in sql:
            sweeps.append(True)

    def progress(signature=None, **_):
        if signature and signature[0] == "search" and len(signature) == 5:
            if len(counts) == 1:
                # The task's progress is visible across connections, but its
                # unfinished target must never be available as a conversation.
                with factory() as observer:
                    item = observer.get(BackgroundJob, job_id)
                    assert item.status == "processing" and item.result["indexed_documents"] == counts[0]
                    assert observer.scalar(select(func.count(Conversation.id))) == 2
            counts.append(signature[-1])

    event.listen(engine, "before_cursor_execute", inspect)
    monkeypatch.setattr(background_jobs, "business_progress", progress)
    try:
        background_jobs.process_background_job(job_id, session_factory=factory)
    finally:
        event.remove(engine, "before_cursor_execute", inspect)
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        assert job.status == "committed", job.error_message
        target = uuid.UUID(job.result["conversation_id"])
        assert background_jobs.retry_background_job(job).status == "committed"
        assert db.scalar(select(func.count(Conversation.id))) == 3
        assert job.result["message_count"] == 854
        assert [db.get(Conversation, cid).message_count for cid in ids] == [760, 94]
        assert db.scalar(select(func.count(Message.id)).where(Message.conversation_id == target)) == 854
        rows, null_vectors, ends = db.execute(text("""
            SELECT count(*), count(*) FILTER (WHERE search_tsv IS NULL),
                   count(*) FILTER (WHERE search_tsv @@ to_tsquery('simple','marker0x0 | marker1x93'))
            FROM search_documents WHERE conversation_id=:cid AND document_type='message'
        """), {"cid": target}).one()
        assert (rows, null_vectors, ends) == (854, 0, 2)
        kinds = dict(db.execute(text("SELECT document_type, count(*) FROM search_documents "
                                     "WHERE conversation_id=:cid AND search_tsv IS NOT NULL GROUP BY 1"),
                                {"cid": target}).all())
        assert kinds == {"conversation": 1, "message": 854, "heading": 3005, "code": 1853}
    assert not sweeps, "A second conversation-wide write repeats work on already indexed rows"
    assert len(counts) > 2 and counts == sorted(set(counts)) and counts[-1] == 5713


def test_cancel_between_index_batches_rolls_back_target_and_leaves_sources(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        ids = sources(db, (37, 38))
        class Stop(Exception):
            pass
        observed = []

        def stop(count):
            observed.append(count)
            raise Stop

        try:
            merge_conversations(db, ids, index_progress=stop)
        except Stop:
            db.rollback()
        else:
            raise AssertionError("did not stop at a completed search batch")
        assert 0 < observed[0] < 76
    with Session(engine) as db:
        assert set(db.scalars(select(Conversation.id))) == set(ids)
        assert db.scalar(select(func.count(Message.id))) == 75
        assert db.scalar(select(func.count(SearchDocument.id))) == 0


def test_queued_merge_rechecks_archived_source_and_retries_same_receipt(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    factory = sessionmaker(engine)
    with factory() as db:
        ids = sources(db, (1, 2))
        options = dict(conversation_ids=ids, title="Synthetic", project_id=None, idempotency_key="same")
        job_id = background_jobs.queue_conversation_merge(db, **options).id
        db.commit()
        db.get(Conversation, ids[-1]).status = "archived"
        db.commit()
        assert background_jobs.claim_next_job(db, job_type="conversation_merge") == job_id
        db.commit()
    background_jobs.process_background_job(job_id, session_factory=factory)
    with factory() as db:
        original = background_jobs.queue_conversation_merge(db, **options)
        assert original.id == job_id and original.status == "failed"
        assert set(db.scalars(select(Conversation.id))) == set(ids)
        assert db.scalar(select(func.count(ConversationEvent.id))) == 0
        db.get(Conversation, ids[-1]).status = "active"
        assert background_jobs.retry_background_job(original).id == job_id
        db.commit()
        assert background_jobs.claim_next_job(db, job_type="conversation_merge") == job_id
        db.commit()
    background_jobs.process_background_job(job_id, session_factory=factory)
    with factory() as db:
        replay = background_jobs.queue_conversation_merge(db, **options)
        assert replay.id == job_id and replay.status == "committed"
        assert replay.result["message_count"] == 3
        assert db.scalar(select(func.count(Conversation.id))) == 3
        assert db.scalar(select(func.count(BackgroundJob.id))) == 1


def test_changed_source_or_archived_project_prevents_publication(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        ids = sources(db, (1, 1))
        project_id = uuid.uuid4()
        db.add(Project(id=project_id, name="Merge target", owner_user_id=LEGACY_OWNER_USER_ID))
        db.commit()
        message_id = db.scalar(select(Message.id).where(Message.conversation_id == ids[0]))

        def change_during_copy(phase, *_):
            if phase != "publishing":
                return
            with Session(engine) as other:
                other.execute(text("SET LOCAL lock_timeout = '2s'"))
                if change == "edit":
                    edit_message(other, message_id, "Committed elsewhere")
                else:
                    archive_project(other, other.get(Project, project_id))
                other.commit()

        for change, expected in (("edit", 409), ("archive", 404)):
            with pytest.raises(MessageEditError) as error:
                merge_conversations(db, ids, project_id=project_id, progress_callback=change_during_copy)
            assert error.value.status_code == expected
            db.rollback()
            assert set(db.scalars(select(Conversation.id))) == set(ids)
            assert db.scalar(select(func.count(ProjectConversation.id))) == 0
            assert db.scalar(select(func.count(ConversationEvent.id)).where(
                ConversationEvent.event_type.like("conversation_merged%"),
            )) == 0
            assert set(db.scalars(select(SearchDocument.conversation_id))).issubset(ids)
        assert db.get(Project, project_id).is_archived
        assert db.get(MessageVersion, db.get(Message, message_id).current_version_id).display_text == "Committed elsewhere"


def test_many_same_title_sources_preserve_order_and_batch_attachment_recovery(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    count = 205
    with Session(engine) as db:
        ids = sources(db, [1] * count)[::-1]
        versions = dict(db.execute(select(Message.conversation_id, Message.current_version_id)).all())
        # Bounded imports can have text with '<' and no inline block JSON.
        # Its projection lookup must also be batched.
        db.query(MessageVersion).update({
            MessageVersion.display_text: MessageVersion.display_text + "1 < 2",
            MessageVersion.plain_text: MessageVersion.plain_text + "1 < 2",
        })
        attachments = {cid: uuid.uuid4() for cid in ids}
        db.add_all([Attachment(id=aid, conversation_id=cid, original_filename="same.txt",
                               display_name="same.txt") for cid, aid in attachments.items()])
        db.flush()
        db.add_all([MessageVersionAttachment(message_version_id=versions[cid], attachment_id=aid,
                                             occurrence_key=str(cid)) for cid, aid in attachments.items()])
        db.commit()
        selects = []

        def observe(_conn, _cursor, statement, *_):
            if statement.lstrip().upper().startswith("SELECT"):
                selects.append(1)

        event.listen(engine, "before_cursor_execute", observe)
        try:
            merged = merge_conversations(db, ids).conversation
            target_id = merged.id
            db.commit()
        finally:
            event.remove(engine, "before_cursor_execute", observe)
        assert len(selects) < count, "Merge started reading individual sources or versions again"
        rows = db.execute(
            select(MessageVersion.plain_text, MessageVersionAttachment.occurrence_key, Attachment.source_attachment_id)
            .select_from(Message)
            .join(MessageVersion, MessageVersion.id == Message.current_version_id)
            .join(MessageVersionAttachment, MessageVersionAttachment.message_version_id == MessageVersion.id)
            .join(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
            .where(Message.conversation_id == target_id, Attachment.conversation_id == target_id)
            .order_by(Message.order_key)
        ).all()
        assert [row.occurrence_key for row in rows] == [str(cid) for cid in ids]
        assert [row.source_attachment_id for row in rows] == [str(attachments[cid]) for cid in ids]
        expected = [normalize_text(f"marker{i}x0 " + "synthetic paragraph for the search index. " * 60 + "1 < 2")
                    for i in reversed(range(count))]
        assert [row.plain_text for row in rows] == expected
        assert merged.first_user_message == expected[0]
        assert merged.content_hash == content_hash("\n".join(expected))
        assert db.scalar(select(func.count(ConversationEvent.id)).where(
            ConversationEvent.event_type == "conversation_merged_into",
        )) == count
