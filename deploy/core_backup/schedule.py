"""Civil-day coverage, durable retries and a cheap replication-slot probe."""
from __future__ import annotations

from datetime import datetime, timedelta
import shutil
import uuid
from zoneinfo import ZoneInfo

from .storage import BackupError, exact_dir, require


STALE = {'slot_gap', 'slot_lost', 'integrity_error', 'missing_point', 'missing_block',
         'schema_changed', 'publication_changed', 'forked_history', 'invalid_transaction',
         'incomplete_transaction', 'unsupported_change', 'replay_mismatch', 'asset_mismatch'}
TEMPORARY = {'busy', 'slot_busy', 'database_unavailable', 'snapshot_failed', 'target_unavailable',
             'transfer_failed', 'interrupted', 'ack_pending'}
BACKOFF = (60, 300, 900, 1800, 3600)
PROBE_SECONDS = 300


def due(now, values, last_day):
    local = now.astimezone(ZoneInfo(values['timezone']))
    day = local.date()
    if local.strftime('%H:%M') < values['time']:
        if last_day is None:
            return None
        day -= timedelta(days=1)
    return day if last_day is None or last_day < day else None


def elapsed(now, stamp):
    if not stamp:
        return None
    return (now - datetime.fromisoformat(stamp)).total_seconds()


def needs_probe(now, report):
    age = elapsed(now, report.get('checked_at'))
    return age is None or age < 0 or age >= PROBE_SECONDS


def fail(report, code, now):
    report.update(state='stale' if code in STALE else 'failed', error=code, retry_at=None)
    if code in TEMPORARY:
        attempt = report.get('failures', 0) + 1
        report['failures'] = attempt
        if attempt <= len(BACKOFF):
            report['retry_at'] = (now + timedelta(seconds=BACKOFF[attempt-1])).isoformat()
    report['needs_attention'] = not report['retry_at']


def plan(now, values, last_day, report, *, requested, compact):
    """The mailbox row is locked. Only a completed capture changes last_day."""
    previous = report.get('state')
    if previous == 'running':
        # The scheduler holds the exclusive lock, so the previous owner has exited.
        fail(report, 'interrupted', now)
    if previous in ('failed', 'stale') and 'needs_attention' not in report:
        # Old schedulers wrote last_day before capture. Recover that missed request.
        code = report.get('error') or 'operation_failed'
        fail(report, 'interrupted' if code == 'operation_failed' else code, now)
    report.update(enabled=True, schedule=values['time'], timezone=values['timezone'])
    report.setdefault('state', 'idle')
    if requested:
        reason = 'manual'
        report['failures'] = 0
    elif report.get('needs_attention'):
        return False
    elif report.get('retry_at'):
        if elapsed(now, report['retry_at']) < 0:
            return False
        reason = 'retry'
    elif due(now, values, last_day):
        reason = 'scheduled'
    elif report.get('wal_pressure'):
        delay = elapsed(now, report.get('last_attempt'))
        if delay is not None and 0 <= delay < PROBE_SECONDS:
            return False
        reason = 'wal'
    else:
        return False
    # Only a retry of the interrupted maintenance operation can inherit compact.
    # A Web request must never start a fresh baseline as a side effect.
    report.update(state='running', error=None, last_attempt=now.isoformat(), reason=reason,
                  retry_at=None, needs_attention=False,
                  compact=compact or (reason == 'retry' and bool(report.get('compact'))))
    report.setdefault('operation', uuid.uuid4().hex)
    return True


def complete(report, point, written, values, last_day):
    # If a long upload finishes after midnight, coverage follows the actual cut.
    cut = datetime.fromisoformat(point['created'])
    day = due(cut, values, last_day)
    report.update(state='success', error=None, written_bytes=written, lsn=point['end'],
                  generation=point['generation'], last_success=point['created'],
                  failures=0, retry_at=None, needs_attention=False, restore_verified=False)
    report.pop('operation', None)
    report.pop('compact', None)
    return day


def sample_wal(db, values, report, now):
    if not report.get('generation'):
        return
    row = db.execute("""SELECT wal_status,safe_wal_size,
        pg_wal_lsn_diff(pg_current_wal_lsn(),confirmed_flush_lsn)::bigint,
        pg_wal_lsn_diff(pg_current_wal_lsn(),restart_lsn)::bigint,confirmed_flush_lsn::text
        FROM pg_replication_slots WHERE slot_name=%s AND database=current_database()
        AND plugin='pgoutput'""", (values['name'],)).fetchone()
    require(row and row[0] in ('reserved', 'extended') and None not in row[2:], 'slot_lost')
    _, safe, lag, retained, confirmed = row
    if not report.get('operation'):
        require(confirmed == report['lsn'], 'slot_gap')
    diff = elapsed(now, report.get('wal_checked_at'))
    rate = max(0, int((lag - (report.get('lag_bytes') or 0)) / diff)) if diff and diff > 0 else 0
    # Only an explicitly configured local WAL filesystem describes the database host.
    free = None
    if values.get('wal_directory'):
        try:
            free = shutil.disk_usage(exact_dir(values['wal_directory'])).free
        except (BackupError, OSError):
            # A failed optional disk probe must not prevent consuming WAL.
            pass
    limits = [max(0, n) for n in (safe, free) if n is not None]
    headroom = min(limits) if limits else None
    # Act when lag consumes half the budget or the recent rate threatens the
    # remaining headroom within 15 minutes. A pinned restart_lsn alone is not progress.
    pressure = bool(lag > 0 and headroom is not None and max(lag, rate * 900) >= headroom)
    report.update(lag_bytes=max(0, lag), wal_bytes=max(0, retained), safe_wal_bytes=safe,
                  wal_probe_error=bool(values.get('wal_directory') and free is None),
                  wal_free_bytes=free, wal_bytes_per_second=rate, wal_pressure=pressure,
                  wal_checked_at=now.isoformat())


def freshness(report, now):
    age = elapsed(now, report.get('last_success'))
    report['age_seconds'] = None if age is None else max(0, int(age))
    report['overdue'] = bool(age is not None and age >= 86400 and report.get('state') != 'running')
