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


def test_pg_file_formats_retry_exact_capacity_and_replay(projection_client, monkeypatch):
    """Read the canonical rows after a real rejected write and a retained retry."""
    import gzip
    import io
    import zipfile
    from pathlib import Path

    from app.core.config import get_settings
    from app.models.import_record import ImportRecord
    from app.models.message_version import MessageVersion
    from app.services.search.projection_check import inspect_projection
    from background_job_test_utils import process_queued_jobs
    from test_adaptive_import_api import _create, _save_mapping
    from test_canjson_parser import _jsonl, _manifest, _message

    client, factory = projection_client
    source_root = Path(get_settings().import_storage_dir)

    def usage():
        response = client.get("/api/me/storage?limit=0")
        assert response.status_code == 200
        return response.json()["used_bytes"]

    def limit(size):
        response = client.put("/api/admin/features", json={
            "storage_quota_enabled": True, "maximum_storage_bytes": size,
            "maximum_import_files": 1, "maximum_import_size_mb": 1,
            "maximum_canonical_messages": 1, "maximum_bundle_entries": 1,
        })
        assert response.status_code == 200
        caps = client.get("/api/auth/capabilities").json()
        assert caps["maximum_storage_bytes"] == size
        assert caps["maximum_import_files"] == caps["maximum_bundle_entries"] == 0

    def transcript(label):
        question, answer = f"问题 {label} Ω", f"回答 {label} 🪶"
        markdown = f"## User\n\n{question}\n\n## Assistant\n\n{answer}"
        return [("user", question), ("assistant", answer)], markdown.encode()

    def sources():
        body = {"metadata": {"powered_by": "ChatGPT Exporter", "title": "Synthetic"},
                "messages": [{"role": "Prompt", "say": "JSON 你好"}]}
        yield "direct", [("source.json", json.dumps(body).encode(), "application/json")], [[("user", "JSON 你好")]]
        yield "direct", [("source.canonical.jsonl.gz", gzip.compress(_jsonl(_manifest(), _message())),
                          "application/gzip")], [[("user", "# Heading\n\nBody")]]
        for ext in ("md", "txt", "html", "zip", "zip64"):
            expected, data = transcript(ext)
            mime = "text/markdown" if ext == "md" else "text/plain"
            if ext == "html":
                data = (f'<article data-message-author-role="user">{expected[0][1]}</article>'
                        f'<script>ignore()</script><article data-message-author-role="assistant">'
                        f'{expected[1][1]}</article>').encode()
                mime = "text/html"
            if ext in ("zip", "zip64"):
                stream = io.BytesIO()
                with monkeypatch.context() as patch:
                    if ext == "zip64":
                        # Force the ZIP64 directory and member headers independently of
                        # the separate multi-GiB scale run. Never change reader limits.
                        patch.setattr(zipfile, "ZIP64_LIMIT", 1)
                    with zipfile.ZipFile(stream, "w") as archive:
                        archive.writestr("conversation.md", data)
                        archive.writestr("manifest.json", '{"version":"1","messages":[{},{}],"assets":[]}')
                data, mime = stream.getvalue(), "application/zip"
                assert (b"PK\x06\x06" in data) == (ext == "zip64")
            yield "adaptive", [(f"{ext}.{'zip' if ext == 'zip64' else ext}", data, mime)], [expected]

    def check_import(mode, files, expected):
        label = files[0][0]
        with factory() as db:
            committed = db.query(Conversation).count()
        before = usage()
        cost = sum(len(body.encode()) for transcript_rows in expected for _, body in transcript_rows)
        limit(before + cost - 1)
        if mode == "direct":
            response = client.post("/api/imports/preview", files={"files": files[0]})
            assert response.status_code == 200, label
            iid = response.json()["import_id"]
        else:
            preview = _create(client, files)
            if not preview["can_import"]:
                preview = _save_mapping(client, preview, f"Synthetic {label}")
            assert preview["can_import"] and preview["conversation_count"] == len(expected), label
            iid = preview["import_id"]
        url = f"/api/imports/{iid}/commit"
        assert client.post(url, json={}).status_code == 202, label
        run(iid)
        task = client.get(f"/api/tasks/{iid}").json()
        assert task["status"] == "failed" and task["failure"]["code"] == "ACCOUNT_STORAGE_EXCEEDED", label
        assert usage() == before and (source_root / iid).is_dir(), label
        with factory() as db:
            assert db.query(Conversation).count() == committed
            assert db.get(ImportRecord, uuid.UUID(iid)).artifacts
        limit(before + cost)
        retry = client.post(f"/api/tasks/{iid}/retry")
        assert retry.status_code == 200 and retry.json()["status"] == "queued", (label, retry.status_code)
        run(iid)
        replay = client.post(url, json={})
        assert replay.status_code == 200, (label, replay.status_code)
        ids = replay.json()["conversation_ids"]
        assert len(set(ids)) == len(ids) == len(expected)
        assert client.post(url, json={}).json()["conversation_ids"] == ids
        assert usage() == before + cost and not (source_root / iid).exists(), label
        with factory() as db:
            assert db.query(Conversation).count() == committed + len(ids)
            for cid, transcript_rows in zip(ids, expected, strict=True):
                conversation = db.get(Conversation, uuid.UUID(cid))
                assert conversation.message_count == len(transcript_rows) and conversation.turn_count == 1
                assert conversation.owner_user_id == db.get(ImportRecord, uuid.UUID(iid)).owner_user_id
                actual = db.execute(select(Message.role, MessageVersion.display_text)
                                    .join(MessageVersion, MessageVersion.id == Message.current_version_id)
                                    .where(Message.conversation_id == conversation.id)
                                    .order_by(Message.order_key)).all()
                assert actual == transcript_rows, label
                assert not inspect_projection(db, conversation.id, deep=True).counts
        return ids

    limit(0)
    for case in sources():
        check_import(*case)
    first, a = transcript("batch-one")
    second, b = transcript("batch-two")
    batch = check_import("adaptive", [("a.md", a, "text/markdown"), ("b.md", b, "text/markdown")],
                         [first, second])
    # Export at the exact capacity, in reverse selection order. Read the actual
    # downloaded bytes back through the upload/analysis and worker paths.
    request = {"conversation_ids": batch[::-1]}
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    path = "/api/conversations/batch-export"
    response = client.post(path, json=request, headers=headers)
    assert response.status_code == 202
    job = response.json()["job_id"]
    process_queued_jobs(until_job_id=job)
    assert client.post(path, json=request, headers=headers).json()["job_id"] == job
    task = client.get(f"/api/tasks/{job}").json()
    assert task["status"] == "committed"
    download = client.get(task["result"]["download_url"])
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        assert archive.testzip() is None and len(archive.namelist()) == 2
    copied = check_import("adaptive", [("restored.zip", download.content, "application/zip")], [second, first])
    assert not set(batch).intersection(copied)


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


def test_pg_projection_snapshot_streams_one_read_only_cut_and_cancels(projection_client, monkeypatch):
    from scripts import check_search_projection as audit

    client, factory = projection_client
    engine = factory.kw['bind']
    last = uuid.UUID(target(client))
    with factory() as db:
        owner = db.get(Conversation, last).owner_user_id
        # More than one maximum-size repair page. Empty titles need no documents.
        db.execute(Conversation.__table__.insert(), [dict(
            id=uuid.UUID(int=i), owner_user_id=owner, title='', display_title='', status='archived',
            parser_version='fixture', source_type='manual', source_profile='manual') for i in range(1, 52)])
        db.commit()
    before = audit.review_snapshot(engine)
    assert before['comparable'] and before['totals']['scanned'] == 52 and not before['differences']
    original = audit.inspect_projection
    seen, transactions, streams, reads = [], set(), [], set()

    def trace(connection, cursor, statement, params, context, _many):
        if connection is writing:
            return
        reads.add(statement.strip().split()[0].upper())
        assert 'FOR UPDATE' not in statement.upper()
        if 'FROM conversations' in statement and 'ORDER BY conversations.id' in statement:
            assert 'LIMIT' not in statement and 'OFFSET' not in statement
            streams.append((context.execution_options.get('yield_per'), cursor.name))

    def inspect(db, cid):
        transactions.add(tuple(db.execute(text(
            "SELECT current_setting('transaction_isolation'),current_setting('transaction_read_only'),"
            "pg_backend_pid(),pg_current_snapshot()::text")).one()))
        seen.append(cid)
        if len(seen) == 1:
            writer.get(Conversation, last).status = 'archived'
            writer.query(SearchDocument).filter_by(conversation_id=last, document_type='conversation').one().title = 'stale'
            writer.commit()
        return original(db, cid)

    with factory() as writer, monkeypatch.context() as patch:
        writing = writer.connection()
        patch.setattr(audit, 'inspect_projection', inspect)
        event.listen(engine, 'before_cursor_execute', trace)
        try:
            during = audit.review_snapshot(engine, expect_binding=before['binding_digest'])
        finally:
            event.remove(engine, 'before_cursor_execute', trace)
    assert reads == {'SET', 'SELECT'} and len(streams) == 1 and all(streams[0])
    assert len(transactions) == 1 and next(iter(transactions))[:2] == ('repeatable read', 'on')
    assert len(set(seen)) == len(seen) == 52 and seen[-1] == last
    assert during['totals'] == before['totals'] and during['differences'] == {}
    assert during['document_digests'] == before['document_digests']
    assert during['snapshot_digest'] == audit._hash(next(iter(transactions))[-1])
    stops = iter([False, False, True])
    checked_out = engine.pool.checkedout()
    with pytest.raises(audit.ReviewError, match='Cancelled'):
        audit.review_snapshot(engine, cancelled=lambda: next(stops))
    assert engine.pool.checkedout() == checked_out
    after = audit.review_snapshot(engine)
    assert after['totals']['archived'] == 52 and after['differences'] == {'conversation.content': 1}
    assert after['scope_digest'] != before['scope_digest']
    assert after['document_digests']['conversation'] != before['document_digests']['conversation']
    assert after['document_counts'] == before['document_counts']
    assert after['dry_run'] and not {'confirmation', 'next_offset', 'resume'}.intersection(after)
    with pytest.raises(audit.ReviewError, match='binding'):
        audit.review_snapshot(engine, expect_binding=before['binding_digest'])
    with pytest.raises(audit.ReviewError, match='revision changed'):
        audit.review_page(engine, limit=50, confirm=after['binding_digest'])
    with monkeypatch.context() as patch:
        import sys
        for flags in (['--snapshot', '--apply', '--confirm-token', after['binding_digest']],
                      ['--snapshot', '--limit', '1'], ['--expect-binding', before['binding_digest']]):
            patch.setattr(sys, 'argv', ['check_search_projection', *flags])
            with pytest.raises(SystemExit) as error:
                audit.main()
            assert error.value.code == 2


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
        from scripts.check_search_projection import review_snapshot
        waiting = review_snapshot(engine)
        assert not waiting['comparable'] and waiting['totals']['pending'] == 1
        job.status = 'committed'
        db.commit()
        settled = review_snapshot(engine)
        assert settled['job_digest'] != waiting['job_digest'] and not settled['totals'].get('pending')
        assert settled['binding_digest'] != waiting['binding_digest']
        version = db.get(MessageVersion, current)
        original_version = version.search_document_version
        version.search_document_version = 'synthetic-foreign'
        db.commit()
        foreign = review_snapshot(engine)
        assert not foreign['comparable'] and foreign['totals']['older_index_version'] > 0
        assert foreign['scope_digest'] != settled['scope_digest']
        version.search_document_version = original_version
        victim = db.query(Message).filter_by(conversation_id=other).first()
        victim.current_version_id = db.query(Message).filter_by(conversation_id=cid).first().current_version_id
        victim_id = victim.id
        db.commit()
    blocked = review_page(engine, verify_files=True)
    assert blocked['totals']['blocked'] == 2 and blocked['differences']['source.current_version'] == 1
    assert not blocked['confirmation']
    assert client.get(f'/api/conversations/{other}/dialogue-index').status_code == 409
    before = contents(str(cid))
    assert client.patch(f'/api/messages/{victim_id}', json={'content_markdown': 'wrong parent'}).status_code == 409
    assert contents(str(cid)) == before


def test_pg_edit_two_turns_mixed_body_hash_and_attachment_order(projection_client):
    from app.models.attachment import Attachment, MessageVersionAttachment
    from app.models.background_job import BackgroundJob
    from app.models.message_version import MessageVersion
    from app.services.background_jobs import claim_next_job, process_background_job
    from app.services.canonical.stream_persistence import conversation_hash, ordered_hash_rows
    from app.services.import_pipeline.canonical_draft import content_hash
    from app.services.search.projection_check import inspect_projection
    from background_job_test_utils import process_queued_jobs
    from test_incremental_derived_index import snapshot

    client, factory = projection_client
    cid = _fixture(client)
    first, middle, question, last = contents(str(cid))
    # Finish the import fixture's own follow-up jobs before measuring edits.
    process_queued_jobs()
    with factory() as db:
        scan = claim_next_job(db, job_type="content_noise_scan", exclude_job_types=())
        assert scan is not None
        claim = db.info["claimed_background_execution"]
        db.commit()
    process_background_job(scan, session_factory=factory, expected_execution=claim)
    with factory() as db:
        assert db.get(BackgroundJob, scan).status == "committed"
        assert not db.query(BackgroundJob).filter_by(status="queued").count()
        original = snapshot(db, cid, (middle.id, question.id, last.id))
        attachment = db.query(Attachment).filter_by(conversation_id=cid).one().id
        revision = db.get(Conversation, cid).offline_revision
    for blank in ("", " \t\n"):
        assert client.patch(f"/api/messages/{middle.id}", json={"content_markdown": blank}).status_code == 400
    with factory() as db:
        assert db.get(Conversation, cid).offline_revision == revision
        assert not db.query(BackgroundJob).filter_by(status="queued").count()
    changes = [
        (middle, "## 更新\n\n$$\nx^2 + y^2 = z^2\n$$\n\n```py\nprint(42)\n```"),
        (question, f"[one](cr-asset://{attachment})\n\n[two](cr-asset://{attachment})"),
        (last, "# Last\n\n" + "长" * 175000),
    ]
    for message, body in changes:
        response = client.patch(f"/api/messages/{message.id}", json={
            "base_version_id": str(message.current_version_id), "content_markdown": body,
        })
        assert response.status_code == 200
    with factory() as db:
        pending = db.query(BackgroundJob).filter_by(status="queued", job_type="conversation_derived_rebuild").one()
        assert set(pending.payload["message_ids"]) == {str(item.id) for item, _ in changes}
    assert process_queued_jobs()
    current = contents(str(cid))
    assert current[0] == first
    assert [r.display_text for r in current[1:]] == [body for _, body in changes]
    with factory() as db:
        c = db.get(Conversation, cid)
        assert (c.message_count, c.turn_count) == (4, 2)
        assert snapshot(db, cid, (middle.id, question.id, last.id)) == original
        for row, _ in changes:
            assert db.get(MessageVersion, row.current_version_id).display_text == row.display_text
        occurrences = db.query(MessageVersionAttachment).filter_by(message_version_id=current[2].current_version_id)
        assert [(link.attachment_id, link.block_index) for link in occurrences.order_by(
            MessageVersionAttachment.display_order)] == [(attachment, 0), (attachment, 1)]
        assert not inspect_projection(db, cid).counts
        joined = "\n".join(db.get(MessageVersion, m.current_version_id).plain_text for m in current)
        assert c.content_hash == conversation_hash(ordered_hash_rows(db, cid)) == content_hash(joined)
        # An empty legacy body is valid input to the ordered digest, including
        # at a page boundary. No new blank edit is accepted by the API.
        for row, value in zip(current, ["", "\r\n  ", "文" * 682, "大" * 175000], strict=True):
            db.get(MessageVersion, row.current_version_id).plain_text = value
        db.flush()
        assert conversation_hash(ordered_hash_rows(db, cid)) == content_hash("\n\n\n" + "文" * 682 + "\n" + "大" * 175000)
        db.rollback()


def test_pg_edit_rollback_includes_save_receipt_and_queued_work(projection_client, monkeypatch):
    from app.api.routes import messages
    from app.models.background_job import BackgroundJob
    from app.models.conversation_event import ConversationEvent
    from app.models.message_version import MessageVersion
    from app.services.editing import message_edit_service as edits
    from app.services.search.projection_check import inspect_projection
    from background_job_test_utils import process_queued_jobs

    client, factory = projection_client
    cid = target(client)
    process_queued_jobs()
    original = contents(cid)
    mid, operation = original[-1].id, uuid.uuid4()
    body = dict(content_markdown="### Changed\n\nnew text", operation_id=str(operation),
                base_version_id=str(original[-1].current_version_id))
    path = f"/api/messages/{mid}"
    with factory() as db:
        revision = db.get(Conversation, uuid.UUID(cid)).offline_revision
        jobs = db.query(BackgroundJob).count()
    for module, name in ((edits, "_create_version"), (edits, "_write_event"),
                         (messages, "_apply_removed_attachment_actions"),
                         (messages, "queue_conversation_derived_rebuild")):
        original_step = getattr(module, name)
        reached = []

        def interrupt(*args, **kwargs):
            original_step(*args, **kwargs)
            reached.append(name)
            raise edits.MessageEditError("Synthetic conflict", 409)

        with monkeypatch.context() as patch:
            patch.setattr(module, name, interrupt)
            assert client.patch(path, json=body).status_code == 409
        assert reached == [name]
        assert contents(cid) == original
        with factory() as db:
            assert db.get(Conversation, uuid.UUID(cid)).offline_revision == revision
            assert db.query(MessageVersion).filter_by(message_id=mid).count() == 1
            assert db.get(ConversationEvent, operation) is None
            assert db.query(BackgroundJob).count() == jobs

    assert client.patch(path, json=body).status_code == 200
    receipt = client.patch(path, json=body)
    assert receipt.status_code == 200 and receipt.json()["operation_id"] == str(operation)
    assert client.patch(path, json={**body, "content_markdown": "different"}).status_code == 409
    assert process_queued_jobs()
    with factory() as db:
        assert db.query(MessageVersion).filter_by(message_id=mid).count() == 2
        assert db.query(BackgroundJob).count() == jobs + 1
        assert db.get(ConversationEvent, operation).target_version_id == db.get(Message, mid).current_version_id
        assert not inspect_projection(db, uuid.UUID(cid)).counts


def test_pg_stats_cannot_publish_an_older_edit(projection_client, monkeypatch):
    from app.models.message_version import MessageVersion
    from app.services.canonical import stream_persistence as stream
    from app.services.editing.message_edit_service import edit_message, refresh_conversation_stats
    from app.services.import_pipeline.canonical_draft import content_hash

    client, factory = projection_client
    cid = uuid.UUID(target(client))
    first, last = contents(str(cid))
    original = stream.conversation_hash
    reads = []

    def concurrent_commit(rows):
        value = original(rows)
        reads.append(value)
        if len(reads) == 1:
            # Rebuilds hold KEY SHARE during the pass. A concurrent edit can
            # commit after its cursor opened, before statistics are published.
            with factory() as writer:
                writer.execute(text("SET LOCAL lock_timeout = '1500ms'"))
                edit_message(writer, first.id, "new question " + "文" * 5000, rebuild_derived=False)
                writer.commit()
        return value

    monkeypatch.setattr(stream, "conversation_hash", concurrent_commit)
    with factory() as db:
        before = db.get(Conversation, cid).offline_revision
        db.execute(text("SELECT id FROM conversations WHERE id=:id FOR KEY SHARE"), {"id": cid})
        refresh_conversation_stats(db, cid, bump_revision=False)
        db.commit()
    with factory() as db:
        current = db.get(Conversation, cid)
        body = [db.get(MessageVersion, db.get(Message, m.id).current_version_id).plain_text for m in (first, last)]
        assert current.offline_revision == before + 1
        assert current.content_hash == content_hash("\n".join(body)) != reads[0]
        assert current.first_user_message == body[0]
        assert (current.turn_count, current.message_count) == (1, 2)
        assert len(reads) == 2
        refresh_conversation_stats(db, cid, bump_revision=False)
        assert len(reads) == 3


def test_pg_synchronous_edits_do_not_replace_unrelated_projections(projection_client):
    import hashlib
    from app.services.editing.message_edit_service import (
        edit_message, merge_messages, restore_message_version, split_message,
    )
    from app.services.search.projection_check import inspect_projection
    from test_incremental_derived_index import snapshot

    client, factory = projection_client
    cid = _fixture(client)
    first, middle, question, last = contents(str(cid))
    with factory() as db:
        original = snapshot(db, cid, (middle.id,))
        assert original[0] and original[1]
        for step in ("create", "replace", "restore"):
            if step == "create":
                edit_message(db, middle.id, "inline $x+1$ and code `a`")
            elif step == "replace":
                edit_message(db, middle.id, "```py\nprint(42)\n```", save_mode="replace_current",
                             base_content_hash=hashlib.sha256(b"inline $x+1$ and code `a`").hexdigest())
            else:
                restore_message_version(db, middle.id, middle.current_version_id)
            db.commit()
            db.expire_all()
            assert snapshot(db, cid, (middle.id,)) == original
            assert not inspect_projection(db, cid).counts
        assert contents(str(cid))[::2] == [first, question]
        assert contents(str(cid))[-1] == last
        parts = split_message(db, middle.id, split_offset=len("Original "))
        inserted = parts.new_message.id
        db.commit()
        db.expire_all()
        assert snapshot(db, cid, (middle.id, inserted)) == original
        assert not inspect_projection(db, cid).counts
        merge_messages(db, [middle.id, inserted], separator=" ")
        db.commit()
        db.expire_all()
        assert snapshot(db, cid, (middle.id, inserted)) == original
        assert not inspect_projection(db, cid).counts
        assert db.get(Message, inserted).is_deleted
    # The low-level helper includes tombstones. Split and merge renumber
    # the visible keys, so verify ordering and the retired row separately.
    after = contents(str(cid))
    assert [m.id for m in after] == [first.id, middle.id, question.id, last.id, inserted]
    assert [m.order_key for m in after[:4]] == [f"{i:06d}" for i in range(1, 5)]
    assert after[-1].order_key.startswith("deleted-")
    for row, old in zip((after[0], after[2], after[3]), (first, question, last), strict=True):
        assert (row.current_version_id, row.display_text, row.author_label) == (
            old.current_version_id, old.display_text, old.author_label)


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


def test_pg_split_preserves_history_anchors_and_only_selected_objects(projection_client):
    from app.models.annotation import ConversationAnnotation
    from app.models.attachment import Attachment, AssetObject, MessageVersionAttachment
    from app.models.message_version import MessageVersion
    from app.models.reading_position import ReadingPosition
    from app.models.render_block import RenderBlock
    from app.services.editing.message_edit_service import edit_message, select_message_version
    from app.services.search.projection_check import inspect_projection

    client, factory = projection_client
    cid = _fixture(client)
    user, answer = contents(str(cid))[-2:]
    with factory() as db:
        subject = str(db.get(Conversation, cid).owner_user_id)
        original = db.query(Attachment).one()
        aid, asset = original.id, original.asset_object_id
        v2 = edit_message(db, answer.id, '## Second\n\nTwo').current_version.id
        v3 = edit_message(db, answer.id, '## Third\n\nThree').current_version.id
        select_message_version(db, answer.id, v2)
        # The only file occurs on a historical version of the selected question.
        edit_message(db, user.id, 'Revised question')
        db.add(Attachment(conversation_id=cid, original_filename='unselected', display_name='unselected'))
        block = db.query(RenderBlock).filter_by(message_version_id=v2, block_index=0).one()
        locator = {'block_id': str(block.id), 'version_id': str(v2), 'message_id': str(answer.id),
                   'current_version_id': str(v2), 'character_offset': 2, 'order_key': 'old',
                   'ordinal': 4, 'progress': 70, 'scroll_ratio': .7}
        db.add(ReadingPosition(conversation_id=cid, subject_key=subject, message_id=answer.id,
                               block_index=0, scroll_offset=12, anchor_data=locator))
        parent = ConversationAnnotation(conversation_id=cid, subject_key=subject, message_id=answer.id,
            message_version_id=v2, metadata_={'anchor': locator}, comment_markdown=f'[x](cr-asset://{aid})')
        db.add(parent)
        db.flush()
        db.add(ConversationAnnotation(conversation_id=cid, subject_key=subject, message_id=answer.id,
            message_version_id=v3, conflict_of_id=parent.id, comment_markdown='separate conflict'))
        db.add(ConversationAnnotation(conversation_id=cid, subject_key=str(uuid.uuid4()), message_id=answer.id,
            message_version_id=v3, comment_markdown='unrelated identity'))
        db.commit()
        expected_digest = db.get(AssetObject, asset).sha256
    before = contents(str(cid))
    route = f'/api/conversations/{cid}/split-workspace/requests'
    body = {'mode': 'discrete_copy', 'message_ids': [str(answer.id), str(user.id)]}
    headers = {'Idempotency-Key': 'history-copy'}
    result = client.post(route, json=body, headers=headers)
    assert result.status_code == 200, result.text
    assert client.post(route, json=body, headers=headers).json() == result.json()
    target_id = uuid.UUID(result.json()['conversations'][0]['conversation_id'])
    assert contents(str(cid)) == before
    copied_question, copied_answer = contents(str(target_id))
    assert copied_question.display_text == 'Revised question' and copied_answer.display_text == '## Second\n\nTwo'
    with factory() as db:
        assert db.query(Conversation).count() == 2
        versions = db.query(MessageVersion).filter_by(message_id=copied_answer.id).order_by(
            MessageVersion.version_number).all()
        assert [v.display_text for v in versions] == [answer.display_text, '## Second\n\nTwo', '## Third\n\nThree']
        assert [v.based_on_version_id for v in versions[1:]] == [v.id for v in versions[:2]]
        assert copied_answer.current_version_id == versions[1].id
        clone = db.query(Attachment).filter_by(conversation_id=target_id).one()
        assert clone.id != aid and clone.asset_object_id == asset
        assert db.query(AssetObject).one().sha256 == expected_digest
        old_question = db.query(MessageVersion).filter_by(message_id=copied_question.id, version_number=1).one()
        assert str(clone.id) in old_question.display_text and str(aid) not in old_question.display_text
        assert db.query(MessageVersionAttachment).filter_by(attachment_id=clone.id).one().message_version_id == old_question.id
        position = db.query(ReadingPosition).filter_by(conversation_id=target_id).one()
        assert position.message_id == copied_answer.id and position.scroll_offset == 12
        new_block = db.query(RenderBlock).filter_by(message_version_id=versions[1].id, block_index=0).one()
        assert position.anchor_data == {**{k: v for k, v in locator.items() if k != 'scroll_ratio'},
            'block_id': str(new_block.id), 'message_id': str(copied_answer.id),
            'version_id': str(versions[1].id), 'current_version_id': str(versions[1].id),
            'order_key': copied_answer.order_key, 'ordinal': 2, 'progress': 100}
        assert db.query(ReadingPosition).filter_by(conversation_id=cid).one().anchor_data == locator
        annotations = db.query(ConversationAnnotation).filter_by(conversation_id=target_id).all()
        assert len(annotations) == 2
        original = next(row for row in annotations if not row.conflict_of_id)
        assert original.comment_markdown == f'[x](cr-asset://{clone.id})'
        assert original.metadata_['anchor']['block_id'] == str(new_block.id)
        assert original.message_version_id == versions[1].id
        assert next(row for row in annotations if row.conflict_of_id).conflict_of_id == original.id
        assert not inspect_projection(db, target_id).counts
    # In a narrower selection the note is the only link to this object.
    note_only = client.post(route, json={"mode": "discrete_copy", "message_ids": [str(answer.id)]},
                            headers={"Idempotency-Key": "annotation-only-file"})
    assert note_only.status_code == 200
    cid2 = uuid.UUID(note_only.json()["conversations"][0]["conversation_id"])
    with factory() as db:
        binding = db.query(Attachment).filter_by(conversation_id=cid2).one()
        assert binding.asset_object_id == asset and binding.id != aid
        assert not db.query(MessageVersionAttachment).filter_by(attachment_id=binding.id).count()
        assert db.query(ConversationAnnotation).filter_by(conversation_id=cid2, conflict_of_id=None).one(
        ).comment_markdown == f'[x](cr-asset://{binding.id})'
        assert not inspect_projection(db, cid2).counts


def test_pg_native_append_dense_occurrences_keep_receipts_and_identity(projection_client, monkeypatch, tmp_path):
    import tempfile
    from app.models.attachment import Attachment, AssetObject, MessageVersionAttachment
    from app.services.adaptive_import import append_choices, native_append_source as native
    from app.services.search.projection_check import inspect_projection
    from test_append_existing_conversation import ready

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    client, factory = projection_client
    cid, destination = _fixture(client), target(client)
    before = contents(str(cid))
    vid = before[-2].current_version_id
    with factory() as db:
        original = db.query(Attachment).filter_by(conversation_id=cid).one()
        asset = db.get(AssetObject, original.asset_object_id)
        assert native.attachment_usable(original, asset)
        original_link = db.query(MessageVersionAttachment).filter_by(message_version_id=vid).one()
        original_id = str(original_link.attachment_id)
        descriptors = [native.attachment_descriptor(original_link, original, asset)]
        owner = db.get(Conversation, cid).owner_user_id
        # Many independent same-name bindings to one object, a missing file and
        # repeated uses of one binding. Deliberately shuffle text and display order.
        for i in range(428):
            absent = i == 402
            item = original if i >= 403 else Attachment(
                id=uuid.uuid4(), conversation_id=cid, original_filename="同名 [1].csv", display_name="同名 [1].csv",
                asset_object_id=None if absent else asset.id, scan_status="not_available" if absent else original.scan_status,
                status="missing" if absent else "available", resolution_status="missing" if absent else "resolved",
                metadata_={"rank": i, "title": "中文"},
            )
            link = MessageVersionAttachment(id=uuid.uuid4(), message_version_id=vid, attachment_id=item.id,
                occurrence_key=f"{'中aZ'[i % 3]}-{i}", display_order=500-i, placement="inline", relation_type="file",
                display_mode="card", caption=f"caption {i}", alt_text="a\nb")
            db.add_all([item, link])
            descriptors.append(native.attachment_descriptor(link, item, None if absent else asset))
        db.flush()
        message = db.get(Message, before[-2].id)
        expected = append_choices.digest([str(message.id), str(vid), message.content_hash, sorted(descriptors)])
        page = native.read_page(db, owner, native.create_book(db, db.get(Conversation, cid)), 0)
        assert page[2]["signature"] == expected
        assert (page[2]["assets"], page[2]["missing"]) == (404, 1)
        db.commit()
        bind = db.get_bind()

    iid, meta = ready(client, destination, str(cid))
    selection = {"target": destination, "edition": meta["edition"], "volume": 0,
                 "ranges": [[0, 1], [2, 3]], "selected_count": 2}
    approved = review(client, iid, selection)
    assert (approved["add"], approved["missing"]) == (2, 1)
    body = {**selection, "receipt": approved["receipt"]}
    declined = client.post(endpoint(iid, "confirm"), json=body)
    assert declined.status_code == 409 and declined.json()["detail"]["code"] == "APPEND_REVIEW_CHANGED"
    assert len(contents(destination)) == 2
    body["allow_partial"] = True
    assert client.post(endpoint(iid, "confirm"), json=body).status_code == 202
    lookups = []

    def count_bindings(conn, cursor, sql, params, *args):
        if "FROM attachments" in sql and "attachments.source_attachment_id IN" in sql:
            lookups.append(len(params))

    event.listen(bind, "before_cursor_execute", count_bindings)
    try:
        run(iid)
    finally:
        event.remove(bind, "before_cursor_execute", count_bindings)
    receipt = client.post(endpoint(iid, "confirm"), json=body)
    assert receipt.status_code == 200 and receipt.json()["result"]["added"] == 2
    assert 1 <= len(lookups) <= 4 and max(lookups) <= 205
    assert not list(tmp_path.glob(".append-assets-*"))
    assert contents(str(cid)) == before
    rows = contents(destination)
    assert len(rows) == 4 and rows[-2].display_text == before[0].display_text
    with factory() as db:
        def occurrences(version):
            return db.execute(select(MessageVersionAttachment.occurrence_key, MessageVersionAttachment.display_order,
                MessageVersionAttachment.caption, MessageVersionAttachment.alt_text, MessageVersionAttachment.block_index,
                MessageVersionAttachment.placement, MessageVersionAttachment.relation_type, Attachment.original_filename,
                Attachment.asset_object_id).join(Attachment, MessageVersionAttachment.attachment_id == Attachment.id)
                .filter(MessageVersionAttachment.message_version_id == version)
                .order_by(MessageVersionAttachment.display_order, MessageVersionAttachment.occurrence_key)).all()

        copied = occurrences(rows[-1].current_version_id)
        assert len(copied) == 429 and copied == occurrences(vid)
        tid = uuid.UUID(destination)
        assert db.query(Attachment).filter_by(conversation_id=tid).count() == 404
        assert db.query(AssetObject).count() == 1
        assert not inspect_projection(db, tid).counts
        assert original_id not in rows[-1].display_text
        assert "cr-asset://" in rows[-1].display_text
    again, meta = ready(client, destination, str(cid))
    repeated = review(client, again, {**selection, "edition": meta["edition"]})
    assert (repeated["skip"], repeated["add"]) == (2, 0)
    from background_job_test_utils import process_queued_jobs
    split = client.post(f"/api/conversations/{cid}/split-workspace/requests",
                        headers={"Idempotency-Key": "dense-selection", "Prefer": "respond-async"},
                        json={"mode": "discrete_copy", "message_ids": [str(before[-2].id)]})
    assert split.status_code == 202
    task_id = split.json()["job_id"]
    process_queued_jobs(until_job_id=task_id)
    result = client.get(f"/api/tasks/{task_id}").json()
    assert result["status"] == "committed", result.get("error_message")
    copy, = contents(result["result"]["conversation_ids"][0])
    with factory() as db:
        assert occurrences(copy.current_version_id) == copied
        assert db.query(AssetObject).count() == 1
        assert not inspect_projection(db, uuid.UUID(result["result"]["conversation_ids"][0])).counts
        from app.services.editing.conversation_merge_service import validate_source_attachment_integrity
        owners = {before[-2].id: cid}
        with pytest.raises(ValueError, match="missing render block"):
            validate_source_attachment_integrity(db, owners, [vid])
        misplaced = db.query(MessageVersionAttachment).filter_by(message_version_id=vid, block_index=None).first()
        misplaced.block_index = 999
        db.flush()
        with pytest.raises(ValueError, match="missing render block"):
            validate_source_attachment_integrity(db, owners, [vid], preserve_unlocated=True)
        db.rollback()


def test_pg_native_append_stage_rollback_and_replay(projection_client, monkeypatch):
    from app.models.append_item import AppendItem
    from app.models.attachment import Attachment, AssetObject
    from app.models.conversation_event import ConversationEvent
    from app.models.import_record import ImportRecord
    from app.services import selective_append
    from app.services.adaptive_import import native_append_links, native_append_source
    from app.services.canonical import stream_persistence
    from app.services.search import search_indexer
    from app.services.search.projection_check import inspect_projection
    from test_append_existing_conversation import ready

    client, factory = projection_client
    source, dest = str(_fixture(client)), target(client)
    before, original, cid = contents(dest), contents(source), uuid.UUID(dest)
    iid, meta = ready(client, dest, source)
    chosen = {"target": dest, "edition": meta["edition"], "volume": 0, "ranges": [[2, 4]], "selected_count": 2}

    def submit():
        payload = {**chosen, "receipt": review(client, iid, chosen)["receipt"]}
        assert client.post(endpoint(iid, "confirm"), json=payload).status_code == 202
        return payload

    def verify(count):
        assert contents(source) == original
        with factory() as db:
            assert db.query(Attachment).filter_by(conversation_id=cid).count() == count
            assert db.query(AssetObject).count() == 1
            assert db.query(AppendItem).filter_by(conversation_id=cid).count() == count * 2
            assert db.query(ConversationEvent).filter_by(conversation_id=cid, event_type="messages_appended").count() == count
            assert db.get(Conversation, cid).message_count == 2 + count * 2
            assert not inspect_projection(db, cid).counts

    for module, name in (
        (stream_persistence, "_persist_one"),
        (native_append_links._Bindings, "publish"),
        (stream_persistence, "refresh_appended_stats"),
        (search_indexer, "rebuild_search_and_toc_for_conversation"),
        (selective_append, "_persist"),
    ):
        submit()
        calls = []
        real = getattr(module, name)

        def abort(*args, **kwargs):
            real(*args, **kwargs)
            calls.append(name)
            raise ValueError("Synthetic unpublished append")

        with monkeypatch.context() as patch:
            patch.setattr(module, name, abort)
            run(iid)
        assert calls == [name]
        with factory() as db:
            assert db.get(ImportRecord, uuid.UUID(iid)).status == "failed"
        assert contents(dest) == before
        verify(0)
    # If the local selection is truncated or reordered, a valid source and
    # matching message count alone must not allow the wrong rows to publish.
    for corrupt in ("truncate", "reorder"):
        submit()
        opened = []
        original_iter = native_append_source.ReviewedSelection.__iter__

        def damage(plan):
            opened.append(plan.file)
            plan.file.rollover()
            plan.file.seek(0)
            first, second = plan.file.read(plan._row.size), plan.file.read(plan._row.size)
            assert len(first) == len(second) == plan._row.size and first != second
            if corrupt == "truncate":
                plan.file.truncate(len(first) + 1)
            else:
                plan.file.seek(0)
                plan.file.write(second + first)
            return original_iter(plan)

        with monkeypatch.context() as patch:
            patch.setattr(native_append_source.ReviewedSelection, "__iter__", damage)
            run(iid)
        assert len(opened) == 1 and opened[0].closed
        with factory() as db:
            assert db.get(ImportRecord, uuid.UUID(iid)).status == "failed"
        assert contents(dest) == before
        verify(0)
    payload = submit()
    reads = []
    selected = selective_append.choices.selected

    def count_selection(*args, **kwargs):
        reads.append(True)
        yield from selected(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(selective_append.choices, "selected", count_selection)
        publish = native_append_links._Bindings.publish

        def check_visibility(*args, **kwargs):
            publish(*args, **kwargs)
            # The writer already inserted the rows. An independent reader
            # must still see the pre-append state, including the old references.
            assert contents(dest) == before
            verify(0)

        patch.setattr(native_append_links._Bindings, "publish", check_visibility)
        run(iid)
    assert len(reads) == 1, "Only one pass through the reviewed source selection is needed."
    receipt = client.post(endpoint(iid, "confirm"), json=payload)
    assert receipt.status_code == 200 and receipt.json()["result"]["added"] == 2
    assert len(contents(dest)) == 4
    verify(1)


def test_pg_copy_stage_failures_and_stale_selection_roll_back(projection_client, monkeypatch, tmp_path):
    import tempfile
    from app.models.attachment import Attachment
    from app.services.editing import conversation_merge_service as copy
    from app.services.editing.message_edit_service import (
        MessageEditError, edit_message, execute_conversation_split, merge_conversations,
        plan_conversation_split, split_conversation,
    )

    client, factory = projection_client
    source, other = _fixture(client), uuid.UUID(target(client))
    first = contents(str(source))[0]
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    for phase in ('creating', 'messages', 'source_refs', 'versions', 'blocks', 'annotations',
                  'headings', 'search', 'publishing'):
        def stop(step, *_):
            if step == phase:
                raise InterruptedError

        with factory() as db, pytest.raises(InterruptedError):
            merge_conversations(db, [source, other], progress_callback=stop)
        with factory() as db, pytest.raises(InterruptedError):
            groups = plan_conversation_split(db, conversation_id=source, mode="range_copy", start_message_id=first.id)
            execute_conversation_split(db, conversation_id=source, mode="range_copy", groups=groups,
                                       progress_callback=stop)
        assert not list(tmp_path.glob('reader-history-*'))
        with factory() as db:
            assert set(db.scalars(select(Conversation.id))) == {source, other}
            assert db.query(Attachment).count() == 1
    # A retry from fresh sessions must be readable in full, including all
    # source versions and bindings. Roll back these probes before the race.
    from app.services.search.projection_check import inspect_projection
    with factory() as db:
        copied = merge_conversations(db, [source, other])
        split = execute_conversation_split(db, conversation_id=source, mode="range_copy", groups=groups)[0]
        for result, count in ((copied, 6), (split, 4)):
            assert result.conversation.message_count == count
            assert db.query(Attachment).filter_by(conversation_id=result.conversation.id).count() == 1
            assert not inspect_projection(db, result.conversation.id).counts
        db.rollback()

    validate = copy._validate_attachment_copy
    def concurrent_change(*args):
        validate(*args)
        with factory() as writer:
            writer.execute(text("SET LOCAL lock_timeout = '2s'"))
            edit_message(writer, first.id, 'new committed version')
            writer.commit()

    with monkeypatch.context() as patch:
        patch.setattr(copy, '_validate_attachment_copy', concurrent_change)
        with factory() as db, pytest.raises(MessageEditError) as error:
            split_conversation(db, source, first.id)
        assert error.value.status_code == 409
    assert not list(tmp_path.glob('reader-history-*'))
    with factory() as db:
        assert set(db.scalars(select(Conversation.id))) == {source, other}
        assert contents(str(source))[0].display_text == 'new committed version'
        split_conversation(db, source, first.id)
        db.commit()
        assert db.query(Conversation).count() == 3


def test_pg_background_split_replay_atomic_retry_and_source_revision(projection_client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from app.models.administration import InstanceFeaturePolicy
    from app.models.background_job import BackgroundJob
    from app.models.conversation_split import ConversationSplitReceipt
    from app.services.account_storage import usage
    from app.services.editing import conversation_merge_service as copy
    from app.services.editing.message_edit_service import edit_message
    from app.services.search.projection_check import inspect_projection
    from background_job_test_utils import process_queued_jobs

    client, factory = projection_client
    cid = target(client)
    first, last = contents(cid)
    path = f"/api/conversations/{cid}/split-workspace"
    data = dict(mode="boundary_copy", boundary_message_id=str(first.id), titles=["Earlier", "Later"])

    def submit(key, body=None, prefer=True):
        headers = {"Idempotency-Key": key}
        if prefer:
            headers["Prefer"] = "respond-async"
        return client.post(path + "/requests", json=body or data, headers=headers)

    def task(identity):
        return client.get(f"/api/tasks/{identity}").json()

    def preview():
        index = client.get(f"/api/conversations/{cid}/dialogue-index")
        assert index.status_code == 200
        data["source_revision"] = index.json()["source_revision"]
        response = client.post(path + "/preview", json=data)
        assert response.status_code == 200
        assert data["source_revision"] is not None
        assert response.json()["source_revision"] == data["source_revision"]

    preview()
    small = submit("tiny")
    assert small.status_code == 200 and len(small.json()["conversations"]) == 2
    with factory() as db:
        # A short selection with a large historical version must also queue.
        edit_message(db, last.id, "测" * 175000)
        edit_message(db, last.id, "short again")
        db.commit()
    stale = submit("stale")
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "SPLIT_SOURCE_CHANGED"
    stale_preview = client.post(path + "/preview", json=data)
    assert stale_preview.status_code == 409 and stale_preview.json()["detail"]["code"] == "SPLIT_SOURCE_CHANGED"
    assert submit("tiny").json() == small.json()
    preview()
    original = contents(cid)
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(submit, ["copy", "copy"]))
    assert [r.status_code for r in replies] == [202, 202]
    job_id, repeat = (r.json()["job_id"] for r in replies)
    assert job_id == repeat
    assert submit("copy", prefer=False).status_code == 409
    assert submit("copy", {**data, "titles": ["other"]}).status_code == 409
    assert any(t["job_id"] == job_id and t["status"] == "queued" and t["cancellable"]
               for t in client.get("/api/tasks/active").json())
    with factory() as db:
        assert db.query(BackgroundJob).filter_by(job_type="conversation_split").count() == 1
        assert db.query(Conversation).count() == 3
        owner = db.get(Conversation, uuid.UUID(cid)).owner_user_id
        policy = db.get(InstanceFeaturePolicy, 1) or InstanceFeaturePolicy(id=1)
        policy.storage_quota_enabled = True
        policy.maximum_storage_bytes = sum(usage(db, owner).values()) + 1
        db.add(policy)
        db.commit()
    process_queued_jobs(until_job_id=job_id)
    assert task(job_id)["error_message"] == "ACCOUNT_STORAGE_EXCEEDED"
    with factory() as db:
        assert db.query(Conversation).count() == 3
        assert db.query(ConversationSplitReceipt).count() == 1
        db.get(InstanceFeaturePolicy, 1).maximum_storage_bytes = 0
        db.commit()
    assert client.post(f"/api/tasks/{job_id}/retry").json()["status"] == "queued"
    process_queued_jobs(until_job_id=job_id)
    done = task(job_id)
    assert done["status"] == "committed" and done["progress"] == 100
    assert done["processed_items"] == done["total_items"] == 2
    result = submit("copy")
    assert result.status_code == 200
    copies = result.json()["conversations"]
    assert [c["conversation_id"] for c in copies] == done["result"]["conversation_ids"]
    assert [c["title"] for c in copies] == data["titles"]
    with factory() as db:
        assert db.query(Conversation).count() == 5
        assert db.query(ConversationSplitReceipt).count() == 2
        for row, target_row in zip(original, copies, strict=True):
            assert contents(target_row["conversation_id"])[0].display_text == row.display_text
            assert not inspect_projection(db, uuid.UUID(target_row["conversation_id"])).counts
    assert contents(cid) == original

    cancel = submit("cancel").json()["job_id"]
    checkpoints = []
    index = copy.rebuild_search_documents_for_conversation

    def stop_in_second_half(*args, **kwargs):
        checkpoints.append(True)
        if len(checkpoints) == 2:
            assert submit("cancel").json()["job_id"] == cancel
            assert client.post(f"/api/tasks/{cancel}/cancel").status_code == 200
        return index(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(copy, "rebuild_search_documents_for_conversation", stop_in_second_half)
        process_queued_jobs(until_job_id=cancel)
    assert len(checkpoints) == 2 and task(cancel)["status"] == "cancelled"
    project = client.post("/api/projects", json={"name": "Disposable split destination"}).json()["id"]
    moved = submit("moved", {**data, "project_id": project}).json()["job_id"]
    assert client.patch(f"/api/projects/{project}", json={"is_archived": True}).is_success
    process_queued_jobs(until_job_id=moved)
    assert task(moved)["error_message"] == "SPLIT_DESTINATION_CHANGED"
    assert task(moved)["result"]["source_conversation_ids"] == [cid]
    assert client.post(f"/api/tasks/{moved}/retry").status_code == 409
    changed = submit("changed").json()["job_id"]
    with factory() as db:
        edit_message(db, first.id, "after admission")
        db.commit()
    process_queued_jobs(until_job_id=changed)
    assert task(changed)["error_message"] == "SPLIT_SOURCE_CHANGED"
    assert client.post(f"/api/tasks/{changed}/retry").status_code == 409
    with factory() as db:
        assert db.query(Conversation).count() == 5
        assert db.query(ConversationSplitReceipt).count() == 2
        surviving = set(db.scalars(select(Conversation.id))) - {uuid.UUID(cid)}
    preview()
    removed = submit("removed").json()["job_id"]
    assert client.delete(f"/api/conversations/{cid}").is_success
    process_queued_jobs(until_job_id=removed)
    assert task(removed)["error_message"] == "SPLIT_SOURCE_UNAVAILABLE"
    assert not task(removed)["result"].get("source_conversation_ids")
    assert client.post(f"/api/tasks/{removed}/retry").status_code == 409
    with factory() as db:
        assert set(db.scalars(select(Conversation.id))) == surviving
        assert db.query(ConversationSplitReceipt).count() == 0
