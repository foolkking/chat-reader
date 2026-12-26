import hashlib
import unicodedata
import uuid

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.user_feature_entry import UserFeatureEntry
from app.models.conversation import Conversation
from app.schemas.user_feature_entries import (
    ConversationTagValue,
    ExportPresetValue,
    OfflineChecklistValue,
    ReadingListValue,
    SavedSearchValue,
    UserFeatureEntryRead,
)
from app.services.preferences import get_or_create_preferences
from app.services.ownership import OwnershipScope, LEGACY_OWNERSHIP_SCOPE
from app.services.conversation_revision import bump_offline_revision

VALUE_SCHEMAS = {
    "saved-search": SavedSearchValue,
    "export-preset": ExportPresetValue,
    "reading-list": ReadingListValue,
    "offline-checklist": OfflineChecklistValue,
    "conversation-tag": ConversationTagValue,
}
COLLECTION_QUOTAS = {
    "saved-search": "saved_search_count",
    "export-preset": "export_preset_count",
    "reading-list": "reading_list_count",
    "offline-checklist": "offline_checklist_count",
    "conversation-tag": "conversation_tag_count",
}


class UserFeatureEntryConflict(ValueError):
    pass


class UserFeatureEntryLimit(ValueError):
    pass


def list_entries(db: Session, subject_key: str, collection: str) -> list[UserFeatureEntryRead]:
    _ensure_collection(collection)
    get_or_create_preferences(db, subject_key)
    rows = db.scalars(
        select(UserFeatureEntry)
        .where(
            UserFeatureEntry.subject_key == subject_key,
            UserFeatureEntry.collection == collection,
        )
        .order_by(UserFeatureEntry.updated_at.desc(), UserFeatureEntry.id)
    ).all()
    return [entry_read(row) for row in rows]


def write_entry(
    db: Session,
    subject_key: str,
    collection: str,
    entry_id: uuid.UUID,
    expected_revision: int,
    value: dict,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
    *,
    allow_inactive: bool = False,
) -> UserFeatureEntryRead:
    schema = _ensure_collection(collection)
    parsed = schema.model_validate(value)
    from app.services.feature_policies import scoped_policy
    quotas = scoped_policy(db, ownership_scope.owner_user_id)
    # Validate additions/edits, not existing entries during read/export or a
    # full system restore. Lowering a quota must not make saved data unreadable.
    size_field = {"offline-checklist": ("targets", "offline_checklist_targets"),
                  "conversation-tag": ("conversation_ids", "batch_action_count")}.get(collection)
    if size_field:
        field, quota = size_field
        if quotas[quota] and len(getattr(parsed, field)) > quotas[quota]:
            raise UserFeatureEntryLimit("This selection exceeds the configured account limit.")
    normalized_value = parsed.model_dump(mode="json")
    if collection == "saved-search":
        lock_feature_collection(db, subject_key, "conversation-tag")
    _lock_entry(db, subject_key, collection, entry_id)
    get_or_create_preferences(db, subject_key, allow_inactive=allow_inactive)
    if collection == "reading-list":
        source = db.scalar(select(Conversation).where(
            Conversation.id == parsed.conversation_id,
            ownership_scope.predicate(Conversation),
            Conversation.deleted_at.is_(None),
        ).with_for_update())
        if source is None:
            raise UserFeatureEntryConflict("The selected conversation is unavailable.")
    if collection == "saved-search" and parsed.tag_id:
        tag = db.get(UserFeatureEntry, parsed.tag_id)
        if tag is None or tag.subject_key != subject_key or tag.collection != "conversation-tag":
            raise UserFeatureEntryConflict("The selected tag is unavailable.")
    if collection == "conversation-tag":
        conversation_ids = set(parsed.conversation_ids)
        if conversation_ids:
            owned_count = db.query(Conversation.id).filter(
                Conversation.id.in_(conversation_ids),
                ownership_scope.predicate(Conversation),
                Conversation.deleted_at.is_(None),
            ).count()
            if owned_count != len(conversation_ids):
                raise UserFeatureEntryConflict("One or more conversations are unavailable.")
        normalized_name = _normalized_tag_name(parsed.name)
        for existing in db.scalars(select(UserFeatureEntry).where(
            UserFeatureEntry.subject_key == subject_key,
            UserFeatureEntry.collection == collection,
            UserFeatureEntry.id != entry_id,
        )):
            try:
                existing_name = ConversationTagValue.model_validate(existing.value).name
            except Exception:
                continue
            if _normalized_tag_name(existing_name) == normalized_name:
                raise UserFeatureEntryConflict("A tag with this name already exists.")
    row = db.scalar(
        select(UserFeatureEntry)
        .where(
            UserFeatureEntry.subject_key == subject_key,
            UserFeatureEntry.collection == collection,
            UserFeatureEntry.id == entry_id,
        )
        .with_for_update()
    )
    previous_value = row.value if row is not None else None
    if row is None:
        if expected_revision != 0:
            raise UserFeatureEntryConflict("The saved entry no longer exists.")
        if db.get(UserFeatureEntry, entry_id) is not None:
            raise UserFeatureEntryConflict("The saved entry identity is unavailable.")
        count = db.scalar(
            select(func.count()).select_from(UserFeatureEntry).where(
                UserFeatureEntry.subject_key == subject_key,
                UserFeatureEntry.collection == collection,
            )
        )
        maximum = quotas[COLLECTION_QUOTAS[collection]]
        if maximum and count >= maximum:
            raise UserFeatureEntryConflict("This collection is full. Remove an entry before adding another.")
        row = UserFeatureEntry(
            id=entry_id,
            subject_key=subject_key,
            collection=collection,
            revision=1,
            value=normalized_value,
        )
        db.add(row)
    else:
        if expected_revision != row.revision:
            raise UserFeatureEntryConflict("The saved entry changed. Reload it before saving.")
        row.revision += 1
        row.value = normalized_value
    if collection == "reading-list":
        duplicate = db.scalar(select(UserFeatureEntry.id).where(
            UserFeatureEntry.subject_key == subject_key,
            UserFeatureEntry.collection == collection,
            UserFeatureEntry.id != entry_id,
            UserFeatureEntry.value["conversation_id"].as_string() == str(parsed.conversation_id),
        ).limit(1))
        if duplicate is not None:
            raise UserFeatureEntryConflict("This conversation is already in the reading list. Reload the list.")
    if collection == "conversation-tag" and previous_value != normalized_value:
        _invalidate_tag_packages(db, previous_value, normalized_value, ownership_scope)
    db.flush()
    return entry_read(row)


def delete_entry(
    db: Session,
    subject_key: str,
    collection: str,
    entry_id: uuid.UUID,
    expected_revision: int,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> None:
    _ensure_collection(collection)
    _lock_entry(db, subject_key, collection, entry_id)
    get_or_create_preferences(db, subject_key)
    row = db.scalar(
        select(UserFeatureEntry)
        .where(
            UserFeatureEntry.subject_key == subject_key,
            UserFeatureEntry.collection == collection,
            UserFeatureEntry.id == entry_id,
        )
        .with_for_update()
    )
    if row is None:
        raise LookupError("The saved entry no longer exists.")
    if expected_revision != row.revision:
        raise UserFeatureEntryConflict("The saved entry changed. Reload it before deleting.")
    if collection == "conversation-tag":
        lock_feature_collection(db, subject_key, "saved-search")
        for search in db.scalars(select(UserFeatureEntry).where(
            UserFeatureEntry.subject_key == subject_key,
            UserFeatureEntry.collection == "saved-search",
            UserFeatureEntry.value["tag_id"].as_string() == str(entry_id),
        ).with_for_update()):
            search.value = {**search.value, "tag_id": None}
            search.revision += 1
        _invalidate_tag_packages(db, row.value, None, ownership_scope)
    db.delete(row)
    db.flush()


def entry_read(row: UserFeatureEntry) -> UserFeatureEntryRead:
    return UserFeatureEntryRead(
        id=row.id,
        collection=row.collection,
        revision=row.revision,
        value=row.value,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def merge_tags(db: Session, subject_key: str, source_id: uuid.UUID, target_id: uuid.UUID,
               source_revision: int, target_revision: int, scope: OwnershipScope) -> UserFeatureEntryRead:
    """Atomic union and saved-search redirect, with the existing collection lock order."""
    if source_id == target_id:
        raise UserFeatureEntryConflict("Choose two different tags.")
    lock_feature_collection(db, subject_key, "conversation-tag")
    lock_feature_collection(db, subject_key, "saved-search")
    rows = db.scalars(select(UserFeatureEntry).where(
        UserFeatureEntry.subject_key == subject_key, UserFeatureEntry.collection == "conversation-tag",
        UserFeatureEntry.id.in_([source_id, target_id]),
    ).order_by(UserFeatureEntry.id).with_for_update()).all()
    by_id = {row.id: row for row in rows}
    source, target = by_id.get(source_id), by_id.get(target_id)
    if source is None or target is None or source.revision != source_revision or target.revision != target_revision:
        raise UserFeatureEntryConflict("Tags changed. Read the current result before merging.")
    merged = sorted(set(source.value.get("conversation_ids", [])) | set(target.value.get("conversation_ids", [])))
    # Validate before any write. Never truncate a collection at its limit.
    value = ConversationTagValue(name=target.value["name"], conversation_ids=merged).model_dump(mode="json")
    result = write_entry(db, subject_key, "conversation-tag", target_id, target_revision, value, scope)
    for search in db.scalars(select(UserFeatureEntry).where(
        UserFeatureEntry.subject_key == subject_key, UserFeatureEntry.collection == "saved-search",
        UserFeatureEntry.value["tag_id"].as_string() == str(source_id),
    ).with_for_update()):
        search.value = {**search.value, "tag_id": str(target_id)}
        search.revision += 1
    _invalidate_tag_packages(db, source.value, None, scope)
    db.delete(source)
    db.flush()
    return result


def _ensure_collection(collection: str):
    schema = VALUE_SCHEMAS.get(collection)
    if schema is None:
        raise LookupError("Unsupported user feature collection.")
    return schema


def _normalized_tag_name(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _invalidate_tag_packages(db: Session, previous: dict | None, current: dict | None, scope: OwnershipScope) -> None:
    ids = {
        uuid.UUID(str(value))
        for tag in (previous, current) if isinstance(tag, dict)
        for value in tag.get("conversation_ids", [])
    }
    if not ids:
        return
    for conversation in db.scalars(select(Conversation).where(
        Conversation.id.in_(ids), scope.predicate(Conversation),
    ).order_by(Conversation.id)):
        bump_offline_revision(conversation)


def _lock_entry(db: Session, subject_key: str, collection: str, entry_id: uuid.UUID) -> None:
    lock_feature_collection(db, subject_key, collection)


def lock_feature_collection(db: Session, subject_key: str, collection: str) -> None:
    """Acquire before conversation rows (tag writes use this same lock order)."""
    if db.get_bind().dialect.name != "postgresql":
        return
    # Serialize collection membership as well as revisions: two tabs may add
    # the same conversation using different client-generated entry IDs.
    raw = f"user-feature-entry:{subject_key}:{collection}".encode()
    key = int.from_bytes(hashlib.sha256(raw).digest()[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
