"""Narrow root-only mailbox. No credentials, backup path, payload or shell command crosses it."""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import text

from app.services.administration import record_admin_audit


DISPLAY = {"schedule", "timezone", "last_success", "generation", "lsn", "lag_bytes", "wal_bytes",
           "available_bytes", "written_bytes", "target_available", "error", "last_attempt", "retry_at",
           "failures", "needs_attention", "checked_at", "probe_error", "age_seconds", "overdue",
           "safe_wal_bytes", "wal_free_bytes", "wal_bytes_per_second", "wal_pressure", "wal_probe_error",
           "restore_verified"}


def snapshot(db, *, actor=None, request_id=None):
    row = None
    if db.get_bind().dialect.name == "postgresql" and db.scalar(text(
            "SELECT to_regclass('chat_reader_backup.control') IS NOT NULL")):
        lock = " FOR UPDATE" if actor is not None else ""
        row = db.execute(text("SELECT requested,heartbeat > clock_timestamp() - interval '90 seconds',"
                              "status FROM chat_reader_backup.control WHERE singleton" + lock)).first()
    if not row or not row[2].get("enabled"):
        if actor is not None:
            raise HTTPException(409, "Server backups are disabled.")
        return {"state": "disabled"}
    requested, online, status = row
    state = status.get("state", "idle")
    if actor is not None:
        if not online:
            raise HTTPException(503, "The backup service is offline.")
        if not requested and state != "running":
            db.execute(text("UPDATE chat_reader_backup.control SET requested=true WHERE singleton"))
            record_admin_audit(db, actor_user_id=actor, action="CORE_BACKUP_REQUESTED", request_id=request_id)
            db.commit()
            requested = True
    return {"state": "offline" if not online else "queued" if requested else state,
            **{key: status[key] for key in DISPLAY if key in status}}
