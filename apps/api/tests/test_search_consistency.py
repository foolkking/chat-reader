"""Read projections independently of the worker and compare them with a fresh rebuild."""
import uuid

from sqlalchemy import select

from app.models.conversation import Conversation
from app.models.heading import Heading
from app.models.message import Message
from app.models.search_document import SearchDocument
from app.services.search.search_indexer import rebuild_search_and_toc_for_conversation
from test_import_preview_api import client  # noqa: F401
from test_incremental_derived_index import sample, session


def test_real_rename_matches_recovered_heading_search(client):
    cid = uuid.UUID(sample(client, 2)['conversation']['id'])
    assert client.patch(f'/api/conversations/{cid}', json={'display_title': '新的标题 & test'}).status_code == 200
    with session() as db:
        def rows():
            return sorted(db.execute(select(SearchDocument.title, SearchDocument.search_text).filter_by(
                conversation_id=cid, document_type='heading')).all())

        before = rows()
        assert len(before) == 4
        rebuild_search_and_toc_for_conversation(db, cid)
        assert before == rows()


def test_same_counts_wrong_content_cannot_certify_an_append_prefix(client):
    from app.services.search.projection_check import inspect_projection

    cid = uuid.UUID(sample(client, 2)['conversation']['id'])
    with session() as db:
        after = db.query(Message.order_key).filter_by(conversation_id=cid).order_by(Message.order_key.desc()).first()[0]
        assert not inspect_projection(db, cid, through=after, deep=False).counts
        for kind in ('message', 'heading', 'code'):
            doc = db.query(SearchDocument).filter_by(conversation_id=cid, document_type=kind).first()
            doc.search_text = 'stale text in an otherwise complete projection'
            db.flush()
            assert inspect_projection(db, cid, through=after, deep=False).counts == {kind + '.content': 1}
            db.rollback()


def test_account_toc_repair_keeps_other_owners_and_updates_heading_search(client):
    from app.models.user import User
    from background_job_test_utils import process_queued_jobs
    from test_toc_api import _commit_toc_sample

    own = uuid.UUID(_commit_toc_sample(client, "Mine", "Expected"))
    other = uuid.UUID(_commit_toc_sample(client, "Another account", "Unchanged"))
    with session() as db:
        user = User(id=uuid.uuid4())
        db.add(user)
        db.flush()
        db.get(Conversation, other).owner_user_id = user.id
        foreign = db.query(Heading).filter_by(conversation_id=other).one().id
        db.query(SearchDocument).filter_by(conversation_id=own, document_type='heading').delete()
        original = {r.id for r in db.query(SearchDocument).filter_by(conversation_id=own, document_type='message')}
        db.commit()
    request = client.post(f'/api/conversations/{own}/toc/refresh', json={
        'refresh_dialogue_index': False, 'refresh_section_toc': True, 'section_scope': 'all_conversations',
    })
    assert request.status_code == 202
    job = request.json()['job_id']
    process_queued_jobs(until_job_id=job)
    result = client.get(f'/api/tasks/{job}').json()
    assert result['status'] == 'committed' and result['result']['section_conversation_count'] == 1
    with session() as db:
        assert db.query(Heading).filter_by(conversation_id=other).one().id == foreign
        assert db.query(SearchDocument).filter_by(conversation_id=own, document_type='heading').one().plain_text == 'Expected'
        assert original == {r.id for r in db.query(SearchDocument).filter_by(conversation_id=own, document_type='message')}
