import hashlib
import re
import tempfile
import uuid
from collections.abc import Callable, Generator
from itertools import groupby
from pathlib import Path
from shutil import copyfileobj
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.models.attachment import (
    AssetDerivative,
    AssetObject,
    Attachment,
    AttachmentUploadSession,
    AttachmentUploadItem,
    MessageVersionAttachment,
)
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.models.conversation import Conversation
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.schemas.attachment import (
    AttachmentFinalizeRequest,
    AttachmentBatchDownloadRequest,
    AttachmentDirectoryItem,
    AttachmentDirectoryResponse,
    AttachmentListRead,
    AttachmentOccurrenceLocationRead,
    AttachmentRead,
    AttachmentUpdateRequest,
    AttachmentUploadItemRead,
    AttachmentUploadSessionCreate,
    AttachmentUploadSessionRead,
    AttachmentTextSearchMatch,
    AttachmentTextSearchRead,
)
from app.schemas.task import BackgroundTaskRead
from app.api.routes.tasks import background_job_read
from app.services.background_jobs import queue_attachment_derivative, queue_attachment_download
from app.services.exporting.attachment_download import AttachmentDownloadError
from app.services.assets.scanner import scan_status_allows_use
from app.services.assets.attachment_service import (
    AttachmentAccessError,
    attachment_content,
    attachment_read,
    attachment_read_with_geometry,
    get_owner_attachment,
    get_share_attachment,
)
from app.services.assets.asset_store import get_asset_store
from app.services.assets.text_search import AttachmentTextSearchError, search_text_file
from app.services.assets.upload_service import (
    AttachmentUploadError,
    add_upload_item,
    create_upload_session,
    delete_upload_item,
    finalize_upload_items,
    get_upload_session,
    remove_unreferenced_attachment,
)
from app.services.conversation_revision import bump_offline_revision
from app.services.uploads import UploadLimitError, bounded_upload_staging_sync
from app.services.sharing.share_service import ShareError, resolve_accessible_share
from app.services.ownership import OwnershipScope, get_owned, ownership_scope_from_request

from app.api.upload_route import UploadRoute

router = APIRouter(tags=["attachments"], route_class=UploadRoute)
_ACTIVE_MIME_TYPES = {"image/svg+xml", "text/html", "application/xhtml+xml", "application/xml", "text/xml"}
_INLINE_MIME_TYPES = {
    "application/json",
    "application/pdf",
    "image/avif",
    "image/gif",
    "image/jpeg",
    "image/png",
    "image/webp",
    "text/csv",
    "text/markdown",
    "text/plain",
}
MAX_RANGE_RESPONSE_BYTES = 8 * 1024 * 1024


@router.post(
    "/api/conversations/{conversation_id}/attachment-upload-sessions",
    response_model=AttachmentUploadSessionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_attachment_upload_session(
    conversation_id: uuid.UUID,
    payload: AttachmentUploadSessionCreate,
    request: Request,
    db: Session = Depends(get_db),
) -> AttachmentUploadSessionRead:
    try:
        _owned_conversation(db, conversation_id, ownership_scope_from_request(request))
        session = create_upload_session(
            db,
            conversation_id=conversation_id,
            target_message_id=payload.target_message_id,
            base_message_version_id=payload.base_message_version_id,
            request_id=payload.request_id,
        )
        db.commit()
        return _upload_session_read(session)
    except AttachmentUploadError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post(
    "/api/attachment-upload-sessions/{session_id}/items",
    response_model=AttachmentUploadItemRead,
    status_code=status.HTTP_201_CREATED,
)
def upload_attachment_item(
    session_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    request_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
) -> AttachmentUploadItemRead:
    try:
        _owned_upload_session(db, session_id, ownership_scope_from_request(request))
        with bounded_upload_staging_sync([file]):
            item = add_upload_item(
                db,
                session_id=session_id,
                filename=file.filename or "attachment.bin",
                declared_mime_type=file.content_type,
                source=file.file,
                request_id=request_id,
            )
        db.commit()
        return _upload_item_read(item)
    except UploadLimitError as exc:
        db.rollback()
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
            headers={"Retry-After": "15"} if exc.status_code == 429 else None,
        ) from exc
    except AttachmentUploadError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get(
    "/api/attachment-upload-sessions/{session_id}",
    response_model=AttachmentUploadSessionRead,
)
def read_attachment_upload_session(
    session_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> AttachmentUploadSessionRead:
    try:
        _owned_upload_session(db, session_id, ownership_scope_from_request(request))
        session = get_upload_session(db, session_id)
        db.commit()
        return _upload_session_read(session)
    except AttachmentUploadError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.delete(
    "/api/attachment-upload-sessions/{session_id}/items/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_attachment_upload_item(
    session_id: uuid.UUID,
    item_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    try:
        _owned_upload_session(db, session_id, ownership_scope_from_request(request))
        delete_upload_item(db, session_id=session_id, item_id=item_id)
        db.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except AttachmentUploadError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post(
    "/api/conversations/{conversation_id}/attachments",
    response_model=AttachmentListRead,
    status_code=status.HTTP_201_CREATED,
)
def create_conversation_attachments(
    conversation_id: uuid.UUID,
    payload: AttachmentFinalizeRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AttachmentListRead:
    try:
        ownership_scope = ownership_scope_from_request(request)
        _owned_conversation(db, conversation_id, ownership_scope)
        for item_id in payload.upload_item_ids:
            # Load item state only under the finalizer's lock, including a
            # concurrent retry that waited for the first request to commit.
            session_id = db.scalar(select(AttachmentUploadItem.session_id).where(AttachmentUploadItem.id == item_id))
            if session_id is None:
                raise AttachmentUploadError("Upload item not found.", 404)
            _owned_upload_session(db, session_id, ownership_scope)
        result = finalize_upload_items(
            db,
            conversation_id=conversation_id,
            item_ids=payload.upload_item_ids,
            image_lane_width=payload.image_lane_width,
            ownership_scope=ownership_scope,
        )
        db.commit()
        return AttachmentListRead(items=[attachment_read(item) for item in result.attachments])
    except AttachmentUploadError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception:
        db.rollback()
        raise


@router.post(
    "/api/conversations/{conversation_id}/attachment-downloads",
    response_model=BackgroundTaskRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_attachment_download(
    conversation_id: uuid.UUID,
    payload: AttachmentBatchDownloadRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> BackgroundTaskRead:
    normalized = sorted(str(value) for value in payload.attachment_ids)
    selection_hash = hashlib.sha256((str(conversation_id) + ":" + ",".join(normalized)).encode("utf-8")).hexdigest()
    try:
        job = queue_attachment_download(
            db,
            conversation_id=conversation_id,
            attachment_ids=payload.attachment_ids,
            idempotency_key=idempotency_key or f"attachment-download:{selection_hash}",
            ownership_scope=ownership_scope_from_request(request),
        )
        db.commit()
        return background_job_read(job)
    except AttachmentDownloadError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/api/conversations/{conversation_id}/attachments", response_model=AttachmentListRead)
def list_conversation_attachments(
    conversation_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    scope = ownership_scope_from_request(request)
    try:
        _owned_conversation(db, conversation_id, scope)
    except AttachmentUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    # Finish the authorized read before sending any bytes. Slow clients never
    # own a live server cursor. Only large directories spill to a private file.
    body = tempfile.SpooledTemporaryFile(max_size=512 * 1024)
    try:
        _write_attachment_list(body, _attachment_rows(db, conversation_id, scope))
        size = body.tell()
        body.seek(0)
        if size <= 512 * 1024:
            with body:
                return Response(body.read(), media_type="application/json")
        return _AttachmentListResponse(body, size)
    except BaseException:
        body.close()
        raise


class _AttachmentStreamResponse(StreamingResponse):
    def __init__(self, content, *, close: Callable[[], None], **kwargs):
        super().__init__(content, **kwargs)
        self._close = close

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # An interrupted send can leave the sync iterator suspended at yield.
            self._close()


class _AttachmentListResponse(_AttachmentStreamResponse):
    def __init__(self, body, size):
        super().__init__(
            iter(lambda: body.read(64 * 1024), b""),
            close=body.close,
            headers={"Content-Length": str(size)},
            media_type="application/json",
        )


def _attachment_rows(db, conversation_id, scope):
    # Keep the message filter inside the outer join. An attachment with no
    # live message (or only a deleted one) is still visible as an unused file.
    links = (
        db.query(
            MessageVersionAttachment.attachment_id,
            MessageVersionAttachment.message_version_id,
            MessageVersionAttachment.occurrence_key,
            MessageVersionAttachment.placement,
            MessageVersionAttachment.block_index,
            Message.id.label("message_id"),
            Message.current_version_id,
            Message.order_key,
            Message.role,
            MessageVersion.version_number,
            func.substr(MessageVersion.plain_text, 1, 160).label("preview"),
            RenderBlock.id.label("render_block_id"),
        )
        .select_from(MessageVersionAttachment)
        .join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id)
        .join(Message, Message.id == MessageVersion.message_id)
        .outerjoin(
            RenderBlock,
            (RenderBlock.message_version_id == MessageVersionAttachment.message_version_id)
            & (RenderBlock.block_index == MessageVersionAttachment.block_index),
        )
        .filter(Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
        .subquery()
    )
    statement = (
        select(Attachment, links)
        .select_from(Attachment)
        .join(Conversation, Conversation.id == Attachment.conversation_id)
        .outerjoin(links, links.c.attachment_id == Attachment.id)
        .filter(
            scope.predicate(Conversation), Conversation.deleted_at.is_(None),
            Attachment.conversation_id == conversation_id,
            Attachment.deleted_at.is_(None), Attachment.status != "detached",
        )
        .options(selectinload(Attachment.asset_object))
        .order_by(
            Attachment.created_at, Attachment.id, links.c.order_key,
            links.c.version_number, links.c.block_index, links.c.occurrence_key,
        )
        .execution_options(stream_results=True)
    )
    # Limit the primary cursor only. Propagating the ORM yield_per option to
    # selectinload also disables the asset loader's required unique() pass.
    with db.execute(statement).yield_per(500) as result:
        yield from result


def _write_attachment_list(body, rows):
    body.write(b'{"items":[')
    for index, (_, group) in enumerate(groupby(rows, key=lambda row: row[0].id)):
        if index:
            body.write(b",")
        count = current = messages = 0
        previous = None
        # One file can be referenced in every message. Bound that case too.
        with tempfile.SpooledTemporaryFile(max_size=128 * 1024) as occurrences:
            for row in group:
                attachment = row[0]
                if row.message_id is None:
                    continue
                occurrence = AttachmentOccurrenceLocationRead(
                    message_id=row.message_id, message_version_id=row.message_version_id,
                    is_current_version=row.message_version_id == row.current_version_id,
                    message_order_key=row.order_key, message_role=row.role,
                    version_number=row.version_number, message_preview=row.preview,
                    occurrence_key=row.occurrence_key, placement=row.placement,
                    block_index=row.block_index, render_block_id=row.render_block_id,
                )
                if count:
                    occurrences.write(b",")
                occurrences.write(occurrence.model_dump_json().encode())
                count += 1
                current += occurrence.is_current_version
                # order_key is unique within this conversation.
                messages += row.message_id != previous
                previous = row.message_id
            item = attachment_read(attachment)
            item.occurrence_count = count
            item.current_occurrence_count = current
            item.message_count = messages
            item.is_used = current > 0
            body.write(item.model_dump_json(exclude={"occurrences"})[:-1].encode())
            body.write(b',"occurrences":[')
            occurrences.seek(0)
            copyfileobj(occurrences, body, length=64 * 1024)
            body.write(b"]}")
    body.write(b"]}")


@router.get("/api/attachments/directory", response_model=AttachmentDirectoryResponse)
def list_attachment_directory(
    request: Request,
    q: str | None = Query(default=None, max_length=200),
    mime_type: str | None = Query(default=None, max_length=200),
    used: str = Query(default="all", pattern="^(all|used|unused)$"),
    project_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> AttachmentDirectoryResponse:
    """List owned files across conversations; this endpoint is read-only."""
    scope = ownership_scope_from_request(request)
    query = (
        db.query(Attachment, Conversation)
        .join(Conversation, Conversation.id == Attachment.conversation_id)
        .filter(
            scope.predicate(Conversation),
            Conversation.deleted_at.is_(None),
            Conversation.status.in_(("active", "archived")),
            Attachment.deleted_at.is_(None),
            Attachment.status != "detached",
        )
    )
    if q and q.strip():
        search = q.strip()
        query = query.filter(
            or_(
                Attachment.display_name.icontains(search, autoescape=True),
                Attachment.original_filename.icontains(search, autoescape=True),
            )
        )
    if mime_type:
        query = query.outerjoin(AssetObject, AssetObject.id == Attachment.asset_object_id).filter(
            or_(
                Attachment.declared_mime_type == mime_type,
                Attachment.detected_mime_type == mime_type,
                AssetObject.detected_mime_type == mime_type,
            )
        )
    if project_id is not None:
        query = query.join(ProjectConversation, ProjectConversation.conversation_id == Conversation.id).join(
            Project, Project.id == ProjectConversation.project_id,
        ).filter(
            Project.id == project_id, Project.owner_user_id.is_not_distinct_from(Conversation.owner_user_id),
        )

    current_usage = (
        db.query(MessageVersionAttachment.id)
        .join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id)
        .join(Message, Message.id == MessageVersion.message_id)
        .filter(
            MessageVersionAttachment.attachment_id == Attachment.id,
            Message.conversation_id == Attachment.conversation_id,
            Message.current_version_id == MessageVersion.id,
            Message.is_deleted.is_(False),
        )
        .exists()
    )
    if used == "used":
        query = query.filter(current_usage)
    elif used == "unused":
        query = query.filter(~current_usage)

    total = int(query.with_entities(func.count(Attachment.id)).scalar() or 0)
    rows = (
        query.options(
            selectinload(Attachment.asset_object),
            selectinload(Conversation.project_links).selectinload(ProjectConversation.project),
        )
        .order_by(Attachment.created_at.desc(), Attachment.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    attachment_ids = [attachment.id for attachment, _conversation in rows]
    occurrence_stats: dict[uuid.UUID, tuple[int, int, int]] = {}
    if attachment_ids:
        stats = (
            db.query(
                MessageVersionAttachment.attachment_id,
                func.count(MessageVersionAttachment.id),
                func.sum(
                    case(
                        (Message.current_version_id == MessageVersionAttachment.message_version_id, 1),
                        else_=0,
                    )
                ),
                func.count(func.distinct(Message.id)),
            )
            .join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id)
            .join(Message, Message.id == MessageVersion.message_id)
            .join(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
            .filter(
                MessageVersionAttachment.attachment_id.in_(attachment_ids),
                Message.conversation_id == Attachment.conversation_id,
                Message.is_deleted.is_(False),
            )
            .group_by(MessageVersionAttachment.attachment_id)
            .all()
        )
        occurrence_stats = {
            attachment_id: (int(total_count), int(current_count or 0), int(message_count))
            for attachment_id, total_count, current_count, message_count in stats
        }

    items: list[AttachmentDirectoryItem] = []
    for attachment, conversation in rows:
        project_summary = _conversation_project_summary(conversation)
        total_occurrences, current_occurrences, message_count = occurrence_stats.get(attachment.id, (0, 0, 0))
        read = attachment_read(attachment)
        item_data = read.model_dump()
        item_data.update(
            {
                "conversation_title": conversation.title,
                "conversation_display_title": conversation.display_title,
                "project_id": project_summary[0],
                "project_name": project_summary[1],
                "occurrence_count": total_occurrences,
                "current_occurrence_count": current_occurrences,
                "message_count": message_count,
                "is_used": current_occurrences > 0,
            }
        )
        items.append(
            AttachmentDirectoryItem(**item_data)
        )
    return AttachmentDirectoryResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(items) < total,
    )


@router.patch("/api/conversations/{conversation_id}/attachments/{attachment_id}", response_model=AttachmentRead)
def update_conversation_attachment(
    conversation_id: uuid.UUID,
    attachment_id: uuid.UUID,
    payload: AttachmentUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AttachmentRead:
    try:
        _owned_conversation(db, conversation_id, ownership_scope_from_request(request))
    except AttachmentUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    attachment = db.get(Attachment, attachment_id)
    if attachment is None or attachment.conversation_id != conversation_id or attachment.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Attachment not found.")
    display_name = Path(payload.display_name).name.strip()[:500]
    if not display_name:
        raise HTTPException(status_code=422, detail="Attachment display name is required.")
    if display_name == attachment.display_name:
        return attachment_read(attachment)
    from app.services.search.search_indexer import rebuild_search_documents_for_conversation

    try:
        attachment.display_name = display_name
        # Unplaced files also belong to the owner's offline package.
        affected_ids = _attachment_conversation_ids(db, attachment_id) | {conversation_id}
        for affected_conversation_id in affected_ids:
            rebuild_search_documents_for_conversation(db, affected_conversation_id)
            affected_conversation = db.get(Conversation, affected_conversation_id)
            if affected_conversation is not None:
                bump_offline_revision(affected_conversation)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return attachment_read(attachment)


@router.delete(
    "/api/conversations/{conversation_id}/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_conversation_attachment(
    conversation_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    try:
        _owned_conversation(db, conversation_id, ownership_scope_from_request(request))
        attachment = db.get(Attachment, attachment_id)
        if attachment is None or attachment.conversation_id != conversation_id or attachment.deleted_at is not None:
            raise AttachmentUploadError("Attachment not found.", 404)
        remove_unreferenced_attachment(db, attachment)
        db.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except AttachmentUploadError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception:
        db.rollback()
        raise


@router.post("/api/attachments/{attachment_id}/derivatives/{derivative_type}", response_model=BackgroundTaskRead, status_code=status.HTTP_202_ACCEPTED)
def queue_attachment_derivative_route(
    attachment_id: uuid.UUID,
    derivative_type: str,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> BackgroundTaskRead:
    if derivative_type not in {"text_extract", "image_thumbnail", "image_preview"}:
        raise HTTPException(status_code=422, detail="Unsupported attachment derivative type.")
    try:
        ownership_scope = ownership_scope_from_request(request)
        attachment_content(get_owner_attachment(db, attachment_id, ownership_scope))
        job = queue_attachment_derivative(
            db,
            attachment_id=attachment_id,
            derivative_type=derivative_type,
            idempotency_key=idempotency_key or f"attachment-derivative:{attachment_id}:{derivative_type}",
            ownership_scope=ownership_scope,
        )
        db.commit()
        return background_job_read(job)
    except AttachmentAccessError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get(
    "/api/attachments/{attachment_id}/derivatives/{derivative_type}/content",
    operation_id="get_attachment_derivative_content",
)
@router.head(
    "/api/attachments/{attachment_id}/derivatives/{derivative_type}/content",
    operation_id="head_attachment_derivative_content",
)
def get_attachment_derivative_content(
    attachment_id: uuid.UUID,
    derivative_type: str,
    request: Request,
    disposition: str = Query(default="inline", pattern="^(inline|attachment)$"),
    range_header: str | None = Header(default=None, alias="Range"),
    db: Session = Depends(get_db),
) -> Response:
    try:
        attachment = get_owner_attachment(db, attachment_id, ownership_scope_from_request(request))
        attachment_content(attachment)
        derivative = db.query(AssetDerivative).join(
            AssetObject,
            AssetObject.id == AssetDerivative.source_asset_object_id,
        ).filter(
            AssetDerivative.derivative_type == derivative_type,
            AssetDerivative.status == "ready",
            AssetObject.id == attachment.asset_object_id,
        ).order_by(AssetDerivative.created_at.desc()).first()
        if derivative is None:
            raise AttachmentAccessError("Attachment derivative not found.")
        asset = db.get(AssetObject, derivative.derivative_asset_object_id)
        if (asset is None or asset.status != "available" or asset.deleted_at is not None
                or not scan_status_allows_use(asset.scan_status)):
            raise AttachmentAccessError("Attachment derivative is unavailable.", 423)
        try:
            path = get_asset_store().resolve_key(asset.storage_key)
        except (ValueError, FileNotFoundError):
            raise AttachmentAccessError("Attachment derivative is missing.")
        # Deduplication can return the original CSV object for a text extract.
        # Its stored MIME belongs to the source, not the generated projection.
        mime, suffix = ("text/plain", ".txt") if derivative_type == "text_extract" else (asset.detected_mime_type, ".png")
        return _content_response(path, mime, f"{attachment.display_name}.{derivative_type}{suffix}", request.method, disposition, range_header)
    except AttachmentAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/api/attachments/{attachment_id}", response_model=AttachmentRead)
def get_attachment_metadata(
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> AttachmentRead:
    try:
        return attachment_read_with_geometry(get_owner_attachment(db, attachment_id, ownership_scope_from_request(request)))
    except AttachmentAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/api/attachments/{attachment_id}/text/search", response_model=AttachmentTextSearchRead)
def search_attachment_text(
    attachment_id: uuid.UUID,
    request: Request,
    q: str = Query(min_length=1, max_length=256),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None, max_length=4096),
    db: Session = Depends(get_db),
) -> AttachmentTextSearchRead:
    try:
        content = attachment_content(get_owner_attachment(db, attachment_id, ownership_scope_from_request(request)))
        page = search_text_file(
            attachment_id=str(attachment_id),
            sha256=content.asset_object.sha256,
            byte_size=content.asset_object.byte_size,
            path=content.path,
            query=q,
            limit=limit,
            cursor=cursor,
        )
        return AttachmentTextSearchRead(
            matches=[AttachmentTextSearchMatch(byte_offset=item.byte_offset, preview=item.preview) for item in page.matches],
            scanned_bytes=page.scanned_bytes,
            complete=page.complete,
            nextCursor=page.next_cursor,
        )
    except AttachmentTextSearchError as exc:
        status_code = 409 if exc.code == "cursor_stale" else 422
        raise HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)}) from exc
    except AttachmentAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/api/attachments/{attachment_id}/content", operation_id="get_attachment_content")
@router.head("/api/attachments/{attachment_id}/content", operation_id="head_attachment_content")
def get_attachment_content(
    attachment_id: uuid.UUID,
    request: Request,
    disposition: str = Query(default="inline", pattern="^(inline|attachment)$"),
    range_header: str | None = Header(default=None, alias="Range"),
    db: Session = Depends(get_db),
) -> Response:
    try:
        content = attachment_content(get_owner_attachment(db, attachment_id, ownership_scope_from_request(request)))
        return _content_response(content.path, content.asset_object.detected_mime_type, content.attachment.display_name, request.method, disposition, range_header)
    except AttachmentAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get(
    "/api/shared/{token}/attachments/{attachment_id}/content",
    operation_id="get_shared_attachment_content",
)
@router.head(
    "/api/shared/{token}/attachments/{attachment_id}/content",
    operation_id="head_shared_attachment_content",
)
def get_shared_attachment_content(
    token: str,
    attachment_id: uuid.UUID,
    request: Request,
    disposition: str = Query(default="inline", pattern="^(inline|attachment)$"),
    range_header: str | None = Header(default=None, alias="Range"),
    db: Session = Depends(get_db),
) -> Response:
    try:
        share = resolve_accessible_share(db, token, request.cookies.get("chat_reader_share_unlock"))
        content = attachment_content(get_share_attachment(db, share, attachment_id))
        return _content_response(content.path, content.asset_object.detected_mime_type, content.attachment.display_name, request.method, disposition, range_header, cache_control="private, no-store")
    except (AttachmentAccessError, ShareError) as exc:
        raise HTTPException(status_code=getattr(exc, "status_code", 404), detail=str(exc)) from exc


@router.get("/api/shared/{token}/attachments/{attachment_id}", response_model=AttachmentRead)
def get_shared_attachment_metadata(
    token: str,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> AttachmentRead:
    try:
        share = resolve_accessible_share(db, token, request.cookies.get("chat_reader_share_unlock"))
        attachment = get_share_attachment(db, share, attachment_id)
        return attachment_read_with_geometry(attachment, content_prefix=f"/api/shared/{token}/attachments")
    except (AttachmentAccessError, ShareError) as exc:
        raise HTTPException(status_code=getattr(exc, "status_code", 404), detail=str(exc)) from exc


def _conversation_project_summary(conversation: Conversation) -> tuple[uuid.UUID | None, str | None]:
    for relation in conversation.project_links:
        project = relation.project
        if (project is not None and project.owner_user_id == conversation.owner_user_id
                and not project.is_default and not project.is_archived):
            return project.id, project.name
    return None, None


def _content_response(
    path: Path,
    mime_type: str,
    filename: str,
    method: str,
    disposition: str,
    range_header: str | None,
    *,
    cache_control: str = "private, max-age=3600",
) -> Response:
    size = path.stat().st_size
    start, end, status_code = _resolve_range(range_header, size)
    if mime_type in _ACTIVE_MIME_TYPES or not _inline_allowed(mime_type):
        disposition = "attachment"
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": cache_control,
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(_safe_download_name(filename))}",
        "Content-Length": str(max(0, end - start + 1)),
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    if method == "HEAD":
        return Response(status_code=status_code, media_type=mime_type, headers=headers)
    reader = _read_range(path, start, end)
    return _AttachmentStreamResponse(
        reader,
        close=reader.close,
        status_code=status_code,
        media_type=mime_type,
        headers=headers,
    )


def _resolve_range(value: str | None, size: int) -> tuple[int, int, int]:
    if size == 0:
        return 0, -1, 200
    if value is None:
        return 0, size - 1, 200
    # Keep a single preview/seek request bounded. Full downloads without a
    # Range header remain unchanged, while clients can request the next range
    # using the truthful Content-Range response.
    match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", value.strip())
    if match is None or "," in value:
        raise HTTPException(status_code=416, detail="Only one byte range is supported.", headers={"Content-Range": f"bytes */{size}"})
    first, last = match.groups()
    if not first and not last:
        raise HTTPException(status_code=416, detail="Invalid byte range.", headers={"Content-Range": f"bytes */{size}"})
    if not first:
        length = int(last)
        start = max(0, size - min(length, MAX_RANGE_RESPONSE_BYTES))
        end = size - 1
    else:
        start = int(first)
        end = int(last) if last else size - 1
    if start >= size or start > end:
        raise HTTPException(status_code=416, detail="Byte range is outside the attachment.", headers={"Content-Range": f"bytes */{size}"})
    return start, min(end, size - 1, start + MAX_RANGE_RESPONSE_BYTES - 1), 206


def _read_range(path: Path, start: int, end: int) -> Generator[bytes, None, None]:
    remaining = max(0, end - start + 1)
    with path.open("rb") as source:
        source.seek(start)
        while remaining:
            chunk = source.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _inline_allowed(mime_type: str) -> bool:
    return mime_type in _INLINE_MIME_TYPES or mime_type.startswith("audio/") or mime_type.startswith("video/")


def _safe_download_name(filename: str) -> str:
    value = Path(filename).name.replace("\r", "_").replace("\n", "_").strip()
    return value[:240] or "attachment.bin"


def _owned_conversation(db: Session, conversation_id: uuid.UUID, scope: OwnershipScope) -> Conversation:
    conversation = get_owned(db, Conversation, conversation_id, scope)
    if conversation is None or conversation.deleted_at is not None:
        raise AttachmentUploadError("Conversation not found.", 404)
    return conversation


def _attachment_conversation_ids(db: Session, attachment_id: uuid.UUID) -> set[uuid.UUID]:
    return {
        row[0]
        for row in (
            db.query(Message.conversation_id)
            .join(MessageVersion, MessageVersion.message_id == Message.id)
            .join(MessageVersionAttachment, MessageVersionAttachment.message_version_id == MessageVersion.id)
            .filter(MessageVersionAttachment.attachment_id == attachment_id)
            .all()
        )
    }


def _owned_upload_session(
    db: Session,
    session_id: uuid.UUID,
    scope: OwnershipScope,
) -> AttachmentUploadSession:
    session = db.get(AttachmentUploadSession, session_id)
    if session is None:
        raise AttachmentUploadError("Upload session not found.", 404)
    if get_owned(db, Conversation, session.conversation_id, scope) is None:
        raise AttachmentUploadError("Upload session not found.", 404)
    return session


def _upload_item_read(item: AttachmentUploadItem) -> AttachmentUploadItemRead:
    return AttachmentUploadItemRead(
        id=item.id,
        client_filename=item.client_filename,
        declared_mime_type=item.declared_mime_type,
        detected_mime_type=item.detected_mime_type,
        byte_size=item.byte_size,
        sha256=item.sha256,
        validation_status=item.validation_status,
        scan_status=item.scan_status,
        error_code=item.error_code,
        created_at=item.created_at,
    )


def _upload_session_read(session) -> AttachmentUploadSessionRead:
    from datetime import datetime, timezone
    expiry = session.expires_at if session.expires_at.tzinfo else session.expires_at.replace(tzinfo=timezone.utc)
    return AttachmentUploadSessionRead(
        id=session.id,
        conversation_id=session.conversation_id,
        target_message_id=session.target_message_id,
        base_message_version_id=session.base_message_version_id,
        status="expired" if session.status == "open" and expiry <= datetime.now(timezone.utc) else session.status,
        expires_at=session.expires_at,
        created_at=session.created_at,
        items=[_upload_item_read(item) for item in session.items if item.validation_status != "abandoned"],
    )
