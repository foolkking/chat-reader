"""Host-only scheduler. Public data tables never contain host paths or credentials."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import hmac
import json
import os
from pathlib import Path
import re
import stat
import time
import tomllib
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from .capture import capture, slot_status
from .restore import restore
from .storage import BackupError, Store, encoded, exact_dir, require, sync_dir


CONTROL = 'chat_reader_backup.control'
STALE = {'slot_gap', 'slot_lost', 'integrity_error', 'missing_point', 'missing_block',
         'schema_changed', 'publication_changed', 'forked_history'}


def private_file(path):
    path = Path(path)
    require(path.is_absolute() and path.resolve(strict=True) == path and path.is_file(), 'invalid_config')
    info = path.stat()
    if os.name != 'nt':
        require(info.st_uid == os.geteuid() and not stat.S_IMODE(info.st_mode) & 0o077, 'private_file_required')
    return path


def config(path):
    path = private_file(path)
    values = tomllib.loads(path.read_text('utf-8'))
    require(set(values) <= {'enabled', 'database', 'assets', 'destination', 'key_file', 'name', 'r2',
                            'capacity', 'time', 'timezone'}, 'invalid_config')
    require(type(values.get('enabled', False)) is bool, 'invalid_config')
    if not values.get('enabled'):
        return values, None
    values.setdefault('time', '03:00')
    values.setdefault('timezone', os.environ.get('TZ') or 'UTC')
    ZoneInfo(values['timezone'])
    require(re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', values['time']), 'invalid_config')
    key = private_file(values['key_file'])
    for directory in (Path(values['destination']), Path(values['assets'])):
        require(directory.is_absolute() and not key.is_relative_to(directory.resolve())
                and not path.is_relative_to(directory.resolve()), 'invalid_config')
    return values, key.read_bytes()


def open_store(values, key):
    return Store(values['destination'], values['name'], key, r2=values.get('r2', False),
                 capacity=values.get('capacity', 0))


def install(db):
    # Outside public, and outside the publication. The Web process can only request a run.
    if not db.execute("SELECT to_regnamespace('chat_reader_backup')").fetchone()[0]:
        db.execute('CREATE SCHEMA IF NOT EXISTS chat_reader_backup')
    db.execute(f'''CREATE TABLE IF NOT EXISTS {CONTROL} (
        singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton), requested boolean NOT NULL DEFAULT false,
        heartbeat timestamptz, last_day date, status jsonb NOT NULL DEFAULT '{{}}'::jsonb)''')
    db.execute(f'INSERT INTO {CONTROL}(singleton) VALUES(true) ON CONFLICT DO NOTHING')


def due(now, values, last_day):
    local = now.astimezone(ZoneInfo(values['timezone']))
    day = local.date()
    if (last_day is None or last_day < day) and local.strftime('%H:%M') >= values['time']:
        return day
    return None


def diagnose(exc):
    if isinstance(exc, BackupError) and re.fullmatch('[a-z_]{1,48}', str(exc)):
        return str(exc)
    return 'operation_failed'


def monitor(db, store, report):
    report.update(target_available=False, available_bytes=None, lag_bytes=None, wal_bytes=None)
    try:
        report['available_bytes'] = store.available()
        report['target_available'] = True
        _, point = store.latest()
        if point:
            require(report.get('generation', 0) <= point['generation'], 'missing_point')
            confirmed, _, lag, wal, _ = slot_status(db, store.name)
            require(confirmed in {point['end'], point['prior']}, 'slot_gap')
            require(confirmed == point['end'], 'ack_pending')
            report.update(lag_bytes=max(0, lag), wal_bytes=max(0, wal),
                          lsn=point['end'], last_success=point['created'], generation=point['generation'])
        elif db.execute('SELECT 1 FROM pg_replication_slots WHERE slot_name=%s', (store.name,)).fetchone():
            raise BackupError('missing_point')
        elif report.get('generation'):
            raise BackupError('missing_point')
    except (BackupError, OSError) as exc:
        code = diagnose(exc)
        report.update(state='stale' if code in STALE else 'failed', error=code)


def publish(db, report):
    db.execute(f'UPDATE {CONTROL} SET heartbeat=clock_timestamp(), status=%s', (Jsonb(report),))


def cycle(db, values, key, *, manual=False, compact=False):
    # Consume requests and persist the civil day under the same row lock. Repeated
    # fall-back hours run once. A missed spring-forward minute runs on the next tick.
    with db.transaction():
        requested, last_day, report = db.execute(f'SELECT requested,last_day,status FROM {CONTROL} FOR UPDATE').fetchone()
        day = due(datetime.now(timezone.utc), values, last_day)
        run = manual or requested or day is not None
        report.update(enabled=True, schedule=values['time'], timezone=values['timezone'])
        if report.get('state') == 'running':
            report.update(state='failed', error='interrupted')
        report.setdefault('state', 'idle')
        if run:
            db.execute(f'UPDATE {CONTROL} SET requested=false,last_day=coalesce(%s,last_day)', (day,))
            report.update(state='running', error=None)
        publish(db, report)
    try:
        store = open_store(values, key)
        if run:
            if report.get('generation'):
                _, point = store.latest()
                require(point and point['generation'] >= report['generation'], 'missing_point')
            with ThreadPoolExecutor(max_workers=1) as pool:
                task = pool.submit(capture, values['database'], store, values['assets'], compact=compact)
                while not task.done():
                    try:
                        task.result(timeout=10)
                    except TimeoutError:
                        publish(db, report)
                point = task.result()
            report.update(state='success', error=None, written_bytes=store.written,
                          lsn=point['end'], generation=point['generation'], last_success=point['created'])
        monitor(db, store, report)
    except Exception as exc:
        code = diagnose(exc)
        report.update(state='stale' if code in STALE else 'failed', error=code)
        if code in {'target_unavailable', 'capacity_unknown'} or isinstance(exc, OSError):
            report.update(target_available=False, available_bytes=None)
    publish(db, report)
    return report


@contextmanager
def exclusive(db, name):
    lock = 'core-backup-control:' + name
    require(db.execute('SELECT pg_try_advisory_lock(hashtext(%s))', (lock,)).fetchone()[0], 'busy')
    try:
        yield
    finally:
        db.execute('SELECT pg_advisory_unlock(hashtext(%s))', (lock,))


def attest(store, result):
    return {'result': result, 'mac': store.address(b'restore-drill-v1\0' + encoded(result))}


def verify(store, receipt):
    result = receipt['result']
    require(hmac.compare_digest(attest(store, result)['mac'], receipt['mac']), 'drill_required')
    return result['point']


def operate(args):
    values, key = config(args.config)
    if not values.get('enabled'):
        if values.get('database') and args.command == 'serve':
            with psycopg.connect(values['database'], autocommit=True) as db:
                install(db)
                db.execute(f'UPDATE {CONTROL} SET requested=false')
                publish(db, {'state': 'disabled', 'enabled': False})
        return {'state': 'disabled'}
    if args.command == 'restore':
        # A drill can run on a separate machine even when the source database is offline.
        store = open_store(values, key)
        parent = exact_dir(args.directory)
        require(not parent.is_relative_to(Path(values['assets']).resolve()), 'invalid_config')
        result = restore(store, args.admin_url, parent)
        receipt = parent / result['database'] / 'verified.json'
        with receipt.open('xb') as stream:
            stream.write(encoded(attest(store, result)))
            stream.flush()
            os.fsync(stream.fileno())
        sync_dir(receipt.parent)
        return result
    with psycopg.connect(values['database'], autocommit=True) as db:
        if args.command in {'gc-plan', 'gc-local'}:
            store = open_store(values, key)
            with exclusive(db, store.name):
                require(db.execute('SELECT pg_try_advisory_lock(hashtext(%s))', ('crb:' + store.name,)).fetchone()[0], 'busy')
                verified = verify(store, json.loads(Path(args.receipt).read_bytes()))
                return {'files': store.reclaim(verified, apply=args.command == 'gc-local')}
        install(db)
        while True:
            with exclusive(db, values['name']):
                report = cycle(db, values, key, manual=args.command != 'serve', compact=args.command == 'compact')
            if args.command != 'serve':
                return report
            time.sleep(20)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True, type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('serve', 'run', 'compact', 'restore', 'gc-plan', 'gc-local'):
        action = commands.add_parser(command)
        if command == 'restore':
            action.add_argument('--admin-url', default='postgresql://127.0.0.1/postgres')
            action.add_argument('--directory', type=Path, required=True)
        if command.startswith('gc-'):
            action.add_argument('--receipt', type=Path, required=True)
    args = parser.parse_args()
    try:
        result = operate(args)
    except Exception as exc:
        result = {'state': 'failed', 'error': diagnose(exc)}
    print(json.dumps(result, sort_keys=True))
    return 1 if result.get('state') in ('failed', 'stale') else 0


if __name__ == '__main__':
    raise SystemExit(main())
