import uuid
import hashlib
import json

from sqlalchemy import text
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.conversation import Conversation
from app.models.import_record import utc_now
from app.models.message import Message
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.models.reading_position import ReadingPosition, ReadingPositionSyncReceipt
from app.schemas.reading import ReadingPositionRead, ReadingPositionSyncRequest, ReadingPositionSyncResponse
from app.models.recent_item import RecentItem
from app.services.ownership import LEGACY_OWNERSHIP_SCOPE, OwnershipScope, get_owned, owned_query
from app.services.subject_account import lock_subject_account


class ReadingServiceError(ValueError):
    pass


class ReadingSyncReplayError(ReadingServiceError):
    pass


def _lock(db: Session, key: str) -> None:
    if db.get_bind().dialect.name == "postgresql":
        value = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": value})


def position_read(position: ReadingPosition) -> ReadingPositionRead:
    return ReadingPositionRead.model_validate(position, from_attributes=True)


def _same_position(position: ReadingPosition, values: dict) -> bool:
    return all(getattr(position, key) == value for key, value in values.items())


def sync_reading_position(db: Session, conversation_id: uuid.UUID, payload: ReadingPositionSyncRequest, *, subject_key: str,
                          ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE) -> ReadingPositionSyncResponse:
    _lock(db, f"reading-subject:{subject_key}")
    lock_subject_account(db, subject_key)
    _ensure_conversation(db, conversation_id, ownership_scope)
    digest = hashlib.sha256(json.dumps({"conversation_id": str(conversation_id), **payload.model_dump(mode="json")}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    receipt = db.get(ReadingPositionSyncReceipt, (subject_key, payload.operation_id))
    if receipt:
        if receipt.request_hash != digest:
            raise ReadingSyncReplayError("This reading operation was already used for different changes.")
        return ReadingPositionSyncResponse.model_validate(receipt.response)
    current = get_reading_position(db, conversation_id, subject_key=subject_key, ownership_scope=ownership_scope)
    values = payload.position.model_dump()
    if current and current.revision != payload.base_revision and not _same_position(current, values):
        result = ReadingPositionSyncResponse(operation_id=payload.operation_id, status="conflict", position=position_read(current))
    else:
        position = upsert_reading_position(db, conversation_id, subject_key=subject_key, ownership_scope=ownership_scope, **values)
        result = ReadingPositionSyncResponse(operation_id=payload.operation_id, status="applied", position=position_read(position))
    db.add(ReadingPositionSyncReceipt(subject_key=subject_key, operation_id=payload.operation_id, conversation_id=conversation_id,
        request_hash=digest, response=result.model_dump(mode="json")))
    db.flush()
    return result


DEFAULT_READING_SUBJECT_KEY = "local:default"


def resolve_reading_subject_key() -> str:
    """Single-user identity boundary; replace with the authenticated subject later."""
    return DEFAULT_READING_SUBJECT_KEY


def get_reading_position(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    subject_key: str,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> ReadingPosition | None:
    _ensure_conversation(db, conversation_id, ownership_scope)
    return (
        db.query(ReadingPosition)
        .populate_existing()
        .filter(
            ReadingPosition.conversation_id == conversation_id,
            ReadingPosition.subject_key == subject_key,
        )
        .one_or_none()
    )


def upsert_reading_position(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    subject_key: str,
    message_id: uuid.UUID | None,
    block_index: int | None,
    scroll_offset: int,
    anchor_data: dict,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> ReadingPosition:
    _lock(db, f"reading-subject:{subject_key}")
    lock_subject_account(db, subject_key)
    _lock(db, f"reading-conversation:{conversation_id}")
    conversation = _ensure_conversation(db, conversation_id, ownership_scope, with_recent=True)
    if block_index is not None and block_index < 0:
        raise ReadingServiceError("block_index cannot be negative.")
    if scroll_offset < 0:
        raise ReadingServiceError("scroll_offset cannot be negative.")
    if message_id is not None:
        message = _ensure_message_belongs_to_conversation(db, conversation_id, message_id)
        if block_index is not None and message.block_count > 0 and block_index >= message.block_count:
            raise ReadingServiceError("block_index is outside the current message.")
    elif block_index is not None:
        raise ReadingServiceError("block_index requires message_id.")

    position = (
        db.query(ReadingPosition)
        .populate_existing()
        .filter(
            ReadingPosition.conversation_id == conversation_id,
            ReadingPosition.subject_key == subject_key,
        )
        .one_or_none()
    )
    if position is None:
        position = ReadingPosition(
            id=uuid.uuid4(),
            subject_key=subject_key,
            conversation_id=conversation_id,
            message_id=message_id,
            block_index=block_index,
            scroll_offset=scroll_offset,
            anchor_data=anchor_data,
        )
        db.add(position)
    else:
        if _same_position(position, {"message_id": message_id, "block_index": block_index, "scroll_offset": scroll_offset, "anchor_data": anchor_data}):
            return position
        position.message_id = message_id
        position.block_index = block_index
        position.scroll_offset = scroll_offset
        position.anchor_data = anchor_data
        position.updated_at = utc_now()
        position.revision += 1
    db.flush()
    _touch_recent_item(
        db,
        conversation,
        last_message_id=message_id,
        context={
            "block_index": block_index,
            **({"progress": anchor_data["progress"]} if isinstance(anchor_data.get("progress"), (int, float)) else {}),
        },
        increment_open_count=False,
    )
    return position


def record_recent_item(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
    last_message_id: uuid.UUID | None = None,
    context: dict | None = None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> RecentItem:
    _lock(db, f"reading-conversation:{conversation_id}")
    conversation = _ensure_conversation(db, conversation_id, ownership_scope, with_recent=True)
    if last_message_id is not None:
        _ensure_message_belongs_to_conversation(db, conversation_id, last_message_id)
    project = None
    if project_id is not None:
        project = get_owned(db, Project, project_id, ownership_scope)
        if project is None:
            raise ReadingServiceError("Project not found.")

    recent = _touch_recent_item(
        db,
        conversation,
        project_id=project_id,
        last_message_id=last_message_id,
        context=context,
        increment_open_count=True,
    )
    if project is not None:
        project.last_read_at = utc_now()
    return recent


def _touch_recent_item(
    db: Session,
    conversation: Conversation,
    *,
    project_id: uuid.UUID | None = None,
    last_message_id: uuid.UUID | None = None,
    context: dict | None = None,
    increment_open_count: bool,
) -> RecentItem:
    recent = conversation.recent_item
    if recent is None:
        recent = RecentItem(
            id=uuid.uuid4(),
            conversation=conversation,
            project_id=project_id,
            last_message_id=last_message_id,
            context=context or {},
        )
        db.add(recent)
    else:
        # Retain the authorized parent for the response, including the same
        # recent item and context, without a second lazy load after flush.
        recent.conversation = conversation
        if project_id is not None:
            recent.project_id = project_id
        if last_message_id is not None:
            recent.last_message_id = last_message_id
        if context is not None:
            recent.context = {**(recent.context or {}), **context}
        if increment_open_count:
            recent.open_count += 1
        recent.last_opened_at = utc_now()
    db.flush()
    return recent


def list_recent_items(
    db: Session,
    limit: int,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> list[RecentItem]:
    return (
        db.query(RecentItem)
        .options(
            selectinload(RecentItem.conversation).selectinload(Conversation.recent_item),
            selectinload(RecentItem.conversation)
            .selectinload(Conversation.project_links)
            .selectinload(ProjectConversation.project),
        )
        .join(Conversation, Conversation.id == RecentItem.conversation_id)
        .filter(
            ownership_scope.predicate(Conversation),
            Conversation.status == "active",
            Conversation.deleted_at.is_(None),
        )
        .order_by(RecentItem.last_opened_at.desc())
        .limit(limit)
        .all()
    )


def _ensure_conversation(
    db: Session,
    conversation_id: uuid.UUID,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
    *,
    with_recent: bool = False,
) -> Conversation:
    query = owned_query(db, Conversation, ownership_scope).filter(Conversation.id == conversation_id)
    if with_recent:
        # These callers hold the conversation lock. A prior read in the same
        # session may predate a different device's update to this one-to-one row.
        query = query.options(joinedload(Conversation.recent_item)).populate_existing()
    conversation = query.one_or_none()
    if conversation is None or conversation.deleted_at is not None:
        raise ReadingServiceError("Conversation not found.")
    return conversation


def _ensure_message_belongs_to_conversation(
    db: Session,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
) -> Message:
    message = db.get(Message, message_id)
    if message is None or message.conversation_id != conversation_id:
        raise ReadingServiceError("Message does not belong to conversation.")
    return message
