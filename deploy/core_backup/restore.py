"""Recovery only provisions a new database and a new, separate object tree."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import uuid

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from .capture import CORE, EXCLUDED, OBJECTS, catalog, changes, fields, inventory, messages
from .logical_replication import parse_lsn
from .storage import encoded, exact_dir, require, sync_dir


def check_chain(point):
    require(set(point['base']) == CORE == set(point['schema']['columns']), 'schema_changed')
    cursor = point['start']
    for segment in point['segments']:
        require(segment['start'] == cursor and parse_lsn(segment['end']) >= parse_lsn(cursor), 'slot_gap')
        cursor = segment['end']
    require(cursor == point['end'], 'slot_gap')


def restore_objects(db, point, store, root):
    fingerprint = hashlib.sha256()
    previous, data = None, None
    for key, digest, size in inventory(db):
        fingerprint.update(encoded([key, digest, size]))
        path = root / key
        require(path.resolve() == path and digest in point['assets'], 'invalid_asset')
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        actual = hashlib.sha256()
        with path.open('xb') as output:
            for name, offset, length in point['assets'][digest]:
                if name != previous:
                    previous, data = name, store.read(name)
                require(0 <= offset < offset + length <= len(data), 'asset_mismatch')
                part = memoryview(data)[offset:offset+length]
                output.write(part)
                actual.update(part)
            output.flush()
            os.fsync(output.fileno())
            require(output.tell() == size and actual.hexdigest() == digest, 'asset_mismatch')
        with path.open('rb') as check:
            require(hashlib.file_digest(check, 'sha256').hexdigest() == digest, 'asset_mismatch')
    require(fingerprint.hexdigest() == point['inventory'], 'inventory_mismatch')
    sync_dir(root)


def _load_new_database(db, point, store, root):
    # Migrations seed a default user and preferences. This call is private to restore() below.
    require(catalog(db) == point['schema'], 'schema_changed')
    constraints = db.execute('''SELECT c.relname, k.conname, pg_get_constraintdef(k.oid)
        FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
        WHERE k.contype='f' AND c.relnamespace='public'::regnamespace''').fetchall()
    # Replay already includes source cascades. Re-add and validate every FK at the end.
    for table, name, _ in constraints:
        db.execute(sql.SQL('ALTER TABLE public.{} DROP CONSTRAINT {}').format(sql.Identifier(table), sql.Identifier(name)))
    db.execute(sql.SQL('TRUNCATE {}').format(sql.SQL(',').join(sql.Identifier('public', t) for t in sorted(CORE | EXCLUDED))))
    for table, blocks in point['base'].items():
        query = sql.SQL('COPY public.{} ({}) FROM STDIN').format(sql.Identifier(table), fields(point['schema']['columns'][table]))
        with db.cursor().copy(query) as stream:
            for name in blocks:
                stream.write(store.read(name))
    for segment in point['segments']:
        for _ in changes(messages(store, segment['blocks']), point['schema'], segment['start'], segment['end'], replay=db):
            pass
    # Orphan metadata must not advertise missing blobs after restore.
    for table, condition in OBJECTS.items():
        db.execute(f'DELETE FROM public.{table} WHERE ({condition}) IS NOT TRUE')
    db.execute("UPDATE public.support_messages SET mail_state='UNKNOWN' WHERE mail_state IN ('QUEUED','SENDING')")
    for table, name, ddl in constraints:
        db.execute(sql.SQL('ALTER TABLE public.{} ADD CONSTRAINT {} {}').format(
            sql.Identifier(table), sql.Identifier(name), sql.SQL(ddl)))
    for table in ('instance_feature_policies', 'instance_access_settings'):
        value, called = point['sequences'][table]
        db.execute('SELECT setval(%s::regclass,%s,%s)', (f'public.{table}_id_seq', value, called))
    restore_objects(db, point, store, root)


def restore(store, admin_url, parent):
    admin = make_url(admin_url)
    require(admin.get_backend_name() == 'postgresql' and admin.host in ('localhost', '127.0.0.1', '::1')
            and admin.database == 'postgres' and not admin.query, 'isolated_target_required')
    parent = exact_dir(parent)
    require(not parent.is_relative_to(store.root), 'invalid_config')
    marker, point = store.latest()
    require(point, 'missing_point')
    check_chain(point)
    store.check(point)
    dbname = 'core_restore_' + uuid.uuid4().hex
    target = admin.set(database=dbname, drivername='postgresql+psycopg')
    root = parent / dbname
    root.mkdir(mode=0o700)
    assets = root / 'assets'
    assets.mkdir(mode=0o700)
    with psycopg.connect(admin.set(drivername='postgresql').render_as_string(hide_password=False), autocommit=True) as db:
        db.execute(sql.SQL('CREATE DATABASE {} TEMPLATE template0').format(sql.Identifier(dbname)))
    api = Path(__file__).resolve().parents[2] / 'apps' / 'api'
    env = dict(os.environ, DATABASE_URL=target.render_as_string(hide_password=False), ASSET_STORAGE_DIR=str(assets),
               ASSET_STORAGE_BACKEND='local', APP_ENV='test', PYTHONDONTWRITEBYTECODE='1',
               EXPORT_STORAGE_DIR=str(root/'exports'), IMPORT_STORAGE_DIR=str(root/'imports'), OFFLINE_STORAGE_DIR=str(root/'offline'))
    subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'], env=env, cwd=api, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with psycopg.connect(target.set(drivername='postgresql').render_as_string(hide_password=False)) as db:
        require(db.execute('SELECT current_database()').fetchone()[0] == dbname, 'isolated_target_required')
        _load_new_database(db, point, store, assets)
    # Keep the original headings/render blocks and regenerate only the excluded search index.
    subprocess.run([sys.executable, '-m', 'scripts.rebuild_recovery_search', dbname], env=env, cwd=api,
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    require(store.latest()[0] == marker, 'point_changed')
    return {'point': marker, 'database': dbname, 'objects': len(point['assets']), 'lsn': point['end']}
