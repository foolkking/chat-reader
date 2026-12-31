import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.routes.conversations import _conversation_item
from app.core.database import get_db
from app.models.reading_position import ReadingPosition
from app.models.recent_item import RecentItem
from app.schemas.reading import (
    ReadingContentBaselineResponse,
    ReadingContentChangesResponse,
    ReadingPositionRead,
    ReadingPositionResponse,
    ReadingPositionUpsert,
    ReadingPositionSyncRequest,
    ReadingPositionSyncResponse,
    RecentItemCreate,
    RecentItemRead,
    ReadingListSummaryResponse,
)
from app.services.reading.reading_service import (
    ReadingServiceError,
    get_reading_position,
    list_recent_items,
    record_recent_item,
    upsert_reading_position,
    position_read,
    sync_reading_position,
    ReadingSyncReplayError,
)
from app.services.ownership import ownership_scope_from_request, subject_key_from_request
from app.services.reading_content import (
    ReadingContentError,
    capture_reading_content_baseline,
    get_new_message_changes,
)

router = APIRouter(tags=["reading"])


@router.get("/api/reading-list", response_model=ReadingListSummaryResponse)
def get_reading_list(
    request: Request, response: Response,
    state: Literal["unread", "read", "all"] = "unread",
    q: str = Query(default="", max_length=200),
    project_id: uuid.UUID | None = None,
    sort: Literal["added_desc", "added_asc", "last_read"] = "added_desc",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    from app.services.reading_list import reading_list_summary
    response.headers["Cache-Control"] = "no-store"
    return reading_list_summary(db, subject_key=subject_key_from_request(request),
        ownership_scope=ownership_scope_from_request(request), state=state, q=q,
        project_id=project_id, sort=sort, limit=limit, offset=offset)


@router.get(
    "/api/conversations/{conversation_id}/new-messages",
    response_model=ReadingContentChangesResponse,
)
def get_new_messages(
    conversation_id: uuid.UUID,
    request: Request,
    response: Response,
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
) -> ReadingContentChangesResponse:
    response.headers["Cache-Control"] = "no-store"
    try:
        return get_new_message_changes(
            db,
            conversation_id,
            subject_key=subject_key_from_request(request),
            ownership_scope=ownership_scope_from_request(request),
            limit=limit,
        )
    except ReadingContentError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/api/conversations/{conversation_id}/new-messages/baseline",
    response_model=ReadingContentBaselineResponse,
)
def put_new_message_baseline(
    conversation_id: uuid.UUID,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> ReadingContentBaselineResponse:
    response.headers["Cache-Control"] = "no-store"
    try:
        result = capture_reading_content_baseline(
            db,
            conversation_id,
            subject_key=subject_key_from_request(request),
            ownership_scope=ownership_scope_from_request(request),
        )
        db.commit()
        return result
    except ReadingContentError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/api/conversations/{conversation_id}/reading-position/sync", response_model=ReadingPositionSyncResponse)
def sync_position(conversation_id: uuid.UUID, payload: ReadingPositionSyncRequest, request: Request, db: Session = Depends(get_db)):
    try:
        result = sync_reading_position(db, conversation_id, payload, subject_key=subject_key_from_request(request), ownership_scope=ownership_scope_from_request(request))
        db.commit()
        return result
    except ReadingServiceError as exc:
        db.rollback()
        raise HTTPException(status_code=409 if isinstance(exc, ReadingSyncReplayError) else _status_for_reading_error(exc), detail=str(exc)) from exc


@router.get(
    "/api/conversations/{conversation_id}/reading-position",
    response_model=ReadingPositionResponse,
)
def get_position(conversation_id: uuid.UUID, request: Request, db: Session = Depends(get_db)) -> ReadingPositionResponse:
    try:
        position = get_reading_position(
            db,
            conversation_id,
            subject_key=subject_key_from_request(request),
            ownership_scope=ownership_scope_from_request(request),
        )
    except ReadingServiceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return ReadingPositionResponse(
        conversation_id=conversation_id,
        position=_position_read(position) if position else None,
    )


@router.put(
    "/api/conversations/{conversation_id}/reading-position",
    response_model=ReadingPositionRead,
)
def put_position(
    conversation_id: uuid.UUID,
    payload: ReadingPositionUpsert,
    request: Request,
    db: Session = Depends(get_db),
) -> ReadingPositionRead:
    try:
        position = upsert_reading_position(
            db,
            conversation_id,
            subject_key=subject_key_from_request(request),
            message_id=payload.message_id,
            block_index=payload.block_index,
            scroll_offset=payload.scroll_offset,
            anchor_data=payload.anchor_data,
            ownership_scope=ownership_scope_from_request(request),
        )
        # The service has flushed the write. After commit the ORM would reload
        # the row, which could already belong to the next device's revision.
        response = _position_read(position)
        db.commit()
    except ReadingServiceError as exc:
        db.rollback()
        raise HTTPException(status_code=_status_for_reading_error(exc), detail=str(exc)) from exc
    return response


@router.post("/api/conversations/{conversation_id}/recent", response_model=RecentItemRead)
def record_recent(
    conversation_id: uuid.UUID,
    request: Request,
    payload: RecentItemCreate | None = None,
    db: Session = Depends(get_db),
) -> RecentItemRead:
    payload = payload or RecentItemCreate()
    try:
        recent = record_recent_item(
            db,
            conversation_id,
            project_id=payload.project_id,
            last_message_id=payload.last_message_id,
            context=payload.context,
            ownership_scope=ownership_scope_from_request(request),
        )
        response = _recent_read(recent)
        db.commit()
    except ReadingServiceError as exc:
        db.rollback()
        raise HTTPException(status_code=_status_for_reading_error(exc), detail=str(exc)) from exc
    return response


@router.get("/api/recent-items", response_model=list[RecentItemRead])
def get_recent_items(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[RecentItemRead]:
    return [
        _recent_read(item)
        for item in list_recent_items(db, limit, ownership_scope_from_request(request))
    ]


def _position_read(position: ReadingPosition) -> ReadingPositionRead:
    return position_read(position)


def _recent_read(item: RecentItem) -> RecentItemRead:
    return RecentItemRead(
        id=item.id,
        conversation_id=item.conversation_id,
        project_id=item.project_id,
        last_message_id=item.last_message_id,
        last_opened_at=item.last_opened_at,
        open_count=item.open_count,
        context=item.context,
        conversation=_conversation_item(item.conversation),
    )


def _status_for_reading_error(exc: ReadingServiceError) -> int:
    message = str(exc).lower()
    if "not found" in message:
        return status.HTTP_404_NOT_FOUND
    return status.HTTP_400_BAD_REQUEST
