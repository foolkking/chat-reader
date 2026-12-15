"""Expire only interrupted, never-published ordinary Web transfers."""
from datetime import datetime, timedelta, timezone

PROFILE = "web_upload_v1"


def expire_incomplete(session_factory, should_continue):
    from sqlalchemy import select
    from app.models.import_record import ImportRecord
    from app.services.worker_maintenance import bound_worker_transaction
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    with session_factory() as db:
        bound_worker_transaction(db)
        expired = db.scalars(select(ImportRecord).filter_by(source_profile=PROFILE, session_state='RECEIVING',
            status='receiving').where(ImportRecord.updated_at < cutoff).order_by(ImportRecord.updated_at)
            .limit(5).with_for_update(skip_locked=True))
        for record in expired:
            if not should_continue():
                break
            if record.committed_at is None and record.conversation_id is None:
                from app.services.adaptive_import.service import cancel_session
                record.analysis_summary = {}
                record.artifacts.clear()
                cancel_session(record)
        db.commit()
