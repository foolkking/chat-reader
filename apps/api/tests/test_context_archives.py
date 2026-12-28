"""Real .cr roundtrip for direct Context snapshots, without semantic adoption."""
import json
from pathlib import Path
import zipfile

import pytest

from app.models.user import User
from app.models.background_job import BackgroundJob
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.context_continuation import ContinuationRevision, ContinuationState, ContextMemberObject, ContextBinding
from app.services.assets.asset_store import get_asset_store
from app.services.exporting.personal_archive import create_personal_archive
from app.services.exporting.personal_restore import restore_personal_archive
from app.services.exporting.archive_preflight import inspect_personal_archive
from app.services.exporting.system_archive import SystemArchiveError
from test_context_cleanup import update
from test_system_archive_integrity import archive_db, seed_archive_source  # noqa: F401
from test_personal_restore import repack
from test_system_archive_configuration import configuration_target, bootstrap_target  # noqa: F401


def test_personal_context_roundtrip_and_idempotency(archive_db):
    db = archive_db
    users, conversations, job, _ = seed_archive_source(db)
    for generation in range(3):
        update(db, conversations[0], generation, f'# Current {generation}'.encode())
    from app.services.continuation_files import update_files
    from app.services.ownership import OwnershipScope
    update_files(db, conversations[0].id, OwnershipScope(users[0].id),
        members={'current': b'# Current 3', 'index': b'{"chapters": []}'}, base_generation=3)
    db.add(ContextBinding(conversation_id=conversations[0].id, identity_digest='a' * 64,
        identity={'conversation': 'synthetic-external'}, locator_mapping={'external': 'source-anchor'}))
    db.commit()
    update(db, conversations[1], 0, b'private-other-account')
    artifact = create_personal_archive(db, job_id=job.id, owner_user_id=users[0].id)
    db.commit()
    path = Path(artifact.storage_uri)
    with zipfile.ZipFile(path) as source:
        assert json.loads(source.read('manifest.json'))['context_files_version'] == 1
        assert b'private-other-account' not in b''.join(source.read(name) for name in source.namelist())
        assert b'storage_key' not in source.read('data/context_member_objects.jsonl')
        assert not any('candidate' in name or 'validation' in name for name in source.namelist())
    target = User(normalized_email='context-restore@example.test')
    db.add(target); db.commit()
    digest = inspect_personal_archive(path)['content_digest']
    result = restore_personal_archive(db, path, owner_user_id=target.id, expected_digest=digest)
    db.commit()
    import uuid
    restored_id = uuid.UUID(result['conversation_ids'][0])
    assert restored_id != conversations[0].id
    revisions = db.query(ContinuationRevision).filter_by(conversation_id=restored_id).all()
    assert len(revisions) == 3
    texts = {get_asset_store().resolve_key(db.get(ContextMemberObject, row.current_sha256).storage_key).read_bytes() for row in revisions}
    assert texts == {f'# Current {i}'.encode() for i in (1, 2, 3)}
    selected = db.get(ContinuationState, restored_id).adopted_revision_id
    assert selected in {row.id for row in revisions}
    selected_row = db.get(ContinuationRevision, selected)
    assert get_asset_store().resolve_key(db.get(ContextMemberObject, selected_row.index_sha256).storage_key).read_bytes() == b'{"chapters": []}'
    binding = db.query(ContextBinding).filter_by(conversation_id=restored_id).one()
    assert binding.identity == {'conversation': 'synthetic-external'}
    assert binding.id != db.query(ContextBinding).filter_by(conversation_id=conversations[0].id).one().id
    assert all(row.declared_trust == 'unverified' for row in revisions)
    count = db.query(ContinuationRevision).count()
    assert restore_personal_archive(db, path, owner_user_id=target.id, expected_digest=digest)['already_restored']
    db.commit()
    assert db.query(ContinuationRevision).count() == count
    _verify_index_migration(db, users[0], conversations[0])


def _verify_index_migration(db, owner, conversation):
    from app.services.continuation_files import update_files
    from app.services.offline_continuation import offline_continuation
    from app.services.ownership import OwnershipScope
    source = db.query(Message).filter_by(conversation_id=conversation.id).one()
    old_version = db.query(MessageVersion).filter_by(message_id=source.id, version_number=1).one()
    source_key, version_key = str(source.id), str(old_version.id)
    index = json.dumps({
        "chapters": [{"key_refs": [{"message_id": source_key, "version_id": version_key}]}],
        "segments": [{"message_id": source_key, "message_version_id": str(source.current_version_id)},
                     {"key_refs": [{"message_id": "external-reference"}, {"message_id": []}]}],
        "quote": source_key,
    }, indent=2).encode() + b"\n"
    scope = OwnershipScope(owner.id)
    update_files(db, conversation.id, scope, members={"index": index}, base_generation=4)
    db.commit()

    def migrate():
        job = BackgroundJob(owner_user_id=owner.id, job_type="personal_archive_export")
        db.add(job)
        db.commit()
        artifact = create_personal_archive(db, job_id=job.id, owner_user_id=owner.id)
        db.commit()
        path = Path(artifact.storage_uri)
        result = restore_personal_archive(db, path, owner_user_id=owner.id,
                                          expected_digest=inspect_personal_archive(path)["content_digest"])
        db.commit()
        return result["conversation_ids"]

    def verify(cid):
        import uuid
        local = db.query(Message).filter_by(conversation_id=uuid.UUID(cid)).one()
        previous = db.query(MessageVersion).filter_by(message_id=local.id, version_number=1).one()
        snapshot = offline_continuation(db, local.conversation_id)
        assert snapshot["members"]["index"]["text"].encode() == index
        assert "reader_links" not in snapshot["metadata"]
        assert snapshot["reader_links"] == {
            "messages": {source_key: str(local.id)},
            "message_versions": {version_key: str(previous.id), str(source.current_version_id): str(local.current_version_id)},
        }
        return local.conversation_id, snapshot

    first, = migrate()
    cid, snapshot = verify(first)
    copies = migrate()
    assert len(copies) == 2
    for copy in copies:
        verify(copy)
    generation = snapshot["generation"]
    for step, members in enumerate(({"current": b"# Edited"}, {"index": b"{}"}, {"index": index})):
        row, _ = update_files(db, cid, scope, members=members, base_generation=generation + step)
        db.commit()
        if step == 1:
            assert "reader_links" not in row.source_metadata
        else:
            assert row.source_metadata["reader_links"] == snapshot["reader_links"]


def test_corrupt_context_member_rejected(archive_db, tmp_path):
    db = archive_db
    users, conversations, job, _ = seed_archive_source(db)
    update(db, conversations[0], 0, b'# synthetic')
    artifact = create_personal_archive(db, job_id=job.id, owner_user_id=users[0].id)
    db.commit()
    def corrupt(files, manifest):
        path = next(name for name in files if name.startswith('context/objects/'))
        files[path] = b'tampered'
    path = repack(artifact.storage_uri, tmp_path / 'bad-context.cr', corrupt)
    before = db.query(ContinuationRevision).count()
    with pytest.raises(SystemArchiveError):
        inspect_personal_archive(path)
    assert db.query(ContinuationRevision).count() == before


@pytest.mark.parametrize("damage", ["missing", "same_length"])
def test_context_restore_repairs_only_verified_members_and_rolls_back(archive_db, damage):
    from hashlib import sha256
    from app.services.continuation_candidates import _store_member, read_object

    db = archive_db
    users, conversations, job, _ = seed_archive_source(db)
    data = b"# shared Current"
    digest = sha256(data).hexdigest()
    update(db, conversations[0], 0, data)
    artifact = create_personal_archive(db, job_id=job.id, owner_user_id=users[0].id)
    target = User(normalized_email="verified-repair@example.test")
    db.add(target)
    db.commit()
    path = Path(artifact.storage_uri)
    expected = inspect_personal_archive(path)["content_digest"]
    store = get_asset_store()
    old_key = db.get(ContextMemberObject, digest).storage_key
    original = store.resolve_key(old_key)
    if damage == "missing":
        original.unlink()
    else:
        original.write_bytes(b"x" * len(data))
    assert _store_member(db, data) == digest
    replacement = store.resolve_key(db.get(ContextMemberObject, digest).storage_key)
    assert replacement != original and replacement.read_bytes() == data
    db.rollback()
    assert db.get(ContextMemberObject, digest).storage_key == old_key
    assert not replacement.exists()

    assert not restore_personal_archive(db, path, owner_user_id=target.id, expected_digest=expected).get("already_restored")
    db.commit()
    obj = db.get(ContextMemberObject, digest)
    assert obj.storage_key != old_key and read_object(obj) == data
    assert db.query(ContinuationRevision).filter_by(current_sha256=digest).count() == 2
    repaired_key = obj.storage_key
    assert restore_personal_archive(db, path, owner_user_id=target.id, expected_digest=expected)["already_restored"]
    assert _store_member(db, data) == digest
    db.commit()
    assert db.get(ContextMemberObject, digest).storage_key == repaired_key
    store.resolve_key(repaired_key).unlink()
    _, state = update(db, conversations[0], 1, data)
    assert state.generation == 1
    assert read_object(db.get(ContextMemberObject, digest)) == data
    assert db.query(ContinuationRevision).filter_by(current_sha256=digest).count() == 2


@pytest.mark.parametrize('rollback', [False, True])
def test_system_context_restore(archive_db, configuration_target, tmp_path, monkeypatch, rollback):
    from app.core.config import get_settings
    from app.services.exporting.system_archive import create_system_archive, restore_system_archive
    db = archive_db
    users, conversations, job, _ = seed_archive_source(db)
    users[1].role = 'ADMIN'
    update(db, conversations[0], 0, b'# preserved bytes')
    update(db, conversations[0], 1, b'# second snapshot')
    source_id = conversations[0].id
    artifact = create_system_archive(db, job_id=job.id, include_archived=True)
    db.commit()
    monkeypatch.setenv('ASSET_STORAGE_DIR', str(tmp_path / 'fresh-context'))
    get_settings.cache_clear()
    root, _ = bootstrap_target(configuration_target)
    if rollback:
        from app.services.exporting import archive_context
        original = archive_context.restore_context
        def interrupted(*args):
            original(*args)
            raise RuntimeError('synthetic failure after Context restore')
        monkeypatch.setattr(archive_context, 'restore_context', interrupted)
        with pytest.raises(RuntimeError, match='synthetic failure'):
            restore_system_archive(configuration_target, Path(artifact.storage_uri), target_root_id=root)
        configuration_target.rollback()
        assert configuration_target.query(ContinuationRevision).count() == 0
        assert configuration_target.query(ContextMemberObject).count() == 0
        assert not [p for p in (tmp_path / 'fresh-context').rglob('*') if p.is_file()]
        return
    restore_system_archive(configuration_target, Path(artifact.storage_uri), target_root_id=root)
    configuration_target.commit()
    state = configuration_target.query(ContinuationState).one()
    assert state.conversation_id != source_id
    source_id = state.conversation_id  # All subsequent checks use the additive target graph.
    rows = configuration_target.query(ContinuationRevision).filter_by(conversation_id=source_id).all()
    assert len(rows) == 2
    assert all(row.declared_trust == 'unverified' for row in rows)
    selected = configuration_target.get(ContinuationState, source_id).adopted_revision_id
    row = configuration_target.get(ContinuationRevision, selected)
    obj = configuration_target.get(ContextMemberObject, row.current_sha256)
    assert get_asset_store().resolve_key(obj.storage_key).read_bytes() == b'# second snapshot'
    # Metadata/file existence alone is insufficient: exercise the actual restored
    # business read, export and Offline Reader serialization in the fresh target.
    import uuid
    from app.models.background_job import BackgroundJob
    from app.models.conversation import Conversation
    from app.services.offline_continuation import offline_continuation
    from app.services.offline_packages import build_offline_package
    from app.services.exporting.context_package import create_context_package
    from app.services.ownership import OwnershipScope
    target = configuration_target
    restored_conversation = target.get(Conversation, source_id)
    owner = restored_conversation.owner_user_id
    assert offline_continuation(target, source_id)["members"]["current"]["text"] == "# second snapshot"
    export = create_context_package(target, conversation_id=source_id, job_id=uuid.uuid4(),
        scope_kind="full_conversation", start_message_id=None, output_directory=tmp_path / "restored-exports",
        record_artifact=False, subject_key=str(owner), ownership_scope=OwnershipScope(owner))
    with zipfile.ZipFile(export.storage_uri) as archive:
        assert archive.read("continuation/current.md") == b"# second snapshot"
        assert archive.read("conversation.canjsonl")
    monkeypatch.setenv("OFFLINE_STORAGE_DIR", str(tmp_path / "restored-offline"))
    get_settings.cache_clear()
    offline_job = BackgroundJob(owner_user_id=owner, job_type="offline_package", status="processing", phase="packaging")
    target.add(offline_job)
    target.commit()
    package = build_offline_package(target, job_id=offline_job.id, package_id=uuid.uuid4(),
        scope="conversation", conversation_id=source_id, project_id=None, include_assets="none",
        subject_key=str(owner), ownership_scope=OwnershipScope(owner))
    target.commit()
    with zipfile.ZipFile(package.storage_uri) as archive:
        payload = json.loads(archive.read("package.json"))
        assert payload["conversations"][0]["messages"]
        assert payload["conversations"][0]["continuation"]["members"]["current"]["text"] == "# second snapshot"


def test_pre_context_extension_archive_remains_readable(archive_db, tmp_path):
    from app.services.exporting.archive_context import CONTEXT_TABLES
    users, _, job, _ = seed_archive_source(archive_db)
    artifact = create_personal_archive(archive_db, job_id=job.id, owner_user_id=users[0].id)
    archive_db.commit()
    def legacy(files, manifest):
        manifest.pop('context_files_version')
        removed = {f'data/{name}.jsonl' for name in CONTEXT_TABLES}
        manifest['canonical_entries'] = [row for row in manifest['canonical_entries'] if row['path'] not in removed]
        for name in removed:
            files.pop(name)
    path = repack(artifact.storage_uri, tmp_path / 'legacy.cr', legacy)
    assert 'continuation_revisions' not in inspect_personal_archive(path)['counts']
