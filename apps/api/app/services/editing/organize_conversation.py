"""Preview and atomically organize adjacent same-role messages in one conversation."""
import hashlib
from collections import defaultdict
from itertools import groupby

from sqlalchemy import select

from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.message import Message
from app.services.background_jobs import queue_conversation_derived_rebuild
from app.services.editing.errors import MessageEditError
from app.services.editing.merge_references import live_selections, remap_selections
from app.services.editing.message_edit_service import _merge_ordered_group, _refresh_conversation_stats, _renumber_conversation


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
