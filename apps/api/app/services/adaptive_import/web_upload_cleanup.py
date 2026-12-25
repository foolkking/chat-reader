"""Expire interrupted Web and extension uploads after 24 hours without progress."""
from datetime import datetime, timezone

PROFILE = "web_upload_v1"


def expire_incomplete(session_factory, should_continue, *, now=None):
    from sqlalchemy import and_, or_, select
    from app.models.import_record import ImportRecord
    from app.services.adaptive_import.service import cancel_session
    from app.services.adaptive_import.source_cleanup import SOURCE_RETENTION, db_job_active_subquery
    from app.services.extension_transfer import unfinished_transfer_clause
    from app.services.worker_maintenance import bound_worker_transaction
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
