"""Two real executors: Context commits while an index transaction is in flight."""
import os
import time
import uuid

import pytest
from sqlalchemy import text

from app.models.background_job import BackgroundJob
from app.models.export_artifact import ExportArtifact
from app.services import worker_supervisor as supervisor
from app.services.background_jobs import queue_conversation_derived_rebuild
from app.services.ownership import OwnershipScope
from test_attachment_bundle_postgres import bundle_state, isolated_schema  # noqa: F401
from test_attachment_bundle import queue

pytestmark = pytest.mark.skipif(os.environ.get('SETTINGS_POSTGRES_INTEGRATION') != '1', reason='requires disposable PostgreSQL')


def test_edit_queue_does_not_upgrade_against_active_index_deletion_fence(bundle_state):
    info = bundle_state
    cid = info['sources'][0]
    with info['factory']() as indexing, info['factory']() as editing:
        indexing.execute(text('SELECT id FROM conversations WHERE id=:id FOR KEY SHARE'), {'id': cid})
        editing.execute(text('SET LOCAL lock_timeout=1500'))
        editing.execute(text("UPDATE conversations SET display_title='Synthetic edited' WHERE id=:id"), {'id': cid})
        job = queue_conversation_derived_rebuild(editing, conversation_id=cid,
            idempotency_key='edit-while-indexing', rebuild_versions=False,
            message_ids=[info['messages'][0]], ownership_scope=OwnershipScope(info['owners'][0]))
        assert job.status == 'queued'
        editing.commit()
        # The worker may finish its statistics update after the edit releases
        # its writer lock; neither side needed a FOR UPDATE lock upgrade.
        indexing.execute(text('UPDATE conversations SET turn_count=turn_count WHERE id=:id'), {'id': cid})
        indexing.commit()


def test_context_serialization_commits_before_active_index_finishes(bundle_state, monkeypatch):
    info = bundle_state
    factory = info['factory']
    engine = factory.kw['bind']
    monkeypatch.setenv('DATABASE_URL', engine.url.render_as_string(hide_password=False))
    monkeypatch.setattr(supervisor, 'engine', engine)
    with factory() as db:
        index = queue_conversation_derived_rebuild(db, conversation_id=info['sources'][0], rebuild_versions=False,
            ownership_scope=OwnershipScope(info['owners'][0]), message_ids=[info['messages'][0]], idempotency_key='synthetic-index')
        index_id = index.id
        db.execute(text('CREATE FUNCTION gate_index() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_advisory_xact_lock(731207); RETURN NEW; END $$'))
        db.execute(text('CREATE TRIGGER gate_index BEFORE INSERT ON search_documents FOR EACH ROW EXECUTE FUNCTION gate_index()'))
        db.commit()
    export_id = queue(info, 'context_package')
    children = []
    gate = engine.connect()
    try:
        gate.execute(text('SELECT pg_advisory_lock(731207)')); gate.commit()
        with factory() as db:
            primary = supervisor.claim(db)
            assert primary[1] == index_id
        first = supervisor.spawn(*primary); children.append(first)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            with engine.connect() as check:
                waiting = check.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event='advisory' AND query ILIKE '%INSERT INTO search_documents%'"))
            if waiting:
                break
            assert first.poll() is None, 'Index executor exited before the instrumented write'
            time.sleep(.1)
        assert waiting, 'No actual index transaction reached the barrier'
        with factory() as db:
            assert db.get(BackgroundJob, index_id).phase == 'rebuilding_indexes'
            secondary = supervisor.claim(db, partner=primary[2])
            assert secondary and secondary[1] == export_id
        second = supervisor.spawn(*secondary); children.append(second)
        assert second.wait(timeout=45) == 0
        with factory() as db:
            assert db.get(BackgroundJob, index_id).status == 'processing'
            exported = db.get(BackgroundJob, export_id)
            assert exported.status == 'committed', exported.error_message
            assert db.query(ExportArtifact).filter_by(job_id=export_id).count() == 1
            exported_at = exported.completed_at
        gate.execute(text('SELECT pg_advisory_unlock(731207)')); gate.commit()
        assert first.wait(timeout=45) == 0
        with factory() as db:
            indexed = db.get(BackgroundJob, index_id)
            assert indexed.status == 'committed', indexed.error_message
            assert indexed.started_at < exported_at < indexed.completed_at
            print('Real child overlap, index start / export commit / index commit:', indexed.started_at.isoformat(), exported_at.isoformat(), indexed.completed_at.isoformat())
    finally:
        gate.execute(text('SELECT pg_advisory_unlock_all()')); gate.commit(); gate.close()
        for child in children:
            if child.poll() is None:
                child.terminate(); child.wait(timeout=5)


def test_long_history_full_vs_single_message_indexes(bundle_state):
    """Synthetic 920-message comparison, not a production timing claim."""
    from app.models.message import Message
    from app.models.message_version import MessageVersion
    from app.models.render_block import RenderBlock
    from app.models.heading import Heading
    from app.models.search_document import SearchDocument
    from app.services.canonical.block_builder import build_basic_render_blocks
    from app.services.derived_rebuild import rebuild_conversation_derived_data
    factory = bundle_state['factory']
    cid = bundle_state['sources'][0]
    body = '# Synthetic heading\n\n' + 'synthetic words ' * 900 + '\n\n## Synthetic detail\n\n```py\nprint(1)\n```'
    blocks = build_basic_render_blocks(body)
    with factory() as db:
        start = db.query(Message).filter_by(conversation_id=cid).count()
        for i in range(start, 920):
            mid, vid = uuid.uuid4(), uuid.uuid4()
            db.add(Message(id=mid, conversation_id=cid, role='assistant' if i % 2 else 'user',
                order_key=f'{i:08d}', char_count=len(body), block_count=len(blocks)))
            db.flush()
            db.add(MessageVersion(id=vid, message_id=mid, version_number=1, display_text=body, plain_text=body, content_hash=f'{i:064x}', edit_type='manual'))
            db.flush()
            db.get(Message, mid).current_version_id = vid
            db.add_all([RenderBlock(message_version_id=vid, block_index=n, block_type=b.block_type,
                plain_text=b.plain_text, data=b.data, char_count=b.char_count,
                collapsed_by_default=b.collapsed_by_default, render_priority=b.render_priority) for n, b in enumerate(blocks)])
        db.commit()
        full_start = time.perf_counter()
        full = rebuild_conversation_derived_data(db, cid, rebuild_versions=False)
        db.commit()
        full_seconds = time.perf_counter() - full_start
        untouched = {h.id for h in db.query(Heading).filter(Heading.conversation_id == cid, Heading.message_id != mid)}
        documents = {d.id for d in db.query(SearchDocument).filter(SearchDocument.conversation_id == cid, SearchDocument.message_id != mid)}
        local_start = time.perf_counter()
        local = rebuild_conversation_derived_data(db, cid, rebuild_versions=False, message_ids=[mid])
        db.commit()
        local_seconds = time.perf_counter() - local_start
        assert full.indexed_messages == 920 and local.indexed_messages == 1
        assert untouched == {h.id for h in db.query(Heading).filter(Heading.conversation_id == cid, Heading.message_id != mid)}
        assert documents == {d.id for d in db.query(SearchDocument).filter(SearchDocument.conversation_id == cid, SearchDocument.message_id != mid)}
        print('Synthetic 920 messages; full/index-one seconds:', round(full_seconds, 3), round(local_seconds, 3),
              '; stage ms:', full.stage_ms, local.stage_ms, '; unrelated heading/doc identities retained:', len(untouched), len(documents))
