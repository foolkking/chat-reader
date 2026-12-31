import re
import logging
import time
import uuid
import hashlib
import json
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.core.observability import structured_event
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.models.attachment import Attachment, MessageVersionAttachment
from app.services.exporting.selection_scope import uuid_members
from app.schemas.editing import (
    MessageAttachmentOccurrenceInput,
    MessageEditRequest,
    MessageEditResponse,
    MessageSaveReceipt,
    MessageDeleteResponse,
    MessageMergeRequest,
    MessageMergeResponse,
    MessageSplitRequest,
    MessageSplitResponse,
    MessageTaskToggleRequest,
    MessageVersionHistoryItem,
    MessageVersionHistoryResponse,
    MessageVersionDeleteResponse,
    MessageVersionRestoreRequest,
    MessageVersionSelectRequest,
)
from app.schemas.attachment import MessageVersionAttachmentRead
from app.schemas.message import MessageDetail, MessageVersionRead, RenderBlockRead, version_blocks_for_detail
from app.services.editing.message_edit_service import (
    MessageEditError,
    MessageEditResult,
    edit_message,
    delete_message_version,
    list_message_versions,
    merge_messages,
    restore_message_version,
    restore_soft_deleted_message,
    select_message_version,
    split_message,
    soft_delete_message,
)
from app.services.assets.attachment_service import attachment_read
from app.services.background_jobs import queue_conversation_derived_rebuild
from app.services.canonical.block_builder import extract_markdown_tasks
from app.services.editing.markdown_attachment_references import attachment_references
from app.services.ownership import OwnershipScope, get_owned, ownership_scope_from_request

router = APIRouter(prefix="/api/messages", tags=["messages"])
ASSET_REFERENCE_RE = re.compile(r"cr-asset://(?P<id>[0-9a-fA-F-]{36})")
logger = logging.getLogger(__name__)


@router.post("/merge", response_model=MessageMergeResponse)
def merge_messages_endpoint(
    payload: MessageMergeRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageMergeResponse:
    try:
        result = merge_messages(
            db=db,
            message_ids=payload.message_ids,
            separator=payload.separator,
            edit_reason=payload.edit_reason,
            ownership_scope=ownership_scope_from_request(request),
        )
        response = MessageMergeResponse(
            conversation_id=result.survivor_message.conversation_id,
            survivor_message_id=result.survivor_message.id,
            merged_message_ids=result.merged_message_ids,
            current_version_id=result.current_version.id,
            version_number=result.current_version.version_number,
        )
        db.commit()
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return response


@router.get("/{message_id}", response_model=MessageDetail)
def get_message(
    message_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageDetail:
    return _get_message_detail(message_id, db, ownership_scope_from_request(request))


def _get_message_detail(
    message_id: uuid.UUID,
    db: Session,
    ownership_scope: OwnershipScope | None = None,
) -> MessageDetail:
    message = db.get(Message, message_id)
    if message is not None and ownership_scope is not None:
        if get_owned(db, Conversation, message.conversation_id, ownership_scope) is None:
            message = None
    if message is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found.")
    version = db.get(MessageVersion, message.current_version_id) if message.current_version_id else None
    blocks = (
        db.query(RenderBlock)
        .filter(RenderBlock.message_version_id == message.current_version_id)
        .order_by(RenderBlock.block_index.asc())
        .all()
        if message.current_version_id
        else []
    )
    occurrences = _occurrences_by_block(db, message.current_version_id)
    return _message_detail_read(
        message, _version_read(version, blocks) if version else None,
        [_block_read(block, occurrences.get(block.block_index, [])) for block in blocks],
    )


def _message_detail_read(
    message: Message, version: MessageVersionRead | None, blocks: list[RenderBlockRead],
) -> MessageDetail:
    return MessageDetail(
        id=message.id,
        conversation_id=message.conversation_id,
        role=message.role,
        order_key=message.order_key,
        turn_index=message.turn_index,
        created_at=message.created_at,
        current_version=version,
        render_blocks=blocks,
        block_count=message.block_count,
        char_count=message.char_count,
        is_heavy=message.is_heavy,
        source_refs=[
            {
                "source_type": ref.source_type,
                "source_profile": ref.source_profile,
                "source_conversation_id": ref.source_conversation_id,
                "source_node_id": ref.source_node_id,
                "source_message_id": ref.source_message_id,
                "source_json_index": ref.source_json_index,
                "source_markdown_index": ref.source_markdown_index,
                "is_primary_path": ref.is_primary_path,
                "raw_metadata": ref.raw_metadata,
            }
            for ref in message.source_refs
        ],
    )


def _delete_response(db: Session, message: Message, *, deleted: bool) -> MessageDeleteResponse:
    conversation = db.get(Conversation, message.conversation_id)
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    return MessageDeleteResponse(
        message_id=message.id,
        conversation_id=message.conversation_id,
        deleted=deleted,
        conversation_revision=conversation.offline_revision,
        message=_get_message_detail(message.id, db),
    )


@router.delete("/{message_id}", response_model=MessageDeleteResponse)
def delete_message_endpoint(
    message_id: uuid.UUID,
    request: Request,
    expected_offline_revision: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
) -> MessageDeleteResponse:
    try:
        scope = ownership_scope_from_request(request)
        _require_owned_message(db, message_id, scope)
        result = soft_delete_message(db, message_id, expected_offline_revision=expected_offline_revision)
        conversation_id = result.message.conversation_id
        queue_conversation_derived_rebuild(
            db,
            conversation_id=conversation_id,
            idempotency_key=f"message-delete:{message_id}:{result.message.deleted_at.isoformat()}",
            rebuild_versions=False,
            message_ids=[message_id],
            ownership_scope=scope,
        )
        response = _delete_response(db, result.message, deleted=True)
        db.commit()
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return response


@router.post("/{message_id}/restore", response_model=MessageDeleteResponse)
def restore_deleted_message_endpoint(
    message_id: uuid.UUID,
    request: Request,
    expected_offline_revision: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
) -> MessageDeleteResponse:
    try:
        scope = ownership_scope_from_request(request)
        _require_owned_message(db, message_id, scope)
        result = restore_soft_deleted_message(db, message_id, expected_offline_revision=expected_offline_revision)
        conversation_id = result.message.conversation_id
        queue_conversation_derived_rebuild(
            db,
            conversation_id=conversation_id,
            idempotency_key=f"message-restore:{message_id}:{result.message.order_key}",
            rebuild_versions=False,
            message_ids=[message_id],
            ownership_scope=scope,
        )
        response = _delete_response(db, result.message, deleted=False)
        db.commit()
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return response


@router.post("/{message_id}/split", response_model=MessageSplitResponse)
def split_message_endpoint(
    message_id: uuid.UUID,
    payload: MessageSplitRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageSplitResponse:
    try:
        _require_owned_message(db, message_id, ownership_scope_from_request(request))
        result = split_message(
            db=db,
            message_id=message_id,
            split_offset=payload.split_offset,
            edit_reason=payload.edit_reason,
        )
        response = MessageSplitResponse(
            conversation_id=result.original_message.conversation_id,
            original_message_id=result.original_message.id,
            new_message_id=result.new_message.id,
            original_version_id=result.original_version.id,
            new_version_id=result.new_version.id,
        )
        db.commit()
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return response


@router.get("/{message_id}/save-requests/{operation_id}", response_model=MessageSaveReceipt)
def get_message_save_receipt(
    message_id: uuid.UUID, operation_id: uuid.UUID, request: Request, response: Response,
    db: Session = Depends(get_db),
) -> MessageSaveReceipt:
    from app.services.worker_maintenance import bound_worker_transaction
    bound_worker_transaction(db)
    _require_owned_message(db, message_id, ownership_scope_from_request(request))
    response.headers["Cache-Control"] = "no-store"
    event = db.get(ConversationEvent, operation_id)
    if event is None or event.event_type != "message_save_receipt" or event.target_message_id != message_id:
        # Absence does not prove rollback: an in-flight transaction may commit later.
        raise HTTPException(404, detail={"code": "save_not_confirmed", "message": "No confirmed receipt yet."})
    return MessageSaveReceipt.model_validate(event.payload["receipt"])


@router.patch("/{message_id}", response_model=MessageEditResponse | MessageSaveReceipt)
def update_message(
    message_id: uuid.UUID,
    payload: MessageEditRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageEditResponse | MessageSaveReceipt:
    request_started = time.perf_counter()
    timings: dict[str, float] = {"request_parse_ms": 0.0}
    try:
        from sqlalchemy import text as sql_text
        if db.get_bind().dialect.name == "postgresql":
            db.execute(sql_text(
                "SELECT set_config('lock_timeout', '1500ms', true), "
                "set_config('statement_timeout', '30000ms', true)"
            ))
        scope = ownership_scope_from_request(request)
        # Check the operation and baseline under the same source-write lock.
        # Event PK is the request UUID: replay lookup is bounded and needs no
        # second receipt table or unbounded JSON scan.
        locked_message = _require_owned_message(db, message_id, scope, for_update=True)
        if payload.operation_id:
            request_hash = _message_save_hash(payload)
            event = db.get(ConversationEvent, payload.operation_id)
            if event is not None:
                if (event.event_type != "message_save_receipt"
                    or event.target_message_id != message_id
                    or event.payload.get("request_hash") != request_hash):
                    raise MessageEditError("This request identity belongs to a different save.", 409, code="save_identity_conflict")
                return MessageSaveReceipt.model_validate(event.payload["receipt"])
        if payload.upload_item_ids:
            raise MessageEditError(
                "Attachment uploads must be finalized before saving the message.",
                409,
            )
        try:
            source_text = payload.text_value()
        except ValueError as exc:
            raise MessageEditError(str(exc), 422) from exc
        timings["request_parse_ms"] = round((time.perf_counter() - request_started) * 1000, 3)
        if payload.attachment_occurrences:
            occurrence_keys = [item.occurrence_key for item in payload.attachment_occurrences]
            if len(set(occurrence_keys)) != len(occurrence_keys):
                raise MessageEditError("Attachment occurrence keys must be unique.", 422)
            declared = sorted(str(item.attachment_id) for item in payload.attachment_occurrences)
            referenced = sorted(ref.identifier.lower() for ref in attachment_references(source_text))
            if declared != referenced:
                raise MessageEditError("Attachment occurrence declarations do not match the Markdown references.", 422)
        result = edit_message(
            db=db,
            message_id=locked_message.id,
            new_text=source_text,
            edit_reason=payload.edit_reason,
            base_version_id=payload.base_version_id,
            base_content_hash=payload.base_content_hash,
            save_mode=payload.save_mode,
            rebuild_derived=False,
            attachment_occurrences=payload.attachment_occurrences,
        )
        _apply_removed_attachment_actions(db, result.message, payload.removed_attachment_actions)
        if payload.operation_id:
            conversation = db.get(Conversation, result.message.conversation_id)
            receipt = MessageSaveReceipt(
                operation_id=payload.operation_id, message_id=message_id,
                previous_version_id=result.previous_version_id,
                current_version_id=result.current_version.id,
                version_number=result.current_version.version_number,
                content_hash=result.current_version.content_hash,
                source_content_hash=hashlib.sha256(result.current_version.display_text.encode("utf-8")).hexdigest(),
                conversation_revision=conversation.offline_revision,
            )
            db.add(ConversationEvent(
                id=payload.operation_id, conversation_id=result.message.conversation_id,
                event_type="message_save_receipt", target_message_id=message_id,
                target_version_id=result.current_version.id, created_by="user",
                payload={"request_hash": request_hash, "receipt": receipt.model_dump(mode="json")},
            ))
        timings.update(result.timings)
        queue_started = time.perf_counter()
        derived_job = queue_conversation_derived_rebuild(
            db, conversation_id=result.message.conversation_id,
            idempotency_key=f"message-edit-derived:{result.message.conversation_id}:{result.current_version.id}",
            rebuild_versions=False, message_ids=[message_id], ownership_scope=scope,
        )
        timings["derived_queue_ms"] = round((time.perf_counter() - queue_started) * 1000, 3)
        # Freeze the version, occurrences and revision under the write lock.
        # Nothing from this response is published unless commit succeeds.
        snapshot_started = time.perf_counter()
        snapshot = _edit_snapshot(db, result, derived_job.id)
        timings["response_snapshot_ms"] = round((time.perf_counter() - snapshot_started) * 1000, 3)
        commit_started = time.perf_counter()
        db.commit()
        timings["commit_ms"] = round((time.perf_counter() - commit_started) * 1000, 3)
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception:
        db.rollback()
        raise
    response_started = time.perf_counter()
    response = _edit_response(snapshot=snapshot)
    timings["response_serialize_ms"] = round((time.perf_counter() - response_started) * 1000, 3)
    timings["total_ms"] = round((time.perf_counter() - request_started) * 1000, 3)
    for name in (
        "base_version_check_ms",
        "attachment_validation_ms",
        "markdown_parse_ms",
        "version_insert_ms",
        "occurrence_insert_ms",
        "render_block_ms",
        "commit_ms",
        "response_serialize_ms",
    ):
        timings.setdefault(name, 0.0)
    log = logger.warning if timings["total_ms"] > 1000 else logger.info
    log("message_save_timing message_id=%s conversation_id=%s timings=%s",
        response.message_id, response.conversation_id, timings)
    return response


@router.post("/{message_id}/tasks/{task_key}/toggle", response_model=MessageEditResponse)
def toggle_message_task(
    message_id: uuid.UUID,
    task_key: str,
    payload: MessageTaskToggleRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageEditResponse:
    scope = ownership_scope_from_request(request)
    _require_owned_message(db, message_id, scope)
    message = db.get(Message, message_id)
    if message is None or message.is_deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found.")
    current_version = db.get(MessageVersion, message.current_version_id) if message.current_version_id else None
    if current_version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Current message version not found.")
    if current_version.id != payload.base_version_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Base version does not match current version.")
    task = next((item for item in extract_markdown_tasks(current_version.display_text) if item.task_key == task_key), None)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Markdown task was not found in the current version.")
    if task.checked == payload.checked:
        return _edit_response(snapshot=_edit_snapshot(db, MessageEditResult(message, current_version.id, current_version)))
    marker = current_version.display_text[task.checked_offset: task.checked_offset + 1]
    if marker not in {" ", "x", "X"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Markdown task position is stale.")
    next_text = (
        current_version.display_text[:task.checked_offset]
        + ("x" if payload.checked else " ")
        + current_version.display_text[task.checked_offset + 1:]
    )
    occurrences = [
        MessageAttachmentOccurrenceInput(
            occurrence_key=link.occurrence_key,
            attachment_id=link.attachment_id,
            placement=link.placement,
            display_order=link.display_order,
            alt_text=link.alt_text,
        )
        for link in db.query(MessageVersionAttachment)
        .filter(MessageVersionAttachment.message_version_id == current_version.id)
        .order_by(MessageVersionAttachment.display_order.asc())
        .all()
    ]
    try:
        result = edit_message(
            db=db,
            message_id=message_id,
            new_text=next_text,
            base_content_hash=hashlib.sha256(current_version.display_text.encode("utf-8")).hexdigest(),
            edit_reason="task checklist toggled",
            base_version_id=current_version.id,
            save_mode="create_version" if current_version.version_number == 1 else "replace_current",
            rebuild_derived=False,
            attachment_occurrences=occurrences,
        )
        derived_job = queue_conversation_derived_rebuild(
            db, conversation_id=result.message.conversation_id,
            idempotency_key=f"message-task-derived:{result.message.conversation_id}:{result.current_version.id}",
            message_ids=[message_id], ownership_scope=scope, rebuild_versions=False,
        )
        snapshot = _edit_snapshot(db, result, derived_job.id)
        db.commit()
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception:
        db.rollback()
        raise
    return _edit_response(snapshot=snapshot)


@router.get("/{message_id}/versions", response_model=MessageVersionHistoryResponse)
def get_message_versions(
    message_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageVersionHistoryResponse:
    try:
        _require_owned_message(db, message_id, ownership_scope_from_request(request))
        message = db.get(Message, message_id)
        versions = list_message_versions(db, message_id)
    except MessageEditError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return MessageVersionHistoryResponse(
        message_id=message_id,
        current_version_id=message.current_version_id if message else None,
        items=[
            MessageVersionHistoryItem(
                id=version.id,
                version_number=version.version_number,
                plain_text=version.plain_text,
                display_text=version.display_text,
                edit_type=version.edit_type,
                edit_reason=version.edit_reason,
                created_at=version.created_at,
                created_by=version.created_by,
                based_on_version_id=version.based_on_version_id,
                content_hash=version.content_hash,
                is_current=message is not None and version.id == message.current_version_id,
                is_initial=version.version_number == 1,
                can_delete=version.version_number > 1,
            )
            for version in versions
        ],
    )


@router.put("/{message_id}/current-version", response_model=MessageEditResponse)
def select_message_version_endpoint(
    message_id: uuid.UUID,
    payload: MessageVersionSelectRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageEditResponse:
    try:
        scope = ownership_scope_from_request(request)
        _require_owned_message(db, message_id, scope)
        result = select_message_version(db, message_id, payload.version_id)
        derived_job = None
        if result.previous_version_id != result.current_version.id:
            derived_job = queue_conversation_derived_rebuild(
                db,
                conversation_id=result.message.conversation_id,
                idempotency_key=(
                    f"message-version-select:{message_id}:{result.current_version.id}"
                ),
                rebuild_versions=False,
                message_ids=[message_id],
                ownership_scope=scope,
            )
        snapshot = _edit_snapshot(db, result, derived_job.id if derived_job is not None else None)
        db.commit()
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return _edit_response(snapshot=snapshot)


@router.delete("/{message_id}/versions/{version_id}", response_model=MessageVersionDeleteResponse)
def delete_message_version_endpoint(
    message_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageVersionDeleteResponse:
    try:
        scope = ownership_scope_from_request(request)
        _require_owned_message(db, message_id, scope)
        result = delete_message_version(db, message_id, version_id)
        derived_job = queue_conversation_derived_rebuild(
            db,
            conversation_id=result.message.conversation_id,
            idempotency_key=f"message-version-delete:{message_id}:{version_id}",
            rebuild_versions=False,
            message_ids=[message_id],
            ownership_scope=scope,
        )
        conversation = db.get(Conversation, result.message.conversation_id)
        if conversation is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
        response = MessageVersionDeleteResponse(
            message_id=message_id,
            deleted_version_id=result.deleted_version_id,
            current_version_id=result.current_version.id,
            message=_get_message_detail(message_id, db),
            conversation_revision=conversation.offline_revision,
            warnings=result.warnings,
            derived_status="queued",
            derived_job_id=derived_job.id,
        )
        db.commit()
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return response


@router.post("/{message_id}/versions/{version_id}/restore", response_model=MessageEditResponse)
def restore_message_version_endpoint(
    message_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    payload: MessageVersionRestoreRequest | None = None,
    db: Session = Depends(get_db),
) -> MessageEditResponse:
    try:
        _require_owned_message(db, message_id, ownership_scope_from_request(request))
        result = restore_message_version(
            db=db,
            message_id=message_id,
            version_id=version_id,
            edit_reason=payload.edit_reason if payload else None,
        )
        snapshot = _edit_snapshot(db, result)
        db.commit()
    except MessageEditError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return _edit_response(snapshot=snapshot)


@router.get("/{message_id}/blocks", response_model=list[RenderBlockRead])
def get_message_blocks(
    message_id: uuid.UUID,
    request: Request,
    start: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[RenderBlockRead]:
    message = _require_owned_message(db, message_id, ownership_scope_from_request(request))
    if message is None or message.current_version_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found.")
    blocks = (
        db.query(RenderBlock)
        .filter(RenderBlock.message_version_id == message.current_version_id)
        .order_by(RenderBlock.block_index.asc())
        .offset(start)
        .limit(limit)
        .all()
    )
    occurrences = _occurrences_by_block(db, message.current_version_id, indexes=[b.block_index for b in blocks])
    return [_block_read(block, occurrences.get(block.block_index, [])) for block in blocks]


def _owned_message(
    db: Session, message_id: uuid.UUID, scope: OwnershipScope, *, for_update: bool = False,
) -> Message | None:
    query = (
        db.query(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .filter(Message.id == message_id, scope.predicate(Conversation))
    )
    if for_update:
        query = query.with_for_update(of=Message, key_share=True).populate_existing()
    return query.one_or_none()


def _require_owned_message(
    db: Session, message_id: uuid.UUID, scope: OwnershipScope, *, for_update: bool = False,
) -> Message:
    message = _owned_message(db, message_id, scope, for_update=for_update)
    if message is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found.")
    return message


@dataclass(frozen=True, slots=True)
class _EditSnapshot:
    message: MessageDetail
    previous_version_id: uuid.UUID | None
    attachment_occurrences: list[MessageVersionAttachmentRead]
    attachment_summary: dict
    conversation_revision: int
    warnings: list[str]
    derived_job_id: uuid.UUID | None


def _edit_snapshot(
    db: Session,
    result: MessageEditResult,
    derived_job_id: uuid.UUID | None = None,
) -> _EditSnapshot:
    message, current_version = result.message, result.current_version
    current_version_id = current_version.id
    if current_version.message_id != message.id or message.current_version_id != current_version_id:
        raise MessageEditError("Message version changed. Reload the conversation.", status.HTTP_409_CONFLICT)
    blocks = (
        db.query(RenderBlock)
        .filter(RenderBlock.message_version_id == current_version_id)
        .order_by(RenderBlock.block_index.asc())
        .all()
    )
    block_ids_by_index = {block.block_index: block.id for block in blocks}
    links = (
        db.query(MessageVersionAttachment, Attachment)
        .join(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
        .options(joinedload(Attachment.asset_object))
        .filter(MessageVersionAttachment.message_version_id == current_version_id)
        .order_by(MessageVersionAttachment.display_order.asc(), MessageVersionAttachment.occurrence_key.asc())
        .all()
    )
    occurrences: dict[int, list[MessageVersionAttachment]] = {}
    for link, _attachment in links:
        if link.block_index is not None:
            occurrences.setdefault(link.block_index, []).append(link)
    attachment_occurrences = [
        MessageVersionAttachmentRead(
            id=link.id,
            message_version_id=link.message_version_id,
            attachment=attachment_read(attachment),
            occurrence_key=link.occurrence_key,
            placement=link.placement,
            relation_type=link.relation_type,
            display_order=link.display_order,
            block_index=link.block_index,
            render_block_id=block_ids_by_index.get(link.block_index) if link.block_index is not None else None,
            display_mode=link.display_mode,
            alt_text=link.alt_text,
            caption=link.caption,
        )
        for link, attachment in links
    ]
    attachment_summary, revision = _attachment_summary_and_revision(db, message.conversation_id)
    version_read = _version_read(current_version, blocks)
    block_reads = [_block_read(block, occurrences.get(block.block_index, [])) for block in blocks]
    return _EditSnapshot(
        message=_message_detail_read(message, version_read, block_reads),
        previous_version_id=result.previous_version_id,
        attachment_occurrences=attachment_occurrences,
        attachment_summary=attachment_summary,
        conversation_revision=revision,
        warnings=result.warnings,
        derived_job_id=derived_job_id,
    )


def _edit_response(*, snapshot: _EditSnapshot) -> MessageEditResponse:
    """Build the wire response without a session, including after a lost acknowledgement."""
    message = snapshot.message
    version = message.current_version
    assert version is not None
    return MessageEditResponse(
        message_id=message.id, conversation_id=message.conversation_id,
        previous_version_id=snapshot.previous_version_id,
        current_version_id=version.id, version_number=version.version_number,
        message=message, message_version=version, render_blocks=message.render_blocks,
        attachment_occurrences=snapshot.attachment_occurrences,
        conversation_attachment_summary=snapshot.attachment_summary,
        conversation_revision=snapshot.conversation_revision,
        warnings=snapshot.warnings,
        derived_status="queued" if snapshot.derived_job_id is not None else "ready",
        derived_job_id=snapshot.derived_job_id,
    )


def _message_save_hash(payload: MessageEditRequest) -> str:
    """Preserve the exact canonical JSON of previous receipts without copying large lists."""
    def encode(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()

    large = {key for key in ("upload_item_ids", "attachment_occurrences", "removed_attachment_actions")
             if len(getattr(payload, key)) > 500}
    fields = payload.model_dump(mode="json", exclude={"operation_id", *large})
    if not large:
        return hashlib.sha256(encode(fields)).hexdigest()
    digest = hashlib.sha256(b"{")
    for index, key in enumerate(sorted(fields.keys() | large)):
        if index:
            digest.update(b",")
        digest.update(encode(key) + b":")
        if key not in large:
            digest.update(encode(fields[key]))
            continue
        items = getattr(payload, key)
        digest.update(b"[")
        for start in range(0, len(items), 500):
            if start:
                digest.update(b",")
            chunk = payload.model_copy(update={key: items[start:start + 500]})
            digest.update(encode(chunk.model_dump(mode="json", include={key})[key])[1:-1])
        digest.update(b"]")
    digest.update(b"}")
    return digest.hexdigest()


def _attachment_summary_and_revision(db: Session, conversation_id: uuid.UUID) -> tuple[dict, int]:
    # Keep the two aggregates independent. Joining occurrences to the outer
    # count would multiply attachments with multiple placements or versions.
    active = (
        Attachment.conversation_id == conversation_id,
        Attachment.deleted_at.is_(None),
        Attachment.status != "detached",
    )
    used = (
        db.query(func.count(MessageVersionAttachment.attachment_id.distinct()))
        .join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id)
        .join(Message, Message.id == MessageVersion.message_id)
        .join(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
        .filter(
            Message.conversation_id == conversation_id,
            Message.current_version_id == MessageVersionAttachment.message_version_id,
            Message.is_deleted.is_(False),
            *active,
        )
        .correlate(None).scalar_subquery()
    )
    revision = db.query(Conversation.offline_revision).filter(Conversation.id == conversation_id).scalar_subquery()
    total, missing, used_count, current = db.query(
        func.count(Attachment.id),
        func.count(Attachment.id).filter(Attachment.resolution_status == "missing"),
        used, revision,
    ).filter(*active).one()
    if current is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    return {"total": total, "used": used_count, "missing": missing}, current


def _apply_removed_attachment_actions(db: Session, message: Message, actions) -> None:
    detach_ids = {item.attachment_id for item in actions if item.action == "detach_from_conversation"}
    if not detach_ids:
        return
    owned = db.query(Attachment).filter(
        uuid_members(db, Attachment.id, detach_ids),
        Attachment.conversation_id == message.conversation_id,
        Attachment.deleted_at.is_(None),
    )
    # Match the editor's ordered attachment locks before checking references.
    # Only the count crosses the connection, even for a whole file collection.
    locked = (owned.with_entities(Attachment.id).order_by(Attachment.id)
              .with_for_update(of=Attachment, key_share=True).subquery())
    if db.query(func.count()).select_from(locked).scalar() != len(detach_ids):
        raise MessageEditError("A detached attachment does not belong to this conversation.", 422)
    referenced = (
        db.query(MessageVersionAttachment.attachment_id)
        .join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id)
        .join(Message, Message.id == MessageVersion.message_id)
        .filter(
            uuid_members(db, MessageVersionAttachment.attachment_id, detach_ids),
            Message.current_version_id == MessageVersionAttachment.message_version_id,
            Message.is_deleted.is_(False),
        )
        .first()
    )
    if referenced:
        raise MessageEditError("An attachment cannot be detached while a current message version still uses it.", 409)
    owned.filter(Attachment.status != "detached").update({Attachment.status: "detached"}, synchronize_session=False)
    from app.models.attachment_public_link import AttachmentPublicLink
    db.query(AttachmentPublicLink).filter(
        uuid_members(db, AttachmentPublicLink.attachment_id, detach_ids)
    ).delete(synchronize_session=False)


def _version_read(version: MessageVersion, blocks: list[RenderBlock]) -> MessageVersionRead:
    return MessageVersionRead(
        id=version.id,
        version_number=version.version_number,
        plain_text=version.plain_text,
        display_text=version.display_text,
        blocks=version_blocks_for_detail(version, blocks),
        edit_type=version.edit_type,
        created_at=version.created_at,
        created_by=version.created_by,
        content_hash=version.content_hash,
    )


def _occurrences_by_block(
    db: Session,
    message_version_id: uuid.UUID | None,
    *,
    indexes: list[int] | None = None,
) -> dict[int, list[MessageVersionAttachment]]:
    if message_version_id is None or indexes == []:
        return {}
    grouped: dict[int, list[MessageVersionAttachment]] = {}
    query = db.query(MessageVersionAttachment).filter(MessageVersionAttachment.message_version_id == message_version_id)
    if indexes is not None:
        query = query.filter(MessageVersionAttachment.block_index.in_(indexes))
    for link in (
        query.order_by(
            MessageVersionAttachment.block_index.asc().nullslast(),
            MessageVersionAttachment.display_order.asc(),
            MessageVersionAttachment.occurrence_key.asc(),
        )
        .all()
    ):
        if link.block_index is not None:
            grouped.setdefault(link.block_index, []).append(link)
    return grouped


def _block_read(
    block: RenderBlock,
    occurrence: list[MessageVersionAttachment] | None = None,
) -> RenderBlockRead:
    data = dict(block.data or {})
    links = occurrence or []
    if links:
        first = links[0]
        data.update({
            "messageVersionId": str(first.message_version_id),
            "occurrenceKey": first.occurrence_key,
            "displayOrder": first.display_order,
            "displayMode": first.display_mode,
            "alt": first.alt_text,
            "caption": first.caption,
            "relationType": first.relation_type,
            "attachmentOccurrences": [
                {
                    "messageVersionId": str(link.message_version_id),
                    "occurrenceKey": link.occurrence_key,
                    "attachmentId": str(link.attachment_id),
                    "blockIndex": link.block_index,
                    "renderBlockId": str(block.id),
                    "startOffset": getattr(link, "start_offset", None),
                    "endOffset": getattr(link, "end_offset", None),
                    "displayOrder": link.display_order,
                    "displayMode": link.display_mode,
                    "alt": link.alt_text,
                    "caption": link.caption,
                    "relationType": link.relation_type,
                }
                for link in links
            ],
        })
    return RenderBlockRead(
        id=block.id,
        block_index=block.block_index,
        block_type=block.block_type,
        plain_text=block.plain_text,
        data=data,
        char_count=block.char_count,
        collapsed_by_default=block.collapsed_by_default,
        render_priority=block.render_priority,
    )
