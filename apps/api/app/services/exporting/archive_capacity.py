"""Project validated archive rows onto the destination accounts before publishing files."""
from collections import defaultdict
from dataclasses import dataclass, field
import uuid

from sqlalchemy import select

from app.models.archive_restore import ArchiveRestoreReceipt
from app.models.attachment import AssetObject
from app.models.conversation import Conversation
from app.models.user_skill import UserSkill
from app.services import account_storage as storage
from app.services.editing.attachment_reference_rewriter import ASSET_REFERENCE_RE, rewrite_attachment_markdown
from app.services.exporting.system_archive_user_view import _owner


@dataclass
class _Incoming:
    text: int = 0
    assets: dict = field(default_factory=dict)
    context: dict = field(default_factory=dict)
    skills: dict = field(default_factory=dict)
    legacy: dict = field(default_factory=dict)

    def added(self, db, owner):
        # An object present only under another account still counts in full.
        if self.assets:
            refs = storage.asset_refs([owner])
            q = select(AssetObject.sha256, AssetObject.byte_size).join(refs, refs.c.asset == AssetObject.id)
            # A small restore must not stream an account's entire object catalog.
            # For large imports retain the bounded cursor instead of a huge IN list.
            if len(self.assets) <= 256:
                q = q.where(AssetObject.sha256.in_([digest for digest, _ in self.assets]))
            for key in db.execute(q.execution_options(yield_per=256)):
                self.assets.pop(tuple(key), None)
        if self.context:
            owned = select(Conversation.id).where(Conversation.owner_user_id == owner)
            for digest in db.scalars(storage.context_hashes(owned).execution_options(yield_per=256)):
                self.context.pop(digest, None)
        if self.skills:
            for digest in db.scalars(storage.skill_hashes(owner).execution_options(yield_per=256)):
                self.skills.pop(digest, None)
        if self.legacy:
            q = select(UserSkill.category, UserSkill.locale, UserSkill.content_digest).where(
                UserSkill.subject_key == str(owner), UserSkill.bundle_digest.is_(None))
            for key in db.execute(q.execution_options(yield_per=256)):
                self.legacy.pop(tuple(key), None)
        return self.text + sum(sum(items.values()) for items in (
            self.assets, self.context, self.skills, self.legacy))


def _incoming(archive, owners, *, personal=None, mapping=None):
    """Single traversal per table, even when many source accounts share objects."""
    totals = {owner: _Incoming() for owner in owners}

    def recipient(source):
        return personal if personal is not None else mapping.get(_owner(source))

    # UUID substitutions preserve UTF-8 length except for escaped HTML attributes.
    # Apply the same HTML normalization as the writer only when it could matter.
    replacements = None

    def size(value):
        nonlocal replacements
        if not value:
            return 0
        if "<" in value and archive.ids["attachments"] and ("&" in value or ASSET_REFERENCE_RE.search(value)):
            if replacements is None:
                replacements = {uuid.UUID(key): uuid.uuid5(uuid.NAMESPACE_URL, key)
                                for key in archive.ids["attachments"]}
            value = rewrite_attachment_markdown(value, replacements)
        return len(value.encode())

    sources = {}

    def destination(conversation_id):
        return recipient(sources[conversation_id]) if conversation_id in sources else None

    for row in archive.rows("conversations"):
        owner = recipient(row.get("owner_user_id"))
        if owner in totals:
            sources[row["id"]] = _owner(row.get("owner_user_id"))
            totals[owner].text += size(row.get("description_markdown"))
    parents = archive.parents["messages"]
    for row in archive.rows("message_versions"):
        owner = destination(parents[row["message_id"]])
        if owner in totals:
            totals[owner].text += size(row["display_text"])
    for table in ("annotations", "notebooks"):
        for row in archive.rows(table):
            owner = destination(row["conversation_id"])
            if owner not in totals:
                continue
            # Match SystemArchiveUserView before mapping. Unowned material
            # and the destination administrator can share a target account.
            if personal is None and sources[row["conversation_id"]] != _owner(row.get("subject_key")):
                continue
            if table == "notebooks":
                totals[owner].text += len((row.get("title") or "").encode())
                totals[owner].text += sum(size(b.get("markdown")) for b in row["blocks"])
            elif not row.get("is_deleted"):
                totals[owner].text += size(row.get("comment_markdown"))

    def assign(table, key, recipients, attribute):
        for row in archive.rows(table):
            if attribute == "assets" and not row.get("archive_path"):
                continue
            identity = (row["sha256"], row["byte_size"]) if attribute == "assets" else row["sha256"]
            for target in recipients.get(row[key], ()):
                getattr(totals[target], attribute)[identity] = row["byte_size"]

    assets, detached = defaultdict(set), {}
    for row in archive.rows("attachments"):
        owner = destination(row["conversation_id"])
        if owner not in totals or row.get("deleted_at") or not row.get("asset_object_id"):
            continue
        if row.get("status") == "detached":
            detached[row["id"]] = (row["asset_object_id"], owner)
        else:
            assets[row["asset_object_id"]].add(owner)
    if detached:
        for row in archive.rows("attachment_occurrences"):
            link = detached.pop(row["attachment_id"], None)
            if link:
                assets[link[0]].add(link[1])
    assign("asset_objects", "id", assets, "assets")
    del assets, detached

    context = defaultdict(set)
    for row in archive.rows("continuation_revisions"):
        owner = destination(row["conversation_id"])
        if owner in totals:
            for field_name in ("current_sha256", "index_sha256"):
                if row.get(field_name):
                    context[row[field_name]].add(owner)
    assign("context_member_objects", "sha256", context, "context")

    skills = {}
    for row in archive.rows("skills"):
        owner = recipient(row["subject_key"])
        if owner in totals:
            skills[row["id"]] = owner
            if not row.get("bundle_revision"):
                totals[owner].legacy[(row["category"], row["locale"], row["content_digest"])] = row["byte_size"]
    revisions = {row["id"]: skills[row["user_skill_id"]] for row in archive.rows("skill_bundle_revisions")
                 if row.get("user_skill_id") in skills}
    objects = defaultdict(set)
    for row in archive.rows("skill_bundle_members"):
        if row["revision_id"] in revisions:
            objects[row["object_sha256"]].add(revisions[row["revision_id"]])
    assign("skill_file_objects", "sha256", objects, "skills")
    return totals


def preview_capacity(db, archive, owner):
    limit = storage.policy(db, owner)["limit_bytes"]
    if not limit:
        return {}
    used = sum(storage.usage(db, owner).values())
    restored = db.get(ArchiveRestoreReceipt, (owner, archive.content_digest))
    added = 0 if restored else _incoming(archive, [owner], personal=owner)[owner].added(db, owner)
    return {"storage_capacity": {"used_bytes": used, "added_bytes": added, "limit_bytes": limit,
                                 "shortage_bytes": max(0, used + added - limit) if added else 0}}


def require_restore_capacity(db, archive, *, personal=None, mapping=None):
    owners = {personal} if personal is not None else set(mapping.values()) - {None}
    budgets = storage.restore_budgets(db, owners)
    if not budgets:
        return
    incoming = _incoming(archive, budgets, personal=personal, mapping=mapping)
    for owner, (used, limit) in budgets.items():
        added = incoming[owner].added(db, owner)
        if added and used + added > limit:
            raise storage.StorageExceeded(used, added, limit)
