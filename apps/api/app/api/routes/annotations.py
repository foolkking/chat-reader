import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.annotation import ConversationAnnotation
from app.models.conversation import Conversation
from app.schemas.annotation import (
    AnnotationAnchorStatus,
    AnnotationCreate,
    AnnotationInboxResponse,
    AnnotationInboxSummaryResponse,
    AnnotationType,
    AnnotationRead,
    AnnotationSyncRequest,
    AnnotationSyncResponse,
    AnnotationUpdate,
    NotebookPut,
    NotebookRead,
)
from app.services.annotations import (
    AnnotationError,
    InvalidSyncContent,
    annotation_read,
    create_annotation,
    delete_annotation,
    get_notebook,
    list_notebook_conflicts,
    list_annotations,
    list_annotation_inbox,
    notebook_read,
    put_notebook,
    sync_annotations,
    update_annotation,
)
from app.services.ownership import OwnershipScope, get_owned, ownership_scope_from_request, subject_key_from_request
from app.services.exporting.selection_scope import uuid_members

router = APIRouter(tags=["annotations"])


@router.get("/api/annotations/inbox/summary", response_model=AnnotationInboxSummaryResponse)
def get_annotation_inbox_summary(
    request: Request, response: Response,
    anchor_status: Literal["valid", "remapped", "orphaned", "needs_review", "attention"] | None = None,
    annotation_type: AnnotationType | None = None,
    q: str = Query(default="", max_length=200),
    project_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    sort: Literal["updated", "created"] = "updated",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    from app.services.annotations import annotation_inbox_summary
    response.headers["Cache-Control"] = "no-store"
    return annotation_inbox_summary(db, ownership_scope=ownership_scope_from_request(request),
        subject_key=subject_key_from_request(request), anchor_status=anchor_status,
        annotation_type=annotation_type, q=q, project_id=project_id, conversation_id=conversation_id,
        sort=sort, limit=limit, offset=offset)


@router.get("/api/annotations/inbox", response_model=AnnotationInboxResponse)
def get_annotation_inbox(
    request: Request,
    anchor_status: AnnotationAnchorStatus | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> AnnotationInboxResponse:
    rows, total = list_annotation_inbox(
        db,
        ownership_scope=ownership_scope_from_request(request),
        subject_key=subject_key_from_request(request),
        anchor_status=anchor_status,
        limit=limit,
        offset=offset,
    )
    return AnnotationInboxResponse(
        items=[
            {
                **annotation_read(annotation).model_dump(),
                "conversation_title": title,
            }
            for annotation, title in rows
        ],
        limit=limit,
        offset=offset,
        total=total,
        has_more=offset + len(rows) < total,
    )


@router.get("/api/conversations/{conversation_id}/annotations", response_model=list[AnnotationRead])
def get_annotations(
    conversation_id: uuid.UUID,
    request: Request,
    include_deleted: bool = False,
    db: Session = Depends(get_db),
) -> list[AnnotationRead]:
    try:
        _owned_conversation_or_404(db, conversation_id, ownership_scope_from_request(request))
        return [
            annotation_read(item)
            for item in list_annotations(
                db,
                conversation_id,
                include_deleted=include_deleted,
                subject_key=subject_key_from_request(request),
            )
        ]
    except AnnotationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post(
    "/api/conversations/{conversation_id}/annotations",
    response_model=AnnotationRead,
    status_code=status.HTTP_201_CREATED,
)
def post_annotation(
    conversation_id: uuid.UUID,
    payload: AnnotationCreate,
    request: Request,
    db: Session = Depends(get_db),
) -> AnnotationRead:
    try:
        _owned_conversation_or_404(db, conversation_id, ownership_scope_from_request(request))
        annotation = create_annotation(
            db,
            conversation_id,
            payload,
            subject_key=subject_key_from_request(request),
            deduplicate_reading_point=True,
        )
        db.commit()
        return annotation_read(annotation)
    except AnnotationError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.patch("/api/annotations/{annotation_id}", response_model=AnnotationRead)
def patch_annotation(
    annotation_id: uuid.UUID,
    payload: AnnotationUpdate,
    request: Request,
    db: Session = Depends(get_db),
) -> AnnotationRead:
    try:
        _owned_annotation_or_404(db, annotation_id, ownership_scope_from_request(request))
        annotation = update_annotation(
            db,
            annotation_id,
            payload,
            subject_key=subject_key_from_request(request),
        )
        db.commit()
        return annotation_read(annotation)
    except AnnotationError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.delete("/api/annotations/{annotation_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_annotation(
    annotation_id: uuid.UUID,
    request: Request,
    base_revision: int = Query(ge=1),
    db: Session = Depends(get_db),
) -> Response:
    try:
        _owned_annotation_or_404(db, annotation_id, ownership_scope_from_request(request))
        delete_annotation(
            db,
            annotation_id,
            base_revision,
            subject_key=subject_key_from_request(request),
        )
        db.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except AnnotationError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/api/annotations/sync", response_model=AnnotationSyncResponse)
def post_annotation_sync(
    payload: AnnotationSyncRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AnnotationSyncResponse:
    try:
        ownership_scope = ownership_scope_from_request(request)
        ids = {item.conversation_id for item in payload.operations}
        owned_count = db.query(Conversation.id).filter(
            uuid_members(db, Conversation.id, ids), ownership_scope.predicate(Conversation),
            Conversation.deleted_at.is_(None),
        ).count()
        if owned_count != len(ids):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
        response = sync_annotations(db, payload, subject_key=subject_key_from_request(request))
        db.commit()
        return response
    except InvalidSyncContent as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail={
            "code": "SYNC_CONTENT_INVALID", "operation_index": exc.operation_index, "message": str(exc),
        }) from exc
    except AnnotationError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/api/conversations/{conversation_id}/notebook", response_model=NotebookRead)
def get_conversation_notebook(
    conversation_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> NotebookRead:
    try:
        _owned_conversation_or_404(db, conversation_id, ownership_scope_from_request(request))
        notebook = get_notebook(db, conversation_id, subject_key=subject_key_from_request(request))
        db.commit()
        return notebook_read(notebook)
    except AnnotationError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.put("/api/conversations/{conversation_id}/notebook", response_model=NotebookRead)
def put_conversation_notebook(
    conversation_id: uuid.UUID,
    payload: NotebookPut,
    request: Request,
    db: Session = Depends(get_db),
) -> NotebookRead:
    try:
        _owned_conversation_or_404(db, conversation_id, ownership_scope_from_request(request))
        notebook = put_notebook(
            db,
            conversation_id,
            payload,
            subject_key=subject_key_from_request(request),
        )
        db.commit()
        return notebook_read(notebook)
    except AnnotationError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/api/conversations/{conversation_id}/notebook/conflicts", response_model=list[NotebookRead])
def get_conversation_notebook_conflicts(
    conversation_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> list[NotebookRead]:
    try:
        _owned_conversation_or_404(db, conversation_id, ownership_scope_from_request(request))
        return [
            notebook_read(item)
            for item in list_notebook_conflicts(
                db,
                conversation_id,
                subject_key=subject_key_from_request(request),
            )
        ]
    except AnnotationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _owned_conversation_or_404(
    db: Session,
    conversation_id: uuid.UUID,
    ownership_scope: OwnershipScope,
) -> Conversation:
    conversation = get_owned(db, Conversation, conversation_id, ownership_scope)
    if conversation is None or conversation.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    return conversation


def _owned_annotation_or_404(
    db: Session,
    annotation_id: uuid.UUID,
    ownership_scope: OwnershipScope,
) -> ConversationAnnotation:
    annotation = (
        db.query(ConversationAnnotation)
        .join(Conversation, Conversation.id == ConversationAnnotation.conversation_id)
        .filter(
            ConversationAnnotation.id == annotation_id,
            ownership_scope.predicate(Conversation),
            Conversation.deleted_at.is_(None),
        )
        .one_or_none()
    )
    if annotation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Annotation not found.")
    return annotation
