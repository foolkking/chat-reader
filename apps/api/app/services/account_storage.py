"""Logical, account-local storage. No independent counters, upload holds or release jobs.

A writer owns the account settlement lock from its first durable mutation to
commit. A cancelled transaction therefore cannot leave a charged reservation.
Reads, previews, analysis, transfer and exports do not acquire this lock.
"""
import hashlib

from sqlalchemy import LargeBinary, cast, event, func, select, text
from sqlalchemy.orm import Session

from app.models.administration import InstanceFeaturePolicy
from app.models.annotation import ConversationAnnotation, ConversationNotebook
from app.models.attachment import AssetObject, Attachment
from app.models.context_continuation import ContextMemberObject, ContinuationRevision
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.skill_bundle import SkillBundleMember, SkillBundleRevision, SkillFileObject
from app.models.support_request import UserLimitOverride
from app.models.user_skill import UserSkill


class StorageExceeded(Exception):
    code = "ACCOUNT_STORAGE_EXCEEDED"

    def __init__(self, used, added, limit):
        self.details = {"used_bytes": used, "added_bytes": added, "limit_bytes": limit,
                        "shortage_bytes": used + added - limit}
        super().__init__(self.code)


def policy(db, owner, *, final=False):
    q = select(InstanceFeaturePolicy.storage_quota_enabled, InstanceFeaturePolicy.maximum_storage_bytes).where(
        InstanceFeaturePolicy.id == 1)
    if final:
        q = q.with_for_update(read=True)
    enabled, default = db.execute(q).first() or (False, 0)
    override = db.scalar(select(UserLimitOverride.storage_bytes).where(UserLimitOverride.user_id == owner))
    return {"enabled": enabled, "default_bytes": default, "override_bytes": override,
            "limit_bytes": (default if override is None else override) if enabled else None}


def asset_refs(owners):
    return (select(Conversation.owner_user_id.label("owner"), Attachment.asset_object_id.label("asset"))
            .join(Attachment, Attachment.conversation_id == Conversation.id)
            .where(Conversation.owner_user_id.in_(owners), Attachment.deleted_at.is_(None),
                   Attachment.asset_object_id.is_not(None)).distinct().subquery())


def attachment_usage(db, owners):
    refs = asset_refs(owners)
    return {owner: int(size) for owner, size in db.execute(select(refs.c.owner, func.sum(AssetObject.byte_size))
            .join(AssetObject, AssetObject.id == refs.c.asset).group_by(refs.c.owner))}


def usage(db, owner):
    def size(col):
        if db.get_bind().dialect.name == "sqlite":
            return func.length(cast(col, LargeBinary))
        return func.octet_length(col)

    def total(q):
        return int(db.scalar(q) or 0)

    owned = select(Conversation.id).where(Conversation.owner_user_id == owner)
    messages = total(select(func.sum(size(MessageVersion.display_text))).join(
        Message, Message.id == MessageVersion.message_id).where(Message.conversation_id.in_(owned)))
    messages += total(select(func.sum(size(Conversation.description_markdown))).where(Conversation.owner_user_id == owner))
    notes = total(select(func.sum(size(ConversationAnnotation.comment_markdown))).where(
        ConversationAnnotation.conversation_id.in_(owned), ConversationAnnotation.is_deleted.is_(False)))
    for title, blocks in db.execute(select(ConversationNotebook.title, ConversationNotebook.blocks).where(
            ConversationNotebook.conversation_id.in_(owned)).execution_options(yield_per=20)):
        notes += len((title or "").encode()) + sum(len((b.get("markdown") or "").encode()) for b in blocks)
    members = select(ContinuationRevision.current_sha256).where(ContinuationRevision.conversation_id.in_(owned)).union(
        select(ContinuationRevision.index_sha256).where(ContinuationRevision.conversation_id.in_(owned)))
    context = total(select(func.sum(ContextMemberObject.byte_size)).where(ContextMemberObject.sha256.in_(members)))
    skills = select(UserSkill.id).where(UserSkill.subject_key == str(owner))
    revisions = select(SkillBundleRevision.id).where(SkillBundleRevision.user_skill_id.in_(skills))
    objects = select(SkillBundleMember.object_sha256).where(SkillBundleMember.revision_id.in_(revisions))
    skill = total(select(func.sum(SkillFileObject.byte_size)).where(SkillFileObject.sha256.in_(objects)))
    skill += total(select(func.sum(UserSkill.byte_size)).where(UserSkill.subject_key == str(owner), UserSkill.bundle_revision == 0))
    return {"attachments": attachment_usage(db, [owner]).get(owner, 0), "messages": messages,
            "notes": notes, "context": context, "skills": skill}


class ImportEstimate:
    """Best effort only. Never use a draft, client digest or preview as admission."""
    def __init__(self):
        self.text = 0
        self.objects = {}
        self.members = {}
        self.incomplete = False

    def conversation(self, draft):
        self.text += len((draft.description_markdown or "").encode())
        self.incomplete |= bool(draft.notebooks or draft.annotations or draft.context_restore)
        for row in draft.attachments:
            if row.get("record_type") != "attachment":
                continue
            meta = row.get("metadata") or {}
            if not meta.get("archive_member_id"):
                continue
            obj = row.get("object") or {}
            if isinstance(obj, dict) and obj.get("sha256") and type(obj.get("byte_size")) is int:
                self.objects[obj["sha256"]] = obj["byte_size"]
            elif type(row.get("byte_size")) is int:
                self.members[meta["archive_member_id"]] = row["byte_size"]
            else:
                self.incomplete = True

    def message(self, message):
        for version in message.versions or (message,):
            self.text += len(version.display_text.encode())

    def result(self, db, owner):
        refs = asset_refs([owner])
        hashes = list(self.objects)
        for pos in range(0, len(hashes), 400):
            query = select(AssetObject.sha256, AssetObject.byte_size).join(refs, refs.c.asset == AssetObject.id)
            for sha, size in db.execute(query.where(AssetObject.sha256.in_(hashes[pos:pos + 400]))):
                if self.objects.get(sha) == size:
                    self.objects.pop(sha)
        return {"estimated_bytes": self.text + sum(self.objects.values()) + sum(self.members.values()),
                "partial": self.incomplete or bool(self.members)}


def summary(db, owner):
    result = policy(db, owner)
    parts = usage(db, owner)
    used = sum(parts.values())
    limit = result["limit_bytes"]
    return {**result, "used_bytes": used, "breakdown": parts,
            "available_bytes": max(0, limit - used) if limit else None}


def largest(db, owner, offset, limit):
    refs = asset_refs([owner])
    objects = db.execute(select(AssetObject.id, AssetObject.byte_size).join(refs, refs.c.asset == AssetObject.id)
                         .order_by(AssetObject.byte_size.desc(), AssetObject.id).offset(offset).limit(limit + 1)).all()
    items = {key: {"size": size, "references": 0, "conversations": []} for key, size in objects[:limit]}
    if items:
        query = (select(Attachment.asset_object_id, Attachment.display_name, Conversation.id,
                        Conversation.display_title, Conversation.deleted_at)
                 .join(Conversation, Conversation.id == Attachment.conversation_id)
                 .where(Conversation.owner_user_id == owner, Attachment.deleted_at.is_(None),
                        Attachment.asset_object_id.in_(list(items))).order_by(Conversation.id, Attachment.id))
        for key, name, cid, title, deleted in db.execute(query.execution_options(yield_per=100)):
            item = items[key]
            item.setdefault("name", name)
            item["references"] += 1
            links = item["conversations"]
            if not links or links[-1]["id"] != str(cid):
                links.append({"id": str(cid), "title": title, "deleting": deleted is not None})
    return {"items": list(items.values()), "has_more": len(objects) > limit}


_CONTENT = (Conversation, Message, MessageVersion, Attachment, ConversationAnnotation, ConversationNotebook,
            ContinuationRevision, UserSkill, SkillBundleRevision, SkillBundleMember)
_TABLES = {model.__tablename__ for model in _CONTENT}
_OWNER = "storage.owner"
_BEFORE = "storage.before"


def watch_account(db, owner):
    if owner is not None:
        db.info[_OWNER] = owner


def lock_account_storage(db, owner):
    """Serialize account overrides with first writes, including absent overrides."""
    if db.get_bind().dialect.name == "postgresql":
        key = int.from_bytes(hashlib.sha256(f"storage:{owner}".encode()).digest()[:8], "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def _start(db):
    owner = db.info[_OWNER]
    with db.no_autoflush:
        if not policy(db, owner)["enabled"]:
            db.info[_BEFORE] = None
            return
        lock_account_storage(db, owner)
        db.info[_BEFORE] = sum(usage(db, owner).values())


@event.listens_for(Session, "before_flush")
def _before_flush(db, context, instances):
    if _OWNER not in db.info or _BEFORE in db.info:
        return
    if any(isinstance(item, _CONTENT) for rows in (db.new, db.dirty, db.deleted) for item in rows):
        _start(db)


@event.listens_for(Session, "do_orm_execute")
def _bulk(state):
    db = state.session
    if _OWNER not in db.info or _BEFORE in db.info or not (state.is_insert or state.is_update or state.is_delete):
        return
    if getattr(getattr(state.statement, "table", None), "name", None) in _TABLES:
        _start(db)


@event.listens_for(Session, "before_commit")
def _settle(db):
    if _OWNER not in db.info or db.in_nested_transaction():
        return
    db.flush()
    if _BEFORE not in db.info:
        return
    owner = db.info[_OWNER]
    limit = policy(db, owner, final=True)["limit_bytes"]
    if not limit:
        return
    before = db.info[_BEFORE]
    if before is None:
        # An administrator enabled a finite policy mid-write. Re-evaluate on
        # retry rather than publishing an unknown delta across the switch.
        raise StoragePolicyChanged()
    after = sum(usage(db, owner).values())
    if after > limit and after > before:
        raise StorageExceeded(before, after - before, limit)


class StoragePolicyChanged(Exception):
    code = "STORAGE_POLICY_CHANGED"


@event.listens_for(Session, "after_transaction_end")
def _finish(db, transaction):
    if transaction.parent is None:
        db.info.pop(_BEFORE, None)
