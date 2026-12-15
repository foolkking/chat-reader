"""Ordinary Web upload: bounded transport, one ordered, owner-scoped import receipt."""
import errno
import hashlib
import os
import uuid

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.models.conversation import Conversation
from app.models.import_record import ImportRecord
from app.models.project import Project
from app.services.adaptive_import.bounded_io import release_file_cache
from app.services.adaptive_import.service import (
    _extension, _session_root, begin_session, queue_session_analysis,
    register_stored_source, session_payload,
)
from app.services.adaptive_import.upload_receipts import (
    find_upload_request, lock_upload_request, request_import, request_key, staged_binding,
)
from app.services.adaptive_import.web_upload_cleanup import PROFILE
from app.services.feature_policies import get_feature_policy, scoped_policy
from app.services.ownership import get_owned
from app.services.storage.disk_admission import require_upload_space
from app.services.storage.local_storage import StoredFile

# Part length defines the digest format, never the permitted file size.
CHUNK_BYTES = 4 * 1024**2


class Source(BaseModel):
    name: str = Field(min_length=1)
    size: int = Field(gt=0, strict=True)
    root: str = Field(pattern=r'^[0-9a-f]{64}$')


class Manifest(BaseModel):
    files: list[Source] = Field(min_length=1)
    repair_profile_id: uuid.UUID | None = None
    target_project_id: uuid.UUID | None = None
    append_target: uuid.UUID | None = None


def _identity(scope, key):
    return uuid.uuid5(scope.owner_user_id, f'web-upload-v1/{key}')


def _check(db, scope, manifest):
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(403, {'code': 'IMPORT_DISABLED'})
    quotas = scoped_policy(db, scope.owner_user_id)
    if manifest.append_target:
        if manifest.target_project_id or manifest.repair_profile_id:
            raise HTTPException(422, {'code': 'IMPORT_UPLOAD_REQUEST_CONFLICT'})
        if not db.scalar(select(Conversation.id).filter_by(id=manifest.append_target,
                owner_user_id=scope.owner_user_id, status='active', deleted_at=None)):
            raise HTTPException(404, {'code': 'APPEND_TARGET_UNAVAILABLE'})
    per_file = quotas['append_size_mb' if manifest.append_target else 'import_size_mb']
    if quotas['import_files'] and len(manifest.files) > quotas['import_files']:
        raise HTTPException(422, {'code': 'FILE_COUNT_LIMIT', 'max_files': quotas['import_files']})
    for item in manifest.files:
        if ('\0' in item.name or '/' in item.name or '\\' in item.name or
                _extension(item.name) not in {'.json', '.jsonl', '.gz', '.md', '.markdown', '.txt', '.htm', '.html', '.zip'}):
            raise HTTPException(422, {'code': 'SOURCE_UNSUPPORTED'})
        if per_file and item.size > per_file * 1024**2:
            raise HTTPException(413, {'code': 'FILE_TOO_LARGE', 'max_mib': per_file})
    if not manifest.append_target and quotas['import_total_mb'] and sum(f.size for f in manifest.files) > quotas['import_total_mb'] * 1024**2:
        raise HTTPException(413, {'code': 'IMPORT_TOTAL_SIZE_LIMIT', 'max_mib': quotas['import_total_mb']})
    target = manifest.target_project_id
    if target is not None:
        project = get_owned(db, Project, target, scope)
        if project is None or project.is_archived:
            raise HTTPException(409, {'code': 'IMPORT_PROJECT_ARCHIVED' if project else 'IMPORT_PROJECT_NOT_FOUND'})
        if project.is_default:
            target = None
    return target


def pending(db, scope, key):
    return db.scalar(select(ImportRecord).filter_by(id=_identity(scope, key), owner_user_id=scope.owner_user_id,
        source_profile=PROFILE, session_state='RECEIVING', status='receiving').with_for_update())


def _binding(manifest):
    return hashlib.sha256(manifest.model_dump_json().encode()).hexdigest()


def start(db, scope, key, manifest):
    lock_upload_request(db, scope, key)
    target = _check(db, scope, manifest)
    job = find_upload_request(db, scope, key)
    if job:
        if (job.payload or {}).get('web_upload_binding') != _binding(manifest):
            raise HTTPException(409, {'code': 'IMPORT_UPLOAD_REQUEST_CONFLICT'})
        return {'session': session_payload(request_import(db, scope, job))}
    record = pending(db, scope, key)
    if record:
        if record.analysis_summary['web_manifest'] != manifest.model_dump(mode='json'):
            raise HTTPException(409, {'code': 'IMPORT_UPLOAD_REQUEST_CONFLICT'})
        return {'offset': record.total_bytes}
    identity = _identity(scope, key)
    if db.get(ImportRecord, identity):
        raise HTTPException(410, {'code': 'IMPORT_UPLOAD_RECEIPT_UNAVAILABLE'})
    record = begin_session(db, len(manifest.files), repair_profile_id=manifest.repair_profile_id,
        target_project_id=target, owner_user_id=scope.owner_user_id, record_id=identity)
    record.source_profile, record.session_state, record.phase, record.status = PROFILE, 'RECEIVING', 'receiving', 'receiving'
    record.analysis_summary = {**record.analysis_summary, 'web_manifest': manifest.model_dump(mode='json')}
    db.commit()
    return {'offset': 0}


def _verify(path, item):
    """Re-read the staged file once, checking the client's ordered chunk commitment."""
    digest, root = hashlib.sha256(), hashlib.sha256()
    with path.open('rb') as handle:
        remaining = item.size
        while remaining:
            part = hashlib.sha256()
            size = min(remaining, CHUNK_BYTES)
            remaining -= size
            while size:
                data = handle.read(min(65536, size))
                if not data:
                    raise HTTPException(422, {'code': 'IMPORT_CHUNK_INVALID'})
                part.update(data)
                digest.update(data)
                size -= len(data)
            root.update(part.digest())
            release_file_cache(handle)
        if handle.read(1) or root.hexdigest() != item.root:
            raise HTTPException(422, {'code': 'IMPORT_CHUNK_INVALID'})
    return digest.hexdigest()


def _write(path, offset, size, upload, checksum):
    if upload.size != size or path.is_symlink() or (path.exists() and not path.is_file()):
        raise HTTPException(422, {'code': 'IMPORT_CHUNK_INVALID'})
    path.parent.mkdir(exist_ok=True, parents=True)
    require_upload_space(path.parent, size)
    with path.open('r+b' if path.exists() else 'xb') as handle:
        if handle.seek(0, os.SEEK_END) < offset:
            raise HTTPException(409, {'code': 'IMPORT_CHUNK_INVALID'})
        # Only an unacknowledged suffix can be overwritten after a lost COMMIT.
        handle.seek(offset)
        actual = hashlib.sha256()
        while size:
            data = upload.file.read(min(65536, size))
            if not data:
                raise HTTPException(422, {'code': 'IMPORT_CHUNK_INVALID'})
            handle.write(data)
            actual.update(data)
            size -= len(data)
        if upload.file.read(1) or actual.hexdigest() != checksum:
            handle.truncate(offset)
            raise HTTPException(422, {'code': 'IMPORT_CHUNK_INVALID'})
        handle.truncate()
        release_file_cache(handle, written=True)


def receive(db, scope, key, offset, upload, checksum):
    lock_upload_request(db, scope, key)
    record = pending(db, scope, key)
    if record is None or offset != record.total_bytes:
        raise HTTPException(409, {'code': 'IMPORT_UPLOAD_REQUEST_PENDING'})
    manifest = Manifest.model_validate(record.analysis_summary['web_manifest'])
    target = _check(db, scope, manifest)
    if record.analysis_summary.get('target_project_id') != (str(target) if target else None):
        raise HTTPException(409, {'code': 'IMPORT_PROJECT_NOT_FOUND'})
    local = offset
    for index, item in enumerate(manifest.files):
        if local < item.size:
            break
        local -= item.size
    else:
        raise HTTPException(409, {'code': 'IMPORT_CHUNK_INVALID'})
    size = min(CHUNK_BYTES, item.size - local)
    path = _session_root(record.id) / f'web-{index:08d}{_extension(item.name)}'
    try:
        _write(path, local, size, upload, checksum)
        if local + size == item.size:
            digest = _verify(path, item)
            stored = StoredFile(path.name, f'storage/imports/{record.id}/{path.name}', item.size)
            record.total_bytes -= local
            register_stored_source(db, record, item.name, stored, digest)
        else:
            record.total_bytes += size
    except OSError as exc:
        if exc.errno in {errno.ENOSPC, errno.EDQUOT}:
            raise HTTPException(507, {'code': 'IMPORT_STORAGE_FULL'}) from exc
        raise
    if local + size != item.size or index != len(manifest.files) - 1:
        db.commit()
        return {'offset': offset + size}
    # Until this transaction commits neither a preview nor an analysis receipt
    # is visible. No duplicate multipart, source copy, or second job.
    if find_upload_request(db, scope, key) or len(record.artifacts) != len(manifest.files):
        raise HTTPException(409, {'code': 'IMPORT_UPLOAD_REQUEST_CONFLICT'})
    record.analysis_summary = {k: v for k, v in record.analysis_summary.items() if k != 'web_manifest'}
    if manifest.append_target:
        record.analysis_summary = {**record.analysis_summary, 'append_only': {'target': str(manifest.append_target)}}
    record.source_profile, record.session_state = 'adaptive_json_markdown', 'COLLECTING'
    job = queue_session_analysis(db, record)
    job.idempotency_key = request_key(key)
    job.payload = {**job.payload, 'web_upload_binding': _binding(manifest),
                   'upload_binding': staged_binding(record, manifest.repair_profile_id, manifest.target_project_id)}
    db.commit()
    db.refresh(record)
    return {'session': session_payload(record)}
