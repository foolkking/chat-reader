"""Disposable PostgreSQL recovery checks run by the host-backup integration gate."""
import json
import os
import uuid

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url

from app.models.conversation import Conversation
from app.models.heading import Heading
from app.models.message import Message
from app.models.search_document import SearchDocument
from app.services.search.search_indexer import rebuild_search_and_toc_for_conversation
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_reader_extension import paired  # noqa: F401
from test_selective_append_postgres import pg_client  # noqa: F401
from test_selective_append import contents, endpoint, review, run, stage, target


@pytest.fixture
def projection_client(request):
    assert os.environ.get('SETTINGS_POSTGRES_INTEGRATION') == '1'
    assert make_url(os.environ['DATABASE_URL']).host in ('127.0.0.1', 'localhost', '::1')
    return request.getfixturevalue('pg_client')


@pytest.fixture
def auth_client(projection_client):
    return projection_client[0]


def _append(client, cid, rows, *, start=0):
    iid, fields = stage(client, str(cid), rows)
    body = {**fields, 'indexes': list(range(start, len(rows)))}
    body['receipt'] = review(client, iid, body)['receipt']
    assert client.post(endpoint(iid, 'confirm'), json=body).status_code == 202
    run(iid)
    receipt = client.post(endpoint(iid, 'confirm'), json=body)
    assert receipt.status_code == 200 and receipt.json()['result']['added'] == len(rows) - start


ROWS = [('user', 'Synthetic [file](assets/report.csv)'),
        ('assistant', '# Chapter\n\n```python\nprint(12)\n```\n\n## 重复\n\n## 重复')]


def _fixture(client):
    cid = uuid.UUID(target(client))
    _append(client, cid, ROWS)
    return cid


def test_pg_read_only_dry_run_atomic_cancellation_stale_scope_and_repair(projection_client):
    from scripts.check_search_projection import ReviewError, review_page
    client, factory = projection_client
    engine = factory.kw['bind']
    cid = _fixture(client)
    before = contents(str(cid))
    clean = review_page(engine, verify_files=True)
    assert not clean['differences'] and not clean['confirmation']
    assert clean['totals']['verified_objects'] == clean['totals']['current_references'] == 1
    assert client.patch(f'/api/conversations/{cid}', json={'title': 'Synthetic renamed 标题'}).status_code == 200
    assert not review_page(engine)['differences']
    with factory() as db:
        docs = db.query(SearchDocument).filter_by(conversation_id=cid)
        preserved = docs.filter_by(message_id=before[0][0]).one().id
        chapter = db.query(Heading).filter_by(conversation_id=cid, heading_index=1).one()
        chapter.slug = 'wrong-anchor'
        docs.filter_by(document_type='code').one().search_text = 'private stale text'
        docs.filter_by(document_type='attachment').one().order_key = 'wrong-position'
        db.execute(text("UPDATE search_documents SET search_tsv=to_tsvector('simple','wrong') "
                        "WHERE document_type='message' AND message_id=:mid"), {'mid': before[1][0]})
        db.commit()
    reads = []

    def trace(_connection, _cursor, statement, *_args):
        reads.append(statement.strip().split()[0].upper())

    event.listen(engine, 'before_cursor_execute', trace)
    try:
        first = review_page(engine)
    finally:
        event.remove(engine, 'before_cursor_execute', trace)
    assert set(reads) <= {'SELECT', 'SET'} and first['dry_run'] and first['confirmation']
    assert all(value not in json.dumps(first) for value in (str(cid), 'private stale text', 'wrong-anchor'))
    assert first['differences'] == {'code.content': 1, 'code.vector': 1, 'message.vector': 1,
                                    'attachment.navigation': 1, 'toc.navigation': 1, 'heading.navigation': 1}
    # Changing the same row twice leaves its category, count, owner, canonical
    # content hash and offline revision unchanged. A preview is still stale.
    with factory() as db:
        db.query(SearchDocument).filter_by(conversation_id=cid, document_type='code').one().search_text = 'changed again'
        db.commit()
    with pytest.raises(ReviewError, match='revision changed'):
        review_page(engine, confirm=first['confirmation'])
    first = review_page(engine)
    with factory() as db:
        db.get(Conversation, cid).offline_revision += 1
        db.commit()
    with pytest.raises(ReviewError, match='revision changed'):
        review_page(engine, confirm=first['confirmation'])
    fresh = review_page(engine)
    stops = iter([False, False, True])
    with pytest.raises(ReviewError, match='Cancelled'):
        review_page(engine, confirm=fresh['confirmation'], cancelled=lambda: next(stops))
    assert review_page(engine)['differences'] == first['differences']
    fixed = review_page(engine, confirm=fresh['confirmation'])
    assert fixed['totals']['repaired'] == 1 and not fixed['dry_run']
    assert review_page(engine)['differences'] == {}
    with pytest.raises(ReviewError, match='revision changed'):
        review_page(engine, confirm=fresh['confirmation'])
    assert contents(str(cid)) == before
    with factory() as db:
        assert db.get(SearchDocument, preserved).message_id == before[0][0]


def test_pg_identical_counts_duplicate_wrong_placement_append_and_recovery(projection_client):
    from app.models.render_block import RenderBlock
    from app.services.search.projection_check import inspect_projection
    from scripts.check_search_projection import review_page

    client, factory = projection_client
    cid = _fixture(client)
    engine = factory.kw['bind']
    with factory() as db:
        tail = db.query(Message).filter_by(conversation_id=cid).order_by(Message.order_key.desc()).first()
        for index, kind in enumerate(('code', 'heading'), tail.block_count):
            db.add(RenderBlock(message_version_id=tail.current_version_id, block_type=kind, block_index=index,
                               plain_text=' \t\n\u3000', data={}))
        db.flush()
        assert not inspect_projection(db, cid).counts
        assert not inspect_projection(db, cid, through=tail.order_key, deep=False).counts
        db.add(SearchDocument(conversation_id=cid, message_id=tail.id, message_version_id=tail.current_version_id,
                              document_type='code', plain_text='extraneous', search_text='extraneous',
                              metadata_={'render_block_id': str(uuid.uuid4())}))
        db.flush()
        assert inspect_projection(db, cid).counts['code.extra'] == 1
        db.rollback()
        docs = db.query(SearchDocument).filter_by(conversation_id=cid)
        messages = docs.filter_by(document_type='message').order_by(SearchDocument.order_key).all()
        messages[0].message_id = messages[1].message_id
        messages[0].message_version_id = messages[1].message_version_id
        docs.filter_by(document_type='attachment').one().search_text = 'wrong attachment'
        docs.filter_by(document_type='code').one().plain_text = 'wrong code'
        chapter = docs.filter_by(document_type='heading').first()
        chapter.metadata_ = {**chapter.metadata_, 'block_index': 999}
        db.commit()
    report = review_page(engine)
    for category in ('message.missing', 'message.duplicate', 'attachment.content', 'code.content', 'heading.navigation'):
        assert report['differences'][category] == 1, report
    _append(client, cid, ROWS + [('user', 'Second question'), ('assistant', '## 重复\n\n对照')], start=2)
    assert not review_page(engine)['differences']
    with factory() as db:
        # Corrupt both copies of the same anchor so that comparing search
        # metadata to the cached TOC alone would not detect the error.
        h = db.query(Heading).filter_by(conversation_id=cid, heading_index=0).one()
        chapter = db.query(SearchDocument).filter_by(conversation_id=cid, document_type='heading').filter(
            SearchDocument.metadata_['heading_index'].as_integer() == 0).one()
        h.slug = 'incorrect-slug'
        chapter.metadata_ = {**chapter.metadata_, 'slug': h.slug}
        db.flush()
        tail = db.scalar(select(Message.order_key).filter_by(conversation_id=cid).order_by(Message.order_key.desc()))
        assert inspect_projection(db, cid, through=tail, deep=False).headings
        db.rollback()
        h = db.query(Heading).filter_by(conversation_id=cid, heading_index=0).one()
        h.level = 6
        db.flush()
        assert inspect_projection(db, cid, through=tail, deep=False).headings
        db.rollback()

        def projection():
            return list(db.execute(select(SearchDocument.document_type, SearchDocument.order_key,
                SearchDocument.message_id, SearchDocument.message_version_id, SearchDocument.search_text,
                SearchDocument.search_tsv).where(SearchDocument.conversation_id == cid)
                .order_by(SearchDocument.document_type, SearchDocument.order_key, SearchDocument.search_text)))

        daily = projection()
        rebuild_search_and_toc_for_conversation(db, cid)
        assert projection() == daily
    assert len(contents(str(cid))) == 6


def test_pg_resume_pending_work_missing_file_and_foreign_version_are_not_repaired(projection_client, tmp_path, monkeypatch):
    from app.core.config import get_settings
    from app.models.attachment import AssetDerivative, AssetObject, MessageVersionAttachment
    from app.models.background_job import BackgroundJob
    from app.services.assets.asset_store import get_asset_store
    from scripts.check_search_projection import ReviewError, review_page

    client, factory = projection_client
    cid, other = _fixture(client), uuid.UUID(target(client))
    engine = factory.kw['bind']
    first = review_page(engine, limit=1)
    assert first['next_offset'] == 1 and first['resume']
    with pytest.raises(ReviewError, match='boundary moved'):
        review_page(engine, offset=1, limit=1, resume='stale')
    second = review_page(engine, offset=1, limit=1, resume=first['resume'])
    assert second['next_offset'] is None and second['totals']['scanned'] == 1
    with factory() as db:
        link = db.query(MessageVersionAttachment).one()
        original = link.block_index
        from app.models.render_block import RenderBlock
        from app.services.editing.message_edit_service import edit_message
        from app.models.message_version import MessageVersion
        version = db.get(MessageVersion, link.message_version_id)
        mid, asset_id = version.message_id, link.attachment_id
        edit_message(db, mid, f'First paragraph\n\n[first](cr-asset://{asset_id})\n\n[second](cr-asset://{asset_id})')
        db.commit()
        assert not review_page(engine)['differences']
        current = db.get(Message, mid).current_version_id
        links = db.query(MessageVersionAttachment).filter_by(message_version_id=current).order_by(
            MessageVersionAttachment.display_order).all()
        assert len(links) == 2
        assert db.query(RenderBlock).filter_by(message_version_id=current, block_index=0).one()
        position = links[0].block_index
        links[0].block_index = 0
        db.commit()
        misplaced = review_page(engine)
        assert misplaced['differences']['source.attachment_placement'] == 1 and not misplaced['confirmation']
        links[0].block_index = position
        db.delete(links[1])
        db.commit()
        missing = review_page(engine)
        assert missing['differences']['source.attachment_missing_link'] == 1 and not missing['confirmation']
        db.delete(links[0])
        db.commit()
        absent = review_page(engine)
        assert absent['differences']['source.attachment_missing_link'] == 2 and not absent['confirmation']
        db.add_all([MessageVersionAttachment(message_version_id=current, attachment_id=asset_id,
                                             display_order=index, block_index=index + 1) for index in range(2)])
        db.commit()
        assert not review_page(engine)['differences']
        link.block_index = 999
        db.commit()
        broken = review_page(engine)
        assert broken['differences'] == {'source.attachment_block': 1} and not broken['confirmation']
        link.block_index = original
        derivative = AssetObject(sha256='a' * 64, byte_size=22, detected_mime_type='text/plain',
                                 storage_key='extracts/synthetic', status='available')
        original_asset = db.query(AssetObject).one()
        db.add(derivative)
        db.flush()
        entry = AssetDerivative(source_asset_object_id=original_asset.id, derivative_asset_object_id=derivative.id,
                                derivative_type='text_extract', generator='fixture', generator_version='1')
        db.add(entry)
        db.commit()
        empty = tmp_path / 'must-stay-absent'
        with monkeypatch.context() as settings:
            settings.setenv('ASSET_STORAGE_DIR', str(empty))
            get_settings.cache_clear()
            damaged = review_page(engine)
            assert damaged['differences']['source.unreadable_extract'] == 2
            assert not damaged['confirmation'] and not empty.exists()
        get_settings.cache_clear()
        db.delete(entry)
        db.flush()
        db.delete(derivative)
        db.commit()
    with factory() as db:
        job = BackgroundJob(job_type='conversation_derived_rebuild', owner_user_id=db.get(Conversation, other).owner_user_id,
                            payload={'conversation_id': str(other)})
        db.add(job)
        db.commit()
        row = db.query(AssetObject).filter_by(status='available').one()
        get_asset_store().resolve_key(row.storage_key).write_bytes(b'damaged synthetic file')
        pending = review_page(engine, verify_files=True)
        assert pending['totals']['pending'] == 1 and pending['totals']['blocked'] == 1
        assert pending['differences'] == {'source.object_bytes': 1} and not pending['confirmation']
        job.status = 'committed'
        victim = db.query(Message).filter_by(conversation_id=other).first()
        victim.current_version_id = db.query(Message).filter_by(conversation_id=cid).first().current_version_id
        db.commit()
    blocked = review_page(engine, verify_files=True)
    assert blocked['totals']['blocked'] == 2 and blocked['differences']['source.current_version'] == 1
    assert not blocked['confirmation']


def test_pg_compare_import_extension_edit_merge_split_and_delete(projection_client, paired, monkeypatch):
    from app.core.config import get_settings
    from background_job_test_utils import process_queued_jobs
    from scripts.check_search_projection import review_page
    from test_reader_extension import commit, submit
    from test_split_merge_api import _commit_messages

    client, factory = projection_client
    _, grant, _ = paired
    engine = factory.kw['bind']

    def check(stage):
        report = review_page(engine, verify_files=True)
        assert not report['totals'].get('pending') and not report['differences'], (stage, report)
        return report['totals']

    with monkeypatch.context() as settings:
        settings.setenv('IMPORT_COMMIT_INLINE', 'true')
        get_settings.cache_clear()
        source = _commit_messages(client, 'Synthetic', [
            {'role': 'Prompt', 'say': 'Synthetic question'},
            {'role': 'Response', 'say': '# Standalone\n\n## 重复\n\n```text\nvalue\n```'},
        ])
    get_settings.cache_clear()
    assert check('ordinary')['scanned'] == 1
    iid, review_data = submit(client, grant, ROWS)
    other = commit(client, grant, iid, review_data)
    assert check('extension')['verified_objects'] == 1
    iid, review_data = submit(client, grant, ROWS + [('user', 'Added'), ('assistant', '# After append')])
    assert review_data['action'] == 'append' and commit(client, grant, iid, review_data) == other
    check('extension append')
    tail = contents(other)[-1]
    assert client.patch(f'/api/messages/{tail.id}', json={
        'content_markdown': '# After editing\n\n```py\nprint(3)\n```',
        'base_version_id': str(tail.current_version_id),
    }).status_code == 200
    assert review_page(engine)['totals']['pending'] == 1
    assert process_queued_jobs()
    assert check('edit')['historical_versions'] == 1
    sources = contents(source), contents(other)
    merge = client.post('/api/conversations/merge', json={
        'conversation_ids': [source, other], 'title': 'Combined',
    })
    assert merge.status_code == 202
    jid = merge.json()['job_id']
    process_queued_jobs(until_job_id=jid)
    task = client.get(f'/api/tasks/{jid}').json()
    assert task['status'] == 'committed'
    merged = task['result']['conversation_id']
    assert check('merge')['scanned'] == 3
    repeated = [h['slug'] for h in client.get(f'/api/conversations/{merged}/toc').json()['items']
                if h['text'] == '重复']
    assert repeated == ['重复', '重复-2', '重复-3']
    rows = contents(merged)
    split = client.post(f'/api/conversations/{merged}/split', json={
        'start_message_id': str(rows[2].id), 'end_message_id': str(rows[-1].id), 'title': 'Selected',
    })
    assert split.status_code == 200
    assert check('split')['scanned'] == 4
    assert client.delete(f'/api/messages/{rows[-1].id}').status_code == 200
    assert process_queued_jobs()
    assert check('delete')['scanned'] == 4
    assert sources == (contents(source), contents(other))
    # A copy made while the source TOC is incomplete must still index the
    # destination's current blocks. The copy must not repair the source.
    from app.services.search.projection_check import inspect_projection
    with factory() as db:
        db.query(Heading).filter_by(conversation_id=uuid.UUID(source), heading_index=0).delete()
        db.commit()
    retry = client.post('/api/conversations/merge', json={
        'conversation_ids': [source, other], 'title': 'Independent copy',
    })
    assert retry.status_code == 202
    jid = retry.json()['job_id']
    process_queued_jobs(until_job_id=jid)
    task = client.get(f'/api/tasks/{jid}').json()
    assert task['status'] == 'committed'
    with factory() as db:
        assert not inspect_projection(db, uuid.UUID(task['result']['conversation_id'])).counts
        assert inspect_projection(db, uuid.UUID(source)).counts['toc.missing'] == 1


def test_pg_rank_navigation_share_and_offline_match_after_rebuild(projection_client):
    from zipfile import ZipFile
    from app.models.background_job import BackgroundJob
    from app.services.offline_packages import build_offline_package
    from app.services.ownership import OwnershipScope
    from app.services.search.search_service import search
    from scripts.check_search_projection import review_page

    client, factory = projection_client
    cid = _fixture(client)
    message = contents(str(cid))[-1]
    base = f'/api/conversations/{cid}'
    share = client.post(base + '/shares', json={
        'scope': 'selected_messages', 'selected_message_ids': [str(message.id)], 'content_mode': 'live',
    })
    assert share.status_code == 200
    shared = f"/api/shared/{share.json()['token']}/find"
    anchor = client.get(base + '/toc').json()['items'][0]
    assert client.put(base + '/reading-position', json={
        'message_id': str(message.id), 'block_index': anchor['block_index'], 'scroll_offset': 17,
    }).status_code == 200

    def snapshot():
        location = {k: anchor[k] for k in ('message_id', 'message_version_id', 'render_block_id', 'block_index')}
        assert client.post(base + '/resolve-locator', json=location).json()['status'] == 'EXACT'
        public = client.post(shared, json={'q': '重复'}).json()['items']
        assert public and all(row['message_id'] == str(message.id) for row in public)
        assert client.post(shared, json={'q': 'Synthetic'}).json()['items'] == []
        with factory() as db:
            owner = db.get(Conversation, cid).owner_user_id
            scope = OwnershipScope(owner)
            assert search(db, '重复', ownership_scope=OwnershipScope(uuid.uuid4()), limit=20, offset=0).total == 0
            hits = []
            for word, filters in [('重复', {}), ('print', {'document_type': 'code'}),
                                  ('report.csv', {'document_type': 'attachment'}),
                                  ('Chapter', {'role': 'assistant'})]:
                page = search(db, word, ownership_scope=scope, conversation_id=cid, limit=20, offset=0, **filters)
                assert page.total == len(page.items) > 0
                hits.append([(x.rank, x.document_type, x.message_id, x.order_key) for x in page.items])
                hits.append(sorted(str((x.render_block_id, x.block_index, x.attachment_id)) for x in page.items))
            job = BackgroundJob(job_type='offline_package', owner_user_id=owner)
            db.add(job)
            db.flush()
            artifact = build_offline_package(db, job_id=job.id, package_id=uuid.uuid4(), scope='conversation',
                conversation_id=cid, project_id=None, subject_key=str(owner), ownership_scope=scope)
            db.commit()
            with ZipFile(artifact.storage_uri) as package:
                assert package.testzip() is None
                saved = json.loads(package.read('package.json'))['conversations'][0]
        assert len(saved['headings']) == 3 and saved['reading_position']['scroll_offset'] == 17
        assert {row['document_type'] for row in saved['search_documents']} >= {'attachment', 'code', 'heading'}
        def stable(row):
            return json.dumps({k: v for k, v in row.items() if k != 'id'}, sort_keys=True)
        return (hits, client.get(base + '/reading-position').json(), [stable(h) for h in saved['headings']],
                sorted(stable(d) for d in saved['search_documents']), saved['messages'])

    before = snapshot()
    with factory() as db:
        rebuild_search_and_toc_for_conversation(db, cid)
        db.commit()
    assert not review_page(factory.kw['bind'])['differences']
    assert before == snapshot()


def test_pg_search_page_count_sort_ties_and_wrong_conversation(projection_client):
    from app.services.ownership import OwnershipScope
    from app.services.search.search_service import search

    client, factory = projection_client
    first, second = _fixture(client), uuid.UUID(target(client))
    # The two identical replies are folded into one global result. Provide
    # another distinct reply so even the role filter must cross a page.
    _append(client, second, ROWS + [('user', 'Follow-up'), ('assistant', '重复 another answer')])
    with factory() as db:
        scope = OwnershipScope(db.get(Conversation, first).owner_user_id)
        for filters, expected in (({'conversation_id': first}, 3), ({'grouped': True}, 2),
                                  ({'terms_mode': True}, 7), ({}, 6),
                                  ({'document_type': 'heading'}, 4), ({'role': 'assistant'}, 2)):
            for sort in ('relevance', 'imported', 'content_updated'):
                def page(offset, size):
                    return search(db, '重复', ownership_scope=scope, sort=sort, offset=offset, limit=size, **filters)

                baseline = page(0, 50)
                assert baseline.total == len(baseline.items) == expected, (filters, sort, baseline.total)
                if filters.get('role'):
                    assert sorted(hit.occurrence_count for hit in baseline.items) == [1, 2]
                if filters.get('grouped'):
                    assert sorted(hit.hit_count for hit in baseline.items) == [3, 4]
                paged = []
                for i in range(baseline.total):
                    result = page(i, 1)
                    assert result.total == baseline.total and result.has_more == (i + 1 < baseline.total)
                    paged.extend(result.items)
                assert paged == baseline.items
                past = page(baseline.total + 1, 1)
                assert past.total == baseline.total and not past.items and not past.has_more
        # A stale reference can point at a real message owned by a different
        # conversation. The global page must not publish its invalid locator.
        foreign = db.query(Message).filter_by(conversation_id=second).first()
        misplaced = db.query(SearchDocument).filter_by(conversation_id=first, document_type='code').one()
        local = misplaced.message_id
        misplaced.message_version_id = foreign.current_version_id
        for mid in (local, foreign.id):
            misplaced.message_id = mid
            db.flush()
            result = search(db, 'print', document_type='code', ownership_scope=scope, offset=0, limit=10)
            assert result.total == 1 and result.items[0].conversation_id == second
            found = search(db, 'print', document_type='code', ownership_scope=scope, offset=0, limit=10,
                           reader_find=True, conversation_id=first)
            assert found.total == 0 and found.items == []


def test_pg_heading_patch_preserves_anchors_across_pages_and_rollback(projection_client, monkeypatch):
    from app.models.render_block import RenderBlock
    from app.services.editing.message_edit_service import edit_message
    from app.services.search.projection_check import inspect_projection
    from app.services.toc import heading_patch

    client, factory = projection_client
    cid = _fixture(client)
    with factory() as db:
        head, middle, _, end = db.scalars(select(Message.id).where(
            Message.conversation_id == cid).order_by(Message.order_key)).all()

        def snapshot():
            return db.execute(select(
                Heading.id, Heading.message_id, Heading.message_version_id, Heading.render_block_id,
                Heading.block_index, Heading.heading_index, Heading.level, Heading.text,
                Heading.slug, Heading.order_key,
            ).where(Heading.conversation_id == cid).order_by(Heading.heading_index)).all()

        initial = snapshot()
        edit_message(db, end, ROWS[1][1] + '\n\nchanged body', rebuild_derived=False)
        rebuild_search_and_toc_for_conversation(db, cid, message_ids=[end])
        edited = snapshot()
        assert [h.id for h in edited] == [h.id for h in initial]
        assert all(a.message_version_id != b.message_version_id and a.render_block_id != b.render_block_id
                   and a[4:] == b[4:] for a, b in zip(initial, edited))
        assert not inspect_projection(db, cid).counts
        # Include an empty block, a legacy fallback slug and a repeat on the
        # far side of both the cursor page and the on-disk counter boundary.
        for i, title in enumerate([f'Title {n}' for n in range(520)] + ['', '🔥', '重复'], 100):
            db.add(RenderBlock(message_version_id=edited[0].message_version_id, block_index=i,
                               block_type='heading', plain_text=title, data={'level': 4}))
        db.flush()
        rebuild_search_and_toc_for_conversation(db, cid)
        before = snapshot()
        assert len(before) == 525 and before[-2].slug == 'heading-524' and before[-1].slug == '重复-3'
        db.commit()

        def add():
            edit_message(db, middle, '## 重复\n\n# New\n\n' + 'Long paragraph. ' * 1024, rebuild_derived=False)
            rebuild_search_and_toc_for_conversation(db, cid, message_ids=[middle])

        write = heading_patch._write
        def interrupted(*args):
            write(*args)
            raise InterruptedError
        with monkeypatch.context() as patch:
            patch.setattr(heading_patch, '_write', interrupted)
            with pytest.raises(InterruptedError):
                add()
            db.rollback()
        assert snapshot() == before and not inspect_projection(db, cid).counts
        add()
        moved = snapshot()
        assert len(moved) == 527 and [h.id for h in moved[2:]] == [h.id for h in before]
        assert moved[-2].slug == 'heading-526' and moved[-1].slug == '重复-4'
        assert not inspect_projection(db, cid).counts
        # An order change must use the new message positions, even when a
        # heading belongs to another, otherwise untouched message.
        db.get(Message, end).order_key = '0'
        db.flush()
        rebuild_search_and_toc_for_conversation(db, cid, message_ids=select(Message.id).where(Message.id == head))
        reordered = snapshot()
        assert [row.id for row in reordered] == [h.id for h in moved[2:] + moved[:2]]
        assert not inspect_projection(db, cid).counts
        db.get(Message, middle).is_deleted = True
        db.flush()
        rebuild_search_and_toc_for_conversation(db, cid, message_ids=[middle])
        compacted = snapshot()
        assert [row.id for row in compacted] == [h.id for h in before]
        assert not inspect_projection(db, cid).counts
        rebuild_search_and_toc_for_conversation(db, cid)
        assert [r[1:] for r in snapshot()] == [r[1:] for r in compacted]


def test_pg_rebuild_keeps_current_and_historical_blocks_and_repairs_partial_data(projection_client):
    import hashlib

    from app.models.attachment import MessageVersionAttachment
    from app.models.message_version import MessageVersion
    from app.models.render_block import RenderBlock
    from app.services.derived_rebuild import rebuild_conversation_derived_data
    from app.services.editing.message_edit_service import edit_message, select_message_version
    from app.services.search.projection_check import inspect_projection

    client, factory = projection_client
    cid = _fixture(client)
    tail = contents(str(cid))[-1]
    base = f'/api/conversations/{cid}'
    anchor = client.get(base + '/toc').json()['items'][0]
    old_locator = {k: anchor[k] for k in ('message_id', 'message_version_id', 'render_block_id', 'block_index')}
    assert client.put(base + '/reading-position', json={**{
        k: anchor[k] for k in ('message_id', 'block_index')}, 'scroll_offset': 23,
        'anchor_data': {'block_id': anchor['render_block_id']}}).status_code == 200
    before_position = client.get(base + '/reading-position').json()
    long_body = '# Chapter\n\n' + '正文和公式 $x^2$\n\n' * 140 + '```py\nprint(42)\n```'
    with factory() as db:
        v2 = edit_message(db, tail.id, long_body).current_version.id
        result = edit_message(db, tail.id, long_body + '\n\nLast', save_mode='replace_current',
                              base_version_id=v2, base_content_hash=hashlib.sha256(long_body.encode()).hexdigest())
        assert result.current_version.id == v2 and not result.current_version.blocks
        v3 = edit_message(db, tail.id, '# Current\n\nCurrent body').current_version.id
        db.commit()
        assert not inspect_projection(db, cid).counts

        def snapshot():
            versions = db.execute(select(MessageVersion.id, MessageVersion.message_id, MessageVersion.display_text,
                MessageVersion.version_number, MessageVersion.based_on_version_id,
                MessageVersion.plain_text).order_by(MessageVersion.id)).all()
            blocks = db.execute(select(RenderBlock.id, RenderBlock.message_version_id, RenderBlock.block_index,
                RenderBlock.block_type, RenderBlock.plain_text, RenderBlock.data).order_by(RenderBlock.id)).all()
            references = db.execute(select(MessageVersionAttachment.id, MessageVersionAttachment.attachment_id,
                MessageVersionAttachment.message_version_id, MessageVersionAttachment.block_index,
                MessageVersionAttachment.display_order, MessageVersionAttachment.occurrence_key)
                .order_by(MessageVersionAttachment.id)).all()
            return versions, blocks, references

        expected = snapshot()
        assert len(expected[0]) == 6 and len(expected[1]) > 140 and len(expected[2]) == 1
        historical = next(row for row in expected[1] if row.message_version_id == v2 and row.block_index == 1)
        db.get(RenderBlock, historical.id).plain_text = 'corrupt'
        db.get(RenderBlock, historical.id).data = {'text': 'stale projection'}
        db.add(RenderBlock(message_version_id=v3, block_index=99999, block_type='paragraph', data={}))
        db.commit()
        broken = snapshot()
        assert broken != expected
        def abort(phase, *_):
            if phase == 'rebuilding_versions':
                raise InterruptedError
        with pytest.raises(InterruptedError):
            rebuild_conversation_derived_data(db, cid, progress_callback=abort)
        db.rollback()
        assert snapshot() == broken
        for committed in (True, False):
            rebuilt = rebuild_conversation_derived_data(db, cid, commit_batches=committed)
            db.commit()
            assert rebuilt.rebuilt_versions == 6 and rebuilt.rebuilt_blocks == len(expected[1])
            assert snapshot() == expected and not inspect_projection(db, cid).counts
        # Recreate a genuinely missing block. A missing ID cannot be inferred
        # from text, but surviving references and the canonical location stay intact.
        db.delete(db.get(RenderBlock, historical.id))
        db.flush()
        rebuild_conversation_derived_data(db, cid)
        db.commit()
        versions, blocks, refs = snapshot()
        assert versions == expected[0] and refs == expected[2]
        assert len(blocks) == len(expected[1])
        assert sorted((b[1:] for b in blocks), key=lambda r: r[:2]) == sorted(
            (b[1:] for b in expected[1]), key=lambda r: r[:2])
        assert len({b.id for b in expected[1]} - {b.id for b in blocks}) == 1
        select_message_version(db, tail.id, tail.current_version_id)
        db.commit()
    assert client.get(base + '/reading-position').json() == before_position
    assert client.post(base + '/resolve-locator', json=old_locator).json()['status'] == 'EXACT'
    page = client.get(base + '/message-window', params={'include_blocks': True}).json()
    assert page['items'][-1]['current_version']['blocks'][0]['plain_text'] == 'Chapter'


def test_pg_concurrent_byte_settlement_and_detached_history_charge(projection_client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.models.administration import InstanceFeaturePolicy
    from app.models.annotation import ConversationNotebook
    from app.models.attachment import Attachment, MessageVersionAttachment
    from app.services.account_storage import StorageExceeded, usage, watch_account

    client, factory = projection_client
    first, second = _fixture(client), uuid.UUID(target(client))
    with factory() as db:
        owner = db.get(Conversation, first).owner_user_id
        # An empty notebook still contributes its title, exactly once.
        db.add(ConversationNotebook(conversation_id=first, subject_key=str(owner), title='笔记', blocks=[]))
        literal = '字\0tail ' + r'\u0000'
        db.add(ConversationNotebook(conversation_id=first, subject_key=str(owner), title=None, is_conflict=True,
                                    blocks=[{'markdown': literal}]))
        db.flush()
        initial = usage(db, owner)
        assert initial['notes'] == 6 + len(literal.encode()) and initial['attachments'] > 0
        policy = db.get(InstanceFeaturePolicy, 1) or InstanceFeaturePolicy(id=1)
        policy.storage_quota_enabled = True
        policy.maximum_storage_bytes = sum(initial.values()) + 7
        db.add(policy)
        db.commit()

    barrier = Barrier(2)
    def write(cid):
        with factory() as db:
            watch_account(db, owner)
            db.add(ConversationNotebook(conversation_id=cid, subject_key=str(owner), title='题',
                blocks=[{'markdown': '🌍'}, {'markdown': ''}, {'type': 'divider'}], is_conflict=True))
            barrier.wait(timeout=15)
            try:
                db.commit()
                return 'saved'
            except StorageExceeded as exc:
                db.rollback()
                assert exc.details['added_bytes'] == exc.details['shortage_bytes'] == 7
                return 'full'
    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(write, (first, second))) == ['full', 'saved']
    with factory() as db:
        assert usage(db, owner) == {**initial, 'notes': initial['notes'] + 7}
        assert any(n.blocks == [{'markdown': literal}] for n in db.query(ConversationNotebook))
        watch_account(db, owner)
        # A metadata-only flush must neither charge nor exempt later writes.
        db.get(Conversation, first).offline_revision += 1
        db.flush()
        assert 'storage.before' not in db.info
        db.get(Conversation, first).description_markdown = 'x'
        with pytest.raises(StorageExceeded) as over:
            db.commit()
        db.rollback()
        assert over.value.details['shortage_bytes'] == 1
        link = db.query(MessageVersionAttachment).one()
        vid, aid = link.message_version_id, link.attachment_id
        db.get(Attachment, aid).status = 'detached'
        db.commit()
        assert usage(db, owner)['attachments'] == initial['attachments']
        db.delete(link)
        db.commit()
        assert usage(db, owner)['attachments'] == 0
        db.get(InstanceFeaturePolicy, 1).maximum_storage_bytes -= 1
        db.commit()
        # A link-only write can make the detached object billable again.
        db.add(MessageVersionAttachment(message_version_id=vid, attachment_id=aid))
        with pytest.raises(StorageExceeded) as over:
            db.commit()
        db.rollback()
        assert over.value.details['shortage_bytes'] == 1
        assert usage(db, owner) == {**initial, 'notes': initial['notes'] + 7, 'attachments': 0}
        assert db.query(MessageVersionAttachment).count() == 0
