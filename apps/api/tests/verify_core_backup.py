"""Compulsory isolated PostgreSQL drill on the host-updater CI shard."""
import hashlib
import importlib
import os
from pathlib import Path
import sys
import uuid

import psycopg
from psycopg import sql
import pytest
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.import_record import ImportRecord
from app.models.attachment import AssetObject, Attachment
from app.models.auth import AuthPrincipal
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_system_archive_integrity import seed_archive_source

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy'))
try:
    cli = importlib.import_module('core_backup.__main__')
    capture = importlib.import_module('core_backup.capture')
    storage = importlib.import_module('core_backup.storage')
    recovery = importlib.import_module('core_backup.restore')
    from verify_database_roles import test_database_role_cutover, managed_role_cluster, role_guard  # noqa: F401
finally:
    sys.path.pop(0)


def test_encrypted_storage_is_bounded_and_detects_corruption(tmp_path):
    root = tmp_path / 'backup'
    root.mkdir()
    key = os.urandom(32)
    store = storage.Store(root, 'crb_test', key, capacity=256)
    block = store.put(b'synthetic private content')
    size = store.written
    assert store.put(b'synthetic private content') == block and store.written == size
    assert b'synthetic private content' not in (root / block).read_bytes()
    with pytest.raises(storage.BackupError, match='integrity_error'):
        storage.Store(root, 'crb_test', os.urandom(32)).read(block)
    with pytest.raises(storage.BackupError, match='insufficient_space'):
        store.put(os.urandom(1024))
    with pytest.raises(storage.BackupError, match='invalid_name'):
        store.read('../other')
    assert store.read(block) == b'synthetic private content'
    (root / block).write_bytes(b'corrupt')
    with pytest.raises(storage.BackupError, match='integrity_error'):
        store.read(block)


def test_snapshot_delta_recovery_and_wal_acknowledgement(isolated_schema, tmp_path, monkeypatch):  # noqa: F811
    engine, migrate = isolated_schema
    assert engine.url.host in {'localhost', '127.0.0.1', '::1'} and engine.url.database.startswith('settings_formats_')
    migrate('head')
    root, assets = tmp_path / 'backups', tmp_path / 'assets'
    root.mkdir()
    monkeypatch.setenv('ASSET_STORAGE_DIR', str(assets))
    monkeypatch.setenv('ASSET_STORAGE_BACKEND', 'local')
    get_settings.cache_clear()
    with Session(engine) as db:
        users, conversations, _, asset = seed_archive_source(db)
        first_key, first_hash = asset.storage_key, asset.sha256
        source = ImportRecord(owner_user_id=users[0].id, source_profile='test', source_fingerprint='never-backed-up')
        db.add(source)
        db.flush()
        db.query(Attachment).one().import_id = source.id
        db.add(AuthPrincipal(id='synthetic-test', user_id=users[0].id, password_hash='synthetic-hash'))
        db.add(AssetObject(sha256='0'*64, byte_size=19, detected_mime_type='text/plain',
                           storage_key='quarantine/never-read', status='quarantined'))
        conversation = conversations[0].id
        db.commit()
    url = engine.url.set(drivername='postgresql')
    dsn = url.render_as_string(hide_password=False)
    admin_dsn = url.set(database='postgres').render_as_string(hide_password=False)
    name = 'crb_drill_' + uuid.uuid4().hex[:14]
    store = storage.Store(root, name, os.urandom(32))
    target = None
    with psycopg.connect(dsn, autocommit=True) as db:
        try:
            with monkeypatch.context() as early:
                def fail_first(*args):
                    raise storage.BackupError('synthetic_failure')
                early.setattr(capture, 'copy_baseline', fail_first)
                with pytest.raises(storage.BackupError, match='synthetic_failure'):
                    capture.capture(dsn, store, assets)
                assert not db.execute('SELECT 1 FROM pg_replication_slots WHERE slot_name=%s', (name,)).fetchone()
            first = capture.capture(dsn, store, assets)
            assert set(first['assets']) == {first_hash}
            assert not (set(first['base']) & capture.EXCLUDED)
            assert 'auth_principals' in first['base'] and 'render_blocks' in first['base']
            assert 'import_id' not in [entry[0] for entry in first['schema']['columns']['attachments']]
            with db.transaction():
                db.execute("UPDATE conversations SET title='edited',summary=repeat('a long synthetic body ',5000) WHERE id=%s", (conversation,))
                db.execute("UPDATE conversations SET title='第二次' WHERE id=%s", (conversation,))
                db.execute("INSERT INTO users(id,role,status,credential_version,created_at,updated_at) VALUES (%s,'USER','ACTIVE',1,now(),now())", (uuid.uuid4(),))
                db.execute('DELETE FROM projects WHERE id=(SELECT id FROM projects ORDER BY id LIMIT 1)')
                db.execute("UPDATE imports SET source_fingerprint='excluded delta'")
            body = os.urandom(storage.BLOCK + 31)
            digest = hashlib.sha256(body).hexdigest()
            key = 'objects/ab/ab' + 'c'*30
            (assets / key).parent.mkdir(exist_ok=True)
            (assets / key).write_bytes(body)
            with Session(engine) as session:
                other = AssetObject(sha256=digest, byte_size=len(body), storage_key=key,
                                    detected_mime_type='text/plain', status='available')
                session.add(Attachment(conversation_id=conversation, asset_object=other,
                                       original_filename='other.txt', display_name='other'))
                session.commit()
            with monkeypatch.context() as patch:
                def fail(*args):
                    raise OSError('target interrupted')
                patch.setattr(store, 'publish', fail)
                with pytest.raises(OSError, match='target interrupted'):
                    capture.capture(dsn, store, assets)
            assert capture.slot_status(db, name)[0] == first['end'] and store.latest()[1] == first
            with monkeypatch.context() as patch:
                def no_baseline(*args):
                    raise AssertionError('increment must not create a baseline')
                patch.setattr(capture, 'copy_baseline', no_baseline)
                second = capture.capture(dsn, store, assets)
                assert second['base'] == first['base'] and len(second['segments']) == 1
                assert second['assets'][first_hash] == first['assets'][first_hash]
                db.execute("DELETE FROM users WHERE normalized_email IS NULL AND role='USER' AND display_name IS NULL AND id NOT IN (SELECT owner_user_id FROM conversations)")
                db.execute("UPDATE conversations SET title='final' WHERE id=%s", (conversation,))
                with patch.context() as crash:
                    original = capture.acknowledge
                    def interrupted(conn, slot, point):
                        if point['generation'] == 3:
                            raise OSError('after publication')
                        original(conn, slot, point)
                    crash.setattr(capture, 'acknowledge', interrupted)
                    with pytest.raises(OSError, match='after publication'):
                        capture.capture(dsn, store, assets)
                assert capture.slot_status(db, name)[0] == second['end']
                current = capture.capture(dsn, store, assets)
            assert current['generation'] == 4 and current['end'] == capture.slot_status(db, name)[0]
            report = recovery.restore(store, admin_dsn, tmp_path)
            target = report['database']
            assert report['objects'] == 2 and report['lsn'] == current['end']
            assert (tmp_path / target / 'assets' / key).read_bytes() == body
            assert (tmp_path / target / 'assets' / first_key).read_bytes() == (assets / first_key).read_bytes()
            with psycopg.connect(url.set(database=target).render_as_string(hide_password=False)) as restored:
                for table, columns in current['schema']['columns'].items():
                    query = sql.SQL('SELECT {} FROM public.{} ORDER BY {}').format(capture.fields(columns),
                        sql.Identifier(table), capture.fields([c for c in columns if c[3]]))
                    if table == 'asset_objects':
                        assert restored.execute('SELECT count(*) FROM asset_objects').fetchone() == (2,)
                    else:
                        assert restored.execute(query).fetchall() == db.execute(query).fetchall(), table
                for table in capture.EXCLUDED - {'search_documents'}:
                    assert restored.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier(table))).fetchone() == (0,)
                assert restored.execute('SELECT count(*) FROM search_documents').fetchone()[0] > 0
                assert restored.execute('SELECT count(*) FROM attachments WHERE import_id IS NOT NULL').fetchone() == (0,)
            receipt = cli.attest(store, report)
            assert cli.verify(store, receipt) == report['point']
            with pytest.raises(storage.BackupError, match='drill_required'):
                cli.verify(store, {**receipt, 'result': {**report, 'point': 'changed'}})
            foreign = root / 'crb1-other-block-not-owned'
            foreign.write_bytes(b'keep')
            obsolete = store.reclaim(cli.verify(store, receipt), apply=True)
            assert obsolete and foreign.read_bytes() == b'keep'
            store.check(store.latest()[1], deep=True)
            compact = capture.capture(dsn, store, assets, compact=True)
            assert compact['segments'] == [] and compact['assets'] == current['assets']
            with pytest.raises(storage.BackupError, match='drill_required'):
                store.reclaim(report['point'], apply=True)
            db.execute('SELECT pg_drop_replication_slot(%s)', (name,))
            status = {}
            cli.monitor(db, store, status)
            assert status['state'] == 'stale' and status['error'] == 'slot_lost'
            with pytest.raises(storage.BackupError, match='slot_lost'):
                capture.capture(dsn, store, assets)
        finally:
            if db.execute('SELECT 1 FROM pg_replication_slots WHERE slot_name=%s AND database=current_database()', (name,)).fetchone():
                db.execute('SELECT pg_drop_replication_slot(%s)', (name,))
            if target:
                assert target.startswith('core_restore_') and len(target) == 45
                db.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(target)))
            get_settings.cache_clear()


def test_schedule_disabled_key_isolation_and_r2_limits(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    path = tmp_path / 'host.toml'
    path.write_text('enabled = false')
    path.chmod(0o600)
    assert cli.config(path) == ({'enabled': False}, None)
    opts = {'timezone': 'UTC', 'time': '03:00'}
    now = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    assert cli.due(now, opts, None) == now.date()
    assert cli.due(now, opts, now.date()) is None
    assert cli.due(now.replace(hour=2), opts, None) is None
    root = tmp_path / 'mount'
    root.mkdir()
    key = root / 'secret'
    key.write_bytes(os.urandom(32))
    key.chmod(0o600)
    path.write_text(f'enabled = true\nassets = "{tmp_path.as_posix()}/assets"\n'
                    f'destination = "{root.as_posix()}"\nkey_file = "{key.as_posix()}"')
    with pytest.raises(storage.BackupError, match='invalid_config'):
        cli.config(path)
    store = storage.Store(root, 'crb_test', key.read_bytes(), r2=True, capacity=20_000_000_000)
    with pytest.raises(storage.BackupError, match='target_unavailable'):
        store.available()
    monkeypatch.setattr(storage.os.path, 'ismount', lambda path: path == root)
    assert store.available() == 10_000_000_000 - 32
    monkeypatch.setattr(storage, 'used_bytes', lambda path: 9_999_999_999)
    with pytest.raises(storage.BackupError, match='insufficient_space'):
        store.put(b'never uploaded')
    assert list(root.iterdir()) == [key]


def test_r2_prepares_complete_generation_and_only_ships_new_encrypted_chunks(tmp_path, monkeypatch):
    root, assets = tmp_path / 'target', tmp_path / 'assets'
    root.mkdir()
    assets.mkdir()
    (root / 'unrelated').write_bytes(b'keep')
    key = os.urandom(32)
    monkeypatch.setattr(storage.os.path, 'ismount', lambda path: path == root)
    transfers = []

    def receive(store, name, raw):
        assert not (root / name).exists()
        assert storage.used_bytes(root) + len(raw) <= store.capacity
        transfers.append(name)
        (root / name).write_bytes(raw)

    monkeypatch.setattr(storage.Store, '_upload', receive)
    body = os.urandom(1024)

    def point(n, data):
        return dict(slot='crb_test', format=1, generation=n, base={'messages': data}, segments=[], assets={})

    store = storage.Store(root, 'crb_test', key, r2=True, capacity=1200)
    with pytest.raises(storage.BackupError, match='insufficient_space'), store.writing(assets):
        block = store.put(body)
        assert block == store.put(body)
        directory = store.pending
        assert body not in (directory / block).read_bytes()
        store.prepare(point(1, [block]), None)  # block fits, complete point does not
    assert not directory.exists() and not transfers and store.latest() == (None, None)
    store = storage.Store(root, 'crb_test', key, r2=True)
    with store.writing(assets):
        first = point(1, [store.put(body)])
        assert not transfers
        store.prepare(first, None)
        assert transfers == [block] and store.latest() == (None, None)
        marker = store.publish(first, None)
    assert transfers == [block, marker] and store.read(block) == body
    transfers.clear()
    with store.writing(assets):
        second = point(2, [store.put(body), store.put(b'new')])
        store.prepare(second, first)
        assert store.latest() == (marker, first)
        new_marker = store.publish(second, first)
    assert transfers == [second['base']['messages'][1], new_marker]
    assert store.latest() == (new_marker, second) and (root / 'unrelated').read_bytes() == b'keep'
    store.check(second, deep=True)
    with pytest.raises(storage.BackupError, match='drill_required'):
        store.reclaim(new_marker, apply=True)


def test_r2_shortage_preserves_prior_point_and_slot_and_cleans_failed_first_cut(isolated_schema, tmp_path, monkeypatch):  # noqa: F811
    engine, migrate = isolated_schema
    migrate('head')
    root, assets = tmp_path / 'mount', tmp_path / 'assets'
    root.mkdir()
    assets.mkdir()
    dsn = engine.url.set(drivername='postgresql').render_as_string(hide_password=False)
    name = 'crb_space_' + uuid.uuid4().hex[:16]
    key = os.urandom(32)
    monkeypatch.setattr(storage.os.path, 'ismount', lambda path: path == root)
    monkeypatch.setattr(storage.Store, '_upload', lambda *args: pytest.fail('partial generation uploaded'))
    with psycopg.connect(dsn, autocommit=True) as db:
        try:
            small = storage.Store(root, name, key, r2=True, capacity=1)
            with pytest.raises(storage.BackupError, match='insufficient_space'):
                capture.capture(dsn, small, assets)
            assert not db.execute('SELECT 1 FROM pg_replication_slots WHERE slot_name=%s', (name,)).fetchone()
            assert not list(root.iterdir())
            local = storage.Store(root, name, key)
            first = capture.capture(dsn, local, assets)
            marker = local.latest()[0]
            db.execute("UPDATE users SET status='ACTIVE'")
            small.capacity = storage.used_bytes(root) + 1
            with pytest.raises(storage.BackupError, match='insufficient_space'):
                capture.capture(dsn, small, assets)
            assert capture.slot_status(db, name)[0] == first['end']
            assert small.latest() == (marker, first)
            second = capture.capture(dsn, local, assets)
            assert second['prior'] == first['end'] and second['generation'] == 2
        finally:
            db.execute('SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots '
                       'WHERE slot_name=%s AND database=current_database() AND NOT active', (name,))


def test_mailbox_deduplicates_and_exposes_only_operational_fields(isolated_schema, tmp_path):  # noqa: F811
    from app.services.core_backup_status import snapshot
    from app.models.administration import AdminAuditLog
    from app.models.user import User
    from fastapi import HTTPException

    engine, migrate = isolated_schema
    migrate('head')
    dsn = engine.url.set(drivername='postgresql').render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as db, Session(engine) as api:
        owner = api.query(User).filter_by(role='ADMIN').one().id
        assert snapshot(api) == {'state': 'disabled'}
        with pytest.raises(HTTPException) as disabled:
            snapshot(api, actor=owner)
        assert disabled.value.status_code == 409
        api.rollback()  # End the disabled request before the host bootstraps its schema.
        cli.install(db)
        cli.publish(db, {'enabled': True, 'state': 'idle', 'database': 'hidden'})
        from sqlalchemy import text
        assert db.execute('SELECT status FROM chat_reader_backup.control').fetchone()[0]['enabled']
        assert api.scalar(text('SELECT current_database()')) == db.execute('SELECT current_database()').fetchone()[0]
        assert api.scalar(text("SELECT to_regclass('chat_reader_backup.control') IS NOT NULL"))
        assert api.scalar(text('SELECT status FROM chat_reader_backup.control'))['enabled']
        assert snapshot(api) == {'state': 'idle'}
        assert snapshot(api, actor=owner) == snapshot(api, actor=owner) == {'state': 'queued'}
        assert api.query(AdminAuditLog).filter_by(action='CORE_BACKUP_REQUESTED').count() == 1
        api.commit()
        values = dict(database=dsn, assets=str(tmp_path/'missing'), destination=str(tmp_path),
                      time='03:00', timezone='UTC', name='crb_mailbox')
        report = cli.cycle(db, values, os.urandom(32))
        assert report['state'] == 'failed'
        assert db.execute('SELECT requested FROM chat_reader_backup.control').fetchone() == (False,)
        db.execute("UPDATE chat_reader_backup.control SET heartbeat=now()-interval '5 minutes'")
        assert snapshot(api)['state'] == 'offline'
        with pytest.raises(HTTPException) as offline:
            snapshot(api, actor=owner)
        assert offline.value.status_code == 503
