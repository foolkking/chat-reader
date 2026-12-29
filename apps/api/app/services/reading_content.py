import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, func, insert, literal, select
from sqlalchemy.orm import Session

from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.reading_content_baseline import ReadingContentBaseline, ReadingContentBaselineMessage
from app.schemas.reading import (
    NewMessageRead,
    ReadingContentBaselineResponse,
    ReadingContentChangesResponse,
)
from app.services.ownership import OwnershipScope, get_owned
from app.services.preferences import get_or_create_preferences


class ReadingContentError(ValueError):
    pass


def _seen_message(baseline_id: uuid.UUID):
    return select(1).where(
        ReadingContentBaselineMessage.baseline_id == baseline_id,
        ReadingContentBaselineMessage.message_id == Message.id,
    ).exists()


def get_new_message_changes(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    subject_key: str,
    ownership_scope: OwnershipScope,
    limit: int = 50,
) -> ReadingContentChangesResponse:
    conversation = get_owned(db, Conversation, conversation_id, ownership_scope)
    if conversation is None or conversation.deleted_at is not None:
        raise ReadingContentError("Conversation not found.")
    baseline = db.scalar(select(ReadingContentBaseline).where(
        ReadingContentBaseline.subject_key == subject_key,
        ReadingContentBaseline.conversation_id == conversation_id,
    ))
    if baseline is None:
        return ReadingContentChangesResponse(
            conversation_id=conversation_id,
            baseline_available=False,
            new_message_count=None,
            items=[],
            limit=limit,
            has_more=False,
        )
    new_query = db.query(Message.id).filter(
        Message.conversation_id == conversation_id,
        Message.is_deleted.is_(False),
        ~_seen_message(baseline.id),
    )
    count = new_query.count()
    rows = []
    if count:
        rows = new_query.with_entities(
            Message.id, Message.order_key, Message.role, MessageVersion.display_text,
        ).outerjoin(MessageVersion, MessageVersion.id == Message.current_version_id).order_by(
            Message.order_key.asc(), Message.id.asc(),
        ).limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    return ReadingContentChangesResponse(
        conversation_id=conversation_id,
        baseline_available=True,
        baseline_captured_at=baseline.captured_at,
        new_message_count=count,
        first_new_message_id=rows[0].id if rows else None,
        items=[
            NewMessageRead(
                message_id=row.id,
                order_key=row.order_key,
                role=row.role,
                preview=" ".join((row.display_text or "").split())[:240],
            )
            for row in rows
        ],
        limit=limit,
        has_more=has_more,
    )


def capture_reading_content_baseline(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    subject_key: str,
    ownership_scope: OwnershipScope,
) -> ReadingContentBaselineResponse:
    conversation = db.scalar(
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            ownership_scope.predicate(Conversation),
            Conversation.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if conversation is None:
        raise ReadingContentError("Conversation not found.")
    get_or_create_preferences(db, subject_key)
    baseline = db.scalar(
        select(ReadingContentBaseline)
        .where(
            ReadingContentBaseline.subject_key == subject_key,
            ReadingContentBaseline.conversation_id == conversation_id,
        )
        .with_for_update()
    )
    member = ReadingContentBaselineMessage.__table__
    visible = (Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
    if baseline is None:
        baseline = ReadingContentBaseline(
            id=uuid.uuid4(),
            subject_key=subject_key,
            conversation_id=conversation_id,
            captured_at=datetime.now(timezone.utc),
        )
        db.add(baseline)
        db.flush()
    else:
        db.execute(delete(member).where(
            member.c.baseline_id == baseline.id,
            ~select(1).where(*visible, Message.id == member.c.message_id).exists(),
        ))
        baseline.captured_at = datetime.now(timezone.utc)
    # Keep the identity set inside the database. A Python UUID default on
    # INSERT ... SELECT would be evaluated only once for the whole statement.
    member_id = (func.lower(func.hex(func.randomblob(16))) if db.get_bind().dialect.name == "sqlite"
                 else func.gen_random_uuid())
    db.execute(insert(member).from_select(
        ["id", "baseline_id", "message_id"],
        select(member_id, literal(baseline.id), Message.id).where(*visible, ~_seen_message(baseline.id)),
    ))
    db.flush()
    total = db.scalar(select(func.count()).select_from(member).where(member.c.baseline_id == baseline.id))
    return ReadingContentBaselineResponse(
        conversation_id=conversation_id,
        captured_at=baseline.captured_at,
        message_count=total,
    )
