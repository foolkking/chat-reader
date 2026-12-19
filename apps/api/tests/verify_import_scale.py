"""Explicit scale checks: pytest -s tests/verify_import_scale.py in apps/api.

Only synthetic, task-local SQLite and file storage. The ZIP check needs about
1.5 GiB of free disk space. Set READER_SCALE_ZIP64=1 to also run the 4 GiB +
17 byte object with 15,000 files and turns. Set READER_SCALE_PLUGIN=1 to run
15,000 plugin attachments and turns. Allow at least 16 GiB free for ZIP64.
Use only task-local temporary directories and run serially.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import uuid
import zipfile

import pytest

from app.core import auth_middleware, memory
from app.core.config import get_settings
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.message import Message
from app.services import uploads
from app.services.adaptive_import.bounded_io import file_hash
from app.services.adaptive_import.web_upload import CHUNK_BYTES
from app.services.extension_transfer import CHUNK_BYTES as EXTENSION_CHUNK_BYTES
from app.services.assets.asset_store import get_asset_store
from test_adaptive_import_api import _complete_analysis
from test_extension_attachment_quotas import commit, configure, members
from test_import_analysis_queue import database
from test_import_preview_api import client  # noqa: F401
from test_reader_extension import EXT, auth_client, drive_analysis, paired as _paired  # noqa: F401
from test_web_import_chunks import part, transfer, web_client as _web_client

paired = _paired
web_client = _web_client


def _real_memory(monkeypatch):
    # The small protocol fixtures normally use a fixed, synthetic memory probe.
    monkeypatch.setattr(uploads, 'available_memory_bytes', memory.available_memory_bytes)


@pytest.mark.parametrize('wide', [False, True] if os.environ.get('READER_SCALE_ZIP64') == '1' else [False])
def test_large_web_zip(web_client, tmp_path, monkeypatch, wide):
    _real_memory(monkeypatch)
    n, turns, target = 512, 1200, round(447.1 * 1024**2)
    if wide:
        from app.services.feature_policies import get_feature_policy
        n = turns = 15000
        with database() as db:
            policy = get_feature_policy(db)
            policy.storage_quota_enabled = True
            policy.maximum_storage_bytes = 5 * 1024**3
            db.commit()
    path = tmp_path / 'synthetic.zip'
    prefix = 'wide' if wide else 'test'
    names = [f'assets/{prefix}{i}.bin' for i in range(n)]
    body = '# Test\n\n' + ''.join(
        f'## User\n\nquestion {i}\n\n## Assistant\n\nanswer {i} '
        + (f'[file]({names[i]})' if i < n else '') + '\n\n' for i in range(turns))
    info = json.dumps({'version': '1', 'assets': [{'path': x, 'kind': 'file'} for x in names],
                       'messages': [{}] * (turns * 2)})
    entries = {'conversation.md': body.encode(), 'manifest.json': info.encode(),
               **{name: f'attachment {i}'.encode() for i, name in enumerate(names[1:])}}
    expected = hashlib.sha256()
    with zipfile.ZipFile(path, 'w') as z:
        for name, data in entries.items():
            z.writestr(name, data)
        # ZIP_STORED, no comments, extra fields or data descriptors. The EOCD
        # and each pair of local/central headers cost 22 and 30+46 bytes.
        big = 2**32 + 17 if wide else target - 22 - sum(76 + len(k) * 2 + len(v) for k, v in entries.items()) - 76 - 2 * len(names[0])
        with z.open(names[0], 'w', force_zip64=wide) as out:
            for pos in range(0, big, 1024**2):
                block = os.urandom(min(1024**2, big - pos))
                out.write(block)
                expected.update(block)
    if wide:
        target = path.stat().st_size
        assert target > 2**32 + 17
    assert path.stat().st_size == target
    root = hashlib.sha256()
    with path.open('rb') as source:
        while block := source.read(CHUNK_BYTES):
            root.update(hashlib.sha256(block).digest())
    url = f'/api/adaptive-import/requests/{uuid.uuid4()}/chunks'
    spec = {'files': [{'name': path.name, 'size': target, 'root': root.hexdigest()}]}
    assert web_client.put(url, json=spec).json() == {'offset': 0}
    pos = chunks = 0
    with path.open('rb') as source:
        while block := source.read(CHUNK_BYTES):
            response = part(web_client, url, pos, block)
            assert response.status_code == 200, response.text
            pos += len(block)
            chunks += 1
            if pos < target:
                assert response.json() == {'offset': pos}
            if chunks == 31:
                assert web_client.put(url, json=spec).json() == {'offset': pos}
    assert pos == target and chunks == ((target + CHUNK_BYTES - 1) // CHUNK_BYTES if wide else 112)
    # Only the server copy should be needed from this point on. Drop the
    # synthetic client's 4 GiB input before starting the attachment commit.
    path.unlink()
    state = _complete_analysis(web_client, response.json()['session'])
    assert state['state'] == 'READY' and state['message_count'] == 2 * turns
    response = web_client.post(f"/api/imports/{state['import_id']}/commit")
    assert response.status_code == 200, response.text
    assert response.json()['message_count'] == 2 * turns
    with database() as db:
        assert db.query(Message).count() == 2 * turns
        assert db.query(Attachment).filter_by(status='available').count() == n
        assert db.query(MessageVersionAttachment).count() == n
        assert db.query(AssetObject).count() == n
        if wide:
            expected_hashes = {hashlib.sha256(entries[name]).hexdigest() for name in names[1:]}
            expected_hashes.add(expected.hexdigest())
            assert len(expected_hashes) == n
            assert expected_hashes.issubset({file_hash(get_asset_store().resolve_key(key))
                                             for (key,) in db.query(AssetObject.storage_key).yield_per(50)})
        asset = db.query(AssetObject).filter_by(byte_size=big).one()
        assert asset.sha256 == expected.hexdigest() == file_hash(get_asset_store().resolve_key(asset.storage_key))
    assert not (Path(get_settings().import_storage_dir) / state['import_id']).exists()
    print('Web ZIP:', target, 'bytes, largest:', big, 'attachments:', n, 'turns:', turns, 'parts:', chunks)


def test_long_exporter_json(web_client, monkeypatch):
    _real_memory(monkeypatch)
    turns = 5000
    data = json.dumps({'metadata': {'powered_by': 'ChatGPT Exporter', 'title': 'Synthetic'},
                       'messages': [{'role': role, 'say': f'{role} {i} ' + 'x' * 440}
                                    for i in range(turns) for role in ('Prompt', 'Response')]}).encode()
    assert len(data) > CHUNK_BYTES
    state = _complete_analysis(web_client, transfer(web_client, [('synthetic.json', data)]))
    assert state['state'] == 'READY' and state['message_count'] == 2 * turns
    result = web_client.post(f"/api/imports/{state['import_id']}/commit")
    assert result.status_code == 200, result.text
    assert result.json()['message_count'] == 2 * turns
    with database() as db:
        assert db.query(Message).count() == 2 * turns
        assert db.query(Message.turn_index).distinct().count() == turns
    print('Exporter JSON:', len(data), 'bytes, turns:', turns)


def test_many_extension_assets(paired, monkeypatch, tmp_path):
    _real_memory(monkeypatch)
    c, headers, _ = paired
    n = 15000 if os.environ.get('READER_SCALE_PLUGIN') == '1' else 2100
    configure(c, 0, object_mb=0)
    if n > 2100:
        # This is test data, not a new product cap: exercise the documented
        # unlimited admin setting instead of inheriting the ordinary 5,000-entry
        # default while proving the plugin path handles a larger valid package.
        response = c.put('/api/admin/features', json={
            'maximum_bundle_entries': 0,
            'maximum_bundle_objects': 0,
        })
        assert response.status_code == 200, response.text

    sample = members(b'placeholder')
    manifest = json.loads(sample['manifest.json'])
    title = manifest['title']
    manifest['assets'] = []
    expected = set()
    for i in range(n):
        name = f'assets/item-{i}.csv'
        data = f'example,{i}\n'.encode()
        digest = hashlib.sha256(data).hexdigest()
        expected.add(digest)
        manifest['assets'].append({
            'path': name,
            'kind': 'file',
            'root': hashlib.sha256(bytes(32) + data).hexdigest(),
        })

    # Build the synthetic source directly on disk. Keeping a second in-memory
    # ZIP plus 30k serialized index lines in the API TestClient process makes
    # the server's real headroom probe charge the test client as if it were the
    # remote uploader, obscuring the bounded server-side import being measured.
    archive_path = tmp_path / 'reader-15k.zip'
    with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_STORED) as archive:
        archive.writestr('manifest.json', json.dumps(manifest).encode())
        # ZIP members cannot be written concurrently. Spool offsets and hashes
        # alongside Markdown, then stream the completed index as its own member.
        index_path = tmp_path / 'reader-source.jsonl'
        with archive.open('conversation.md', 'w') as markdown, index_path.open('xb') as index:
            heading = f'# {title}\n\n'.encode()
            markdown.write(heading)
            md_offset = len(heading)
            for i in range(n):
                name = f'assets/item-{i}.csv'
                for role, text in [('user', f'Question {i}'), ('assistant', f'[file]({name})')]:
                    raw = text.encode()
                    section = f'## {role.capitalize()}\n\n'.encode()
                    markdown.write(section)
                    md_offset += len(section)
                    message_index = 2 * i + (role == 'assistant')
                    row = {
                        'id': f'm-{message_index}',
                        'parent': f'm-{message_index - 1}' if message_index else None,
                        'source_path': [f'node-{message_index}'],
                        'role': role,
                        'bytes': len(raw),
                        'offset': md_offset,
                        'sha256': hashlib.sha256(raw).hexdigest(),
                        'assets': [name] if role == 'assistant' else [],
                        'at': None,
                    }
                    index.write(json.dumps(row).encode() + b'\n')
                    markdown.write(raw + b'\n\n')
                    md_offset += len(raw) + 2
        archive.write(index_path, 'reader/source.jsonl')
        index_path.unlink()
        for i in range(n):
            archive.writestr(f'assets/item-{i}.csv', f'example,{i}\n'.encode())

    del manifest, sample
    import gc
    gc.collect()

    file_digest = hashlib.sha256()
    file_size = 0
    with archive_path.open('rb') as source:
        while block := source.read(CHUNK_BYTES):
            file_digest.update(block)
            file_size += len(block)
    key = str(uuid.uuid4())
    route = EXT + '/transfers/' + key
    binding = {'size': file_size, 'sha256': file_digest.hexdigest()}
    state = c.post(route, headers=headers, json=binding)
    assert state.status_code == 200, state.text
    offset = 0
    with archive_path.open('rb') as source:
        while block := source.read(EXTENSION_CHUNK_BYTES):
            response = c.post(
                route + '/chunks',
                headers=headers,
                data={'offset': str(offset), 'sha256': hashlib.sha256(block).hexdigest()},
                files={'chunk': ('chunk', io.BytesIO(block), 'application/octet-stream')},
            )
            assert response.status_code == 200, response.text
            offset = response.json()['offset']
    assert offset == file_size
    accepted = c.post(route + '/finish', headers=headers)
    assert accepted.status_code == 200, accepted.text
    iid = accepted.json()['id']
    drive_analysis()
    state = c.get(f'{EXT}/imports/{iid}', headers=headers).json()
    assert state['failure'] is None, state['failure']
    assert state['review'], f"phase={state.get('phase')} wait={state.get('wait')} failure={state.get('failure')}"
    assert commit(c, headers, iid, state['review'])
    with auth_middleware.SessionLocal() as db:
        assert db.query(Message).count() == 2 * n
        assert db.query(MessageVersionAttachment).count() == n
        assert db.query(Attachment).filter_by(status='available').count() == n
        assert {a.sha256 for a in db.query(AssetObject)} == expected
        # A complete set alone cannot detect swapping two attachments. Walk
        # the real message -> occurrence -> object chain and re-read every file.
        occurrences = (db.query(Message.turn_index, AssetObject.sha256, AssetObject.storage_key)
                       .select_from(Message)
                       .join(MessageVersionAttachment, MessageVersionAttachment.message_version_id == Message.current_version_id)
                       .join(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
                       .join(AssetObject, AssetObject.id == Attachment.asset_object_id)
                       .filter(Message.role == 'assistant').order_by(Message.turn_index))
        store = get_asset_store()
        checked = 0
        for turn, digest, key in occurrences.yield_per(50):
            assert turn == checked
            assert digest == hashlib.sha256(f'example,{turn}\n'.encode()).hexdigest() == file_hash(store.resolve_key(key))
            checked += 1
        assert checked == n
    assert not (Path(get_settings().import_storage_dir) / iid).exists()
    print('Extension: verified', n, 'assets and', n, 'turns from disk-built input')
