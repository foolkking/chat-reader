"""Split admission and final receipts share one key and one publication transaction."""
import hashlib
import uuid

from sqlalchemy import LargeBinary, func, select, text

from app.models.attachment import MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.conversation_split import ConversationSplitReceipt
from app.models.message_version import MessageVersion
from app.models.project import Project
from app.models.render_block import RenderBlock
from app.schemas.editing import (
    ConversationSplitWorkspaceRequest, ConversationSplitWorkspaceResponse, ConversationTransformResponse,
)
from app.services.editing.errors import MessageEditError
from app.services.ownership import OwnershipScope, get_owned


def lock_request(db, cid, key):
    if db.get_bind().dialect.name == "postgresql":
        digest = hashlib.sha256(f"conversation-split:{cid}:{key}".encode()).digest()
        db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": int.from_bytes(digest[:8], "big", signed=True)})


def find_job(db, scope, cid, key):
    return db.query(BackgroundJob).filter(
        scope.predicate(BackgroundJob), BackgroundJob.job_type == "conversation_split",
        BackgroundJob.idempotency_key == f"{cid}:{key}",
    ).one_or_none()


def check_revision(source, expected):
    if expected is not None and source.offline_revision != expected:
        raise MessageEditError("Split source changed. Review the selection and retry.", 409,
                               code="SPLIT_SOURCE_CHANGED")


def _large_copy(db, groups):
    # This is a routing decision only. Include heavy histories of short
    # selections without reading those bodies into the HTTP process.
    if sum(len(group.message_ids) for group in groups) > 200:
        return True
    body = MessageVersion.display_text
    size = (func.octet_length(body) if db.get_bind().dialect.name == "postgresql"
            else func.length(body.cast(LargeBinary)))
    selected = MessageVersion.message_id.in_([key for group in groups for key in group.message_ids])
    count, size = db.query(func.count(), func.sum(size)).filter(selected).one()
    if count > 200 or (size or 0) > 512 * 1024:
        return True
    # An answer may consist almost entirely of file cards or short blocks.
    # Stop as soon as the background threshold is reached.
    versions = select(MessageVersion.id).where(selected)
    return any(db.scalar(select(model.id).where(model.message_version_id.in_(versions))
                         .offset(200).limit(1)) is not None for model in (MessageVersionAttachment, RenderBlock))


def queue_if_large(db, source, scope, payload, groups, key, digest):
    if not _large_copy(db, groups):
        return None
    if payload.project_id:
        project = get_owned(db, Project, payload.project_id, scope)
        if not project or project.is_archived or project.owner_user_id != source.owner_user_id:
            raise MessageEditError("Project not found.", 404)
    if any(not title.strip() for title in payload.titles[:len(groups)]):
        raise MessageEditError("Conversation title cannot be empty.")
    job = BackgroundJob(
        owner_user_id=scope.owner_user_id, job_type="conversation_split", status="queued", phase="queued",
        total_items=sum(len(group.message_ids) for group in groups),
        idempotency_key=f"{source.id}:{key}",
        payload={"conversation_id": str(source.id), "request": payload.model_dump(mode="json", exclude_none=True),
                 "source_revision": source.offline_revision, "source_status": source.status,
                 "include_legacy_unowned": scope.include_legacy_unowned,
                 "request_digest": digest, "receipt_key": key},
    )
    db.add(job)
    db.flush()
    return job


def split_result(mode, results):
    return ConversationSplitWorkspaceResponse(
        mode=mode,
        conversations=[ConversationTransformResponse(
            conversation_id=item.conversation.id, title=item.conversation.title,
            display_title=item.conversation.display_title, message_count=item.message_count,
        ) for item in results],
    )


def process_split(db, job, scope, report):
    from app.services.editing.message_edit_service import execute_conversation_split, plan_conversation_split

    data = job.payload
    cid = uuid.UUID(data["conversation_id"])
    key = data["receipt_key"]
    request = ConversationSplitWorkspaceRequest.model_validate(data["request"])
    if data.get("include_legacy_unowned") is True:
        scope = OwnershipScope(job.owner_user_id, include_legacy_unowned=True)
    source = get_owned(db, Conversation, cid, scope)
    if not source or source.deleted_at is not None or source.status == "deleted":
        raise MessageEditError("Conversation unavailable.", 404, code="SPLIT_SOURCE_UNAVAILABLE")
    check_revision(source, data["source_revision"])
    if request.project_id is not None:
        project = get_owned(db, Project, request.project_id, scope)
        if not project or project.is_archived or project.owner_user_id != source.owner_user_id:
            raise MessageEditError("Split destination unavailable.", 404, code="SPLIT_DESTINATION_CHANGED")
    groups = plan_conversation_split(
        db, conversation_id=cid, mode=request.mode, start_message_id=request.start_message_id,
        end_message_id=request.end_message_id, boundary_message_id=request.boundary_message_id,
        message_ids=request.message_ids,
    )
    if source.status != data["source_status"] or sum(len(g.message_ids) for g in groups) != job.total_items:
        raise MessageEditError("Split source changed. Review the selection and retry.", 409,
                               code="SPLIT_SOURCE_CHANGED")
    results = execute_conversation_split(
        db, conversation_id=cid, mode=request.mode, groups=groups, titles=request.titles,
        project_id=request.project_id, progress_callback=report,
    )
    # Do not hold the admission lock during the copy. A retry while working
    # must immediately return this task, even if it lost the first response.
    lock_request(db, cid, key)
    response = split_result(request.mode, results)
    db.add(ConversationSplitReceipt(conversation_id=cid, idempotency_key=key,
        request_digest=data["request_digest"], response=response.model_dump(mode="json")))
    db.flush()
    return {"conversation_ids": [str(r.conversation.id) for r in results],
            "source_conversation_ids": [str(cid)], "message_count": job.total_items}
