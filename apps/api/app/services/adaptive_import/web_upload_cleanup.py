"""Expire interrupted Web and extension uploads after 24 hours without progress."""
from datetime import datetime, timezone

from sqlalchemy import and_, or_, select

from app.models.import_record import ImportRecord

PROFILE = "web_upload_v1"


def unfinished_transfer_clause():
    """Only an unpublished reader.zip can still occupy the device's upload slot."""
    transfer = ImportRecord.analysis_summary["extension_transfer"]
    return and_(
        ImportRecord.source_profile == "adaptive_json_markdown",
        ImportRecord.phase == "receiving",
        ImportRecord.session_state == "COLLECTING",
        ImportRecord.status == "analyzing",
        ImportRecord.analysis_summary["extension_device"].as_string().is_not(None),
        transfer["size"].as_string().is_not(None),
        transfer["accepted"].as_boolean().is_not(True),
        ~ImportRecord.artifacts.any(),
    )


def expire_incomplete(session_factory, should_continue, *, now=None):
    from app.services.adaptive_import.session_disposal import cancel_session
    from app.services.adaptive_import.source_cleanup import SOURCE_RETENTION, db_job_active_subquery
    from app.services.worker_maintenance import bound_worker_transaction
    if not should_continue():
        return
    cutoff = (now or datetime.now(timezone.utc)) - SOURCE_RETENTION
    web = and_(ImportRecord.source_profile == PROFILE, ImportRecord.session_state == "RECEIVING",
               ImportRecord.status == "receiving")
    with session_factory() as db:
        bound_worker_transaction(db)
        expired = db.scalars(select(ImportRecord).where(
            ImportRecord.updated_at <= cutoff,
            ImportRecord.committed_at.is_(None), ImportRecord.conversation_id.is_(None),
            or_(web, unfinished_transfer_clause()), ~db_job_active_subquery(),
        ).order_by(ImportRecord.updated_at, ImportRecord.id).limit(5).with_for_update(skip_locked=True))
        for record in expired:
            if not should_continue():
                break
            if record.source_profile == PROFILE:
                record.analysis_summary = {}
                record.artifacts.clear()
            # Preserve the device and binding for idempotent canceled receipts.
            # cancel_session removes the owned directory only after commit.
            cancel_session(record)
        db.commit()
