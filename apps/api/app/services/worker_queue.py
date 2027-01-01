"""Eligibility and ordering shared by the elected worker and its offline hint.

The supervisor owns the lease, task mutation and transaction. Queue helpers
never commit or start execution. Only the locked selection can win a turn.
"""
from datetime import datetime, timezone

from sqlalchemy import or_, select

from app.models.background_job import BackgroundJob
from app.models.import_record import ImportRecord
from app.models.task_execution_control import TaskExecutionControl
from app.services.adaptive_import.resource_wait import eligible, scan_yields
from app.services.execution_control import SLOT


def active_work(primary=None):
    """SQL predicate for work still needing supervision or legacy recovery."""
    checks = []
    for kind, model in (("import", ImportRecord), ("job", BackgroundJob)):
        active = select(model.id).where(model.status.in_(("processing", "cancelling")))
        if primary is not None and primary.task_kind == kind:
            active = active.where(model.id != primary.task_id)
        checks.append(active.exists())
    return or_(*checks)


def previous_owner(db, current):
    # The completed slot survives restarts. Avoid loading its old payload.
    # If cleanup already removed the task, fall back to queue time.
    if current is None:
        return None
    if current.task_kind == "import":
        return db.query(ImportRecord.owner_user_id).filter(ImportRecord.id == current.task_id).first()
    automatic = ((BackgroundJob.job_type == "content_noise_scan")
                 & BackgroundJob.payload["parent_task_id"].as_string().is_not(None))
    return db.query(BackgroundJob.owner_user_id, automatic.label("automatic_scan")).filter(
        BackgroundJob.id == current.task_id,
    ).first()


def turn_order(model, previous, primary_owner, eligible_at):
    """Use the same ordering within each queue and between their two heads."""
    from sqlalchemy import case, func

    owner = model.owner_user_id
    order = []
    after_automatic = getattr(previous, "automatic_scan", False)
    if model is BackgroundJob:
        # New scan chunks yield for one minute, then join owner rotation.
        # Don't make a fully counted page wait again just to check EOF.
        # Counts only affect scheduling. The worker must still recheck
        # the source cursor and win the cancellation/publication race.
        yield_turn = scan_yields(model, eligible_at)
        if after_automatic:
            # A batch of imports can age an entire backlog of automatic
            # reviews at once. Give runnable foreground work the next turn.
            # This is only a sort key: an idle queue still drains immediately.
            yield_turn |= model.payload["parent_task_id"].as_string().is_not(None)
        deferred_scan = (model.job_type == "content_noise_scan") & yield_turn
        order.append(deferred_scan)
    if primary_owner is not None:
        order.append(owner.is_not_distinct_from(primary_owner))
    if previous is not None:
        # Visit every eligible owner before wrapping. Merely preferring a
        # different owner lets two deep queues monopolize consecutive turns.
        # An unowned task has its own turn after the highest account UUID.
        cursor = previous[0]
        if after_automatic:
            # Finish this owner's foreground turn before advancing the
            # cursor. Otherwise with an even number of deep queues the same
            # owners can lose every turn to their own post-import scans.
            # When only deferred scans remain, keep rotating as usual.
            different = owner.is_distinct_from(cursor)
            order.append((different | deferred_scan) if model is BackgroundJob else different)
        if cursor is None:
            order.append(owner.is_(None))
        else:
            order.append(case((owner > cursor, 0), (owner.is_(None), 1), else_=2))
        order.append(owner)
    return [*order, func.coalesce(model.queued_at, model.created_at), model.created_at, model.id]


def priority(kind, selected):
    # Use the exact database sort key for both queue heads. Imports
    # always have normal priority, including when competing with a scan.
    return selected[1:] if kind == "job" else (False, *selected[1:])


def plugin_candidates(query, model, primary):
    """Reject missing proofs and shared attachments in the unlocked queue scan."""
    from sqlalchemy import Uuid, case, cast

    if model is BackgroundJob:
        # Only cast the two common UUID spellings. A missing source or a
        # legacy spelling falls back to the ordinary signature check.
        ref = BackgroundJob.payload["import_id"].as_string()
        valid = ref.regexp_match(r"^([0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12})$", flags="i")
        source = case((valid, cast(ref, Uuid)))
        # Project the summary after sorting, without adding the source to the
        # identity map before the locked recheck. Legacy JSON can contain
        # escaped NULs, so read it whole instead of extracting fields in SQL.
        summary = select(ImportRecord.analysis_summary).where(ImportRecord.id == source).correlate(BackgroundJob)
        rows = query.add_columns(summary.scalar_subquery())
    else:
        rows = ((row, row.analysis_summary) for row in query)
    for row, summary in rows:
        if summary is None:
            yield row
            continue
        proof = summary.get("bounded_plugin_source") if isinstance(summary, dict) else None
        roots = proof.get("assets") if isinstance(proof, dict) else None
        if isinstance(roots, list) and all(isinstance(root, str) and root not in primary[4] for root in roots):
            yield row


def without_parser(db, previous, eligible_at):
    """Find runnable work behind a busy parser without locking the whole backlog."""
    candidates = []
    for kind, model, condition in (
        ("import", ImportRecord, ImportRecord.source_profile == "native_conversation_append_v1"),
        ("job", BackgroundJob, BackgroundJob.job_type != "adaptive_import_analysis"),
    ):
        order = turn_order(model, previous, None, eligible_at)
        row = (db.query(model, *order).filter(model.status == "queued", eligible(model, eligible_at), condition)
               .order_by(*order).with_for_update(skip_locked=True).first())
        if row:
            candidates.append((kind, row))
    return min(candidates, key=lambda item: priority(*item), default=None)


def offline_next(db):
    """Read only sort keys before paying for a cold template.

    Row locks or new arrivals can change the winner. A wrong prediction must
    only cost setup time. The locked claim still selects the actual task.
    """
    previous = previous_owner(db, db.get(TaskExecutionControl, SLOT))
    now = datetime.now(timezone.utc)

    def head(model, field):
        order = turn_order(model, previous, None, now)
        return db.query(field, *order).filter(
            model.status == "queued", eligible(model, now),
        ).order_by(*order).first()

    job = head(BackgroundJob, BackgroundJob.job_type)
    if not job or job[0] != "offline_package":
        return False
    source = head(ImportRecord, ImportRecord.id)
    return not source or priority("job", job) < priority("import", source)
