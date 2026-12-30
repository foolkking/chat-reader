"""Preview and atomically organize adjacent same-role messages in one conversation."""
import hashlib
from collections import defaultdict
from itertools import groupby

from sqlalchemy import select, update

from app.models.annotation import ConversationAnnotation
from app.models.append_item import AppendItem
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.import_record import utc_now
from app.models.message import Message
from app.models.reading_position import ReadingPosition
from app.models.recent_item import RecentItem
from app.models.render_block import RenderBlock
from app.models.share import Share
from app.models.source_message_ref import SourceMessageRef
from app.services.annotations import sync_annotation_document
from app.services.background_jobs import queue_conversation_derived_rebuild
from app.services.editing.errors import MessageEditError
from app.services.editing.message_edit_service import _merge_ordered_group, _refresh_conversation_stats, _renumber_conversation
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


def organize(db, cid, scope, expected=None):
    conversation_query = select(Conversation).where(Conversation.id == cid, scope.predicate(Conversation),
                                                     Conversation.deleted_at.is_(None), Conversation.status == "active")
    if db.scalar(conversation_query.with_only_columns(Conversation.id)) is None:
        raise MessageEditError("Conversation unavailable.", 404)
    rows = select(Message).where(Message.conversation_id == cid, Message.is_deleted.is_(False)).order_by(Message.order_key, Message.id)
    if expected:
        # Source edits and selective append take message locks before Conversation.
        locked = db.scalars(rows.with_only_columns(Message.id).with_for_update(of=Message, key_share=True)).all()
        if db.scalar(conversation_query.with_for_update()) is None:
            raise MessageEditError("Conversation unavailable.", 404)
        prior = db.scalar(select(ConversationEvent).where(ConversationEvent.conversation_id == cid,
            ConversationEvent.event_type == "conversation_organized", ConversationEvent.payload["edition"].as_string() == expected))
        if prior:
            return prior.payload
    messages = db.scalars(rows.execution_options(populate_existing=True)).all()
    if expected and locked != [m.id for m in messages]:
        raise MessageEditError("Review the updated conversation.", 409)
    membership = defaultdict(set)
    selected = live_selections(db, cid, lock=bool(expected))
    for share in selected:
        for message_id in share.selected_message_ids:
            membership[message_id].add(str(share.id))

    digest = hashlib.sha256(str(cid).encode())
    revision = db.scalar(conversation_query.with_only_columns(Conversation.offline_revision))
    digest.update(str(revision).encode() + b"\0")
    groups, protected = [], 0
    for _, role_members in groupby(messages, key=lambda m: m.role):
        members = list(role_members)
        for m in members:
            for part in (m.id, m.role, m.current_version_id, m.order_key, sorted(membership[str(m.id)])):
                digest.update(str(part).encode() + b"\0")
        # Do not widen an existing partial live share by merging a private
        # neighbour into a message exposed by that link.
        runs = [list(run) for _, run in groupby(members, key=lambda m: membership[str(m.id)])]
        protected += len(runs) - 1
        groups.extend(run for run in runs if len(run) > 1)
    edition = digest.hexdigest()
    summary = {"edition": edition, "groups": len(groups), "absorbed": sum(len(g) - 1 for g in groups),
               "protected_boundaries": protected}
    if expected is None:
        from app.services.feature_policies import scoped_policy
        maximum = scoped_policy(db, scope.owner_user_id, initialize=False)["merge_message_count"]
        if maximum and len(groups) + summary["absorbed"] > maximum:
            summary["merge_message_limit"] = maximum
        return summary
    if expected != edition:
        raise MessageEditError("Review the updated conversation.", 409)
    if groups:
        from app.services.feature_policies import check_merge_count
        check_merge_count(db, scope.owner_user_id, sum(map(len, groups)))
    replacements = {}
    for group in groups:
        _merge_ordered_group(db, group, "\n\n", "organize adjacent messages", organize=True)
        replacements.update({str(m.id): str(group[0].id) for m in group[1:]})
    result = {**summary, "replacements": replacements, "conversation_revision": revision,
              "survivor_message_id": str(groups[0][0].id) if len(groups) == 1 else None}
    if groups:
        remap_selections(selected, replacements)
        _renumber_conversation(db, cid)
        _refresh_conversation_stats(db, cid)
        result["conversation_revision"] = db.scalar(conversation_query.with_only_columns(Conversation.offline_revision))
        queue_conversation_derived_rebuild(db, conversation_id=cid, idempotency_key=f"organize:{edition}",
                                           rebuild_versions=False, ownership_scope=scope,
                                           message_ids=[message.id for group in groups for message in group])
        db.add(ConversationEvent(conversation_id=cid, event_type="conversation_organized", created_by="user", payload=result))
        db.flush()
    return result
