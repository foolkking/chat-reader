"""Logical, account-local storage. No independent counters, upload holds or release jobs.

A writer owns the account settlement lock from its first durable mutation to
commit. A cancelled transaction therefore cannot leave a charged reservation.
Reads, previews, analysis, transfer and exports do not acquire this lock.
"""
import hashlib

from sqlalchemy import JSON, LargeBinary, Text, case, cast, column, event, func, inspect, select, text
from sqlalchemy.orm import Session

from app.models.administration import InstanceFeaturePolicy
from app.models.annotation import ConversationAnnotation, ConversationNotebook
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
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


def _instance_policy(db, *, final=False):
    q = select(InstanceFeaturePolicy.storage_quota_enabled, InstanceFeaturePolicy.maximum_storage_bytes).where(
        InstanceFeaturePolicy.id == 1)
    if final:
        q = q.with_for_update(read=True)
    return db.execute(q).first() or (False, 0)


def _owner_policy(db, owner, enabled, default):
    override = db.scalar(select(UserLimitOverride.storage_bytes).where(UserLimitOverride.user_id == owner))
    return {"enabled": enabled, "default_bytes": default, "override_bytes": override,
            "limit_bytes": (default if override is None else override) if enabled else None}


def policy(db, owner, *, final=False):
    return _owner_policy(db, owner, *_instance_policy(db, final=final))


def retained_attachment():
    """An unplaced file belongs to the conversation until explicitly detached.

    Any surviving version link still protects the detached file, including
    history and messages that can be restored. Object leases govern physical GC.
    """
    return Attachment.deleted_at.is_(None) & ((Attachment.status != "detached") | Attachment.version_links.any())


def asset_refs(owners):
    return (select(Conversation.owner_user_id.label("owner"), Attachment.asset_object_id.label("asset"))
            .join(Attachment, Attachment.conversation_id == Conversation.id)
            .where(Conversation.owner_user_id.in_(owners), retained_attachment(),
                   Attachment.asset_object_id.is_not(None)).distinct().subquery())


def attachment_usage(db, owners):
    refs = asset_refs(owners)
    return {owner: int(size) for owner, size in db.execute(select(refs.c.owner, func.sum(AssetObject.byte_size))
            .join(AssetObject, AssetObject.id == refs.c.asset).group_by(refs.c.owner))}


def context_hashes(owned):
    return select(ContinuationRevision.current_sha256).where(ContinuationRevision.conversation_id.in_(owned)).union(
        select(ContinuationRevision.index_sha256).where(ContinuationRevision.conversation_id.in_(owned)))


def skill_hashes(owner):
    skills = select(UserSkill.id).where(UserSkill.subject_key == str(owner))
    revisions = select(SkillBundleRevision.id).where(SkillBundleRevision.user_skill_id.in_(skills))
    return select(SkillBundleMember.object_sha256).where(SkillBundleMember.revision_id.in_(revisions))


def usage(db, owner):
    sqlite = db.get_bind().dialect.name == "sqlite"

    def size(col):
        if sqlite:
            return func.length(cast(col, LargeBinary))
        return func.octet_length(col)

    owned = select(Conversation.id).where(Conversation.owner_user_id == owner)
    refs = asset_refs([owner])
    # Sum within each notebook. Joining the expanded blocks to all notebooks
    # would count its title once per block and drop titles on empty notebooks.
    # PostgreSQL cannot extract JSON NUL into text, and SQLite can truncate
    # at that byte. A one-byte stand-in keeps both escaped NUL and literal
    # backslash sequences the same UTF-8 size. Never change the stored JSON.
    raw = cast(ConversationNotebook.blocks, Text)
    countable = func.replace(raw, r"\u0000", r"\u0001")
    if sqlite:
        blocks = func.json_each(countable).table_valued("value")
        markdown = func.json_extract(blocks.c.value, "$.markdown")
    else:
        source = case((func.strpos(raw, r"\u0000") > 0, cast(countable, JSON)), else_=ConversationNotebook.blocks)
        blocks = func.json_array_elements(source).table_valued(column("value", JSON))
        markdown = blocks.c.value["markdown"].as_string()
    body_bytes = (select(func.sum(size(markdown))).select_from(blocks)
                  .correlate(ConversationNotebook).scalar_subquery())
    notebook_bytes = func.coalesce(size(ConversationNotebook.title), 0) + func.coalesce(body_bytes, 0)
    # One snapshot and one round trip for the independent totals. Joining the
    # collections to each other would multiply versions by attachments.
    queries = (
        select(func.sum(size(MessageVersion.display_text))).join(
            Message, Message.id == MessageVersion.message_id).where(Message.conversation_id.in_(owned)),
        select(func.sum(size(Conversation.description_markdown))).where(Conversation.owner_user_id == owner),
        select(func.sum(size(ConversationAnnotation.comment_markdown))).where(
            ConversationAnnotation.conversation_id.in_(owned), ConversationAnnotation.is_deleted.is_(False)),
        select(func.sum(ContextMemberObject.byte_size)).where(ContextMemberObject.sha256.in_(context_hashes(owned))),
        select(func.sum(SkillFileObject.byte_size)).where(SkillFileObject.sha256.in_(skill_hashes(owner))),
        select(func.sum(UserSkill.byte_size)).where(UserSkill.subject_key == str(owner), UserSkill.bundle_revision == 0),
        select(func.sum(AssetObject.byte_size)).join(refs, refs.c.asset == AssetObject.id),
        select(func.sum(notebook_bytes)).where(ConversationNotebook.conversation_id.in_(owned)),
    )
    totals = db.execute(select(*(query.scalar_subquery() for query in queries))).one()
    messages, descriptions, notes, context, members, skills, attachments, notebooks = (int(n or 0) for n in totals)
    return {"attachments": attachments, "messages": messages + descriptions,
            "notes": notes + notebooks, "context": context, "skills": members + skills}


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
                 .where(Conversation.owner_user_id == owner, retained_attachment(),
                        Attachment.asset_object_id.in_(list(items))).order_by(Conversation.id, Attachment.id))
        for key, name, cid, title, deleted in db.execute(query.execution_options(yield_per=100)):
            item = items[key]
            item.setdefault("name", name)
            item["references"] += 1
            links = item["conversations"]
            if not links or links[-1]["id"] != str(cid):
                links.append({"id": str(cid), "title": title, "deleting": deleted is not None})
    return {"items": list(items.values()), "has_more": len(objects) > limit}


_CONTENT = (Conversation, Message, MessageVersion, Attachment, MessageVersionAttachment, ConversationAnnotation,
            ConversationNotebook, ContinuationRevision, UserSkill, SkillBundleRevision,
            SkillBundleMember)
_TABLES = {model.__tablename__ for model in _CONTENT}
# Only these fields on existing rows participate in usage(). Keep all
# inserts, deletes, relationship moves, bulk writes and other models guarded.
_BILLED_FIELDS = {
    Conversation: ("id", "owner_user_id", "description_markdown"),
    Message: ("id", "conversation_id"),
    MessageVersion: ("id", "message_id", "display_text"),
}


def _affects_usage(item):
    if not isinstance(item, _CONTENT):
        return False
    fields = _BILLED_FIELDS.get(type(item))
    if not fields:
        return True
    state = inspect(item)
    # A relationship assignment can defer synchronizing the foreign key
    # until after before_flush. History inspection must not lazy load it.
    return (any(state.attrs[key].history.has_changes() for key in fields)
            or any(state.attrs[rel.key].history.has_changes() for rel in state.mapper.relationships))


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


def watch_restore_accounts(db, owners, *, new=False, adopt_features=False):
    """Register each destination once, before restoring any account's content."""
    pending = sorted(set(owners).difference(db.info.get(_BEFORE, {})))
    if not pending:
        return
    with db.no_autoflush:
        for owner in pending:
            lock_account_storage(db, owner)
        before = db.info.setdefault(_BEFORE, {})
        # New users have no prior content, even when they inherit a finite cap.
        if new:
            before.update(dict.fromkeys(pending, 0))
            return
        # An explicit settings adoption can enable capacity in this transaction.
        measure = adopt_features or _instance_policy(db)[0]
        for owner in pending:
            before[owner] = sum(usage(db, owner).values()) if measure else None


def restore_budgets(db, owners):
    """Use the locked, pre-write baselines with the policy chosen for this restore."""
    enabled, default = _instance_policy(db)
    if not enabled:
        return {}
    budgets = {}
    for owner in sorted(owners):
        limit = _owner_policy(db, owner, enabled, default)["limit_bytes"]
        if limit:
            before = db.info.get(_BEFORE, {}).get(owner)
            if before is None:
                raise StoragePolicyChanged()
            budgets[owner] = (before, limit)
    return budgets


def _start(db):
    owner = db.info[_OWNER]
    with db.no_autoflush:
        before = db.info.setdefault(_BEFORE, {})
        enabled, default = _instance_policy(db)
        if not enabled:
            before[owner] = None
            return
        lock_account_storage(db, owner)
        # An unlimited writer still serializes with changes to its override.
        # If a finite limit appears before commit, _settle rejects the stale
        # write instead of treating an unmeasured baseline as zero.
        limit = _owner_policy(db, owner, enabled, default)["limit_bytes"]
        before[owner] = sum(usage(db, owner).values()) if limit else None


@event.listens_for(Session, "before_flush")
def _before_flush(db, context, instances):
    if _OWNER not in db.info or db.info[_OWNER] in db.info.get(_BEFORE, {}):
        return
    if (any(isinstance(item, _CONTENT) for rows in (db.new, db.deleted) for item in rows)
            or any(_affects_usage(item) for item in db.dirty)):
        _start(db)


def before_bulk_write(db: Session, table_name: str | None) -> None:
    """Measure usage before the first ORM statement or driver-level COPY."""
    if _OWNER not in db.info or db.info[_OWNER] in db.info.get(_BEFORE, {}):
        return
    if table_name in _TABLES:
        _start(db)


def import_budget(db, owner):
    """A lower-bound check can only use a measured, locked write baseline."""
    before = db.info.get(_BEFORE, {}).get(owner)
    if before is None or owner is None or db.info.get(_OWNER) != owner:
        return None
    limit = policy(db, owner)["limit_bytes"]
    return (before, limit) if limit else None


@event.listens_for(Session, "do_orm_execute")
def _bulk(state):
    if state.is_insert or state.is_update or state.is_delete:
        before_bulk_write(state.session, getattr(getattr(state.statement, "table", None), "name", None))


@event.listens_for(Session, "before_commit")
def _settle(db):
    if db.in_nested_transaction() or (_OWNER not in db.info and _BEFORE not in db.info):
        return
    db.flush()
    baselines = db.info.get(_BEFORE)
    if not baselines:
        return
    enabled, default = _instance_policy(db, final=True)
    if not enabled:
        return
    for owner, before in baselines.items():
        limit = _owner_policy(db, owner, enabled, default)["limit_bytes"]
        if not limit:
            continue
        if before is None:
            # A finite policy was enabled mid-write without a measured baseline.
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
