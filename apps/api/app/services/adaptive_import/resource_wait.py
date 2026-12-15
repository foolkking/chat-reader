"""Durable, bounded resource backoff. Never sleeps with a transaction or slot."""
from datetime import datetime, timedelta, timezone
from math import isfinite
from sqlalchemy import or_

from app.services.task_errors import import_failure_from_exception


def eligible(model, now=None):
    return or_(model.next_run_at.is_(None), model.next_run_at <= (now or datetime.now(timezone.utc)))


def finish_wait(row, field):
    data = dict(getattr(row, field) or {})
    waiting = dict(data.get("resource_wait") or {})
    since = waiting.pop("waiting_since", None)
    waiting.pop("remaining_seconds", None)
    waiting.pop("next_retry_at", None)
    if since:
        duration = max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(since)).total_seconds())
        waiting["waited_seconds"] = max(0.0, float(waiting.get("waited_seconds", 0))) + duration
    if waiting:
        data["resource_wait"] = waiting
        setattr(row, field, data)
    row.next_run_at = None


def defer_resource(row, record, exc, *, stage):
    failure = import_failure_from_exception(exc, stage=stage)
    if (record.source_profile != "adaptive_json_markdown" or failure["code"] not in {
            "UPLOAD_MEMORY_PRESSURE", "UPLOAD_QUEUE_FULL", "UPLOAD_QUEUE_TIMEOUT"}):
        return False
    now = datetime.now(timezone.utc)
    field = "analysis_summary" if row is record else "result"
    data = dict(getattr(row, field) or {})
    wait = dict(data.get("resource_wait") or {})
    attempt = int(wait.get("checks", 0)) + 1
    wait.pop("remaining_seconds", None)
    delay = 15 if attempt == 1 else 30 if attempt == 2 else 60
    wait.update(reason=failure["code"], checks=attempt, waiting_since=now.isoformat())
    row.next_run_at = now + timedelta(seconds=delay)
    wait["next_retry_at"] = row.next_run_at.isoformat() if row.next_run_at else None
    data.update(resource_wait=wait, failure=None)
    setattr(row, field, data)
    row.status = "queued"
    row.phase = "waiting_resources"
    row.attempt_count = max(0, row.attempt_count - 1)
    row.heartbeat_at = now
    row.completed_at = None
    row.started_at = None
    row.error_message = None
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
    if raw.get("reason") not in {"UPLOAD_MEMORY_PRESSURE", "UPLOAD_QUEUE_FULL", "UPLOAD_QUEUE_TIMEOUT"}:
        return None
    waited = raw.get("waited_seconds", 0)
    if type(waited) not in (int, float) or not isfinite(waited) or waited < 0:
        return None
    return {
        "reason": raw["reason"],
        "next_retry_at": raw.get("next_retry_at"),
        "waited_seconds": waited,
    }
