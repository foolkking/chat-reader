"""Independent ZIPs must reconstruct the exact logical package, or nothing."""
import base64
import hashlib
import json
import random
import uuid
import zipfile

import pytest

from app.services.context_protocol.multipart import HEADER, PartsArchive, PartsError, read_header, sibling_paths
from app.services.context_protocol.source import PackageSource
from app.services.exporting.context_parts import write_parts
from app.services.exporting.context_package import ContextPackageError
from test_import_preview_api import client  # noqa: F401


def package(tmp_path, maximum=50000):
    randomizer = random.Random(73)
    raw = b''.join(json.dumps({'record_type': 'message', 'turn_index': i // 2,
        'body': base64.b64encode(randomizer.randbytes(28000)).decode()}).encode() + b'\n' for i in range(8))
    source = tmp_path / 'source.jsonl'
    source.write_bytes(raw)
    members = {'conversation.canjsonl': source, 'assets/synthetic.bin': randomizer.randbytes(11000)}
    original = {name: value if isinstance(value, bytes) else value.read_bytes() for name, value in members.items()}
    manifest = {'format': 'chat-reader-context-package', 'format_version': '1.1', 'package_id': str(uuid.uuid4()),
                'files': {name: {'byte_size': len(value), 'sha256': hashlib.sha256(value).hexdigest()}
                          for name, value in original.items()}}
    parts = write_parts(manifest, members, maximum=maximum, directory=tmp_path,
                        stem='Synthetic', cleanup_paths=[])
    paths = []
    for temporary, _, name in parts or []:
        path = tmp_path / name
        temporary.replace(path)
        paths.append(path)
    return paths, original, manifest


def test_parts_are_independent_zips_bounded_and_exact(tmp_path):
    paths, original, manifest = package(tmp_path)
    assert len(paths) > 1
    for path in paths:
        assert path.stat().st_size <= 50000
        with zipfile.ZipFile(path) as archive:
            assert archive.testzip() is None
            assert b'context-part.json' in archive.read('README.md')
    with PartsArchive(list(reversed(paths))) as archive:
        assert json.loads(archive.read('manifest.json')) == manifest
        assert {name: archive.read(name) for name in original} == original
    with zipfile.ZipFile(paths[0]) as first:
        assert sibling_paths(paths[0], read_header(first)) == paths
    with PackageSource(paths[0]) as source:
        assert source.read_bytes('conversation.canjsonl') == original['conversation.canjsonl']


@pytest.mark.parametrize('mutation', ['missing', 'duplicate', 'mixed', 'bytes', 'offset', 'path'])
def test_incomplete_or_modified_parts_fail_closed(tmp_path, mutation):
    paths, _, _ = package(tmp_path)
    if mutation == 'missing':
        paths.pop()
    elif mutation == 'duplicate':
        paths[-1] = paths[0]
    else:
        with zipfile.ZipFile(paths[0]) as archive:
            contents = {name: archive.read(name) for name in archive.namelist()}
        if mutation == 'bytes':
            name = next(name for name in contents if name.startswith('raw/'))
            contents[name] = b'x' + contents[name][1:]
        else:
            header = json.loads(contents[HEADER])
            if mutation == 'mixed':
                header['set']['package_id'] = str(uuid.uuid4())
            elif mutation == 'offset':
                header['set']['pieces'][0]['offset'] += 1
            else:
                header['set']['pieces'][0]['path'] = '../escape'
            contents[HEADER] = json.dumps(header).encode()
        with zipfile.ZipFile(paths[0], 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, body in contents.items():
                archive.writestr(name, body)
    with pytest.raises(PartsError):
        PartsArchive(paths)


def test_small_export_remains_normal_and_oversized_record_is_not_truncated(tmp_path):
    paths, _, _ = package(tmp_path, 500000)
    assert paths == []
    with pytest.raises(ContextPackageError, match='CONTEXT_SPLIT_MEMBER_TOO_LARGE'):
        package(tmp_path, 12000)


def test_real_export_parts_restore_one_complete_conversation(client, tmp_path):
    from pathlib import Path
    from app.models.conversation import Conversation
    from app.models.message import Message
    from app.models.message_version import MessageVersion
    from app.models.administration import InstanceFeaturePolicy
    from app.models.background_job import BackgroundJob
    from app.models.export_artifact import ExportArtifact
    from app.services.background_jobs import claim_next_job, process_background_job
    from test_incremental_derived_index import sample, session
    from test_adaptive_import_api import _create
    from test_zip_markdown_attachments import _commit
    created = sample(client, 32)
    cid = uuid.UUID(created['conversation']['id'])
    rng = random.Random(603)
    expected = []
    with session() as db:
        for message in db.query(Message).filter_by(conversation_id=cid).order_by(Message.order_key):
            body = base64.b64encode(rng.randbytes(48000)).decode()
            version = db.get(MessageVersion, message.current_version_id)
            version.display_text = version.plain_text = body
            version.content_hash = hashlib.sha256(body.encode()).hexdigest()
            expected.append((message.role, body))
        db.get(InstanceFeaturePolicy, 1).maximum_context_part_mb = 1
        db.commit()
    request = {'format': 'context_package', 'context_split': True}
    url = f'/api/conversations/{cid}/exports'
    headers = {'Idempotency-Key': 'synthetic-parts'}
    queued = client.post(url, json=request, headers=headers)
    assert queued.status_code == 202, queued.text
    assert client.post(url, json=request, headers=headers).json()['job_id'] == queued.json()['job_id']
    with session() as db:
        identity = claim_next_job(db, job_type='conversation_export'); db.commit()
    process_background_job(identity, session_factory=session)
    with session() as db:
        job = db.get(BackgroundJob, identity)
        assert job.status == 'committed', job.error_message
        parts = db.query(ExportArtifact).filter_by(job_id=identity).order_by(ExportArtifact.part_index).all()
        assert len(parts) > 1 and all(Path(part.storage_uri).stat().st_size <= 1000000 for part in parts)
        assert len(job.result['parts']) == len(parts)
        assert len({part.expires_at for part in parts}) == 1
        assert all(part.retention_seconds == 180 for part in parts)
        public = client.get(f'/api/exports/{parts[0].id}').json()
        assert [part['artifact_id'] for part in public['parts']] == [str(part.id) for part in parts]
        uploads = [(part.filename, Path(part.storage_uri).read_bytes(), 'application/zip') for part in parts]
    imported = _create(client, list(reversed(uploads)))
    assert imported['state'] == 'READY', imported
    first = _commit(client, imported)
    assert _commit(client, imported) == first
    with session() as db:
        restored = db.query(Conversation).filter(Conversation.id != cid).one()
        actual = [(m.role, v.display_text) for m, v in db.query(Message, MessageVersion).join(
            MessageVersion, MessageVersion.id == Message.current_version_id).filter(
            Message.conversation_id == restored.id).order_by(Message.order_key)]
        assert actual == expected
