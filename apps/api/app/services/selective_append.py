"""Import selected messages into an existing conversation or a fresh, independent one."""
import hashlib
import hmac
import json
import re
import uuid
from datetime import datetime, timezone
from itertools import islice

from fastapi import HTTPException
from sqlalchemy import case, func, or_, select

from app.core.config import get_settings
from app.models.append_item import AppendItem
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.message import Message, STANDALONE_ANSWER
from app.models.message_version import MessageVersion
from app.models.project import Project
from app.models.reader_extension import ExtensionDevice
from app.models.share import Share
from app.models.source_message_ref import SourceMessageRef
from app.services.adaptive_import import append_choices as choices
from app.services.adaptive_import.reader_package import PROFILE
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.feature_policies import get_feature_policy
from app.services.reader_preview import dialogue_preview


class _TailMoved(Exception):
    """The candidate tail moved while acquiring the source/target lock pair."""


def submitted_decision(summary):
    # v0.1.10 cannot read ranges. If it explicitly reconfirms indexes after a
    # downgrade, its newer write leaves the unknown range key untouched.
    summary = summary or {}
    return summary.get("append_decision") or summary.get("append_range_decision") or summary.get("append_create_decision") or {}


def decision_digest(decision):
    """Keep only a fixed-size idempotency receipt after retiring append inputs."""
    encoded = json.dumps(decision, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def matches_decision_digest(expected, decision):
    return isinstance(expected, str) and hmac.compare_digest(expected, decision_digest(decision))


def with_submitted_decision(summary, decision):
    out = dict(summary or {})
    out.pop("append_decision", None)
    out.pop("append_range_decision", None)
    # Older workers require a conversation id. They must never execute a
    # project decision as an append, even for a small indexes selection.
    out.pop("append_create_decision", None)
    key = "append_range_decision" if "ranges" in decision else "append_decision"
    out["append_create_decision" if "new_project_id" in decision else key] = decision
    return out


def _last_message(cid):
    return select(Message.id).where(Message.conversation_id == cid, Message.is_deleted.is_(False)
                                    ).order_by(Message.order_key.desc(), Message.id.desc()).limit(1)


def authorize(db, record, *, lock=False):
    mode = (record.analysis_summary or {}).get("append_only")
    if not mode or not record.owner_user_id:
        raise HTTPException(404)
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(403, "Import is disabled.")
    if source := mode.get("source"):
        if not db.scalar(select(Conversation.id).where(
                Conversation.id == uuid.UUID(source), Conversation.owner_user_id == record.owner_user_id,
                Conversation.deleted_at.is_(None), Conversation.status == "active")):
            raise HTTPException(404)
    if device := mode.get("device"):
        from app.services.extension_access import alive, principal_for
        q = select(ExtensionDevice).where(ExtensionDevice.id == uuid.UUID(device))
        grant = db.scalar(q.with_for_update() if lock else q)
        user = principal_for(db, grant)
        if (not get_settings().reader_extension_capture or user.id != record.owner_user_id
                or not alive(grant.expires_at, datetime.now(timezone.utc))):
            raise HTTPException(403, "Import authorization expired.")
    return mode


def target_for(db, record, cid, *, lock=False):
    mode = authorize(db, record, lock=lock)
    if mode.get("target") and mode["target"] != str(cid):
        raise HTTPException(404)
    q = select(Conversation).where(Conversation.id == cid, Conversation.owner_user_id == record.owner_user_id,
                                   Conversation.deleted_at.is_(None))
    if lock:
        # Source edits lock Message before updating Conversation. Taking these
        # locks in the opposite order would deadlock against replace_current.
        if db.scalar(q.with_only_columns(Conversation.id)) is None:
            raise HTTPException(404)
        tail = db.scalar(_last_message(cid).with_for_update(of=Message, key_share=True))
    target = db.scalar((q.with_for_update() if lock else q).execution_options(populate_existing=True))
    if target is None:
        raise HTTPException(404)
    if target.status != "active":
        raise HTTPException(409, {"code": "APPEND_TARGET_READ_ONLY"})
    if lock and db.scalar(_last_message(cid)) != tail:
        # Another appender/structural edit may have installed a different tail.
        # Never lock that new message after Conversation: return a fresh review,
        # and require a new confirmation rather than reversing the lock order.
        raise _TailMoved()
    return target


def _lock_native_pair(db, owner_id, source_id, target_id):
    """Lock both candidate tails, then both conversations, in stable UUID order."""
    if source_id == target_id:
        raise HTTPException(409, {"code": "APPEND_TARGET_INVALID"})
    ordered_ids = sorted((source_id, target_id), key=lambda value: value.bytes)
    rows = db.execute(select(Conversation.id, Conversation.status).where(
        Conversation.id.in_(ordered_ids),
        Conversation.owner_user_id == owner_id,
        Conversation.deleted_at.is_(None),
    )).all()
    statuses = {row.id: row.status for row in rows}
    if source_id not in statuses:
        raise AdaptiveImportError(
            "APPEND_SOURCE_CHANGED", "The source conversation changed. Review it again.", layer="validation",
        )
    if target_id not in statuses:
        raise HTTPException(404)
    if statuses[target_id] != "active":
        raise HTTPException(409, {"code": "APPEND_TARGET_READ_ONLY"})

    tails = {}
    for conversation_id in ordered_ids:
        tails[conversation_id] = db.scalar(
            _last_message(conversation_id).with_for_update(of=Message, key_share=True)
        )

    conversations = {}
    for conversation_id in ordered_ids:
        conversations[conversation_id] = db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.owner_user_id == owner_id,
                Conversation.deleted_at.is_(None),
            ).with_for_update().execution_options(populate_existing=True)
        )
    source, target = conversations[source_id], conversations[target_id]
    if source is None or source.status != "active":
        raise AdaptiveImportError(
            "APPEND_SOURCE_CHANGED", "The source conversation changed. Review it again.", layer="validation",
        )
    if target is None:
        raise HTTPException(404)
    if target.status != "active":
        raise HTTPException(409, {"code": "APPEND_TARGET_READ_ONLY"})
    if any(db.scalar(_last_message(conversation_id)) != tails[conversation_id]
           for conversation_id in ordered_ids):
        raise _TailMoved()
    return source, target


def tail_state(db, target, *, lock=False):
    from app.services.sharing.share_service import share_settings_revision
    # content_hash is maintained by both edit paths, but normalizes whitespace
    # (including Markdown hard breaks). Bind exact display_text as well. On PG
    # the digest stays in the database: a long tail is not loaded into the API.
    body = (func.encode(func.sha256(func.convert_to(MessageVersion.display_text, "UTF8")), "hex")
            if db.get_bind().dialect.name == "postgresql" else MessageVersion.display_text)
    q = select(Message.id, Message.current_version_id, Message.order_key, Message.role,
               func.substr(MessageVersion.plain_text, 1, 1024).label("brief"),
               MessageVersion.content_hash, body.label("body_revision")).outerjoin(
        MessageVersion, MessageVersion.id == Message.current_version_id).where(
        Message.conversation_id == target.id, Message.is_deleted.is_(False)).order_by(Message.order_key.desc()).limit(1)
    # This is deliberately a separate statement AFTER the Message lock. A
    # joined locking SELECT can see the pre-wait version row under READ COMMITTED.
    last = db.execute(q).first()
    shares = select(Share).where(Share.conversation_id == target.id, Share.scope == "conversation",
            Share.content_mode == "live", Share.revoked_at.is_(None),
            or_(Share.expires_at.is_(None), Share.expires_at > datetime.now(timezone.utc))).order_by(Share.id)
    scope = [share_settings_revision(s) for s in db.scalars(shares.with_for_update() if lock else shares)]
    title = target.display_title or target.title
    exact = last.body_revision if last else None
    if last and exact is not None and db.get_bind().dialect.name != "postgresql":
        exact = hashlib.sha256(exact.encode("utf-8")).hexdigest()
    revision = choices.digest([str(target.id), title,
        [*[str(v) for v in last[:3]], last.role, last.content_hash, exact] if last else None, scope])
    return ({"title": title, "tail": {"role": last.role, "text": dialogue_preview(last.brief or "", last.role, empty="")} if last else None,
             "live_share": bool(scope)}, revision)


def _classified(db, record, cid, source, selection):
    """One page of source and duplicate flags, even for millions of selections."""
    coordinates = selection if isinstance(selection, dict) else {"indexes": selection}
    selected = iter(choices.selected(record, source, **coordinates, db=db))
    while rows := list(islice(selected, choices.PAGE)):
        by_item = {r["item"]: r for r in rows}
        seen, unchanged = set(), set()
        for item, signature in db.execute(select(AppendItem.item_key, AppendItem.signature).where(
                AppendItem.conversation_id == cid, AppendItem.source_key == source["source"],
                AppendItem.item_key.in_(by_item)).execution_options(yield_per=choices.PAGE)):
            seen.add(item)
            if signature == by_item[item]["signature"]:
                unchanged.add(item)
        if source["chat"]:
            by_native = {r["native"]: r for r in rows}
            for native, signature, fingerprint in db.execute(select(SourceMessageRef.source_message_id,
                    SourceMessageRef.raw_metadata["item_digest"].as_string(),
                    SourceMessageRef.raw_metadata["fingerprint"].as_string())
                    .join(Message, SourceMessageRef.message_id == Message.id).where(
                        Message.conversation_id == cid, SourceMessageRef.source_type == "chatgpt",
                        SourceMessageRef.source_profile == PROFILE, SourceMessageRef.source_conversation_id == source["chat"],
                        SourceMessageRef.source_message_id.in_(by_native)).execution_options(yield_per=choices.PAGE)):
                row = by_native[native]
                seen.add(row["item"])
                if signature == row["signature"] or row["fingerprint"] and fingerprint == row["fingerprint"]:
                    unchanged.add(row["item"])
        for row in rows:
            yield row, row["item"] in unchanged, row["item"] in seen
        from app.services.adaptive_import.bounded_io import checkpoint
        checkpoint()


def can_create(mode):
    return bool(mode.get("device") and not mode.get("target") and not mode.get("source"))


def _project_for_excerpt(db, record, project_id, *, lock):
    if not can_create(authorize(db, record, lock=lock)):
        raise HTTPException(409, {"code": "APPEND_TARGET_FIXED"})
    q = select(Project).where(Project.id == project_id, Project.owner_user_id == record.owner_user_id,
                              Project.is_archived.is_(False))
    if lock:
        # Match project edits and the Conversation insert hook's lock order.
        from app.services.navigation_order_lock import lock_navigation_order
        lock_navigation_order(db.connection(), record.owner_user_id)
        q = q.with_for_update()
    project = db.scalar(q.execution_options(populate_existing=True))
    if not project:
        raise HTTPException(409, {"code": "APPEND_PROJECT_UNAVAILABLE"})
    return project


def review(db, record, cid, volume, indexes=None, *, ranges=None, selected_count=None, new_project_id=None, lock=False):
    coordinates = {"indexes": indexes} if ranges is None else {"ranges": ranges, "selected_count": selected_count}
    if (cid is None) == (new_project_id is None):
        raise HTTPException(409, {"code": "APPEND_TARGET_INVALID"})
    source = choices.book(record, volume)
    if source.get("native_conversation"):
        if new_project_id is not None:
            raise HTTPException(409, {"code": "APPEND_TARGET_INVALID"})
        from app.services.adaptive_import.native_append_source import verify_book
        if lock:
            try:
                mode = authorize(db, record, lock=False)
                if mode.get("target") and mode["target"] != str(cid):
                    raise HTTPException(404)
                _source, target = _lock_native_pair(
                    db, record.owner_user_id, uuid.UUID(source["native_conversation"]), cid,
                )
            except _TailMoved:
                current = review(db, record, cid, volume, **coordinates)[0]
                raise HTTPException(409, {"code": "APPEND_REVIEW_CHANGED", "review": current}) from None
            verify_book(db, record.owner_user_id, source)
        else:
            verify_book(db, record.owner_user_id, source)
            target = target_for(db, record, cid, lock=False)
    elif new_project_id is not None:
        project = _project_for_excerpt(db, record, new_project_id, lock=lock)
        target = None
    else:
        try:
            target = target_for(db, record, cid, lock=lock)
        except _TailMoved:
            current = review(db, record, cid, volume, **coordinates)[0]
            raise HTTPException(409, {"code": "APPEND_REVIEW_CHANGED", "review": current}) from None
    intervals = choices.selection_ranges(**coordinates, count=source["count"])
    all_digest, fresh_digest = hashlib.sha256(), hashlib.sha256()
    total = added = changed = missing = 0
    def classified():
        if target is None:
            for row in choices.selected(record, source, **coordinates, db=db):
                yield row, False, False
        else:
            yield from _classified(db, record, cid, source, coordinates)

    title = ""
    for row, duplicate, known in classified():
        if target is None and not title:
            title = row["text"].strip()[:80]
        total += 1
        all_digest.update(bytes.fromhex(choices.digest([row["index"], row["signature"]])))
        if duplicate:
            continue
        added += 1
        changed += int(known)
        missing += row["missing"]
        fresh_digest.update(bytes.fromhex(choices.digest(row["index"])))
    if target is None:
        state = {"new_project_id": str(project.id), "project_name": None if project.is_default else project.name,
                 "title": title or "ChatGPT", "tail": None, "live_share": False}
        revision = choices.digest(["new-conversation", state])
    else:
        state, revision = tail_state(db, target, lock=lock)
    from app.services.adaptive_import.reentry import REVIEW_EPOCH
    epoch = (record.analysis_summary or {}).get(REVIEW_EPOCH)
    proof = choices.digest([str(record.owner_user_id), str(record.id), str(cid), volume, record.draft_sha256,
        source["generation"], source.get("native_revision"), intervals, total, all_digest.hexdigest(), fresh_digest.hexdigest(),
        changed, missing, revision, source["source_partial"], *([epoch] if epoch else [])])
    receipt = hmac.new(get_settings().auth_secret_value().encode(), ("tail-v2:"+proof).encode(),
                       hashlib.sha256).hexdigest()
    # Reiterate the immutable, digest-checked pages under the same transaction.
    fresh = (row for row, duplicate, _ in classified() if not duplicate)
    return ({**state, "receipt": receipt, "add": added, "skip": total-added, "changed": changed,
             "missing": missing, "partial": bool(source["source_partial"] or missing)}, target, source, fresh)


def consent(info, decision):
    return (hmac.compare_digest(info["receipt"], decision["receipt"]) and
            (not info["add"] or (not info["live_share"] or decision["allow_share"])
             and (not info["partial"] or decision["allow_partial"]) and (not info["changed"] or decision["allow_changed"])))


def next_key(previous):
    if not previous:
        return "00000001"
    if len(previous) > 110 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", previous):
        raise ValueError("The existing order cannot be safely extended.")
    whole, dot, frac = previous.partition(".")
    n = int(whole) + (1_000_000 if dot and len(whole) >= 12 else 1)
    if len(str(n)) <= len(whole):
        return str(n).zfill(len(whole)) + (dot + "0"*len(frac) if dot else "")
    # At an integer-width boundary keep numeric *and* lexicographic order.
    if dot and int(frac) + 1 < 10**len(frac):
        return whole + "." + str(int(frac)+1).zfill(len(frac))
    return previous + ("" if dot else ".") + "000001"


def _appended_message_ids(conversation_id, after, through):
    # Only the holder of the destination lock can extend this tail. Keep
    # the SQL selection usable by consumers that only have message IDs.
    return select(Message.id).where(
        Message.conversation_id == conversation_id,
        Message.is_deleted.is_(False),
        Message.order_key > after,
        Message.order_key <= through,
    ).execution_options(reader_append_after=after)


class _AppendWriter:
    """Group short current versions with their receipts inside the caller's transaction."""
    def __init__(self, db, target, progress, total):
        self.db, self.target, self.progress, self.total = db, target, progress, total
        self.messages, self.ids, self.children = [], {}, []
        self.size = self.completed = self.reported = 0

    def write(self, message, *, linked):
        from app.services.canonical.stream_persistence import _persist_one, _short_record_size
        from app.services.adaptive_import.bounded_io import checkpoint

        checkpoint()
        # Attachments can flush existing ORM work or issue their own queries.
        # Large bodies retain the streaming writer and never join a batch.
        short = not linked and message.source_message_id and message.source_current_version_id
        cost = _short_record_size(message, vars(message)) if short else None
        if (cost is None or self.size + cost > 256 * 1024
                or message.source_message_id in self.ids):
            self.flush()
        if cost is None:
            return _persist_one(self.db, self.target, message)
        self.size += cost
        return _persist_one(self.db, self.target, message, batch=self)

    def stage(self, message, message_id, version_ids):
        self.messages.append(message)
        self.ids[message.source_message_id] = message_id, version_ids

    def add(self, child):
        # An intervening autoflush must never see a child before its parent.
        self.children.append(child)

    def finish_message(self):
        self.completed += 1
        if not self.messages or len(self.messages) >= 25:
            self.flush()

    def flush(self):
        if self.completed == self.reported:
            return
        from app.services.canonical.persistence import _persist_messages, _report
        from app.services.adaptive_import.bounded_io import checkpoint

        if self.messages:
            # Selection imports keep their own provenance, never a synthesized
            # default source ref for each uploaded message.
            _persist_messages(self.target, self.messages, self.db,
                              preserved_source_message_ids=set(self.ids), reserved_ids=self.ids)
        self.db.add_all(self.children)
        self.db.flush()
        self.messages.clear()
        self.ids.clear()
        self.children.clear()
        self.size = 0
        checkpoint()
        self.reported = self.completed
        _report(self.progress, "persisting", 10 + round(65 * self.completed / self.total),
                self.completed, self.total)


def _persist_native_selected(
    db, record, target, source, rows, info, progress,
    *, previous, turns, preceding_standalone, last_question, here,
):
    """Copy selected current rows, reusing same-account asset objects in place."""
    from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
    from app.services.canonical import persistence as cp
    from app.services.import_pipeline.canonical_draft import content_hash, normalize_text
    from app.services.adaptive_import.native_append_source import (
        attachment_descriptor,
        attachment_usable,
        message_signature,
    )
    from app.services.adaptive_import.bounded_io import checkpoint

    source_id = uuid.UUID(source["native_conversation"])
    source_attachment_type = "native_conversation_append"
    completed = 0
    writer = _AppendWriter(db, target, progress, info["add"])

    while batch := list(islice(rows, choices.PAGE)):
        attachment_cache = {}
        transient_objects = []
        message_ids = [uuid.UUID(row["native"]) for row in batch]
        metadata_rows = db.execute(
            select(
                Message.id,
                Message.role,
                Message.author_label,
                Message.order_key,
                Message.turn_index,
                Message.created_at,
                Message.current_version_id,
                Message.content_hash,
                MessageVersion.edit_type,
                # One page of selected short bodies only. Oversized versions
                # are fetched individually without hydrating blocks or history.
                case((func.length(MessageVersion.display_text) <= 4096,
                      MessageVersion.display_text)).label("short_body"),
            )
            .join(MessageVersion, (MessageVersion.id == Message.current_version_id)
                  & (MessageVersion.message_id == Message.id))
            .where(
                Message.conversation_id == source_id,
                Message.id.in_(message_ids),
                Message.is_deleted.is_(False),
            )
            .order_by(Message.order_key, Message.id)
        ).all()
        metadata = {row.id: row for row in metadata_rows}
        if set(metadata) != set(message_ids):
            raise AdaptiveImportError(
                "APPEND_SOURCE_CHANGED", "The source conversation changed. Review it again.", layer="commit",
            )

        version_ids = [row.current_version_id for row in metadata_rows]
        attachment_ids = list(db.scalars(
            select(Attachment.id)
            .join(MessageVersionAttachment, MessageVersionAttachment.attachment_id == Attachment.id)
            .where(MessageVersionAttachment.message_version_id.in_(version_ids))
            .distinct()
            .order_by(Attachment.id)
        ))
        locked_attachments = db.scalars(
            select(Attachment)
            .where(Attachment.id.in_(attachment_ids))
            .order_by(Attachment.id)
            .with_for_update(of=Attachment)
            .execution_options(populate_existing=True)
        ).all() if attachment_ids else []
        asset_ids = sorted(
            {attachment.asset_object_id for attachment in locked_attachments if attachment.asset_object_id},
            key=lambda value: value.bytes,
        )
        locked_assets = db.scalars(
            select(AssetObject)
            .where(AssetObject.id.in_(asset_ids))
            .order_by(AssetObject.id)
            .with_for_update(of=AssetObject)
            .execution_options(populate_existing=True)
        ).all() if asset_ids else []
        assets_by_id = {asset.id: asset for asset in locked_assets}
        linked_rows = db.execute(
            select(MessageVersionAttachment, Attachment)
            .join(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
            .where(MessageVersionAttachment.message_version_id.in_(version_ids))
            .order_by(
                MessageVersionAttachment.message_version_id,
                MessageVersionAttachment.display_order,
                MessageVersionAttachment.occurrence_key,
            )
            .execution_options(populate_existing=True)
        ).all()
        links_by_version = {}
        for link, attachment in linked_rows:
            asset = assets_by_id.get(attachment.asset_object_id)
            links_by_version.setdefault(link.message_version_id, []).append((link, attachment, asset))
            transient_objects.extend((link, attachment))
        transient_objects.extend(locked_attachments)
        transient_objects.extend(locked_assets)

        for row in batch:
            checkpoint()
            message_id = uuid.UUID(row["native"])
            current = metadata.get(message_id)
            if current is None or current.current_version_id is None:
                raise AdaptiveImportError(
                    "APPEND_SOURCE_CHANGED", "The source conversation changed. Review it again.", layer="commit",
                )
            version_id = current.current_version_id
            body = current.short_body
            if body is None:
                body = db.scalar(select(MessageVersion.display_text).where(
                    MessageVersion.id == version_id, MessageVersion.message_id == message_id))
            if body is None:
                raise AdaptiveImportError(
                    "APPEND_SOURCE_CHANGED", "The source conversation changed. Review it again.", layer="commit",
                )

            source_links = links_by_version.get(version_id, [])
            if not hmac.compare_digest(
                message_signature(
                    message_id,
                    current.current_version_id,
                    current.content_hash,
                    [attachment_descriptor(link, attachment, asset)
                     for link, attachment, asset in source_links],
                ),
                row["signature"],
            ):
                raise AdaptiveImportError(
                    "APPEND_SOURCE_CHANGED", "The source conversation changed. Review it again.", layer="commit",
                )
            attachment_map = {}
            copied_links = []
            for link, source_attachment, asset in source_links:
                object_id = asset.id if asset is not None else None
                can_reuse = bool(
                    source_attachment.conversation_id == source_id
                    and attachment_usable(source_attachment, asset)
                )
                reusable_object_id = object_id if can_reuse else None
                metadata_copy = dict(source_attachment.metadata_ or {})
                for key in ("archive_artifact_id", "archive_member_id", "archive_path"):
                    metadata_copy.pop(key, None)
                source_attachment_key = choices.digest([
                    str(source_attachment.id),
                    str(reusable_object_id) if reusable_object_id else None,
                    source_attachment.status,
                    source_attachment.scan_status,
                    source_attachment.resolution_status,
                    source_attachment.original_filename,
                    source_attachment.display_name,
                    source_attachment.declared_mime_type,
                    source_attachment.detected_mime_type,
                    metadata_copy,
                ])
                target_attachment_id = attachment_cache.get(source_attachment_key)
                if target_attachment_id is None:
                    existing = db.scalar(select(Attachment).where(
                        Attachment.conversation_id == target.id,
                        Attachment.source_type == source_attachment_type,
                        Attachment.source_attachment_id == source_attachment_key,
                        Attachment.import_id.is_(None),
                        Attachment.deleted_at.is_(None),
                    ).execution_options(populate_existing=True))
                    if existing is not None:
                        target_attachment_id = existing.id
                        transient_objects.append(existing)
                        if can_reuse and existing.asset_object_id != reusable_object_id:
                            raise AdaptiveImportError(
                                "APPEND_SOURCE_CHANGED", "A reused attachment changed. Review it again.", layer="commit",
                            )
                    else:
                        target_attachment_id = uuid.uuid4()
                        copied_attachment = Attachment(
                            id=target_attachment_id,
                            conversation_id=target.id,
                            asset_object_id=reusable_object_id,
                            import_id=None,
                            original_filename=source_attachment.original_filename[:500] or "attachment.bin",
                            display_name=source_attachment.display_name[:500] or "Attachment",
                            declared_mime_type=source_attachment.declared_mime_type,
                            detected_mime_type=source_attachment.detected_mime_type,
                            status="available" if can_reuse else "missing",
                            scan_status=source_attachment.scan_status if can_reuse else "not_available",
                            source_type=source_attachment_type,
                            source_attachment_id=source_attachment_key,
                            metadata_=metadata_copy,
                            resolution_status="resolved" if can_reuse else "missing",
                        )
                        db.add(copied_attachment)
                        transient_objects.append(copied_attachment)
                    attachment_cache[source_attachment_key] = target_attachment_id
                attachment_map[str(source_attachment.id)] = target_attachment_id
                copied_links.append((link, target_attachment_id))

            display_text = cp._rewrite_asset_markdown(body, {
                source_id: str(target_id) for source_id, target_id in attachment_map.items()
            })
            plain_text = normalize_text(display_text)
            order_key = next_key(previous)
            orphan = current.role == "assistant" and (
                not row["question"] or not last_question or here.get(row["question"]) != last_question
            )
            if current.role == "user" or orphan or preceding_standalone:
                turns += 1
            preceding_standalone = bool(orphan)
            persistable = cp.PersistableMessage(
                role=current.role,
                plain_text=plain_text,
                display_text=display_text,
                order_key=order_key,
                turn_index=max(0, turns - 1),
                created_at=current.created_at,
                content_hash=content_hash(display_text, current.role),
                edit_type=current.edit_type or "native_append",
                warnings=[],
                source_conversation_id=str(source_id),
                source_message_id=str(message_id),
                source_current_version_id=str(version_id),
                author_label=STANDALONE_ANSWER if orphan else current.author_label,
            )
            identity = writer.write(persistable, linked=bool(copied_links))
            new_message_id, version_map = identity[str(message_id)]
            current_target_version_id = version_map[str(version_id)]
            for link, target_attachment_id in copied_links:
                db.add(MessageVersionAttachment(
                    id=uuid.uuid4(),
                    message_version_id=current_target_version_id,
                    attachment_id=target_attachment_id,
                    occurrence_key=(link.occurrence_key or uuid.uuid4().hex)[:255],
                    placement=(link.placement or "inline")[:50],
                    relation_type=(link.relation_type or "file")[:50],
                    display_order=link.display_order,
                    block_index=link.block_index,
                    display_mode=(link.display_mode or "card")[:50],
                    alt_text=link.alt_text,
                    caption=link.caption,
                ))
            writer.add(SourceMessageRef(
                id=uuid.uuid4(),
                message_id=new_message_id,
                source_type="chat_reader",
                source_profile="native_conversation_append_v1",
                source_conversation_id=str(source_id),
                source_message_id=str(message_id),
                raw_metadata={
                    "native_append": True,
                    "native_append_import_id": str(record.id),
                },
            ))
            if current.role == "user":
                last_question = new_message_id
                here = {row["item"]: new_message_id}
                if not target.first_user_message:
                    target.first_user_message = plain_text[:2000]
            writer.add(AppendItem(
                conversation_id=target.id,
                source_key=source["source"],
                item_key=row["item"],
                signature=row["signature"],
                message_id=new_message_id,
            ))
            previous = order_key
            writer.finish_message()
            completed += 1
        writer.flush()
        for obj in transient_objects:
            if obj in db:
                db.expunge(obj)
    if completed != info["add"]:
        raise cp.CommitImportError("The selected source changed; review it again.")
    return completed, turns, previous


def persist(db, record, progress):
    """Stage the append. The caller publishes it with the cleanup receipt."""
    mode = (record.analysis_summary or {}).get("append_only") or {}
    # Keep the existing resource policy through final hashing and index rebuild,
    # not just while the draft iterator happens to be open. A native source
    # streams only selected database rows and must not be charged as a staged
    # archive or parser working set.
    if mode.get("native_source"):
        result = _persist(db, record, progress)
    else:
        from app.services.adaptive_import.memory_budget import import_analysis_admission
        with import_analysis_admission(db, record, stage="commit"):
            result = _persist(db, record, progress)
    # Admission's final checkpoint can still reject the work. It must precede
    # the sole canonical commit, including the import receipt and derived rows.
    return result


def _persist(db, record, progress):
    from app.services.canonical import persistence as cp
    from app.services.canonical.stream_persistence import conversation_hash
    from app.services.conversation_revision import bump_offline_revision
    from app.services.search.search_indexer import rebuild_search_and_toc_for_conversation
    decision = submitted_decision(record.analysis_summary)
    if not decision:
        raise cp.CommitImportError("A reviewed selection is required.")
    cid = uuid.UUID(decision["target"]) if "target" in decision else None
    project_id = uuid.UUID(decision["new_project_id"]) if "new_project_id" in decision else None
    coordinates = {k: decision[k] for k in ("indexes", "ranges", "selected_count") if k in decision}
    if project_id is not None:
        coordinates["new_project_id"] = project_id
    try:
        info, target, source, fresh = review(db, record, cid, decision["volume"], **coordinates, lock=True)
    except HTTPException as exc:
        if exc.status_code == 409 and isinstance(exc.detail, dict) and exc.detail.get("code") in {
            "APPEND_REVIEW_CHANGED", "APPEND_SOURCE_CHANGED", "APPEND_TARGET_READ_ONLY",
            "APPEND_PROJECT_UNAVAILABLE",
        }:
            raise AdaptiveImportError("APPEND_REVIEW_CHANGED", "Review the current destination again.", layer="commit") from exc
        raise
    if not consent(info, decision):
        raise AdaptiveImportError("APPEND_REVIEW_CHANGED", "Review the current destination again.", layer="commit")
    native = bool(source.get("native_conversation"))
    if native:
        # Native sources are paged from canonical rows. They have no ZIP,
        # staged draft, attachment body copy, or archive verification step.
        if project_id is not None or target is None:
            raise AdaptiveImportError("APPEND_TARGET_INVALID", "Native append requires its existing destination.", layer="commit")
        directory = None
        verified = None
    else:
        # Both old and new durable draft formats, including small non-streaming uploads.
        from app.services.adaptive_import.archive_sources import verify_archive_sources
        from app.services.adaptive_import.append_scratch import attachment_ids
        from app.services.adaptive_import.bounded_io import file_hash
        from app.services.import_pipeline.draft_store import iter_import_draft
        directory = choices.directory(record)
        path = (directory.parent / record.draft_storage_uri).resolve()
        if path.parent != directory or file_hash(path) != record.draft_sha256:
            raise AdaptiveImportError("SOURCE_CHANGED", "The staged source changed; no messages were appended.", layer="commit")
        verified = set()
    if not native:
        verify_archive_sources(record, verified)
    if project_id is not None:
        from app.services.editing.message_edit_service import _create_empty_conversation
        from app.services.ownership import OwnershipScope
        from app.services.projects.project_service import add_conversation_to_project
        if not info["add"]:
            raise cp.CommitImportError("An empty selection cannot create a conversation.")
        # Allocate only after approval and verification. Project membership,
        # selected rows, attachments and the receipt share one transaction.
        target = _create_empty_conversation(db, title=info["title"], source_type="import",
                                            source_profile="reader_excerpt", owner_user_id=record.owner_user_id)
        target.created_at = datetime.now(timezone.utc)
        cid = target.id
        add_conversation_to_project(db, project_id, cid, ownership_scope=OwnershipScope(record.owner_user_id))
    # Renumbering an existing row, even a deleted row, is not an append.
    previous = db.scalar(select(func.max(Message.order_key)).where(Message.conversation_id == cid,
                      ~Message.order_key.like("deleted-%"))) or ""
    turns = target.turn_count
    preceding_standalone = db.scalar(select(Message.author_label).where(
        Message.conversation_id == cid, Message.is_deleted.is_(False)).order_by(Message.order_key.desc()).limit(1)) == STANDALONE_ANSWER
    last_question = db.scalar(select(Message.id).where(Message.conversation_id == cid, Message.is_deleted.is_(False),
                   Message.role == "user").order_by(Message.order_key.desc()).limit(1))
    here = {}
    append_after = previous
    if last_question and info["add"]:
        for key in db.scalars(select(AppendItem.item_key).where(AppendItem.conversation_id == cid,
                    AppendItem.source_key == source["source"], AppendItem.message_id == last_question)):
            here[key] = last_question
        if source["chat"]:
            for source_message_id in db.scalars(select(SourceMessageRef.source_message_id).where(SourceMessageRef.message_id == last_question,
                    SourceMessageRef.source_profile == PROFILE, SourceMessageRef.source_conversation_id == source["chat"])):
                here[choices.digest(["id", source_message_id])] = last_question
    if info["add"] and native:
        _, turns, previous = _persist_native_selected(
            db,
            record,
            target,
            source,
            fresh,
            info,
            progress,
            previous=previous,
            turns=turns,
            preceding_standalone=preceding_standalone,
            last_question=last_question,
            here=here,
        )
    elif info["add"]:
        from contextlib import closing
        from dataclasses import replace
        from app.services.adaptive_import.append_scratch import attachment_ids
        from app.services.import_pipeline.draft_store import iter_import_draft

        with attachment_ids(directory) as assets, closing(iter_import_draft(record, db=db)) as drafts:
            for volume, draft in enumerate(drafts):
                if volume != decision["volume"]:
                    continue
                units = choices.Units(draft)
                done = 0
                writer = _AppendWriter(db, target, progress, info["add"])
                for done, row in enumerate(fresh, 1):
                    msg, _, links = units.get(row["index"])
                    key = msg.source_message_id or f"selected-{row['index']}"
                    version = msg.source_current_version_id or key+":1"
                    previous = next_key(previous)
                    orphan = msg.role == "assistant" and (
                        not row["question"] or not last_question or here.get(row["question"]) != last_question)
                    if msg.role == "user" or orphan or preceding_standalone:
                        turns += 1
                    preceding_standalone = bool(orphan)
                    # Only the *reviewed current* body becomes version 1 of a NEW message.
                    msg = replace(msg, source_message_id=key, source_current_version_id=version, versions=[],
                                  order_key=previous, turn_index=max(0, turns-1))
                    chosen_assets = list(dict.fromkeys(str(r["attachment_id"]) for r in links))
                    new_assets = [units.assets[a] for a in chosen_assets if a not in assets]
                    child = cp._from_exporter_draft(replace(draft, messages=[msg], stream_records=None, attachments=new_assets,
                                                source_refs=[], annotations=[], notebooks=[]))
                    if new_assets:
                        writer.flush()
                        assets.update(cp._persist_canjson_attachments(db, record, target, child, verified_archives=verified))
                    mapped = {a: assets[a] for a in chosen_assets}
                    converted = cp._rewrite_persistable_attachment_ids(child.messages, mapped)[0]
                    if orphan:
                        converted = replace(converted, author_label=STANDALONE_ANSWER)
                    identity = writer.write(converted, linked=bool(links))
                    mid = identity[key][0]
                    if msg.role == "user":
                        last_question = mid
                        here = {row["item"]: mid}
                        if not target.first_user_message:
                            target.first_user_message = msg.plain_text[:2000]
                    if links:
                        cp._persist_canjson_attachment_refs(db, replace(child, attachments=links), identity, mapped)
                    writer.add(AppendItem(conversation_id=cid, source_key=source["source"], item_key=row["item"],
                                          signature=row["signature"], message_id=mid))
                    writer.finish_message()
                writer.flush()
                if done != info["add"]:
                    raise cp.CommitImportError("The selected source changed; review it again.")
                break
            else:
                raise cp.CommitImportError("The selected source is unavailable.")

    if info["add"]:
        target.message_count += info["add"]
        target.turn_count = turns
        target.updated_at = target.sort_time = datetime.now(timezone.utc)
        target.content_hash = conversation_hash(db.execute(select(MessageVersion.plain_text).join(Message,
            Message.current_version_id == MessageVersion.id).where(Message.conversation_id == cid, Message.is_deleted.is_(False))
            .order_by(Message.order_key).execution_options(yield_per=8)))
        bump_offline_revision(target)
        db.flush()
        rebuild_search_and_toc_for_conversation(
            db, cid, message_ids=_appended_message_ids(cid, append_after, previous))
    result = {"target": str(cid), "added": info["add"], "skipped": info["skip"], "partial": info["partial"] and bool(info["add"])}
    if project_id is not None:
        result["created"] = True
    db.add(ConversationEvent(conversation_id=cid, event_type="conversation_imported" if project_id else "messages_appended", created_by="import",
                             payload={"added": info["add"], "skipped": info["skip"], "import_id": str(record.id)}))
    record.analysis_summary = {**record.analysis_summary, "append_result": result}
    record.conversation_id = cid
    record.status, record.phase, record.session_state = "committed", "completed", "COMPLETED"
    record.progress, record.processed_messages, record.total_messages = 100, info["add"], info["add"]
    record.completed_at = record.committed_at = record.heartbeat_at = datetime.now(timezone.utc)
    record.error_message = None
    return cp.CommitImportResult(record.id, "committed", [cid], 1, info["add"])
