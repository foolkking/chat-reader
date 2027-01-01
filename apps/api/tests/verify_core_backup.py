"""Compulsory isolated PostgreSQL drill on the host-updater CI shard."""
import hashlib
import importlib
import os
from pathlib import Path
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import psycopg
from psycopg import sql
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.import_record import ImportRecord
from app.models.attachment import AssetObject, Attachment
from app.models.auth import AuthPrincipal
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_system_archive_integrity import seed_archive_source
from verify_search_projection import (  # noqa: F401
    auth_client, paired, pg_client, projection_client,
    test_pg_file_formats_retry_exact_capacity_and_replay,
    test_pg_compare_import_extension_edit_merge_split_and_delete,
    test_pg_edit_two_turns_mixed_body_hash_and_attachment_order,
    test_pg_edit_rollback_includes_save_receipt_and_queued_work,
    test_pg_stats_cannot_publish_an_older_edit,
    test_pg_synchronous_edits_do_not_replace_unrelated_projections,
    test_pg_concurrent_byte_settlement_and_detached_history_charge,
    test_pg_heading_patch_preserves_anchors_across_pages_and_rollback,
    test_pg_identical_counts_duplicate_wrong_placement_append_and_recovery,
    test_pg_rank_navigation_share_and_offline_match_after_rebuild,
    test_pg_rebuild_keeps_current_and_historical_blocks_and_repairs_partial_data,
    test_pg_read_only_dry_run_atomic_cancellation_stale_scope_and_repair,
    test_pg_projection_snapshot_streams_one_read_only_cut_and_cancels,
    test_pg_resume_pending_work_missing_file_and_foreign_version_are_not_repaired,
    test_pg_search_page_count_sort_ties_and_wrong_conversation,
    test_pg_split_preserves_history_anchors_and_only_selected_objects,
    test_pg_native_append_dense_occurrences_keep_receipts_and_identity,
    test_pg_native_append_stage_rollback_and_replay,
    test_pg_copy_stage_failures_and_stale_selection_roll_back,
    test_pg_background_split_replay_atomic_retry_and_source_revision,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy'))
try:
    cli = importlib.import_module('core_backup.__main__')
    capture = importlib.import_module('core_backup.capture')
    storage = importlib.import_module('core_backup.storage')
    recovery = importlib.import_module('core_backup.restore')
    schedule = importlib.import_module('core_backup.schedule')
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
                # Write through another connection while the backup holds its
                # snapshot and is packing a multi-block attachment. No waits
                # for publication, and no leaking this edit into the old cut.
                copy_assets, put = capture.copy_assets, store.put
                chunks = []
                during_edit = 'interactive edit during asset capture'

                def pack(snapshot, *args):
                    def put_and_edit(data):
                        chunks.append(len(data))
                        if len(chunks) == 1:
                            with db.transaction():
                                db.execute("SET LOCAL lock_timeout = '250ms'")
                                db.execute("SET LOCAL statement_timeout = '1500ms'")
                                assert db.execute("UPDATE conversations SET summary=%s WHERE id=%s",
                                                  (during_edit, conversation)).rowcount == 1
                            assert snapshot.execute("SELECT summary FROM conversations WHERE id=%s",
                                                    (conversation,)).fetchone()[0] != during_edit
                        return put(data)
                    with monkeypatch.context() as active:
                        active.setattr(store, 'put', put_and_edit)
                        return copy_assets(snapshot, *args)

                with patch.context() as active:
                    active.setattr(capture, 'copy_assets', pack)
                    second = capture.capture(dsn, store, assets)
                assert chunks == [storage.BLOCK, 31]
                assert second['base'] == first['base'] and len(second['segments']) == 1
                assert second['assets'][first_hash] == first['assets'][first_hash]
                at_cut = recovery.restore(store, admin_dsn, tmp_path)
                assert at_cut['database'].startswith('core_restore_') and len(at_cut['database']) == 45
                try:
                    assert at_cut['lsn'] == second['end']
                    with psycopg.connect(url.set(database=at_cut['database']).render_as_string(hide_password=False)) as old:
                        assert old.execute("SELECT title,summary FROM conversations WHERE id=%s",
                                           (conversation,)).fetchone() == ('第二次', 'a long synthetic body ' * 5000)
                finally:
                    db.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(at_cut['database'])))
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
            from scripts.check_search_projection import review_page
            restored_engine = create_engine(engine.url.set(database=target))
            try:
                review = review_page(restored_engine)
                assert not review['differences'] and not review['confirmation']
                assert review['totals']['historical_references'] == review['totals']['historical_versions'] == 1
            finally:
                restored_engine.dispose()
            with psycopg.connect(url.set(database=target).render_as_string(hide_password=False)) as restored:
                assert restored.execute("SELECT summary FROM conversations WHERE id=%s",
                                        (conversation,)).fetchone() == (during_edit,)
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
            cli.install(db)
            verified = tmp_path / 'receipt.json'
            verified.write_bytes(storage.encoded(receipt))
            with monkeypatch.context() as drill:
                drill.setattr(cli, 'config', lambda _: (dict(enabled=True, name=name, database=dsn), None))
                drill.setattr(cli, 'open_store', lambda *args: store)
                args = SimpleNamespace(config=None, command='gc-plan', receipt=verified)
                with cli.exclusive(db, name), pytest.raises(storage.BackupError, match='busy'):
                    cli.operate(args)
                with db.transaction():
                    db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ('crb:' + name,))
                    with pytest.raises(storage.BackupError, match='busy'):
                        cli.operate(args)
                assert cli.operate(args)['files']
            checked = db.execute('SELECT status FROM chat_reader_backup.control').fetchone()[0]
            assert checked['restore_verified'] is False  # No matching point in the mailbox yet.
            cli.monitor(db, store, checked)
            assert checked['restore_verified'] is True
            with pytest.raises(storage.BackupError, match='drill_required'):
                cli.verify(store, {**receipt, 'result': {**report, 'point': 'changed'}})
            foreign = root / 'crb1-other-block-not-owned'
            foreign.write_bytes(b'keep')
            obsolete = store.reclaim(cli.verify(store, receipt), apply=True)
            assert obsolete and foreign.read_bytes() == b'keep'
            store.check(store.latest()[1], deep=True)
            compact = capture.capture(dsn, store, assets, compact=True)
            assert compact['segments'] == [] and compact['assets'] == current['assets']
            cli.monitor(db, store, checked)
            assert checked['restore_verified'] is False
            with pytest.raises(storage.BackupError, match='drill_required'):
                store.reclaim(report['point'], apply=True)
            # A compacted point can retire both manifests and old block-only data.
            marker = store.latest()[0]
            compacted = recovery.restore(store, admin_dsn, tmp_path)
            try:
                assert cli.verify(store, cli.attest(store, compacted)) == marker
                pending = store.reclaim(marker)
                assert pending[0] == report['point'] and len(pending) > 1
                original_unlink = Path.unlink

                def stop_on_block(path, *args, **kwargs):
                    if path.name == pending[1]:
                        raise OSError('interrupted cleanup')
                    return original_unlink(path, *args, **kwargs)

                with monkeypatch.context() as crash, pytest.raises(OSError, match='interrupted cleanup'):
                    crash.setattr(Path, 'unlink', stop_on_block)
                    store.reclaim(marker, apply=True)
                store.check(store.latest()[1], deep=True)
                assert store.reclaim(marker, apply=True) == pending[1:]
                assert store.reclaim(marker, apply=True) == []
                assert {p.name for p in root.iterdir()} == {marker, foreign.name} | store.dependencies(compact)
            finally:
                assert compacted['database'].startswith('core_restore_')
                db.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(compacted['database'])))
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
    # A remote write succeeded but its reply was lost. The previous authenticated
    # point must stay usable and a retry must verify/reuse the orphan, not resend it.
    transfers.clear()

    def interrupted(store, name, raw):
        receive(store, name, raw)
        raise OSError('lost block reply')

    with monkeypatch.context() as crash, pytest.raises(OSError, match='lost block reply'), store.writing(assets):
        crash.setattr(storage.Store, '_upload', interrupted)
        third = point(3, [store.put(body), store.put(b'another')])
        store.prepare(third, second)
    assert store.latest() == (new_marker, second)
    store.check(second, deep=True)
    orphan = transfers[0]
    with store.writing(assets):
        third = point(3, [store.put(body), store.put(b'another')])
        store.prepare(third, second)
        assert transfers == [orphan] and third['base']['messages'][1] == orphan
        with monkeypatch.context() as crash, pytest.raises(storage.BackupError, match='capacity_unknown'):
            def unknown(_):
                raise storage.BackupError('capacity_unknown')
            crash.setattr(storage, 'used_bytes', unknown)
            store.publish(third, second)
        assert transfers == [orphan] and store.latest() == (new_marker, second)
        new_marker = store.publish(third, second)
    assert transfers == [orphan, new_marker]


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
        cli.publish(db, {'enabled': True, 'state': 'idle', 'database': 'hidden',
                         'operation': 'internal', 'verified_point': 'private', 'last_alert': 'internal'})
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
        cli.publish(db, {**report, 'state': 'running'})
        assert snapshot(api, actor=owner)['state'] == 'running'
        assert api.query(AdminAuditLog).filter_by(action='CORE_BACKUP_REQUESTED').count() == 1
        api.commit()
        assert db.execute('SELECT requested FROM chat_reader_backup.control').fetchone() == (False,)
        db.execute("UPDATE chat_reader_backup.control SET heartbeat=now()-interval '5 minutes'")
        assert snapshot(api)['state'] == 'offline'
        with pytest.raises(HTTPException) as offline:
            snapshot(api, actor=owner)
        assert offline.value.status_code == 503


def test_civil_day_retries_exhaustion_manual_resume_and_wal_pressure():
    values = dict(time='03:00', timezone='Asia/Shanghai', name='reader_lab')
    now = datetime.fromisoformat('2026-12-30T03:00:00+08:00')
    assert cli.due(now - timedelta(minutes=1), values, date(2026, 12, 28)) == date(2026, 12, 29)
    opts = dict(time='01:30', timezone='America/New_York')
    first = datetime.fromisoformat('2026-11-01T05:40:00+00:00')
    assert cli.due(first + timedelta(hours=1), opts, cli.due(first, opts, None)) is None
    spring = datetime.fromisoformat('2026-03-08T07:01:00+00:00')
    assert cli.due(spring, {**opts, 'time': '02:30'}, None) == date(2026, 3, 8)
    previous = now.date() - timedelta(days=1)
    report = {}

    def run(when, requested=False):
        return schedule.plan(when, values, previous, report, requested=requested, compact=False)

    assert run(now) and report['reason'] == 'scheduled'
    op = report['operation']
    for delay in schedule.BACKOFF:
        schedule.fail(report, 'target_unavailable', now)
        assert not run(now + timedelta(seconds=delay-1))
        now += timedelta(seconds=delay)
        assert run(now) and report['reason'] == 'retry' and report['operation'] == op
    schedule.fail(report, 'transfer_failed', now)
    assert report['needs_attention'] and not run(now + timedelta(days=1))
    assert run(now, requested=True) and report['failures'] == 0
    for code in ('insufficient_space', 'schema_changed', 'slot_lost', 'permission_denied'):
        schedule.fail(report, code, now)
        assert report['needs_attention'] and not report['retry_at'] and not run(now + timedelta(days=1))
    assert run(now, requested=True)
    report.clear()
    report.update(state='failed', error='operation_failed')  # legacy last_day already marked
    assert not schedule.plan(now, values, now.date(), report, requested=False, compact=False)
    assert schedule.plan(now + timedelta(minutes=1), values, now.date(), report, requested=False, compact=False)
    report.clear()
    report.update(state='success', generation=1, lsn='0/1', lag_bytes=20, wal_checked_at=now.isoformat(),
                  last_attempt=now.isoformat(), last_success=(now-timedelta(days=2)).isoformat())
    probe = SimpleNamespace(execute=lambda *args: SimpleNamespace(
        fetchone=lambda: ('reserved', 1000, 120, 140, '0/1')))
    schedule.sample_wal(probe, values, report, now + timedelta(seconds=20))
    assert report['wal_pressure'] and report['wal_bytes_per_second'] == 5
    assert not schedule.plan(now + timedelta(seconds=20), values, now.date(), report, requested=False, compact=False)
    schedule.freshness(report, now)
    assert report['overdue'] and report['age_seconds'] == 172800
    assert schedule.plan(now + timedelta(minutes=5), values, now.date(), report, requested=False, compact=False)
    assert report['reason'] == 'wal'


def test_pressure_degrades_safely_and_retries_do_not_change_the_backup_kind(tmp_path, monkeypatch):
    now = datetime(2026, 12, 30, 23, 58, tzinfo=timezone.utc)
    values = dict(time='03:00', timezone='UTC', name='crb_test', wal_directory=str(tmp_path))
    report = dict(state='success', lsn='0/100', generation=1)
    probe = SimpleNamespace(execute=lambda *args: SimpleNamespace(
        fetchone=lambda: ('reserved', None, 600, 1220, '0/100')))
    monkeypatch.setattr(schedule.shutil, 'disk_usage', lambda _: SimpleNamespace(free=599))
    schedule.sample_wal(probe, values, report, now)
    assert report['wal_pressure'] and not report['wal_probe_error'] and report['wal_free_bytes'] == 599
    values['wal_directory'] = str(tmp_path / 'gone')
    schedule.sample_wal(probe, values, report, now + timedelta(seconds=20))
    assert report['wal_probe_error'] and report['wal_free_bytes'] is None
    assert schedule.plan(now, values, now.date(), report, requested=True, compact=True)
    schedule.fail(report, 'database_unavailable', now)
    assert schedule.plan(now + timedelta(minutes=1), values, now.date(), report, requested=False, compact=False)
    assert report['compact']
    schedule.fail(report, 'insufficient_space', now)
    assert schedule.plan(now, values, now.date(), report, requested=True, compact=False)
    assert not report['compact']
    cut = dict(created=now.isoformat(), end='0/101', generation=2)
    yesterday = now.date() - timedelta(days=1)
    assert schedule.complete(report, cut, 1, values, yesterday) == now.date()
    assert cli.due(now + timedelta(minutes=5), values, now.date()) is None
    assert cli.due(now + timedelta(hours=4), values, now.date()) == now.date() + timedelta(days=1)
    with pytest.raises(storage.BackupError, match='slot_gap'):
        schedule.sample_wal(probe, values, report, now + timedelta(hours=4))


def test_serve_disconnects_before_sleep_even_when_busy(isolated_schema, tmp_path, monkeypatch):  # noqa: F811
    import time
    from unittest.mock import Mock

    engine, _ = isolated_schema
    dsn = engine.url.set(drivername='postgresql').render_as_string(hide_password=False)
    values = dict(enabled=True, database=dsn, name='crb_idle', destination=str(tmp_path),
                  time='03:00', timezone='UTC')
    now = datetime(2027, 1, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(cli, 'config', lambda _: (values, os.urandom(32)))
    cycle = cli.cycle
    install = Mock(wraps=cli.install)
    monkeypatch.setattr(cli, 'install', install)
    record_alert = cli.record_alert
    active = []
    named_lock = 'core-backup-control:' + values['name']

    class StopServing(Exception):
        pass

    with psycopg.connect(dsn, autocommit=True) as observer:
        def clients():
            # The updater counts even idle TCP clients. Exclude only this test's observer.
            return observer.execute("""SELECT pid FROM pg_stat_activity WHERE datname=current_database()
                AND client_addr IS NOT NULL AND pid<>pg_backend_pid()""").fetchall()

        def check_active(db):
            assert db.autocommit
            assert clients() == [(db.info.backend_pid,)]
            for lock in ('core-backup-control', named_lock):
                assert not observer.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s))', (lock,)).fetchone()[0]

        def tick(db, *args, **kwargs):
            check_active(db)
            return cycle(db, *args, clock=lambda: now, **kwargs)

        def alert(db, report):
            check_active(db)
            assert report['state'] == 'idle' and report['target_available']
            active.append(db)
            record_alert(db, report)

        steps = iter((1, 2, 3))

        def sleep(seconds):
            step = next(steps)
            assert seconds == 20
            # PostgreSQL can take a moment to retire a disconnected backend.
            deadline = time.monotonic() + 2
            while clients() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert clients() == []
            assert len(active) == (1 if step < 3 else 2)
            assert active[-1].closed
            heartbeat, = observer.execute(f'SELECT heartbeat FROM {cli.CONTROL}').fetchone()
            assert (heartbeat is None) == (step == 2)
            if step == 1:
                observer.execute(f'UPDATE {cli.CONTROL} SET heartbeat=NULL')
                assert observer.execute('SELECT pg_try_advisory_lock(hashtext(%s))', (named_lock,)).fetchone()[0]
            elif step == 2:
                assert observer.execute('SELECT pg_advisory_unlock(hashtext(%s))', (named_lock,)).fetchone()[0]
            else:
                raise StopServing

        monkeypatch.setattr(cli, 'cycle', tick)
        monkeypatch.setattr(cli, 'record_alert', alert)
        monkeypatch.setattr(cli, 'time', SimpleNamespace(sleep=sleep))
        with pytest.raises(StopServing):
            cli.operate(SimpleNamespace(command='serve', config=None))
        install.assert_called_once()


def test_slow_probe_keeps_heartbeat_and_alert_survives_restart(monkeypatch, capsys):
    calls = []
    db = SimpleNamespace(execute=lambda *args: calls.append(args))
    report = dict(retry_at='synthetic', error='not-for-logs', database='synthetic-secret')
    waits = iter((False, False, True))
    monkeypatch.setattr(cli, 'wait', lambda tasks, timeout: SimpleNamespace(done=next(waits)))
    assert cli.with_heartbeat(db, report, lambda: 123) == 123
    assert len(calls) == 2 and all('heartbeat=clock_timestamp()' in args[0] for args in calls)
    cli.record_alert(db, report)
    persisted = calls[-1][1][0].obj
    assert persisted == {'last_alert': 'retry_scheduled'}
    cli.record_alert(db, {**report, **persisted})
    cli.record_alert(db, persisted.copy())
    assert capsys.readouterr().err.splitlines() == ['core_backup: retry_scheduled', 'core_backup: recovered']


def test_scheduled_capture_resumes_after_network_failure_and_lost_ack(isolated_schema, tmp_path, monkeypatch):
    engine, migrate = isolated_schema
    migrate('head')
    dsn = engine.url.set(drivername='postgresql').render_as_string(hide_password=False)
    root, assets = tmp_path / 'target', tmp_path / 'assets'
    root.mkdir()
    assets.mkdir()
    name, key = 'crb_retry_' + uuid.uuid4().hex[:16], os.urandom(32)
    values = dict(enabled=True, database=dsn, name=name, destination=str(root), assets=str(assets),
                  timezone='UTC', time='00:00', capacity=100_000_000)
    started = datetime.now(timezone.utc)
    calls, scans = [], []
    original = storage.used_bytes

    def count(directory):
        scans.append(directory)
        return original(directory)

    def capture_once(*args, **kwargs):
        calls.append(kwargs['operation'])
        if len(calls) == 1:
            raise OSError('temporary network failure')
        return capture.capture(*args, **kwargs)

    monkeypatch.setattr(storage, 'used_bytes', count)
    monkeypatch.setattr(cli, 'capture', capture_once)
    with psycopg.connect(dsn, autocommit=True) as db:
        cli.install(db)

        def tick(seconds):
            with cli.exclusive(db, name):
                return cli.cycle(db, values, key, clock=lambda: started + timedelta(seconds=seconds))

        try:
            failed = tick(0)
            assert failed['state'] == 'failed' and failed['retry_at'] and len(calls) == 1
            assert db.execute("SELECT last_day FROM chat_reader_backup.control").fetchone() == (None,)
            assert tick(20)['state'] == 'failed' and tick(59)['state'] == 'failed'
            assert len(calls) == 1
            success = tick(60)
            assert success['state'] == 'success' and success['generation'] == 1 and calls[0] == calls[1]
            assert db.execute("SELECT last_day FROM chat_reader_backup.control").fetchone() == (started.date(),)
            scans.clear()
            for second in range(80, 360, 20):
                assert tick(second)['generation'] == 1
            assert not scans and len(calls) == 2
            assert tick(360)['state'] == 'success' and len(scans) == 1
            db.execute("UPDATE chat_reader_backup.control SET requested=true")
            with monkeypatch.context() as patch:
                ack = capture.acknowledge

                def lose_ack(conn, slot, point):
                    if point['generation'] == 2:
                        raise OSError('lost after publication')
                    return ack(conn, slot, point)

                patch.setattr(capture, 'acknowledge', lose_ack)
                interrupted = tick(380)
            assert interrupted['state'] == 'failed' and interrupted['retry_at']
            store = cli.open_store(values, key)
            marker, second = store.latest()
            assert second['generation'] == 2 and capture.slot_status(db, name)[0] == success['lsn']
            # Simulate a host restart with a durable in-progress request.
            cli.publish(db, {**interrupted, 'state': 'running'})
            assert tick(400)['retry_at'] and len(calls) == 3
            db.execute("UPDATE chat_reader_backup.control SET requested=true")
            resumed = tick(420)
            assert resumed['state'] == 'success' and resumed['generation'] == 2
            assert len(calls) == 4 and calls[2] == calls[3] and store.latest()[0] == marker
            assert capture.slot_status(db, name)[0] == second['end']
            assert second['segments'][-1]['blocks'] == []  # only mailbox writes since the baseline
            db.execute("UPDATE chat_reader_backup.control SET requested=true")
            with monkeypatch.context() as patch:
                read = storage.Store.read

                def interrupt_readback(self, filename):
                    if 'point-0000000000000003-' in filename:
                        raise OSError('target disconnected during manifest verification')
                    return read(self, filename)

                patch.setattr(storage.Store, 'read', interrupt_readback)
                failed_read = tick(440)
            last_marker, third = store.latest()
            assert failed_read['retry_at'] and failed_read['generation'] == 2 and third['generation'] == 3
            assert capture.slot_status(db, name)[0] == second['end']
            assert store.read(marker) == storage.encoded(second)
            assert tick(460)['state'] == 'failed'
            assert tick(500)['generation'] == 3
            assert calls[4] == calls[5] and store.latest()[0] == last_marker
            assert capture.slot_status(db, name)[0] == third['end']
            with cli.exclusive(db, name):
                wrong_key = cli.cycle(db, values, os.urandom(32), manual=True)
            assert wrong_key['error'] == 'integrity_error' and wrong_key['needs_attention']
            assert store.latest()[0] == last_marker and capture.slot_status(db, name)[0] == third['end']
            db.execute("SELECT pg_drop_replication_slot(%s)", (name,))
            stale = tick(520)
            assert stale['state'] == 'stale' and stale['needs_attention'] and stale['error'] == 'slot_lost'
            assert tick(86400)['state'] == 'stale' and len(calls) == 6
        finally:
            db.execute('SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots '
                       'WHERE slot_name=%s AND database=current_database() AND NOT active', (name,))
