"""Test the same ordered chunk protocol used by the Web import dialog."""
import hashlib
import io
import json
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.models.attachment import AssetObject, Attachment
from app.models.background_job import BackgroundJob
from app.models.import_record import ImportRecord
from app.services.adaptive_import import archive_sources, web_upload
from app.services.feature_policies import get_feature_policy
from test_adaptive_import_api import _complete_analysis
from test_import_analysis_queue import database, source
from test_import_preview_api import client  # noqa: F401
from test_reader_extension import auth_client, paired  # noqa: F401


@pytest.fixture
def web_client(request, monkeypatch):
    web = request.getfixturevalue('client')
    monkeypatch.setenv('IMPORT_BOUNDED_ZIP_ENABLED', 'true')
    get_settings.cache_clear()
    with database() as db:
        row = get_feature_policy(db)
        for field in ('import_size_mb', 'import_total_mb', 'attachment_size_mb', 'bundle_object_mb',
                      'bundle_entries', 'bundle_objects', 'canonical_messages'):
            setattr(row, 'maximum_' + field, 0)
        db.commit()
    yield web
    get_settings.cache_clear()


def manifest(files):
    descriptions = []
    for name, body in files:
        digest = hashlib.sha256()
        for pos in range(0, len(body), web_upload.CHUNK_BYTES):
            digest.update(hashlib.sha256(body[pos:pos + web_upload.CHUNK_BYTES]).digest())
        descriptions.append({'name': name, 'size': len(body), 'root': digest.hexdigest()})
    return {'files': descriptions}


def part(c, url, offset, body, sha=None):
    return c.post(url, params={'offset': offset}, headers={'X-Chunk-SHA256': sha or hashlib.sha256(body).hexdigest()},
                  files={'chunk': ('part', body, 'application/octet-stream')})


def transfer(c, files):
    url = f'/api/adaptive-import/requests/{uuid.uuid4()}/chunks'
    spec = manifest(files)
    assert c.put(url, json=spec).json() == {'offset': 0}
    offset = 0
    for _, body in files:
        for pos in range(0, len(body), web_upload.CHUNK_BYTES):
            data = body[pos:pos + web_upload.CHUNK_BYTES]
            response = part(c, url, offset, data)
            assert response.status_code == 200, response.text
            offset += len(data)
    return response.json()['session']


def test_receipt_resumes_without_repeating_the_first_file_or_job(web_client):
    from sqlalchemy import event
    from app.models.source_artifact import SourceArtifact

    c, key = web_client, uuid.uuid4()
    receipt = f'/api/adaptive-import/requests/{key}'
    url = receipt + '/chunks'
    a, b = source(), source().replace(b'retained', b'second') + b' ' * web_upload.CHUNK_BYTES
    files = [('z.json', a), ('a.json', b)]
    spec = manifest(files)
    assert c.put(url, json=spec).json() == {'offset': 0}
    assert part(c, url, 0, a, '0'*64).status_code == 422

    def no_early_load(*args):
        pytest.fail('An intermediate part loaded the completed sources')

    event.listen(SourceArtifact, 'load', no_early_load)
    try:
        assert part(c, url, 0, a).json() == {'offset': len(a)}
        assert part(c, url, 0, a).status_code == 409
        assert c.put(url, json=manifest(files[::-1])).status_code == 409
        assert c.post('/api/adaptive-import/sessions', headers={'Idempotency-Key': str(key)},
                      files={'files': files[0]}).status_code == 409
        assert c.get(receipt).json()['receipt'] is None
        assert c.get('/api/adaptive-import/sessions').json()['total'] == 0
        with database() as db:
            record = db.query(ImportRecord).one()
            assert 'source_order' not in record.analysis_summary
            assert record.analysis_summary['web_bounds']['ends'] == [len(a), len(a) + len(b)]
        n = web_upload.CHUNK_BYTES
        assert part(c, url, len(a), b[:n]).json() == {'offset': len(a)+n}
    finally:
        event.remove(SourceArtifact, 'load', no_early_load)
    with database() as db:
        # Resume a transfer accepted by an older server with no offset index.
        record = db.query(ImportRecord).one()
        record.analysis_summary = {k: v for k, v in record.analysis_summary.items() if k != 'web_bounds'}
        db.commit()
    assert c.put(url, json=spec).json() == {'offset': len(a)+n}
    assert part(c, url, len(a)+n, b'x'*len(b[n:])).status_code == 422
    session = part(c, url, len(a)+n, b[n:]).json()['session']
    assert c.put(url, json=spec).json()['session']['import_id'] == session['import_id']
    assert c.get(receipt).json()['receipt']['import_id'] == session['import_id']
    with database() as db:
        assert db.query(BackgroundJob).count() == 1
        record = db.query(ImportRecord).one()
        from app.services.adaptive_import.ordering import ordered_artifacts
        assert [(a.filename, a.sha256) for a in ordered_artifacts(record)] == [
            (name, hashlib.sha256(body).hexdigest()) for name, body in files]
        assert record.total_bytes == len(a)+len(b)
        assert not {'web_manifest', 'web_bounds'} & record.analysis_summary.keys()
        get_feature_policy(db).maximum_import_files = 1
        db.commit()
    # An accepted receipt is still recoverable after the quota was lowered.
    assert c.put(url, json=spec).json()['session']['import_id'] == session['import_id']
    assert c.put(url, json=manifest(files[::-1])).status_code == 409
    with database() as db:
        get_feature_policy(db).maximum_import_files = 0
        db.commit()
    assert _complete_analysis(c, session)['state'] == 'READY'


@pytest.mark.parametrize(('field', 'code'), [('import_size_mb','FILE_TOO_LARGE'), ('import_total_mb','IMPORT_TOTAL_SIZE_LIMIT'), ('import_files','FILE_COUNT_LIMIT')])
def test_current_account_quota_applies_to_whole_upload_and_each_resume(web_client, field, code):
    c = web_client
    url = f'/api/adaptive-import/requests/{uuid.uuid4()}/chunks'
    spec = manifest([('one.md', b'1'), ('two.md', b'2' * (1024**2+1))])
    assert c.put(url, json=spec).json() == {'offset': 0}
    with database() as db:
        setattr(get_feature_policy(db), 'maximum_'+field, 1)
        db.commit()
    assert part(c, url, 0, b'1').json()['detail']['code'] == code
    assert c.put(url, json=spec).json()['detail']['code'] == code
    with database() as db:
        assert db.query(BackgroundJob).count() == 0
        assert db.query(ImportRecord).one().total_bytes == 0


def test_abandoned_chunk_staging_expires_but_accepted_session_survives(web_client):
    c = web_client
    url = f'/api/adaptive-import/requests/{uuid.uuid4()}/chunks'
    spec = manifest([('one.md', b'1'), ('two.md', b'2')])
    assert c.put(url, json=spec).status_code == 200
    assert part(c, url, 0, b'1').status_code == 200
    accepted = transfer(c, [('ok.json', source())])
    root = Path(get_settings().import_storage_dir)
    with database() as db:
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        row = db.query(ImportRecord).filter_by(status='receiving').one()
        stale = root / str(row.id)
        assert stale.is_dir()
        db.query(ImportRecord).update({'updated_at': datetime.now(timezone.utc) - timedelta(hours=25)})
        db.commit()
    from app.services.adaptive_import.web_upload_cleanup import expire_incomplete
    expire_incomplete(factory, lambda: True)
    assert not stale.exists()
    assert (root / accepted['import_id']).is_dir()
    assert _complete_analysis(c, accepted)['state'] == 'READY'


def test_many_attachments_and_turns_committed_with_bounded_catalog_reads(web_client, monkeypatch):
    c = web_client
    archive = io.BytesIO()
    files = {f'assets/a-{i}.txt': f'synthetic {i}'.encode() for i in range(150)}
    text = '# Synthetic transcript\n\n' + ''.join(
        f'## User\n\nQuestion {i}\n\n## Assistant\n\n[answer {i}](assets/a-{i}.txt)\n\n' for i in range(150))
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('conversation.md', text)
        z.writestr('manifest.json', json.dumps({'version':'1','messages':[], 'assets':[{'path': k, 'kind':'file'} for k in files]}))
        for name, body in files.items():
            z.writestr(name, body)
    ready = _complete_analysis(c, transfer(c, [('sample.zip', archive.getvalue())]))
    assert ready['state'] == 'READY' and ready['message_count'] == 300
    calls = []
    original = archive_sources._read_catalog
    def counted(*args):
        calls.append(1)
        return original(*args)
    monkeypatch.setattr(archive_sources, '_read_catalog', counted)
    committed = c.post(f"/api/imports/{ready['import_id']}/commit")
    assert committed.status_code == 200, committed.text
    assert committed.json()['message_count'] == 300
    assert len(calls) < 10
    with database() as db:
        assert db.query(Attachment).count() == len(files)
        assert {item.sha256 for item in db.query(AssetObject)} == {hashlib.sha256(data).hexdigest() for data in files.values()}


def test_streamed_manifest_honors_configured_metadata_budget_instead_of_4_mib(web_client):
    from app.services.adaptive_import.manifest_stream import read_manifest
    from app.services.processing_quotas import processing_values
    from app.services.feature_policies import scoped_policy
    with database() as db:
        values = scoped_policy(db)
    payload = b'{"messages":[{},' + b' ' * (4 * 1024**2) + b'{}],"assets":[]}'
    with processing_values({**values, 'archive_catalog_mb':5}):
        assert read_manifest(io.BytesIO(payload), 1)['message_count'] == 2
    with processing_values({**values, 'archive_catalog_mb':4}), pytest.raises(ValueError, match='too large'):
        read_manifest(io.BytesIO(payload), 1)


def test_chunked_append_binds_target_and_uses_only_its_own_file_quota(request):
    from test_selective_append import target
    c, _, _ = request.getfixturevalue('paired')
    cid = target(c)
    assert c.put('/api/admin/features', json={'maximum_import_size_mb':1, 'maximum_import_total_mb':1,
        'maximum_append_size_mb':0}).status_code == 200
    payload = source() + b' ' * (1024**2 + 1)
    spec = manifest([('input.json', payload)])
    url = f'/api/adaptive-import/requests/{uuid.uuid4()}/chunks'
    assert c.put(url, json=spec).status_code == 413
    assert c.put(url, json={**spec, 'append_target':str(uuid.uuid4())}).status_code == 404
    spec['append_target'] = cid
    assert c.put(url, json=spec).json() == {'offset':0}
    response = part(c, url, 0, payload)
    assert response.status_code == 200, response.text
    iid = response.json()['session']['import_id']
    assert c.get(f'/api/append-imports/{iid}').json()['target'] == cid


def test_limits_apply_to_manifest_not_multipart_parts(web_client):
    c = web_client
    url = f'/api/adaptive-import/requests/{uuid.uuid4()}/chunks'
    payload = source() + b' ' * 1024**2
    with database() as db:
        get_feature_policy(db).maximum_content_request_mb = 1
        db.commit()
    rejected = c.put(url, json=manifest([('x' * 1024**2 + '.json', payload)]))
    assert rejected.status_code == 413 and rejected.json()['detail']['code'] == 'IMPORT_MANIFEST_TOO_LARGE'
    assert c.put(url, json=manifest([('normal.json', payload)])).status_code == 200
    accepted = part(c, url, 0, payload)
    assert accepted.status_code == 200 and accepted.json()['session']['state'] == 'ANALYZING'


@pytest.mark.parametrize(('field', 'reason'), [
    ('bundle_object_mb', 'ZIP_MEMBER_TOO_LARGE'), ('attachment_size_mb', 'IMPORT_ATTACHMENT_TOO_LARGE'),
    ('bundle_expanded_mb', 'ZIP_EXPANDED_LIMIT'), ('bundle_entries', 'ZIP_ENTRY_LIMIT'),
])
def test_unlimited_file_does_not_hide_archive_or_attachment_reason(web_client, field, reason, monkeypatch):
    from app.services.background_jobs import process_background_job
    from test_import_analysis_queue import claim
    with database() as db:
        setattr(get_feature_policy(db), 'maximum_' + field, 1)
        db.commit()
    with io.BytesIO() as data:
        with zipfile.ZipFile(data, 'w') as z:
            z.writestr('conversation.md', '# Sample\n\n## User\n\nSee [file](a.bin)\n')
            z.writestr('a.bin', b'a' * (1024**2 + 1))
        session = transfer(web_client, [('synthetic.zip', data.getvalue())])
    job, factory = claim(session)
    if reason == 'ZIP_ENTRY_LIMIT':
        # Directory rejection takes precedence even when admission would wait.
        monkeypatch.setattr('app.services.uploads.available_memory_bytes', lambda: 1)
    process_background_job(job, session_factory=factory)
    status = web_client.get(f"/api/adaptive-import/sessions/{session['import_id']}").json()
    assert status['failure']['code'] == reason
    with database() as db:
        assert not db.query(Attachment).count()


def test_attachment_rewrites_preserve_code_unknown_ids_and_legacy_keys():
    from app.services.canonical.persistence import AttachmentRewrites, _rewrite_asset_markdown
    originals = {str(uuid.uuid4()): uuid.uuid4() for _ in range(2200)}
    old, target = next(iter(originals.items()))
    index = AttachmentRewrites(originals)
    assert index.direct
    unknown = f'cr-asset://{uuid.uuid4()}'
    literal = f'```md\ncr-asset://{old}\n```\n'
    text = f'{literal}{unknown} [a](cr-asset://{old}) [b](cr-asset://{old})'
    assert _rewrite_asset_markdown(text, index) == f'{literal}{unknown} [a](cr-asset://{target}) [b](cr-asset://{target})'
    assert _rewrite_asset_markdown('cr-asset://legacy', {'legacy': 'intermediate', 'intermediate': 'final'}) == 'cr-asset://final'



def test_capacity_recheck_rolls_back_and_retries_same_staged_upload(web_client):
    from app.models.conversation import Conversation
    from app.services.account_storage import summary

    def capacity(value):
        with database() as db:
            row = get_feature_policy(db)
            row.storage_quota_enabled = True
            row.maximum_storage_bytes = value
            db.commit()

    capacity(0)
    session = _complete_analysis(web_client, transfer(web_client, [("synthetic.json", source())]))
    assert session["state"] == "READY"
    expected = session["storage_preview"]["estimated_bytes"]
    assert expected > 1 and session["storage_preview"]["partial"] is False
    url = f"/api/imports/{session['import_id']}/commit"
    capacity(expected - 1)
    result = web_client.post(url)
    assert result.status_code == 409, result.text
    assert result.json()["detail"]["shortage_bytes"] == 1
    with database() as db:
        record = db.query(ImportRecord).one()
        assert record.status == "failed" and record.session_state == "FAILED"
        assert record.analysis_summary["failure"]["code"] == "ACCOUNT_STORAGE_EXCEEDED"
        assert record.analysis_summary["failure"]["retryable"]
        assert not db.query(Conversation).count()
        assert summary(db, record.owner_user_id)["used_bytes"] == 0
    capacity(expected)
    assert web_client.post(url).status_code == 200
    assert web_client.post(url).status_code == 200
    with database() as db:
        record = db.query(ImportRecord).one()
        assert db.query(Conversation).count() == 1
        assert summary(db, record.owner_user_id)["used_bytes"] == expected
