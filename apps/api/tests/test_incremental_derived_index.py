"""Local edits must not replace unrelated bodies, headings or search documents."""
import uuid

import pytest

from sqlalchemy import event

from app.core.database import get_db
from app.main import app
from app.models.background_job import BackgroundJob
from app.models.heading import Heading
from app.models.message import Message
from app.models.search_document import SearchDocument
from app.services.background_jobs import claim_next_job, process_background_job
from app.services.search.search_indexer import rebuild_search_and_toc_for_conversation
from test_import_preview_api import client  # noqa: F401


def sample(client, size=6):
    from app.services.editing.message_edit_service import insert_manual_messages
    contents = [{'role': 'user' if i % 2 == 0 else 'assistant',
                 'content_markdown': f'# Repeated\n\nSynthetic {i}\n\n## Detail {i}\n\n```py\nprint({i})\n```'}
                for i in range(size)]
    response = client.post('/api/conversations', json={
        'title': 'Synthetic incremental index',
        'messages': contents[:2],
    })
    assert response.status_code == 201, response.text
    created = response.json()
    with session() as db:
        for item in contents[2:]:
            result = insert_manual_messages(db, conversation_id=uuid.UUID(created['conversation']['id']),
                anchor_message_id=uuid.UUID(created['messages'][-1]['id']), position='after', mode='single',
                messages=[(item['role'], item['content_markdown'])])
            created['messages'].append({'id': str(result.messages[0].id)})
        rebuild_search_and_toc_for_conversation(db, uuid.UUID(created['conversation']['id']))
        db.commit()
    return created


def session():
    return next(app.dependency_overrides[get_db]())


@pytest.mark.parametrize('missing', [None, uuid.UUID(int=999)])
def test_stats_never_silently_omit_missing_current_version(client, missing):
    from app.models.conversation import Conversation
    from app.services.editing.message_edit_service import refresh_conversation_stats, MessageEditError
    created = sample(client, 2)
    cid = uuid.UUID(created['conversation']['id'])
    with session() as db:
        conversation = db.get(Conversation, cid)
        before = conversation.message_count, conversation.content_hash
        db.get(Message, uuid.UUID(created['messages'][0]['id'])).current_version_id = missing
        with pytest.raises(MessageEditError, match='[Vv]ersion'):
            refresh_conversation_stats(db, cid)
        assert (conversation.message_count, conversation.content_hash) == before


def test_symbol_heading_after_empty_legacy_block_retains_full_builder_slug(client):
    from app.models.render_block import RenderBlock
    created = sample(client, 2)
    cid = uuid.UUID(created['conversation']['id'])
    first, last = [uuid.UUID(item['id']) for item in created['messages']]
    with session() as db:
        db.add(RenderBlock(message_version_id=db.get(Message, first).current_version_id, block_index=99,
            block_type='heading', plain_text='', data={'level': 2, 'title': ''}, char_count=0))
        db.add(RenderBlock(message_version_id=db.get(Message, last).current_version_id, block_index=99,
            block_type='heading', plain_text='🔥', data={'level': 2, 'title': '🔥'}, char_count=1))
        db.flush()
        rebuild_search_and_toc_for_conversation(db, cid)
        expected = [(h.text, h.slug, h.heading_index) for h in db.query(Heading).filter_by(conversation_id=cid).order_by(Heading.heading_index)]
        rebuild_search_and_toc_for_conversation(db, cid, message_ids=[last])
        assert expected == [(h.text, h.slug, h.heading_index) for h in db.query(Heading).filter_by(conversation_id=cid).order_by(Heading.heading_index)]


def run_queue():
    with session() as db:
        jid = claim_next_job(db, job_type='conversation_derived_rebuild')
        assert jid
        db.commit()
    process_background_job(jid, session_factory=session)
    with session() as db:
        job = db.get(BackgroundJob, jid)
        assert job.status == 'committed', job.error_message
        return dict(job.result)


def snapshot(db, cid, excluded=()):
    return (
        {(h.message_id, h.block_index): (h.id, h.text, h.slug, h.heading_index)
         for h in db.query(Heading).filter_by(conversation_id=cid) if h.message_id not in excluded},
        {(d.message_id, d.document_type, (d.metadata_ or {}).get('block_index')): d.id
         for d in db.query(SearchDocument).filter_by(conversation_id=cid)
         if d.message_id and d.message_id not in excluded},
    )


def test_edit_reuses_other_messages_and_matches_full_reference(client):
    created = sample(client)
    cid = uuid.UUID(created['conversation']['id'])
    mid = uuid.UUID(created['messages'][1]['id'])
    with session() as db:
        before = snapshot(db, cid, (mid,))
    assert client.patch(f'/api/messages/{mid}', json={'display_text': '# Repeated\n\nChanged'}).status_code == 200
    result = run_queue()
    with session() as db:
        after = snapshot(db, cid, (mid,))
        assert {k: v[0] for k, v in before[0].items()} == {k: v[0] for k, v in after[0].items()}
        assert before[1] == after[1]
        actual = [(h.message_id, h.text, h.slug, h.heading_index) for h in db.query(Heading)
                  .filter_by(conversation_id=cid).order_by(Heading.heading_index)]
        rebuild_search_and_toc_for_conversation(db, cid)
        expected = [(h.message_id, h.text, h.slug, h.heading_index) for h in db.query(Heading)
                    .filter_by(conversation_id=cid).order_by(Heading.heading_index)]
        assert actual == expected
    assert result['indexed_messages'] == 1
    assert result['rebuild_scope'] == 'messages'


def test_pending_edits_union_dirty_ids_without_losing_an_edit(client):
    created = sample(client)
    mids = [m['id'] for m in created['messages'][:2]]
    for mid in mids:
        assert client.patch(f'/api/messages/{mid}', json={'display_text': '# Changed ' + mid[:2]}).status_code == 200
    with session() as db:
        jobs = db.query(BackgroundJob).filter_by(job_type='conversation_derived_rebuild', status='queued').all()
        assert len(jobs) == 1
        assert set(jobs[0].payload['message_ids']) == set(mids)
    assert run_queue()['indexed_messages'] == 2


def test_replace_same_version_after_completed_task_queues_again(client):
    created = sample(client)
    mid = created['messages'][1]['id']
    first = client.patch(f'/api/messages/{mid}', json={'display_text': '# First'}).json()
    run_queue()
    version = first['message']['current_version']
    assert client.patch(f'/api/messages/{mid}', json={
        'display_text': '# Second', 'save_mode': 'replace_current',
        'base_version_id': version['id'], 'base_content_hash': version['source_content_hash'],
    }).status_code == 200
    run_queue()
    with session() as db:
        assert [h.text for h in db.query(Heading).filter_by(message_id=uuid.UUID(mid))] == ['Second']


def test_incremental_does_not_read_unrelated_render_bodies(client):
    created = sample(client, 12)
    mid = created['messages'][5]['id']
    assert client.patch(f'/api/messages/{mid}', json={'display_text': '# Changed'}).status_code == 200
    statements = []
    with session() as db:
        engine = db.get_bind()
    def capture(_c, _cursor, statement, _params, _context, _many):
        statements.append(statement.lower())
    event.listen(engine, 'before_cursor_execute', capture)
    try:
        run_queue()
    finally:
        event.remove(engine, 'before_cursor_execute', capture)
    body_reads = [s for s in statements if s.startswith('select') and 'message_versions.display_text' in s]
    assert body_reads and all('messages.id in' in s for s in body_reads), body_reads
    assert not any('message_versions.blocks' in s for s in statements if s.startswith('select'))


def test_message_deletion_updates_suffix_without_replacing_unrelated_documents(client):
    created = sample(client)
    cid = uuid.UUID(created['conversation']['id'])
    mid = uuid.UUID(created['messages'][2]['id'])
    with session() as db:
        before = snapshot(db, cid, (mid,))
    assert client.delete(f'/api/messages/{mid}').status_code == 200
    run_queue()
    with session() as db:
        after = snapshot(db, cid, (mid,))
        assert before[1] == after[1]
        assert not db.query(SearchDocument).filter_by(message_id=mid).first()
        assert not db.query(Heading).filter_by(message_id=mid).first()
        for d in db.query(SearchDocument).filter_by(conversation_id=cid):
            if d.message_id:
                message = db.get(Message, d.message_id)
                assert d.order_key == message.order_key
