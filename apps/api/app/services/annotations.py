import hashlib
import json
import uuid
from http import HTTPStatus

from pydantic import ValidationError
from sqlalchemy import Text, cast, func, text
from sqlalchemy.orm import Session

from app.models.annotation import AnnotationSyncReceipt, ConversationAnnotation, ConversationNotebook
from app.models.conversation import Conversation
from app.services.conversation_revision import bump_offline_revision
from app.models.import_record import utc_now
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.heading import Heading
from app.models.project_conversation import ProjectConversation
from app.models.project import Project
from app.schemas.annotation import (
    AnnotationContent,
    AnnotationCreate,
    AnnotationAnchorStatus,
    AnnotationRead,
    AnnotationSyncRequest,
    AnnotationSyncResponse,
    AnnotationUpdate,
    ConflictResolution,
    NotebookBlock,
    NotebookPut,
    NotebookRead,
    SyncOperation,
    SyncOperationResult,
)
from app.services.preferences import DEFAULT_SUBJECT_KEY
from app.services.ownership import OwnershipScope
from app.services.exporting.selection_scope import uuid_members
from app.services.subject_account import lock_subject_account
from app.services.search.annotation_indexer import sync_annotation_document


class AnnotationError(ValueError):
    def __init__(self, message: str, status_code: int = HTTPStatus.BAD_REQUEST) -> None:
        super().__init__(message)
        self.status_code = status_code


class InvalidSyncContent(AnnotationError):
    """A rolled-back request can identify the bad edit without returning its contents."""

    def __init__(self, operation_index: int) -> None:
        super().__init__("Invalid annotation or notebook content. Check the current limits.",
                         HTTPStatus.UNPROCESSABLE_ENTITY)
        self.operation_index = operation_index


def list_annotations(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    include_deleted: bool = False,
    subject_key: str = DEFAULT_SUBJECT_KEY,
) -> list[ConversationAnnotation]:
    _conversation(db, conversation_id)
    query = db.query(ConversationAnnotation).filter(
        ConversationAnnotation.conversation_id == conversation_id,
        ConversationAnnotation.subject_key == subject_key,
    )
    if not include_deleted:
        query = query.filter(ConversationAnnotation.is_deleted.is_(False))
    return query.outerjoin(Message, Message.id == ConversationAnnotation.message_id).order_by(
        Message.order_key.asc(),
        ConversationAnnotation.start_block_index.asc(),
        ConversationAnnotation.created_at.asc(),
        ConversationAnnotation.id.asc(),
    ).all()


def list_annotation_inbox(
    db: Session,
    *,
    ownership_scope: OwnershipScope,
    subject_key: str = DEFAULT_SUBJECT_KEY,
    anchor_status: AnnotationAnchorStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[tuple[ConversationAnnotation, str]], int]:
    base = (
        db.query(ConversationAnnotation, Conversation.display_title, Conversation.title)
        .join(Conversation, Conversation.id == ConversationAnnotation.conversation_id)
        .filter(
            ConversationAnnotation.subject_key == subject_key,
            ConversationAnnotation.is_deleted.is_(False),
            Conversation.deleted_at.is_(None),
            ownership_scope.predicate(Conversation),
        )
    )
    if anchor_status is not None:
        base = base.filter(ConversationAnnotation.anchor_status == anchor_status)
    total = int(
        db.query(func.count(ConversationAnnotation.id))
        .join(Conversation, Conversation.id == ConversationAnnotation.conversation_id)
        .filter(
            ConversationAnnotation.subject_key == subject_key,
            ConversationAnnotation.is_deleted.is_(False),
            Conversation.deleted_at.is_(None),
            ownership_scope.predicate(Conversation),
            *((
                ConversationAnnotation.anchor_status == anchor_status,
            ) if anchor_status is not None else ()),
        )
        .scalar()
        or 0
    )
    rows = (
        base.order_by(
            ConversationAnnotation.updated_at.desc(),
            ConversationAnnotation.id.desc(),
        )
        .offset(offset)
        .limit(limit)
        .all()
    )
    return [(annotation, display_title or title) for annotation, display_title, title in rows], total


def annotation_inbox_summary(db, *, ownership_scope, subject_key, anchor_status,
                             annotation_type, q, project_id, conversation_id, sort, limit, offset):
    a = ConversationAnnotation
    title = func.coalesce(func.nullif(Conversation.display_title, ""), Conversation.title)
    base = db.query(a.id).join(Conversation, Conversation.id == a.conversation_id).filter(
        a.subject_key == subject_key, a.is_deleted.is_(False),
        Conversation.deleted_at.is_(None), ownership_scope.predicate(Conversation),
    )
    if anchor_status == "attention":
        base = base.filter(a.anchor_status.in_(("orphaned", "needs_review")))
    elif anchor_status:
        base = base.filter(a.anchor_status == anchor_status)
    if annotation_type:
        base = base.filter(a.annotation_type == annotation_type)
    if conversation_id:
        base = base.filter(a.conversation_id == conversation_id)
    if project_id:
        base = base.filter(db.query(ProjectConversation.conversation_id).join(
            Project, Project.id == ProjectConversation.project_id,
        ).filter(
            ProjectConversation.conversation_id == a.conversation_id,
            ProjectConversation.project_id == project_id,
            ownership_scope.predicate(Project),
        ).exists())
    if q.strip():
        from sqlalchemy import or_
        needle = q.strip().lower()
        base = base.filter(or_(*(func.lower(func.coalesce(column, "")).contains(needle, autoescape=True)
            for column in (title, a.quote, a.comment_markdown))))
    total = int(base.with_entities(func.count(a.id)).scalar() or 0)
    ordered = a.created_at if sort == "created" else a.updated_at
    rows = base.with_entities(
        a.id, a.conversation_id, title.label("conversation_title"),
        a.message_id, a.message_version_id, a.start_block_index, a.annotation_type, a.anchor_status,
        a.revision, a.created_at, a.updated_at,
        func.substr(func.coalesce(a.quote, ""), 1, 240).label("quote_preview"),
        func.substr(a.comment_markdown, 1, 400).label("comment_preview"),
        (func.length(func.coalesce(a.quote, "")) > 240).label("quote_truncated"),
        (func.length(a.comment_markdown) > 400).label("comment_truncated"),
    ).order_by(ordered.desc(), a.id.desc()).offset(offset).limit(limit).all()
    return {"items": [dict(row._mapping) for row in rows], "total": total,
            "limit": limit, "offset": offset, "has_more": offset + len(rows) < total}

def create_annotation(
    db: Session,
    conversation_id: uuid.UUID,
    payload: AnnotationCreate,
    *,
    subject_key: str = DEFAULT_SUBJECT_KEY,
    deduplicate_reading_point: bool = False,
) -> ConversationAnnotation:
    _lock_subject(db, subject_key)
    conversation = _conversation(db, conversation_id)
    _validate_annotation_anchor(db, conversation_id, payload)
    # The interactive route may converge two tabs saving the same reading
    # point. Sync keeps its original entity ID/receipt contract unchanged.
    if deduplicate_reading_point and payload.annotation_type == "bookmark" and payload.metadata.get("bookmark_kind") == "reading_point":
        existing_points = db.query(ConversationAnnotation).filter(
            ConversationAnnotation.subject_key == subject_key,
            ConversationAnnotation.conversation_id == conversation_id,
            ConversationAnnotation.annotation_type == "bookmark",
            ConversationAnnotation.is_deleted.is_(False),
            ConversationAnnotation.anchor_status.in_(["valid", "remapped"]),
            ConversationAnnotation.message_id == payload.message_id,
            ConversationAnnotation.message_version_id == payload.message_version_id,
            ConversationAnnotation.start_block_index == payload.start_block_index,
            ConversationAnnotation.start_offset == payload.start_offset,
            func.coalesce(ConversationAnnotation.quote, "") == (payload.quote or ""),
        )
        if not payload.quote:
            anchor = payload.metadata.get("reading_anchor")
            block_offset = anchor.get("block_offset") if isinstance(anchor, dict) else None
            # Cast to text rather than integer: imported metadata may contain
            # non-numeric values, which must not abort a PostgreSQL transaction.
            existing_points = existing_points.filter(
                cast(ConversationAnnotation.metadata_["reading_anchor"]["block_offset"].as_string(), Text)
                == (str(block_offset) if block_offset is not None else None)
            )
        existing_point = existing_points.first()
        if existing_point is not None:
            return existing_point
    annotation_id = payload.id or uuid.uuid4()
    if db.get(ConversationAnnotation, annotation_id, populate_existing=True) is not None:
        raise AnnotationError("Annotation id already exists.", HTTPStatus.CONFLICT)
    now = utc_now()
    values = _annotation_values(payload)
    values["metadata_"] = _annotation_metadata(db, conversation_id, payload)
    annotation = ConversationAnnotation(
        id=annotation_id,
        subject_key=subject_key,
        conversation_id=conversation_id,
        **values,
        revision=1,
        created_at=now,
        updated_at=now,
    )
    db.add(annotation)
    _touch_conversation(conversation)
    db.flush()
    sync_annotation_document(db, annotation)
    return annotation


def update_annotation(
    db: Session,
    annotation_id: uuid.UUID,
    payload: AnnotationUpdate,
    *,
    subject_key: str = DEFAULT_SUBJECT_KEY,
) -> ConversationAnnotation:
    _lock_subject(db, subject_key)
    annotation = _annotation(db, annotation_id, subject_key)
    if annotation.revision != payload.base_revision:
        raise AnnotationError("Annotation revision conflict.", HTTPStatus.CONFLICT)
    values = payload.model_dump(exclude_unset=True, exclude={"base_revision"})
    if "metadata" in values:
        values["metadata_"] = values.pop("metadata")
    for key, value in values.items():
        setattr(annotation, key, value)
    annotation.revision += 1
    annotation.updated_at = utc_now()
    content = _annotation_create_from_model(annotation)
    _validate_annotation_anchor(db, annotation.conversation_id, content)
    annotation.metadata_ = _annotation_metadata(db, annotation.conversation_id, content)
    _touch_conversation(_conversation(db, annotation.conversation_id))
    db.flush()
    sync_annotation_document(db, annotation)
    return annotation


def delete_annotation(
    db: Session,
    annotation_id: uuid.UUID,
    base_revision: int,
    *,
    subject_key: str = DEFAULT_SUBJECT_KEY,
) -> ConversationAnnotation:
    _lock_subject(db, subject_key)
    annotation = _annotation(db, annotation_id, subject_key)
    if annotation.revision != base_revision:
        raise AnnotationError("Annotation revision conflict.", HTTPStatus.CONFLICT)
    annotation.is_deleted = True
    annotation.revision += 1
    annotation.updated_at = utc_now()
    _touch_conversation(_conversation(db, annotation.conversation_id))
    db.flush()
    sync_annotation_document(db, annotation)
    return annotation


def get_notebook(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    subject_key: str = DEFAULT_SUBJECT_KEY,
) -> ConversationNotebook:
    _lock_subject(db, subject_key)
    _conversation(db, conversation_id)
    notebook = (
        db.query(ConversationNotebook)
        .populate_existing()
        .filter(
            ConversationNotebook.conversation_id == conversation_id,
            ConversationNotebook.subject_key == subject_key,
            ConversationNotebook.is_conflict.is_(False),
        )
        .order_by(ConversationNotebook.created_at.asc())
        .first()
    )
    if notebook is not None:
        return notebook
    now = utc_now()
    notebook = ConversationNotebook(
        id=uuid.uuid4(),
        subject_key=subject_key,
        conversation_id=conversation_id,
        title=None,
        blocks=[],
        revision=1,
        created_at=now,
        updated_at=now,
    )
    db.add(notebook)
    # Lazily materializing the canonical empty notebook is a read bootstrap,
    # not a user content mutation. Bumping the conversation revision here
    # races the first real edit/delete after Reader hydration because this GET
    # response does not carry a conversation revision handoff.
    db.flush()
    return notebook


def list_notebook_conflicts(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    subject_key: str = DEFAULT_SUBJECT_KEY,
) -> list[ConversationNotebook]:
    _conversation(db, conversation_id)
    return (
        db.query(ConversationNotebook)
        .populate_existing()
        .filter(
            ConversationNotebook.conversation_id == conversation_id,
            ConversationNotebook.subject_key == subject_key,
            ConversationNotebook.is_conflict.is_(True),
        )
        .order_by(ConversationNotebook.created_at.asc())
        .all()
    )


def put_notebook(
    db: Session,
    conversation_id: uuid.UUID,
    payload: NotebookPut,
    *,
    subject_key: str = DEFAULT_SUBJECT_KEY,
) -> ConversationNotebook:
    notebook = get_notebook(db, conversation_id, subject_key=subject_key)
    bootstrap = payload.base_revision == 0 and notebook.revision == 1 and not notebook.blocks and not notebook.title
    if payload.base_revision != notebook.revision and not bootstrap:
        raise AnnotationError("Notebook revision conflict.", HTTPStatus.CONFLICT)
    _validate_notebook_references(db, conversation_id, payload.blocks, subject_key)
    notebook.title = payload.title.strip() or None if payload.title else None
    notebook.blocks = [block.model_dump(mode="json") for block in payload.blocks]
    notebook.revision += 1
    notebook.updated_at = utc_now()
    _touch_conversation(_conversation(db, conversation_id))
    db.flush()
    from app.services.search.personal_content_indexer import sync_personal_content
    sync_personal_content(db, _conversation(db, conversation_id))
    return notebook


def sync_annotations(
    db: Session,
    payload: AnnotationSyncRequest,
    *,
    subject_key: str = DEFAULT_SUBJECT_KEY,
) -> AnnotationSyncResponse:
    _lock_subject(db, subject_key)
    results: list[SyncOperationResult] = []
    # The subject lock serializes writes and retries for this owner. Reading
    # confirmed receipts must not take one PostgreSQL lock per offline edit.
    pending: dict[uuid.UUID, tuple[str, SyncOperationResult, uuid.UUID]] = {}
    for start in range(0, len(payload.operations), 500):
        batch = payload.operations[start:start + 500]
        ids = {op.operation_id for op in batch if op.operation_id not in pending}
        receipts = {row.operation_id: row for row in db.query(
            AnnotationSyncReceipt.operation_id, AnnotationSyncReceipt.subject_key,
            AnnotationSyncReceipt.request_hash, AnnotationSyncReceipt.response,
        ).filter(AnnotationSyncReceipt.operation_id.in_(ids))} if ids else {}
        for operation in batch:
            key = operation.operation_id
            request_hash = _operation_hash(operation)
            receipt = receipts.get(key)
            if receipt is not None or key in pending:
                if receipt is not None:
                    if receipt.subject_key != subject_key:
                        raise AnnotationError("Sync operation not found.", HTTPStatus.NOT_FOUND)
                    previous_hash, saved = receipt.request_hash, SyncOperationResult.model_validate(receipt.response)
                else:
                    previous_hash, saved, _ = pending[key]
                if previous_hash != request_hash:
                    raise AnnotationError("operation_id was reused with a different payload.", HTTPStatus.CONFLICT)
                results.append(saved.model_copy(update={"status": "duplicate"}))
                continue
            try:
                result = _apply_sync_operation(db, operation, subject_key)
            except ValidationError as exc:
                # Nested offline payloads are validated after receipt lookup.
                # Do not echo a private draft in an error or invalidate a replay.
                # One result per earlier operation, including duplicate receipts.
                raise InvalidSyncContent(len(results)) from exc
            pending[key] = (request_hash, result, operation.entity_id)
            results.append(result)
    _publish_receipts(db, pending, subject_key)
    return AnnotationSyncResponse(results=results)


def _publish_receipts(
    db: Session, pending: dict[uuid.UUID, tuple[str, SyncOperationResult, uuid.UUID]], subject_key: str,
) -> None:
    # The primary key fences concurrent reuse by *different* subjects. Insert
    # in one global order. Any collision aborts the entire request, including
    # its content changes, before a single acknowledgement is returned.
    keys = sorted(pending)
    table = AnnotationSyncReceipt.__table__
    for start in range(0, len(keys), 500):
        rows = []
        for key in keys[start:start + 500]:
            digest, result, entity_id = pending[key]
            rows.append(dict(operation_id=key, subject_key=subject_key, entity_type=result.entity_type,
                             entity_id=entity_id, request_hash=digest, response=result.model_dump(mode="json")))
        if db.get_bind().dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert

            stmt = insert(table).values(rows).on_conflict_do_nothing(index_elements=[table.c.operation_id])
            if len(db.execute(stmt.returning(table.c.operation_id)).all()) != len(rows):
                raise AnnotationError("Sync operation not found.", HTTPStatus.NOT_FOUND)
        else:
            db.execute(table.insert(), rows)


def annotation_read(annotation: ConversationAnnotation) -> AnnotationRead:
    return AnnotationRead(
        id=annotation.id,
        conversation_id=annotation.conversation_id,
        message_id=annotation.message_id,
        message_version_id=annotation.message_version_id,
        annotation_type=annotation.annotation_type,
        color=annotation.color,
        start_block_index=annotation.start_block_index,
        start_offset=annotation.start_offset,
        end_block_index=annotation.end_block_index,
        end_offset=annotation.end_offset,
        quote=annotation.quote,
        prefix=annotation.prefix,
        suffix=annotation.suffix,
        comment_markdown=annotation.comment_markdown,
        anchor_status={"active": "valid", "relocated": "remapped", "stale": "needs_review"}.get(
            annotation.anchor_status, annotation.anchor_status
        ),
        revision=annotation.revision,
        is_deleted=annotation.is_deleted,
        conflict_of_id=annotation.conflict_of_id,
        metadata=annotation.metadata_ or {},
        created_at=annotation.created_at,
        updated_at=annotation.updated_at,
    )


def notebook_read(notebook: ConversationNotebook) -> NotebookRead:
    return NotebookRead(
        id=notebook.id,
        conversation_id=notebook.conversation_id,
        title=notebook.title,
        blocks=[NotebookBlock.model_validate(block) for block in notebook.blocks],
        revision=notebook.revision,
        is_conflict=notebook.is_conflict,
        conflict_of_id=notebook.conflict_of_id,
        created_at=notebook.created_at,
        updated_at=notebook.updated_at,
    )


def relocate_annotations_for_new_version(
    db: Session,
    *,
    message: Message,
    version: MessageVersion,
    block_texts: list[str],
) -> None:
    annotations = (
        db.query(ConversationAnnotation)
        .filter(
            ConversationAnnotation.message_id == message.id,
            ConversationAnnotation.is_deleted.is_(False),
        )
        .all()
    )
    if not annotations:
        return
    now = utc_now()
    for annotation in annotations:
        if annotation.annotation_type == "bookmark" and annotation.start_block_index is None and not annotation.quote:
            annotation.message_version_id = version.id
            annotation.anchor_status = "valid"
            annotation.revision += 1
            annotation.updated_at = now
            sync_annotation_document(db, annotation)
            continue
        match = _relocate_quote(
            block_texts,
            annotation.quote or "",
            annotation.prefix or "",
            annotation.suffix or "",
        )
        if match is None:
            annotation.anchor_status = "orphaned"
        else:
            start_block, start_offset, end_block, end_offset = match
            annotation.message_version_id = version.id
            annotation.start_block_index = start_block
            annotation.start_offset = start_offset
            annotation.end_block_index = end_block
            annotation.end_offset = end_offset
            annotation.anchor_status = "remapped"
            annotation.metadata_ = _annotation_metadata(db, annotation.conversation_id, _annotation_create_from_model(annotation))
        annotation.revision += 1
        annotation.updated_at = now
        sync_annotation_document(db, annotation)
    db.flush()


def _apply_sync_operation(
    db: Session,
    operation: SyncOperation,
    subject_key: str,
) -> SyncOperationResult:
    _conversation(db, operation.conversation_id)
    if operation.action == "resolve":
        return _resolve_conflict(db, operation, subject_key)
    if operation.entity_type == "annotation":
        return _sync_annotation(db, operation, subject_key)
    return _sync_notebook(db, operation, subject_key)


def _resolve_conflict(db: Session, operation: SyncOperation, subject_key: str) -> SyncOperationResult:
    # Subject/receipt locks are already held by sync_annotations. The copy and
    # canonical revision are both checked: a stale comparison never overwrites.
    payload = ConflictResolution.model_validate(operation.payload)
    model = ConversationAnnotation if operation.entity_type == "annotation" else ConversationNotebook
    current = db.get(model, operation.entity_id, populate_existing=True)
    copy = db.get(model, payload.conflict_copy_id, populate_existing=True)
    if any(row is None or row.subject_key != subject_key or row.conversation_id != operation.conversation_id
           for row in (current, copy)):
        raise AnnotationError("Conflict not found.", HTTPStatus.NOT_FOUND)
    if copy.conflict_of_id != current.id or (operation.entity_type == "notebook" and not copy.is_conflict):
        raise AnnotationError("Conflict not found.", HTTPStatus.NOT_FOUND)
    if current.revision != operation.base_revision or copy.revision != payload.conflict_revision:
        raise AnnotationError("Conflict changed. Compare the current versions again.", HTTPStatus.CONFLICT)

    if operation.entity_type == "annotation":
        if payload.choice != "server":
            if not payload.deleted:
                _validate_annotation_anchor(db, operation.conversation_id, payload.annotation)
                for key, value in _annotation_values(payload.annotation).items():
                    setattr(current, key, value)
                current.metadata_ = _annotation_metadata(db, operation.conversation_id, payload.annotation)
            current.is_deleted = payload.deleted
            current.revision += 1
            current.updated_at = utc_now()
            sync_annotation_document(db, current)
        # Notebook references to the temporary copy keep pointing at the
        # retained canonical annotation after resolution (even a tombstone).
        notebooks = db.query(ConversationNotebook).filter_by(
            conversation_id=operation.conversation_id, subject_key=subject_key).all()
        for notebook in notebooks:
            if any(str(block.get("annotation_id")) == str(copy.id) for block in notebook.blocks):
                notebook.blocks = [{**block, "annotation_id": str(current.id)}
                    if str(block.get("annotation_id")) == str(copy.id) else block for block in notebook.blocks]
                notebook.revision += 1
                notebook.updated_at = utc_now()
        copy.is_deleted = True
        sync_annotation_document(db, copy)
    elif payload.choice != "server":
        _validate_notebook_references(db, operation.conversation_id, payload.notebook.blocks, subject_key)
        current.title = payload.notebook.title
        current.blocks = [block.model_dump(mode="json") for block in payload.notebook.blocks]
        current.revision += 1
        current.updated_at = utc_now()
    db.delete(copy)
    if operation.entity_type == "notebook":
        # Canonical notebook and its owner-scoped search projection commit
        # together, including server choice and an empty merged notebook.
        from app.services.search.personal_content_indexer import sync_personal_content
        sync_personal_content(db, _conversation(db, operation.conversation_id))
    _touch_conversation(_conversation(db, operation.conversation_id))
    db.flush()
    return _sync_result(operation, current.id, "applied", current.revision)


def _sync_annotation(
    db: Session,
    operation: SyncOperation,
    subject_key: str,
) -> SyncOperationResult:
    existing = db.get(ConversationAnnotation, operation.entity_id, populate_existing=True)
    if existing is not None and existing.subject_key != subject_key:
        raise AnnotationError("Annotation not found.", HTTPStatus.NOT_FOUND)
    if existing is not None and existing.conversation_id != operation.conversation_id:
        raise AnnotationError("Annotation does not belong to the conversation.", HTTPStatus.CONFLICT)
    if operation.action == "delete":
        if existing is None:
            return SyncOperationResult(
                operation_id=operation.operation_id,
                entity_type="annotation",
                entity_id=operation.entity_id,
                status="applied",
                revision=max(operation.base_revision, 1),
            )
        if existing.revision == operation.base_revision:
            deleted = delete_annotation(
                db,
                existing.id,
                operation.base_revision,
                subject_key=subject_key,
            )
            return _sync_result(operation, deleted.id, "applied", deleted.revision)
        conflict = _clone_annotation(db, existing, conflict_of_id=existing.id)
        conflict.is_deleted = True
        sync_annotation_document(db, conflict)
        return _sync_result(operation, existing.id, "conflict", existing.revision, conflict.id)

    payload = AnnotationCreate.model_validate({**operation.payload, "id": operation.entity_id})
    if existing is None:
        created = create_annotation(
            db,
            operation.conversation_id,
            payload,
            subject_key=subject_key,
        )
        return _sync_result(operation, created.id, "applied", created.revision)
    if existing.revision != operation.base_revision:
        conflict = _annotation_from_payload(
            db,
            operation.conversation_id,
            payload,
            annotation_id=uuid.uuid4(),
            conflict_of_id=existing.id,
            revision=1,
            subject_key=subject_key,
        )
        return _sync_result(operation, existing.id, "conflict", existing.revision, conflict.id)
    update_payload = AnnotationUpdate.model_validate({**operation.payload, "base_revision": operation.base_revision})
    updated = update_annotation(db, existing.id, update_payload, subject_key=subject_key)
    return _sync_result(operation, updated.id, "applied", updated.revision)


def _sync_notebook(
    db: Session,
    operation: SyncOperation,
    subject_key: str,
) -> SyncOperationResult:
    current = (
        db.query(ConversationNotebook)
        .populate_existing()
        .filter(
            ConversationNotebook.conversation_id == operation.conversation_id,
            ConversationNotebook.subject_key == subject_key,
            ConversationNotebook.is_conflict.is_(False),
        )
        .first()
    )
    payload = NotebookPut.model_validate({**operation.payload, "id": operation.entity_id, "base_revision": operation.base_revision})
    _validate_notebook_references(db, operation.conversation_id, payload.blocks, subject_key)
    if current is None:
        now = utc_now()
        current = ConversationNotebook(
            id=operation.entity_id,
            subject_key=subject_key,
            conversation_id=operation.conversation_id,
            title=payload.title,
            blocks=[block.model_dump(mode="json") for block in payload.blocks],
            revision=1,
            created_at=now,
            updated_at=now,
        )
        db.add(current)
        _touch_conversation(_conversation(db, operation.conversation_id))
        db.flush()
        from app.services.search.personal_content_indexer import sync_personal_content
        sync_personal_content(db, _conversation(db, operation.conversation_id))
        return _sync_result(operation, current.id, "applied", current.revision)
    if current.revision != operation.base_revision:
        conflict = _clone_notebook_from_payload(db, current, payload)
        return _sync_result(operation, current.id, "conflict", current.revision, conflict.id)
    current.title = payload.title
    current.blocks = [block.model_dump(mode="json") for block in payload.blocks]
    current.revision += 1
    current.updated_at = utc_now()
    _touch_conversation(_conversation(db, operation.conversation_id))
    db.flush()
    from app.services.search.personal_content_indexer import sync_personal_content
    sync_personal_content(db, _conversation(db, operation.conversation_id))
    return _sync_result(operation, current.id, "applied", current.revision)


def _annotation_from_payload(
    db: Session,
    conversation_id: uuid.UUID,
    payload: AnnotationCreate,
    *,
    annotation_id: uuid.UUID,
    conflict_of_id: uuid.UUID | None,
    revision: int,
    subject_key: str = DEFAULT_SUBJECT_KEY,
) -> ConversationAnnotation:
    _validate_annotation_anchor(db, conversation_id, payload)
    now = utc_now()
    values = _annotation_values(payload)
    values["metadata_"] = _annotation_metadata(db, conversation_id, payload)
    annotation = ConversationAnnotation(
        id=annotation_id,
        subject_key=subject_key,
        conversation_id=conversation_id,
        **values,
        revision=revision,
        conflict_of_id=conflict_of_id,
        created_at=now,
        updated_at=now,
    )
    db.add(annotation)
    _touch_conversation(_conversation(db, conversation_id))
    db.flush()
    sync_annotation_document(db, annotation)
    return annotation


def _clone_annotation(
    db: Session, source: ConversationAnnotation, *, conflict_of_id: uuid.UUID
) -> ConversationAnnotation:
    now = utc_now()
    clone = ConversationAnnotation(
        id=uuid.uuid4(),
        subject_key=source.subject_key,
        conversation_id=source.conversation_id,
        message_id=source.message_id,
        message_version_id=source.message_version_id,
        annotation_type=source.annotation_type,
        color=source.color,
        start_block_index=source.start_block_index,
        start_offset=source.start_offset,
        end_block_index=source.end_block_index,
        end_offset=source.end_offset,
        quote=source.quote,
        prefix=source.prefix,
        suffix=source.suffix,
        comment_markdown=source.comment_markdown,
        anchor_status=source.anchor_status,
        revision=1,
        is_deleted=source.is_deleted,
        conflict_of_id=conflict_of_id,
        metadata_=source.metadata_ or {},
        created_at=now,
        updated_at=now,
    )
    db.add(clone)
    db.flush()
    sync_annotation_document(db, clone)
    return clone


def _clone_notebook_from_payload(
    db: Session, current: ConversationNotebook, payload: NotebookPut
) -> ConversationNotebook:
    now = utc_now()
    conflict = ConversationNotebook(
        id=uuid.uuid4(),
        subject_key=current.subject_key,
        conversation_id=current.conversation_id,
        title=payload.title,
        blocks=[block.model_dump(mode="json") for block in payload.blocks],
        revision=1,
        is_conflict=True,
        conflict_of_id=current.id,
        created_at=now,
        updated_at=now,
    )
    db.add(conflict)
    db.flush()
    return conflict


def _annotation_values(payload: AnnotationCreate) -> dict:
    values = payload.model_dump(exclude={"id", "metadata"})
    values["metadata_"] = payload.metadata
    return values


def _validate_annotation_anchor(db: Session, conversation_id: uuid.UUID, payload: AnnotationContent) -> None:
    if payload.message_id is None:
        return
    message = db.get(Message, payload.message_id)
    if message is None or message.conversation_id != conversation_id or message.is_deleted:
        raise AnnotationError("Annotation message was not found.", HTTPStatus.NOT_FOUND)
    if payload.message_version_id is not None:
        version = db.get(MessageVersion, payload.message_version_id)
        if version is None or version.message_id != message.id:
            raise AnnotationError("Annotation version was not found.", HTTPStatus.NOT_FOUND)


def _annotation_create_from_model(annotation: ConversationAnnotation) -> AnnotationContent:
    return AnnotationContent(
        message_id=annotation.message_id,
        message_version_id=annotation.message_version_id,
        annotation_type=annotation.annotation_type,
        color=annotation.color,
        start_block_index=annotation.start_block_index,
        start_offset=annotation.start_offset,
        end_block_index=annotation.end_block_index,
        end_offset=annotation.end_offset,
        quote=annotation.quote,
        prefix=annotation.prefix,
        suffix=annotation.suffix,
        comment_markdown=annotation.comment_markdown,
        anchor_status=annotation.anchor_status,
        metadata=annotation.metadata_ or {},
    )


def _annotation_metadata(db: Session, conversation_id: uuid.UUID, payload: AnnotationContent) -> dict:
    metadata = dict(payload.metadata or {})
    if payload.message_id is None:
        return metadata
    message = db.get(Message, payload.message_id)
    if message is None:
        return metadata
    role_number = db.query(Message.id).filter(
        Message.conversation_id == conversation_id,
        Message.role == message.role,
        Message.is_deleted.is_(False),
        Message.order_key <= message.order_key,
    ).count()
    section = None
    if payload.start_block_index is not None:
        section = db.query(Heading).filter(
            Heading.conversation_id == conversation_id,
            Heading.message_id == message.id,
            Heading.block_index <= payload.start_block_index,
        ).order_by(Heading.block_index.desc()).first()
    metadata.update({
        "message_role": message.role,
        "message_order_key": message.order_key,
        "message_role_number": role_number,
        "section_title": section.text if section else None,
    })
    return metadata


def _validate_notebook_references(
    db: Session, conversation_id: uuid.UUID, blocks: list[NotebookBlock], subject_key: str,
) -> None:
    annotation_ids = {block.annotation_id for block in blocks if block.annotation_id}
    if not annotation_ids:
        return
    valid_count = db.query(ConversationAnnotation.id).filter(
        uuid_members(db, ConversationAnnotation.id, annotation_ids),
        ConversationAnnotation.conversation_id == conversation_id,
        ConversationAnnotation.subject_key == subject_key,
        ConversationAnnotation.is_deleted.is_(False),
    ).count()
    if valid_count != len(annotation_ids):
        raise AnnotationError("Notebook annotation reference was not found.", HTTPStatus.NOT_FOUND)


def _conversation(db: Session, conversation_id: uuid.UUID) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None or conversation.deleted_at is not None:
        raise AnnotationError("Conversation not found.", HTTPStatus.NOT_FOUND)
    return conversation


def _annotation(
    db: Session,
    annotation_id: uuid.UUID,
    subject_key: str = DEFAULT_SUBJECT_KEY,
) -> ConversationAnnotation:
    annotation = db.get(ConversationAnnotation, annotation_id, populate_existing=True)
    if annotation is None or annotation.subject_key != subject_key:
        raise AnnotationError("Annotation not found.", HTTPStatus.NOT_FOUND)
    return annotation


def _touch_conversation(conversation: Conversation) -> None:
    bump_offline_revision(conversation)


def _operation_hash(operation: SyncOperation) -> str:
    raw = json.dumps(operation.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _relocate_quote(
    block_texts: list[str], quote: str, prefix: str, suffix: str
) -> tuple[int, int, int, int] | None:
    if not quote or not block_texts:
        return None
    starts: list[int] = []
    parts: list[str] = []
    cursor = 0
    for index, text in enumerate(block_texts):
        starts.append(cursor)
        parts.append(text)
        cursor += len(text)
        if index < len(block_texts) - 1:
            parts.append("\n")
            cursor += 1
    combined = "".join(parts)
    candidates: list[tuple[int, int]] = []
    offset = combined.find(quote)
    while offset >= 0:
        score = 0
        if prefix and combined[:offset].endswith(prefix):
            score += 2
        if suffix and combined[offset + len(quote):].startswith(suffix):
            score += 2
        candidates.append((score, offset))
        offset = combined.find(quote, offset + 1)
    if not candidates:
        return None
    _, start = max(candidates, key=lambda item: (item[0], -item[1]))
    end = start + len(quote)
    start_block = _block_for_offset(starts, block_texts, start)
    end_block = _block_for_offset(starts, block_texts, max(start, end - 1))
    if start_block is None or end_block is None:
        return None
    return (
        start_block,
        start - starts[start_block],
        end_block,
        min(len(block_texts[end_block]), end - starts[end_block]),
    )


def _block_for_offset(starts: list[int], block_texts: list[str], offset: int) -> int | None:
    for index, start in enumerate(starts):
        if start <= offset <= start + len(block_texts[index]):
            return index
    return None


def _sync_result(
    operation: SyncOperation,
    entity_id: uuid.UUID,
    status: str,
    revision: int,
    conflict_copy_id: uuid.UUID | None = None,
) -> SyncOperationResult:
    return SyncOperationResult(
        operation_id=operation.operation_id,
        entity_type=operation.entity_type,
        entity_id=entity_id,
        status=status,
        revision=revision,
        conflict_copy_id=conflict_copy_id,
    )


def _lock_subject(db: Session, subject_key: str) -> None:
    # The same lock covers online writes, lazy notebook creation and offline
    # batches. It exists before a new entity/receipt row can be SELECTed FOR UPDATE.
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        _advisory_lock(db, f"annotation-subject:{subject_key}")
    lock_subject_account(db, subject_key)


def _advisory_lock(db: Session, key: str) -> None:
    lock_id = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})
