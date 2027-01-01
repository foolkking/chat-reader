"""Move references under the caller's merge transaction and existing message locks."""
from collections import defaultdict

from sqlalchemy import select, update

from app.models.annotation import ConversationAnnotation
from app.models.append_item import AppendItem
from app.models.import_record import utc_now
from app.models.reading_position import ReadingPosition
from app.models.recent_item import RecentItem
from app.models.render_block import RenderBlock
from app.models.share import Share
from app.models.source_message_ref import SourceMessageRef
from app.services.annotations import sync_annotation_document
from app.services.exporting.selection_scope import uuid_members


def live_selections(db, cid, *, lock):
    # A live whole-conversation share can be changed to a selection concurrently.
    # Lock it too, before deciding which boundaries can be joined.
    shares = select(Share).where(Share.conversation_id == cid,
                                 Share.content_mode == "live", Share.revoked_at.is_(None)).order_by(Share.id)
    if lock:
        shares = shares.with_for_update().execution_options(populate_existing=True)
    return [share for share in db.scalars(shares) if share.scope == "selected_messages"]


def remap_selections(shares, replacements):
    for share in shares:
        if any(mid in replacements for mid in share.selected_message_ids):
            share.selected_message_ids = list(dict.fromkeys(replacements.get(mid, mid) for mid in share.selected_message_ids))


def move_group_references(db, messages, versions, merged, *, include_survivor=True):
    survivor = messages[0]
    ids = [m.id for m in messages]
    relocated = ids if include_survivor else ids[1:]
    annotations = db.scalars(select(ConversationAnnotation).where(
        uuid_members(db, ConversationAnnotation.message_id, relocated),
        ConversationAnnotation.is_deleted.is_(False)).with_for_update()).all()
    positions = db.scalars(select(ReadingPosition).where(
        uuid_members(db, ReadingPosition.message_id, relocated)).with_for_update()).all()
    db.execute(update(SourceMessageRef).where(uuid_members(db, SourceMessageRef.message_id, ids[1:])).values(message_id=survivor.id))
    db.execute(update(AppendItem).where(AppendItem.conversation_id == survivor.conversation_id,
        uuid_members(db, AppendItem.message_id, ids[1:])).values(message_id=survivor.id))
    db.execute(update(RecentItem).where(RecentItem.conversation_id == survivor.conversation_id,
        uuid_members(db, RecentItem.last_message_id, ids[1:])).values(last_message_id=survivor.id))
    if not annotations and not positions:
        return
    blocks = defaultdict(list)
    for block in db.scalars(select(RenderBlock).where(uuid_members(db, RenderBlock.message_version_id,
            [v.id for v in versions] + [merged.id])).order_by(RenderBlock.block_index)):
        blocks[block.message_version_id].append((block.block_type, block.plain_text))
    old = [block for v in versions for block in blocks[v.id]]
    # Only use index arithmetic when the actual parsed blocks match in order.
    # Repeated headings/quotes remain anchored to their original occurrence.
    intact = old == blocks[merged.id]
    bases, cursor = {}, 0
    for m, v in zip(messages, versions):
        bases[m.id] = (cursor, len(blocks[v.id]), v.id)
        cursor += len(blocks[v.id])
    now = utc_now()
    for note in annotations:
        offset, count, version_id = bases[note.message_id]
        if note.anchor_status != "orphaned" and note.message_version_id in (None, version_id) and intact:
            if note.start_block_index is None and note.annotation_type == "bookmark" and count:
                note.start_block_index = note.end_block_index = offset
                note.start_offset = note.end_offset = 0
            elif (note.start_block_index is None or note.end_block_index is None or
                  not 0 <= note.start_block_index <= note.end_block_index < count):
                note.anchor_status = "orphaned"
            else:
                note.start_block_index += offset
                note.end_block_index += offset
            if note.anchor_status != "orphaned":
                note.message_version_id = merged.id
                note.anchor_status = "remapped"
        else:
            note.anchor_status = "orphaned"
        note.message_id = survivor.id
        note.revision += 1
        note.updated_at = now
        sync_annotation_document(db, note)
    for position in positions:
        base, count, old_version = bases[position.message_id]
        index = position.block_index or 0
        old_anchor = position.anchor_data or {}
        saved_version = old_anchor.get("version_id") or old_anchor.get("current_version_id")
        exact = intact and 0 <= index < count and saved_version in (None, str(old_version))
        position.message_id = survivor.id
        position.block_index = base + index if exact else None
        position.scroll_offset = position.scroll_offset if exact else 0
        position.anchor_data = {"version_id": str(merged.id)}
        if exact:
            if old_anchor.get("position_mode") in {"block-relative-v1", "block-relative-v2"}:
                position.anchor_data.update(locator_version=2, position_mode="block-relative-v2",
                                            block_offset=position.scroll_offset)
            if isinstance(old_anchor.get("character_offset"), int):
                position.anchor_data["character_offset"] = old_anchor["character_offset"]
        position.revision += 1
        position.updated_at = now
