"""Durable, bounded resource backoff. Never sleeps with a transaction or slot."""
from datetime import datetime, timedelta, timezone
from math import isfinite
from sqlalchemy import or_

from app.services.task_errors import import_failure_from_exception

UPLOAD_PRESSURE = frozenset({"UPLOAD_MEMORY_PRESSURE", "UPLOAD_QUEUE_FULL", "UPLOAD_QUEUE_TIMEOUT"})
PARALLEL_PRESSURE = "TASK_PARALLEL_MEMORY_PRESSURE"


def _instant(value):
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.utcoffset() is not None else None


def _valid_seconds(value):
    try:
        return type(value) in (float, int) and value >= 0 and isfinite(value)
    except OverflowError:
        return False


def eligible(model, now=None):
    return or_(model.next_run_at.is_(None), model.next_run_at <= (now or datetime.now(timezone.utc)))


def scan_yields(model, now):
    """Use the same priority for a queued scan at claim and mid-job rotation."""
    final_check = ((model.phase == "scanning") & (model.total_items > 0)
                   & (model.processed_items == model.total_items))
    return ~final_check & (model.queued_at > now - timedelta(minutes=1))


def finish_wait(row, field):
    data = dict(getattr(row, field) or {})
    raw = data.pop("resource_wait", None)
    waiting = dict(raw) if isinstance(raw, dict) else {}
    since = _instant(waiting.pop("waiting_since", None))
    waiting.pop("remaining_seconds", None)
    waiting.pop("next_retry_at", None)
    if since:
        duration = max(0, (datetime.now(timezone.utc) - since).total_seconds())
        prior = waiting.get("waited_seconds", 0)
        waiting["waited_seconds"] = (prior if _valid_seconds(prior) else 0) + duration
    if waiting:
        data["resource_wait"] = waiting
    if raw is not None:
        setattr(row, field, data)
    row.next_run_at = None


def _queue_wait(row, field, reason, now):
    data = dict(getattr(row, field) or {})
    raw = data.get("resource_wait")
    wait = dict(raw) if isinstance(raw, dict) else {}
    checks = wait.get("checks")
    attempt = checks + 1 if type(checks) is int and checks >= 0 else 1
    wait.pop("remaining_seconds", None)
    delay = 15 if attempt == 1 else 30 if attempt == 2 else 60
    wait.update(reason=reason, checks=attempt, waiting_since=now.isoformat())
    row.next_run_at = now + timedelta(seconds=delay)
    wait["next_retry_at"] = row.next_run_at.isoformat()
    data.update(resource_wait=wait, failure=None)
    setattr(row, field, data)
    row.status = "queued"
    row.phase = "waiting_resources"
    row.heartbeat_at = now
    row.completed_at = None
    row.started_at = None
    row.error_message = None
    return wait


def defer_parallel_job(row, *, now, progress_at):
    """Requeue the actual attempt once, fenced to the serial lane on every retry."""
    row.payload = {**(row.payload or {}), "parallel_disabled": True}
    _queue_wait(row, "result", PARALLEL_PRESSURE, now)
    if progress_at is not None:
        if progress_at.tzinfo is None:
            progress_at = progress_at.replace(tzinfo=timezone.utc)
        row.result["progress_updated_at"] = progress_at.isoformat()


def defer_resource(row, record, exc, *, stage):
    failure = import_failure_from_exception(exc, stage=stage)
    if failure["code"] not in UPLOAD_PRESSURE:
        return False
    if record.source_profile != "adaptive_json_markdown":
        from app.services.adaptive_import.reentry import ordinary_commit_can_wait

        if row is not record or stage != "commit":
            return False
        if failure["code"] == "UPLOAD_MEMORY_PRESSURE":
            from app.services.task_errors import import_exception_chain
            from app.services.uploads import NoUploadHeadroom

            # Keep the original admission result through draft wrappers. A
            # second probe after rollback could misclassify this attempt.
            if any(isinstance(error, NoUploadHeadroom) for error in import_exception_chain(exc)):
                return False
        if not ordinary_commit_can_wait(record):
            return False
    field = "analysis_summary" if row is record else "result"
    wait = _queue_wait(row, field, failure["code"], datetime.now(timezone.utc))
    row.attempt_count = max(0, row.attempt_count - 1)
    if row is record:
        record.session_state = "READY"
    else:
        record.status = "analyzing"
        record.session_state = "ANALYZING"
        record.phase = "waiting_resources"
        record.error_message = row.error_message
        record.analysis_summary = {**(record.analysis_summary or {}), "resource_wait": wait, "failure": None}
    return True


def public_wait(data):
    raw = (data or {}).get("resource_wait")
    if not isinstance(raw, dict):
        return None
    reason = raw.get("reason")
    if not isinstance(reason, str) or (reason not in UPLOAD_PRESSURE and reason != PARALLEL_PRESSURE):
        return None
    waited = raw.get("waited_seconds", 0)
    if not _valid_seconds(waited):
        return None
    next_retry = _instant(raw.get("next_retry_at"))
    return {
        "reason": reason,
        "next_retry_at": next_retry.isoformat() if next_retry else None,
        "waited_seconds": waited,
    }
