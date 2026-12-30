"""Move reader anchors to a copy without changing the source's reading state."""
import uuid

from app.models.reading_position import ReadingPosition
from app.services.ownership import LEGACY_OWNER_USER_ID
from app.services.reading.locator_fields import READER_BLOCK_KEYS, embedded_references


def remap_locator(value, plans, target_id, source_id, attachment_map):
    """Remap typed references only. Never substitute UUIDs inside prose."""
    maps = {
        "conversations": {source_id: target_id},
        "messages": plans.messages,
        "message_versions": plans.versions,
        "attachments": attachment_map,
        "annotations": plans.annotations,
    }

    def remap(item):
        if isinstance(item, list):
            return [remap(child) for child in item]
        if not isinstance(item, dict):
            return item
        references = embedded_references(item, reader=True)
        result = {}
        for name, child in item.items():
            mapping = plans.blocks if name in READER_BLOCK_KEYS else maps.get(references.get(name))
            if mapping is None or child is None:
                result[name] = remap(child)
                continue
            try:
                key = uuid.UUID(str(child))
            except ValueError:
                # An opaque provider reference is not a Reader key.
                result[name] = child
                continue
            mapped = mapping.get(key)
            # A partial copy must not navigate back outside the selection.
            result[name] = str(mapped) if mapped else None
        return result

    return remap(value)


def copy_subjects(target):
    subjects = [str(target.owner_user_id)]
    if target.owner_user_id in (None, LEGACY_OWNER_USER_ID):
        subjects.append("local:default")
    return subjects


def copy_position(db, target, sources, plans, recovery):
    # One position per subject and conversation. Prefer the most recently
    # updated source position which actually survives the selection.
    subjects = copy_subjects(target)
    latest = {}
    for offset in range(0, len(sources), 200):
        source_ids = [source.id for source in sources[offset:offset + 200]]
        positions = db.query(ReadingPosition).filter(
            ReadingPosition.subject_key.in_(subjects),
            ReadingPosition.conversation_id.in_(source_ids),
            ReadingPosition.message_id.is_not(None),
        )
        for row in positions.yield_per(32):
            if row.message_id not in plans.messages:
                continue
            plan = plans.by_message(row.message_id)
            if plan.source_conversation_id != row.conversation_id:
                continue
            previous = latest.get(row.subject_key)
            if not previous or (row.updated_at, row.id) > (previous.updated_at, previous.id):
                latest[row.subject_key] = row

    for row in latest.values():
        plan = plans.by_message(row.message_id)
        metadata = remap_locator(row.anchor_data, plans, target.id, row.conversation_id,
                                 recovery.mapping_for(row.conversation_id))
        ordinal = int(plan.order_key)
        # Pixel ratios depend on the length of the original document.
        metadata.pop("scroll_ratio", None)
        metadata.update(order_key=plan.order_key, ordinal=ordinal, progress=100 * ordinal / len(plans))
        db.add(ReadingPosition(
            subject_key=row.subject_key, conversation_id=target.id, message_id=plan.target_id,
            block_index=row.block_index, scroll_offset=row.scroll_offset, anchor_data=metadata,
            revision=1, updated_at=row.updated_at,
        ))
