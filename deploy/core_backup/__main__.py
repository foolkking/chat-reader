"""Host-only scheduler. Public data tables never contain host paths or credentials."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import hmac
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import tomllib
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from .capture import capture, catalog, database_origin, publication, slot_status
from .restore import restore
from .schedule import STALE, complete, due, fail, freshness, needs_probe, plan, sample_wal
from .storage import BackupError, Store, encoded, exact_dir, require, sync_dir


CONTROL = 'chat_reader_backup.control'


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
                            'capacity', 'time', 'timezone', 'wal_directory'}, 'invalid_config')
    require(type(values.get('enabled', False)) is bool, 'invalid_config')
    if not values.get('enabled'):
        return values, None
    values.setdefault('time', '03:00')
    values.setdefault('timezone', os.environ.get('TZ') or 'UTC')
    ZoneInfo(values['timezone'])
    require(re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', values['time']), 'invalid_config')
    key = private_file(values['key_file'])
    if 'wal_directory' in values:
        require(Path(values['wal_directory']).is_absolute(), 'invalid_config')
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


def diagnose(exc):
    if isinstance(exc, BackupError) and re.fullmatch('[a-z_]{1,48}', str(exc)):
        return str(exc)
    if isinstance(exc, psycopg.OperationalError):
        return 'database_unavailable'
    if isinstance(exc, (subprocess.CalledProcessError, subprocess.TimeoutExpired)):
        return 'transfer_failed'
    if isinstance(exc, PermissionError):
        return 'permission_denied'
    if isinstance(exc, OSError):
        if exc.errno in {errno.ENOSPC, getattr(errno, 'EDQUOT', -1)}:
            return 'insufficient_space'
        return 'target_unavailable'
    return 'operation_failed'


def monitor(db, store, report, *, probe=None):
    report.update(target_available=False, available_bytes=None, lag_bytes=None, wal_bytes=None)
    try:
        free, (marker, point) = probe if probe is not None else (store.available(), store.latest())
        report['available_bytes'] = free
        report['target_available'] = True
        if point:
            require(point['origin'] == database_origin(db), 'schema_changed')
            require(report.get('generation', 0) <= point['generation'], 'missing_point')
            confirmed, _, lag, wal, _ = slot_status(db, store.name)
            require(confirmed in {point['end'], point['prior']}, 'slot_gap')
            require(confirmed == point['end'], 'ack_pending')
            report.update(lag_bytes=max(0, lag), wal_bytes=max(0, wal),
                          lsn=point['end'], last_success=point['created'], generation=point['generation'],
                          restore_verified=report.get('verified_point') == marker)
        elif db.execute('SELECT 1 FROM pg_replication_slots WHERE slot_name=%s', (store.name,)).fetchone():
            raise BackupError('missing_point')
        elif report.get('generation'):
            raise BackupError('missing_point')
    except (BackupError, OSError) as exc:
        code = diagnose(exc)
        report.update(state='stale' if code in STALE else 'failed', error=code)


def publish(db, report, day=None):
    db.execute(f'UPDATE {CONTROL} SET heartbeat=clock_timestamp(), status=%s, last_day=coalesce(%s,last_day)',
               (Jsonb(report), day))


def with_heartbeat(db, report, work):
    # The destination might be a cold network mount. Never hold the mailbox
    # transaction or wait on its filesystem from the heartbeat connection.
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(work)
        while not wait([task], timeout=10).done:
            publish(db, report)
        return task.result()


def cycle(db, values, key, *, manual=False, compact=False, clock=None):
    clock = clock or (lambda: datetime.now(timezone.utc))
    now = clock()
    with db.transaction():
        requested, last_day, report = db.execute(f'SELECT requested,last_day,status FROM {CONTROL} FOR UPDATE').fetchone()
        try:
            sample_wal(db, values, report, now)
        except BackupError as exc:
            fail(report, diagnose(exc), now)
        run = plan(now, values, last_day, report, requested=manual or requested, compact=compact)
        if run:
            db.execute(f'UPDATE {CONTROL} SET requested=false')
        freshness(report, now)
        publish(db, report)
    if not run and not needs_probe(now, report):
        return report

    def execute():
        store = open_store(values, key)
        if report.get('generation'):
            _, point = store.latest()
            require(point and point['generation'] >= report['generation'], 'missing_point')
        point = capture(values['database'], store, values['assets'], compact=report['compact'],
                        operation=report['operation'])
        return point, store.written

    def probe():
        store = open_store(values, key)
        return store, (store.available(), store.latest())

    if run:
        try:
            point, written = with_heartbeat(db, report, execute)
        except Exception as exc:
            code = diagnose(exc)
            fail(report, code, clock())
            if code in {'target_unavailable', 'capacity_unknown', 'transfer_failed', 'insufficient_space',
                        'permission_denied'}:
                report.update(target_available=False, available_bytes=None)
            report.pop('checked_at', None)
            freshness(report, clock())
            publish(db, report)
            return report
        day = complete(report, point, written, values, last_day)
        # Persist the verified capture independently of the later space probe.
        publish(db, report, day)
    try:
        store, details = with_heartbeat(db, report, probe)
        sample = {k: report[k] for k in ('generation', 'verified_point') if k in report}
        monitor(db, store, sample, probe=details)
        if sample.get('error'):
            raise BackupError(sample['error'])
        report.update(sample, probe_error=None)
        if run and report.get('generation'):
            # Do not carry a pre-capture growth estimate into the post-ack sample.
            report.pop('wal_checked_at', None)
            sample_wal(db, values, report, clock())
    except (BackupError, OSError) as exc:
        code = diagnose(exc)
        report.update(probe_error=code, available_bytes=None, target_available=False)
        if code in STALE or (code == 'ack_pending' and not report.get('operation')):
            fail(report, code, clock())
    report['checked_at'] = clock().isoformat()
    freshness(report, clock())
    publish(db, report)
    return report


@contextmanager
def exclusive(db, name):
    # Every destination for this database shares the same single-row mailbox.
    # Keep the namespace lock too while a former host version may still run.
    locks = ['core-backup-control', 'core-backup-control:' + name]
    held = []
    try:
        for lock in locks:
            require(db.execute('SELECT pg_try_advisory_lock(hashtext(%s))', (lock,)).fetchone()[0], 'busy')
            held.append(lock)
        yield
    finally:
        for lock in reversed(held):
            db.execute('SELECT pg_advisory_unlock(hashtext(%s))', (lock,))


def attest(store, result):
    return {'result': result, 'mac': store.address(b'restore-drill-v1\0' + encoded(result))}


def verify(store, receipt):
    result = receipt['result']
    require(hmac.compare_digest(attest(store, result)['mac'], receipt['mac']), 'drill_required')
    return result['point']


def notify_change(previous, report):
    """One host-journal message per change. Never log the mailbox or destination."""
    if report.get('needs_attention'):
        alert = 'manual_intervention'
    elif report.get('retry_at'):
        alert = 'retry_scheduled'
    elif report.get('probe_error'):
        alert = 'destination_check_failed'
    elif report.get('wal_probe_error'):
        alert = 'wal_disk_check_failed'
    elif report.get('overdue'):
        alert = 'recovery_point_overdue'
    elif report.get('wal_pressure'):
        alert = 'wal_pressure'
    else:
        alert = None
    if previous != alert:
        print(f"core_backup: {alert or 'recovered'}", file=sys.stderr, flush=True)
    return alert


def record_alert(db, report):
    previous = report.get('last_alert')
    alert = notify_change(previous, report)
    if alert != previous:
        report['last_alert'] = alert
        db.execute(f'UPDATE {CONTROL} SET status=status || %s', (Jsonb({'last_alert': alert}),))


def serve(values, key):
    installed = False
    while True:
        # The updater treats even an idle host session as a potential writer.
        with psycopg.connect(values['database'], autocommit=True) as db:
            if not installed:
                install(db)
                installed = True
            try:
                with exclusive(db, values['name']):
                    report = cycle(db, values, key)
                    record_alert(db, report)
            except BackupError as exc:
                if str(exc) != 'busy':
                    raise
        time.sleep(20)


def operate(args):
    values, key = config(args.config)
    if not values.get('enabled'):
        if values.get('database') and args.command == 'serve':
            with psycopg.connect(values['database'], autocommit=True) as db:
                install(db)
                with exclusive(db, values.get('name', 'disabled')):
                    db.execute(f"""UPDATE {CONTROL} SET requested=false, heartbeat=clock_timestamp(),
                        status=status || '{{"enabled":false}}'::jsonb""")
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
    if args.command == 'serve':
        return serve(values, key)
    with psycopg.connect(values['database'], autocommit=True) as db:
        if args.command in {'gc-plan', 'gc-local'}:
            store = open_store(values, key)
            with exclusive(db, store.name):
                require(db.execute('SELECT pg_try_advisory_lock(hashtext(%s))', ('crb:' + store.name,)).fetchone()[0], 'busy')
                verified = verify(store, json.loads(Path(args.receipt).read_bytes()))
                marker, point = store.latest()
                require(point and marker == verified, 'drill_required')
                require(point['origin'] == database_origin(db) and point['schema'] == catalog(db), 'schema_changed')
                publication(db, store.name, point['schema'], False)
                confirmed, _, _, _, active = slot_status(db, store.name)
                require(not active and confirmed == point['end'], 'slot_gap')
                files = store.reclaim(verified, apply=args.command == 'gc-local')
                if db.execute("SELECT to_regclass('chat_reader_backup.control')").fetchone()[0]:
                    # Only the authenticated receipt for the current point may
                    # mark it as drilled. A successful upload alone never does.
                    db.execute(f"""UPDATE {CONTROL} SET status=status || %s ||
                        jsonb_build_object('restore_verified',coalesce(status->>'lsn'=%s
                            AND (status->>'generation')::bigint=%s,false))""",
                               (Jsonb({'verified_point': verified}), point['end'], point['generation']))
                return {'files': files}
        install(db)
        with exclusive(db, values['name']):
            return cycle(db, values, key, manual=True, compact=args.command == 'compact')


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
