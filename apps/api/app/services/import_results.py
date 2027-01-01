"""Project owner-visible import receipts without queue, parser or worker dependencies."""
import uuid

from sqlalchemy.orm import Session

from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.import_record import ImportRecord
from app.services.ownership import OwnershipScope


def conversation_ids_for_import(db: Session, record: ImportRecord) -> list[uuid.UUID]:
    if record.status != "committed":
        return [record.conversation_id] if record.conversation_id else []
    return committed_import_results(db, [record])[record.id]


def committed_import_results(
    db: Session, records: list[ImportRecord],
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Resolve a task page without a separate event-history scan per import."""
    by_owner: dict[uuid.UUID | None, list[ImportRecord]] = {}
    for record in records:
        if record.status == "committed":
            by_owner.setdefault(record.owner_user_id, []).append(record)
    results: dict[uuid.UUID, list[uuid.UUID]] = {}
    for owner_id, group in by_owner.items():
        scope = OwnershipScope(owner_id, include_legacy_unowned=owner_id is None)
        results.update(_owned_import_results(db, scope, group))
    return results


def _owned_import_results(db, scope, records):
    keys = {str(record.id): record.id for record in records}
    import_key = ConversationEvent.payload["import_id"].as_string()
    available = (
        scope.predicate(Conversation),
        Conversation.status != "deleted",
        Conversation.deleted_at.is_(None),
    )
    # Deleting the primary result clears this nullable FK, but a committed
    # batch may still have other results. Events can also outlive the committed
    # tombstone before its cascade, or an ownership change.
    rows = (
        db.query(ConversationEvent.conversation_id, import_key)
        .join(Conversation, Conversation.id == ConversationEvent.conversation_id)
        .filter(
            ConversationEvent.event_type == "conversation_imported",
            import_key == next(iter(keys)) if len(keys) == 1 else import_key.in_(keys.keys()),
            *available,
        )
        .order_by(ConversationEvent.created_at.asc(), ConversationEvent.id.asc())
        .all()
    )
    ordered = {record.id: {} for record in records}
    for conversation_id, key in rows:
        ordered[keys[key]][conversation_id] = None
    # A legacy primary can lack an import event. Check all such FKs together
    # against the same owner and deletion predicates before returning any ID.
    missing = {
        r.conversation_id for r in records
        if r.conversation_id is not None and r.conversation_id not in ordered[r.id]
    }
    visible = {cid for (cid,) in db.query(Conversation.id).filter(
        Conversation.id.in_(missing), *available,
    ).all()} if missing else set()
    results = {}
    for record in records:
        ids = ordered[record.id]
        primary = record.conversation_id
        if primary in ids or primary in visible:
            ids.pop(primary, None)
            results[record.id] = [primary, *ids]
        else:
            results[record.id] = list(ids)
    return results


def primary_filename(record: ImportRecord) -> str | None:
    if record.source_profile == "adaptive_json_markdown":
        from app.services.adaptive_import.source_preview import source_title
        return source_title(record)
    return record.md_filename or record.json_filename or record.csv_filename
