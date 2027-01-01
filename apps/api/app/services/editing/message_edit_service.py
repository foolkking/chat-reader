import uuid
import hashlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from http import HTTPStatus

from sqlalchemy import func
from sqlalchemy.orm import Session, load_only

from app.models.conversation import Conversation
from app.models.attachment import Attachment, AssetObject, MessageVersionAttachment
from app.models.conversation_event import ConversationEvent
from app.models.heading import Heading
from app.services.conversation_revision import bump_offline_revision
from app.models.import_record import utc_now
from app.models.message import Message, STANDALONE_ANSWER
from app.services.canonical.turns import TurnCounter, renumbered_turns
from app.services.exporting.selection_scope import uuid_members
from app.models.message_version import MessageVersion
from app.models.project import Project
from app.models.render_block import RenderBlock
from app.models.search_document import SearchDocument
from app.services.canonical.block_builder import build_basic_render_blocks
from app.services.import_pipeline.canonical_draft import (
    BLOCK_BUILDER_VERSION,
    MARKDOWN_PARSER_VERSION,
    NORMALIZER_VERSION,
    PARSER_VERSION,
    SEARCH_DOCUMENT_VERSION,
    content_hash,
)
from app.services.projects.project_service import add_conversation_to_project, ensure_default_project, place_conversation
from app.services.ownership import LEGACY_OWNERSHIP_SCOPE, OwnershipScope, get_owned
from app.services.search.search_indexer import (
    rebuild_search_and_toc_for_conversation,
)
from app.services.annotations import relocate_annotations_for_new_version
from app.services.editing.conversation_merge_service import (
    copy_conversation_history,
    validate_source_attachment_integrity,
)
from app.services.editing.attachment_reference_rewriter import (
    ASSET_REFERENCE_RE,
    attachment_markdown_ids,
    attachment_source_references,
)
from app.services.assets.scanner import allowed_scan_statuses
from app.services.database.bulk_insert import insert_rows
from app.services.editing.transient_upload_references import find_transient_upload_references
from app.services.editing.errors import MessageEditError

MAX_EDIT_TEXT_LENGTH = 200_000
MESSAGE_ORDER_SCALE = Decimal("1000000")
MESSAGE_ORDER_INTEGER_WIDTH = 18
MergeProgressCallback = Callable[[str, int, int, int], None]


@dataclass(frozen=True)
class MessageEditResult:
    message: Message
    previous_version_id: uuid.UUID | None
    current_version: MessageVersion
    warnings: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class MessageSplitResult:
    original_message: Message
    new_message: Message
    original_version: MessageVersion
    new_version: MessageVersion


@dataclass(frozen=True)
class MessageMergeResult:
    survivor_message: Message
    merged_message_ids: list[uuid.UUID]
    current_version: MessageVersion


@dataclass(frozen=True)
class ConversationTransformResult:
    conversation: Conversation
    message_count: int
    attachment_recovery: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class ConversationSplitGroup:
    message_ids: list[uuid.UUID]
    suggested_title: str


@dataclass(frozen=True)
class MessageVersionDeleteResult:
    message: Message
    deleted_version_id: uuid.UUID
    current_version: MessageVersion
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ConversationAutoCleanResult:
    conversation: Conversation
    scanned_messages: int
    cleaned_messages: int


@dataclass(frozen=True)
class ConversationCreateResult:
    conversation: Conversation
    messages: list[Message]


@dataclass(frozen=True)
class MessageInsertResult:
    conversation: Conversation
    messages: list[Message]


@dataclass(frozen=True)
class MessageDeleteResult:
    message: Message
    was_deleted: bool


def edit_message(
    db: Session,
    message_id: uuid.UUID,
    new_text: str,
    edit_reason: str | None = None,
    base_version_id: uuid.UUID | None = None,
    save_mode: str = "create_version",
    rebuild_derived: bool = True,
    attachment_occurrences=None,
    base_content_hash: str | None = None,
) -> MessageEditResult:
    import time

    timings: dict[str, float] = {}
    base_started = time.perf_counter()
    message = _get_editable_message(db, message_id)
    current_version = _get_current_version(db, message)
    timings["base_version_check_ms"] = round((time.perf_counter() - base_started) * 1000, 3)
    markdown_started = time.perf_counter()
    clean_text = _validate_message_text(db, message.conversation_id, new_text)
    timings["request_validation_ms"] = round((time.perf_counter() - markdown_started) * 1000, 3)

    if base_version_id is not None and current_version.id != base_version_id:
        raise MessageEditError("Base version does not match current version.", HTTPStatus.CONFLICT)
    if base_content_hash is not None and hashlib.sha256(current_version.display_text.encode("utf-8")).hexdigest() != base_content_hash:
        raise MessageEditError("Source changed. Compare the latest version before saving.", 409, code="source_changed")
    if clean_text == current_version.display_text:
        raise MessageEditError("No changes to save.")

    if save_mode not in {"create_version", "replace_current"}:
        raise MessageEditError("Unsupported save mode.")
    if save_mode == "replace_current":
        if base_content_hash is None:
            raise MessageEditError("Reload and compare the source before replacing this version.", 409, code="source_baseline_required")
        if current_version.version_number == 1:
            raise MessageEditError("The initial version cannot be replaced.")
        previous_hash = current_version.content_hash
        version_started = time.perf_counter()
        _replace_version_content(
            db=db,
            message=message,
            version=current_version,
            text=clean_text,
            edit_reason=edit_reason or "replace current version",
            timings=timings,
            attachment_occurrences=attachment_occurrences,
        )
        timings["version_insert_ms"] = round((time.perf_counter() - version_started) * 1000, 3)
        _write_event(
            db=db,
            message=message,
            event_type="message_version_replaced",
            target_version_id=current_version.id,
            created_by="user",
            payload={
                "message_id": str(message.id),
                "version_id": str(current_version.id),
                "version_number": current_version.version_number,
                "previous_content_hash": previous_hash,
                "content_hash": current_version.content_hash,
                "edit_reason": current_version.edit_reason,
            },
        )
        if rebuild_derived:
            _refresh_conversation_stats(db, message.conversation_id)
            rebuild_search_and_toc_for_conversation(db, message.conversation_id, message_ids=[message.id])
        db.flush()
        return MessageEditResult(
            message=message,
            previous_version_id=current_version.id,
            current_version=current_version,
            timings=timings,
        )

    version_started = time.perf_counter()
    new_version = _create_version(
        db=db,
        message=message,
        text=clean_text,
        edit_type="manual_edit",
        edit_reason=edit_reason or "manual edit",
        created_by="user",
        based_on_version_id=current_version.id,
        timings=timings,
        attachment_occurrences=attachment_occurrences,
    )
    timings["version_insert_ms"] = round((time.perf_counter() - version_started) * 1000, 3)
    _write_event(
        db=db,
        message=message,
        event_type="message_edited",
        target_version_id=new_version.id,
        created_by="user",
        payload={
            "message_id": str(message.id),
            "previous_version_id": str(current_version.id),
            "new_version_id": str(new_version.id),
            "previous_version_number": current_version.version_number,
            "new_version_number": new_version.version_number,
            "edit_reason": new_version.edit_reason,
            "content_hash": new_version.content_hash,
        },
    )
    if rebuild_derived:
        _refresh_conversation_stats(db, message.conversation_id)
        rebuild_search_and_toc_for_conversation(db, message.conversation_id, message_ids=[message.id])
    db.flush()
    return MessageEditResult(
        message=message,
        previous_version_id=current_version.id,
        current_version=new_version,
        timings=timings,
    )


def create_system_message_version(
    db: Session,
    *,
    message: Message,
    text: str,
    plain_text: str,
    edit_type: str,
    edit_reason: str,
) -> MessageVersion:
    """Create a version for a deterministic system repair while preserving history."""
    current_version = _get_current_version(db, message)
    return _create_version(
        db=db,
        message=message,
        text=_validate_message_text(db, message.conversation_id, text),
        plain_text=plain_text,
        edit_type=edit_type,
        edit_reason=edit_reason,
        created_by="system",
        based_on_version_id=current_version.id,
    )


def auto_clean_conversation(
    db: Session,
    conversation_id: uuid.UUID,
    progress_callback: MergeProgressCallback | None = None,
) -> ConversationAutoCleanResult:
    conversation = _get_active_conversation(db, conversation_id)
    total = db.query(Message.id).filter(
        Message.conversation_id == conversation_id,
        Message.is_deleted.is_(False),
        Message.role == "assistant",
    ).count()
    if progress_callback:
        progress_callback("preserving_source", 90, total, total)
    return ConversationAutoCleanResult(
        conversation=conversation,
        scanned_messages=total,
        cleaned_messages=0,
    )


def split_message(
    db: Session,
    message_id: uuid.UUID,
    split_offset: int,
    edit_reason: str | None = None,
) -> MessageSplitResult:
    message = _get_editable_message(db, message_id)
    current_version = _get_current_version(db, message)
    text = current_version.display_text
    if split_offset <= 0 or split_offset >= len(text):
        raise MessageEditError("Split offset must be inside the message content.")

    first_text = _validate_message_text(db, message.conversation_id, text[:split_offset])
    second_text = _validate_message_text(db, message.conversation_id, text[split_offset:])
    reason = edit_reason or "split message"
    retained_counts = _verified_transform_reference_counts(db, [message], [current_version])

    original_version = _create_version(
        db=db,
        message=message,
        text=first_text,
        edit_type="split",
        edit_reason=reason,
        created_by="user",
        based_on_version_id=current_version.id,
        retained_missing_counts=retained_counts,
    )
    new_message, new_version = _create_message_with_version(
        db=db,
        conversation_id=message.conversation_id,
        role=message.role,
        author_label=message.author_label,
        text=second_text,
        order_key=f"{message.order_key}.split-{uuid.uuid4().hex[:8]}",
        turn_index=message.turn_index,
        created_at=message.created_at,
        edit_type="split",
        edit_reason=reason,
        created_by="user",
        source_type="split",
        based_on_version_id=current_version.id,
        retained_missing_counts=retained_counts,
    )
    _renumber_conversation(db, message.conversation_id)
    _refresh_conversation_stats(db, message.conversation_id)
    _write_event(
        db=db,
        message=message,
        event_type="message_split",
        target_version_id=original_version.id,
        created_by="user",
        payload={
            "message_id": str(message.id),
            "new_message_id": str(new_message.id),
            "previous_version_id": str(current_version.id),
            "original_version_id": str(original_version.id),
            "new_version_id": str(new_version.id),
            "split_offset": split_offset,
            "edit_reason": reason,
        },
    )
    rebuild_search_and_toc_for_conversation(db, message.conversation_id, message_ids=[message.id, new_message.id])
    db.flush()
    return MessageSplitResult(
        original_message=message,
        new_message=new_message,
        original_version=original_version,
        new_version=new_version,
    )


def merge_messages(
    db: Session,
    message_ids: list[uuid.UUID],
    separator: str = "\n\n",
    edit_reason: str | None = None,
    *,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> MessageMergeResult:
    from app.services.editing.organize_conversation import live_selections, remap_selections
    from app.services.feature_policies import check_merge_count

    if len(message_ids) < 2:
        raise MessageEditError("At least two messages are required for merge.")
    unique_ids = list(dict.fromkeys(message_ids))
    if len(unique_ids) != len(message_ids):
        raise MessageEditError("Duplicate message ids are not allowed.")

    selected = uuid_members(db, Message.id, unique_ids)
    sources = (db.query(Message.conversation_id, func.count(Message.id))
               .join(Conversation, Conversation.id == Message.conversation_id)
               .filter(selected, ownership_scope.predicate(Conversation), Conversation.deleted_at.is_(None))
               .group_by(Message.conversation_id).all())
    if sum(count for _, count in sources) != len(unique_ids):
        raise MessageEditError("Message not found.", HTTPStatus.NOT_FOUND)
    if len(sources) != 1:
        raise MessageEditError("Messages must belong to the same conversation.")
    conversation_id = sources[0][0]
    check_merge_count(db, ownership_scope.owner_user_id, len(unique_ids))

    # Renumbering touches the whole conversation. Follow the same message-first
    # lock order as organize, and fence new live shares before reading membership.
    active = db.query(Message).filter(Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
    locked = (active.with_entities(Message.id).order_by(Message.order_key)
              .with_for_update(of=Message, key_share=True).subquery())
    before_count = db.query(func.count()).select_from(locked).scalar()
    source = db.query(Conversation.id).filter(
        Conversation.id == conversation_id, ownership_scope.predicate(Conversation), Conversation.deleted_at.is_(None),
    ).with_for_update().one_or_none()
    if source is None:
        raise MessageEditError("Conversation not found.", HTTPStatus.NOT_FOUND)
    if active.count() != before_count:
        raise MessageEditError("Conversation changed. Review the selection before merging.", HTTPStatus.CONFLICT)
    ordered_messages = active.filter(selected).order_by(Message.order_key).populate_existing().all()
    if len(ordered_messages) != len(unique_ids):
        raise MessageEditError("Deleted messages cannot be edited.")
    if any(m.role != ordered_messages[0].role for m in ordered_messages):
        raise MessageEditError("Only adjacent messages with the same role can be merged.")
    if active.filter(Message.order_key.between(
        ordered_messages[0].order_key, ordered_messages[-1].order_key,
    )).count() != len(unique_ids):
        raise MessageEditError("Messages must be adjacent to merge.")

    shares = live_selections(db, conversation_id, lock=True)
    keys = {str(mid) for mid in unique_ids} if shares else set()
    for share in shares:
        overlap = keys.intersection(share.selected_message_ids)
        if overlap and overlap != keys:
            raise MessageEditError(
                "A live share includes only part of this group. Adjust or revoke that share before merging.",
                HTTPStatus.CONFLICT, code="MERGE_SHARE_SCOPE_CONFLICT",
            )
    result = _merge_ordered_group(db, ordered_messages, separator, edit_reason or "merge messages")
    if shares:
        remap_selections(shares, {str(m.id): str(ordered_messages[0].id) for m in ordered_messages[1:]})
    _renumber_conversation(db, conversation_id)
    _refresh_conversation_stats(db, conversation_id)
    rebuild_search_and_toc_for_conversation(db, conversation_id, message_ids=unique_ids)
    db.flush()
    return result


def _attachment_order_error() -> MessageEditError:
    return MessageEditError(
        "Combining these messages would change attachment references or their order. "
        "Check for unclosed code fences or conflicting link definitions.",
        HTTPStatus.UNPROCESSABLE_ENTITY,
        code="attachment_integrity_invalid",
    )


def _merge_ordered_group(db, ordered_messages, separator, reason, *, organize=False):
    survivor = ordered_messages[0]
    version_ids = [m.current_version_id for m in ordered_messages if m.current_version_id]
    current = {v.id: v for v in db.query(
        MessageVersion.id, MessageVersion.message_id, MessageVersion.display_text,
    ).filter(uuid_members(db, MessageVersion.id, version_ids)).yield_per(256)}
    versions = []
    for message in ordered_messages:
        version = current.pop(message.current_version_id, None)
        _check_current_version(message, version)
        versions.append(version)
    try:
        validate_source_attachment_integrity(
            db,
            {message.id: message.conversation_id for message in ordered_messages},
            [version.id for version in versions],
        )
    except ValueError as exc:
        raise MessageEditError(
            str(exc),
            HTTPStatus.UNPROCESSABLE_ENTITY,
            code="attachment_integrity_invalid",
        ) from exc
    parts = [version.display_text for version in versions if organize or version.display_text.strip()]
    merged_text = separator.join(parts)
    # A fence or reference definition can cross a message boundary. Even two
    # uses of the same file must still bind at the original source positions.
    expected = []
    offset = 0
    for part in parts:
        expected.extend((offset + ref.start, offset + ref.end, ref.identifier)
                        for ref in attachment_source_references(part))
        offset += len(part) + len(separator)
    if [(ref.start, ref.end, ref.identifier) for ref in attachment_source_references(merged_text)] != expected:
        raise _attachment_order_error()

    # ORM iteration by message/version used to issue one round trip per member.
    links_by_version = {}
    for link in db.query(MessageVersionAttachment).filter(
        uuid_members(db, MessageVersionAttachment.message_version_id, version_ids)
    ).order_by(MessageVersionAttachment.block_index, MessageVersionAttachment.display_order,
               MessageVersionAttachment.occurrence_key):
        links_by_version.setdefault(link.message_version_id, []).append(link)
    attachment_declarations = [link for version in versions for link in links_by_version.get(version.id, ())]
    merged_version = _create_version(
        db=db,
        message=survivor,
        text=merged_text,
        edit_type="merged",
        edit_reason=reason,
        created_by="user",
        based_on_version_id=versions[0].id,
        merged_occurrences=attachment_declarations,
        retained_missing_counts=Counter(link.attachment_id for link in attachment_declarations),
        relocate_existing=not organize,
    )

    deleted_at = utc_now()
    absorbed_ids: list[uuid.UUID] = []
    for absorbed in ordered_messages[1:]:
        absorbed.is_deleted = True
        absorbed.deleted_at = deleted_at
        absorbed.deleted_by = "user"
        absorbed.delete_reason = f"merged into {survivor.id}"
        absorbed_ids.append(absorbed.id)

    from app.services.editing.organize_conversation import move_group_references
    move_group_references(db, ordered_messages, versions, merged_version, include_survivor=organize)
    _write_event(
        db=db,
        message=survivor,
        event_type="message_merged",
        target_version_id=merged_version.id,
        created_by="user",
        payload={
            "survivor_message_id": str(survivor.id),
            "merged_message_ids": [str(message.id) for message in ordered_messages],
            "absorbed_message_ids": [str(message_id) for message_id in absorbed_ids],
            "new_version_id": str(merged_version.id),
            "edit_reason": reason,
        },
    )
    db.flush()
    return MessageMergeResult(
        survivor_message=survivor,
        merged_message_ids=[message.id for message in ordered_messages],
        current_version=merged_version,
    )


def _merge_sources(
    db: Session, ids: list[uuid.UUID], scope: OwnershipScope | None, *, publishing: bool = False,
) -> list[Conversation]:
    """Read only headers. Take short, consistently ordered locks at publication."""
    found = {}
    ordered = sorted(ids)
    for start in range(0, len(ordered), 500):
        batch = ordered[start:start + 500]
        query = db.query(Conversation).options(load_only(
            Conversation.id, Conversation.owner_user_id, Conversation.display_title, Conversation.offline_revision,
        )).filter(
            Conversation.id.in_(batch), Conversation.status == "active", Conversation.deleted_at.is_(None),
        )
        if scope is not None:
            query = query.filter(scope.predicate(Conversation))
        if publishing:
            query = query.with_for_update(read=True)
        for source in query.order_by(Conversation.id).populate_existing():
            found[source.id] = source
    if len(found) != len(ids):
        raise MessageEditError("One or more conversations are no longer available.", HTTPStatus.NOT_FOUND)
    return [found[identity] for identity in ids]


def merge_conversations(
    db: Session,
    conversation_ids: list[uuid.UUID],
    title: str | None = None,
    project_id: uuid.UUID | None = None,
    progress_callback: MergeProgressCallback | None = None,
    *,
    index_progress: Callable[[int], None] | None = None,
    ownership_scope: OwnershipScope | None = None,
) -> ConversationTransformResult:
    if len(conversation_ids) < 2:
        raise MessageEditError("At least two conversations are required for merge.")
    unique_ids = list(dict.fromkeys(conversation_ids))
    if len(unique_ids) != len(conversation_ids):
        raise MessageEditError("Duplicate conversation ids are not allowed.")
    conversations = _merge_sources(db, unique_ids, ownership_scope)
    revisions = [(source.owner_user_id, source.offline_revision) for source in conversations]
    owner_user_ids = {conversation.owner_user_id for conversation in conversations}
    if len(owner_user_ids) != 1:
        raise MessageEditError("Every conversation must belong to the same account.", HTTPStatus.NOT_FOUND)
    if project_id is not None:
        owner = conversations[0].owner_user_id
        destination = db.query(Project).filter(
            Project.id == project_id, Project.owner_user_id == owner, Project.is_archived.is_(False),
        )
        if destination.with_entities(Project.id).scalar() is None:
            raise MessageEditError("Project not found.", HTTPStatus.NOT_FOUND)
    merged_title = (title or " / ".join(conversation.display_title for conversation in conversations[:2])).strip()
    if not merged_title:
        merged_title = "Merged conversation"

    new_conversation = _create_empty_conversation(
        db=db,
        title=merged_title,
        source_type="merged",
        source_profile="merged",
        status="processing",
        owner_user_id=conversations[0].owner_user_id,
    )
    copy_result = copy_conversation_history(
        db,
        target=new_conversation,
        sources=conversations,
        progress_callback=progress_callback,
        index_progress=index_progress,
    )
    copied_count = copy_result.message_count
    if project_id is not None:
        from app.services.navigation_order_lock import lock_navigation_order

        # Follow placement's lock order. The project may have been archived
        # or reassigned while the source history was being copied.
        lock_navigation_order(db.connection(), owner)
        if destination.populate_existing().with_for_update(read=True).one_or_none() is None:
            raise MessageEditError("Project not found.", HTTPStatus.NOT_FOUND)
    _attach_conversation_to_project(db, new_conversation.id, project_id)
    # A source can change between batches. Roll back the whole target instead
    # of publishing a mix of revisions or blocking edits for the entire copy.
    current = _merge_sources(db, unique_ids, ownership_scope, publishing=True)
    if revisions != [(source.owner_user_id, source.offline_revision) for source in current]:
        raise MessageEditError("Merge sources changed. Review the conversations and retry.", HTTPStatus.CONFLICT)
    db.add(
        ConversationEvent(
            id=uuid.uuid4(),
            conversation_id=new_conversation.id,
            event_type="conversation_merged",
            payload={
                "source_conversation_ids": [str(conversation.id) for conversation in conversations],
                "order_policy": "request_order",
                "message_count": copied_count,
                "version_count": copy_result.version_count,
                "block_count": copy_result.block_count,
                "annotation_count": copy_result.annotation_count,
                "heading_count": copy_result.heading_count,
                "attachment_count": copy_result.attachment_count,
                "attachment_recovery": copy_result.attachment_recovery,
            },
            created_by="user",
        )
    )
    now = utc_now()
    for start in range(0, len(unique_ids), 500):
        insert_rows(db, ConversationEvent, [{
            "id": uuid.uuid4(),
            "conversation_id": identity,
            "event_type": "conversation_merged_into",
            "payload": {"target_conversation_id": str(new_conversation.id)},
            "created_at": now,
            "created_by": "user",
        } for identity in unique_ids[start:start + 500]])
    new_conversation.status = "active"
    db.flush()
    return ConversationTransformResult(
        conversation=new_conversation,
        message_count=copied_count,
        attachment_recovery=copy_result.attachment_recovery,
    )


def split_conversation(
    db: Session,
    conversation_id: uuid.UUID,
    start_message_id: uuid.UUID,
    end_message_id: uuid.UUID | None = None,
    title: str | None = None,
    project_id: uuid.UUID | None = None,
) -> ConversationTransformResult:
    source = _get_active_conversation(db, conversation_id)
    selected = _split_range(db, source.id, start_message_id, end_message_id)
    revision = (source.owner_user_id, source.offline_revision, source.status)
    split_title = (title or f"{source.display_title} split").strip()
    new_conversation = _create_empty_conversation(
        db=db,
        title=split_title,
        source_type="split",
        source_profile="split",
        owner_user_id=source.owner_user_id,
    )
    copied_count = _copy_split_history(db, new_conversation, source, selected, "conversation_split")
    _attach_conversation_to_project(db, new_conversation.id, project_id)
    _validate_split_revision(db, source.id, revision)
    db.add(
        ConversationEvent(
            id=uuid.uuid4(),
            conversation_id=source.id,
            event_type="conversation_split",
            payload={
                "target_conversation_id": str(new_conversation.id),
                "start_message_id": str(start_message_id),
                "end_message_id": str(end_message_id) if end_message_id else None,
                "message_count": copied_count,
            },
            created_by="user",
        )
    )
    db.add(
        ConversationEvent(
            id=uuid.uuid4(),
            conversation_id=new_conversation.id,
            event_type="conversation_created_from_split",
            payload={"source_conversation_id": str(source.id), "message_count": copied_count},
            created_by="user",
        )
    )
    db.flush()
    return ConversationTransformResult(conversation=new_conversation, message_count=copied_count)


def _split_range(db, cid, start, end):
    selected = db.query(Message.id, Message.order_key).filter(
        Message.conversation_id == cid, Message.is_deleted.is_(False))
    anchors = dict(selected.filter(Message.id.in_([start, end] if end else [start])).all())
    if start not in anchors or (end and end not in anchors):
        raise MessageEditError("Message not found in conversation.", HTTPStatus.NOT_FOUND)
    rows = selected.filter(Message.order_key >= anchors[start])
    if end:
        rows = rows.filter(Message.order_key <= anchors[end])
    result = [row.id for row in rows.order_by(Message.order_key, Message.created_in_system_at, Message.id).yield_per(256)]
    if not result:
        raise MessageEditError("Start message must come before end message.")
    return result


def _validate_split_revision(db, cid, revision):
    current = db.query(Conversation.owner_user_id, Conversation.offline_revision, Conversation.status).filter(
        Conversation.id == cid, Conversation.deleted_at.is_(None), Conversation.status != "deleted",
    ).with_for_update(read=True).one_or_none()
    if current is None or tuple(current) != revision:
        raise MessageEditError("Split source changed. Review the selection and retry.", HTTPStatus.CONFLICT,
                               code="SPLIT_SOURCE_CHANGED")


def _copy_split_history(db, target, source, message_ids, operation, *, progress=None, indexed=None):
    try:
        return copy_conversation_history(
            db, target=target, sources=[source], selected_ids=message_ids, operation=operation,
            progress_callback=progress, index_progress=indexed,
        ).message_count
    except MessageEditError:
        raise
    except ValueError as exc:
        raise MessageEditError("Unable to verify the selected message history.", 422,
                               code="SPLIT_HISTORY_INVALID") from exc


def plan_conversation_split(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    mode: str,
    start_message_id: uuid.UUID | None = None,
    end_message_id: uuid.UUID | None = None,
    boundary_message_id: uuid.UUID | None = None,
    message_ids: list[uuid.UUID] | None = None,
) -> list[ConversationSplitGroup]:
    source = _get_active_conversation(db, conversation_id)
    if mode == "range_copy":
        if start_message_id is None:
            raise MessageEditError("A range start message is required.")
        selected = _split_range(db, source.id, start_message_id, end_message_id)
        return [ConversationSplitGroup(selected, f"{source.display_title} excerpt")]
    # The preview response needs the ordered keys, never a graph of ORM objects.
    keys = db.query(Message.id).filter(Message.conversation_id == source.id, Message.is_deleted.is_(False))
    if mode == "discrete_copy" and message_ids:
        keys = keys.filter(uuid_members(db, Message.id, message_ids))
    messages = [mid for mid, in keys.order_by(Message.order_key, Message.created_in_system_at, Message.id).yield_per(256)]
    if not messages and mode == "discrete_copy" and message_ids:
        raise MessageEditError("Every selected message must belong to the conversation.")
    if not messages:
        raise MessageEditError("Conversation has no messages.")
    if mode == "boundary_copy":
        if boundary_message_id is None:
            raise MessageEditError("A boundary message is required.")
        try:
            boundary_index = messages.index(boundary_message_id)
        except ValueError as exc:
            raise MessageEditError("Message not found in conversation.", HTTPStatus.NOT_FOUND) from exc
        if boundary_index >= len(messages) - 1:
            raise MessageEditError("The boundary must leave messages on both sides.")
        return [
            ConversationSplitGroup(messages[: boundary_index + 1], f"{source.display_title} part 1"),
            ConversationSplitGroup(messages[boundary_index + 1 :], f"{source.display_title} part 2"),
        ]
    if mode == "discrete_copy":
        requested = message_ids or []
        if not requested:
            raise MessageEditError("At least one message must be selected.")
        if len(set(requested)) != len(requested):
            raise MessageEditError("Duplicate message ids are not allowed.")
        requested_set = set(requested)
        selected = [identity for identity in messages if identity in requested_set]
        if len(selected) != len(requested):
            raise MessageEditError("Every selected message must belong to the conversation.")
        return [ConversationSplitGroup(selected, f"{source.display_title} selection")]
    raise MessageEditError("Unsupported conversation split mode.")


def execute_conversation_split(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    mode: str,
    groups: list[ConversationSplitGroup],
    titles: list[str] | None = None,
    project_id: uuid.UUID | None = None,
    progress_callback=None,
) -> list[ConversationTransformResult]:
    source = _get_active_conversation(db, conversation_id)
    revision = (source.owner_user_id, source.offline_revision, source.status)
    requested_titles = titles or []
    results: list[ConversationTransformResult] = []
    total = sum(len(group.message_ids) for group in groups)
    completed = 0
    for index, group in enumerate(groups):
        title = (requested_titles[index] if index < len(requested_titles) else group.suggested_title).strip()
        if not title:
            raise MessageEditError("Conversation title cannot be empty.")
        target = _create_empty_conversation(
            db=db,
            title=title,
            source_type="split",
            source_profile=mode,
            owner_user_id=source.owner_user_id,
        )
        def report(phase, percent, processed, size, details=None):
            if progress_callback:
                fraction = (completed + percent * size / 100) / max(total, 1)
                progress_callback(phase, 5 + round(93 * fraction), completed + processed, total, details)

        def indexed(count):
            size = len(group.message_ids)
            report("search", 88, size, size, {"indexed_documents": count})

        copied_count = _copy_split_history(db, target, source, group.message_ids, f"conversation_{mode}",
                                           progress=report, indexed=indexed)
        completed += copied_count
        db.add(ConversationEvent(
            id=uuid.uuid4(),
            conversation_id=target.id,
            event_type="conversation_created_from_split",
            payload={"source_conversation_id": str(source.id), "mode": mode, "message_count": copied_count},
            created_by="user",
        ))
        results.append(ConversationTransformResult(target, copied_count))
    # Placement takes the account's navigation lock. Do not hold it while
    # copying the second half of a boundary split. Revalidate the destination
    # under the same lock order as other navigation writes.
    if project_id is not None:
        from app.services.navigation_order_lock import lock_navigation_order
        lock_navigation_order(db.connection(), revision[0])
        destination = db.query(Project.id).filter(
            Project.id == project_id, Project.owner_user_id == revision[0], Project.is_archived.is_(False),
        ).with_for_update(read=True).one_or_none()
        if destination is None:
            raise MessageEditError("Split destination unavailable.", HTTPStatus.NOT_FOUND,
                                   code="SPLIT_DESTINATION_CHANGED")
    for result in results:
        _attach_conversation_to_project(db, result.conversation.id, project_id)
    _validate_split_revision(db, source.id, revision)
    db.add(ConversationEvent(
        id=uuid.uuid4(),
        conversation_id=source.id,
        event_type="conversation_split",
        payload={
            "mode": mode,
            "target_conversation_ids": [str(result.conversation.id) for result in results],
            "message_counts": [result.message_count for result in results],
        },
        created_by="user",
    ))
    db.flush()
    return results


def list_message_versions(db: Session, message_id: uuid.UUID) -> list[MessageVersion]:
    message = db.get(Message, message_id)
    if message is None:
        raise MessageEditError("Message not found.", HTTPStatus.NOT_FOUND)
    return (
        db.query(MessageVersion)
        .filter(MessageVersion.message_id == message_id)
        .order_by(MessageVersion.version_number.desc())
        .all()
    )


def select_message_version(db: Session, message_id: uuid.UUID, version_id: uuid.UUID) -> MessageEditResult:
    message = _get_editable_message(db, message_id)
    _lock_unchanged_message(db, message)
    current = _get_current_version(db, message)
    selected = db.get(MessageVersion, version_id)
    if selected is None or selected.message_id != message.id:
        raise MessageEditError("Message version not found.", HTTPStatus.NOT_FOUND)
    if selected.id == current.id:
        return MessageEditResult(message, current.id, current)
    message.current_version_id = selected.id
    _sync_message_from_version(db, message, selected)
    relocate_annotations_for_new_version(
        db,
        message=message,
        version=selected,
        block_texts=[block.plain_text or "" for block in _version_blocks(db, selected.id)],
    )
    _write_event(
        db=db,
        message=message,
        event_type="message_version_selected",
        target_version_id=selected.id,
        created_by="user",
        payload={"previous_version_id": str(current.id), "selected_version_id": str(selected.id)},
    )
    _touch_conversation_after_version_mutation(db, message.conversation_id, bump_revision=False)
    db.flush()
    return MessageEditResult(message, current.id, selected)


def delete_message_version(db: Session, message_id: uuid.UUID, version_id: uuid.UUID) -> MessageVersionDeleteResult:
    message = _get_editable_message(db, message_id)
    _lock_unchanged_message(db, message)
    target = db.get(MessageVersion, version_id)
    if target is None or target.message_id != message.id:
        raise MessageEditError("Message version not found.", HTTPStatus.NOT_FOUND)
    if target.version_number == 1:
        raise MessageEditError("The initial version cannot be deleted.")
    warnings: list[str] = []
    current = _get_current_version(db, message)
    deleting_current = current.id == target.id
    if current.id == target.id:
        fallback = (
            db.query(MessageVersion)
            .filter(MessageVersion.message_id == message.id, MessageVersion.version_number < target.version_number)
            .order_by(MessageVersion.version_number.desc())
            .first()
        )
        if fallback is None:
            raise MessageEditError("No earlier version is available.")
        message.current_version_id = fallback.id
        _sync_message_from_version(db, message, fallback)
        current = fallback
    relocate_annotations_for_new_version(
        db,
        message=message,
        version=current,
        block_texts=[block.plain_text or "" for block in _version_blocks(db, current.id)],
    )
    db.query(MessageVersion).filter(MessageVersion.based_on_version_id == target.id).update(
        {MessageVersion.based_on_version_id: None}, synchronize_session=False
    )
    db.query(Heading).filter(Heading.message_version_id == target.id).delete(synchronize_session=False)
    db.query(SearchDocument).filter(SearchDocument.message_version_id == target.id).delete(synchronize_session=False)
    _write_event(
        db=db,
        message=message,
        event_type="message_version_deleted",
        target_version_id=None,
        created_by="user",
        payload={
            "deleted_version_id": str(target.id),
            "deleted_version_number": target.version_number,
            "selected_version_id": str(current.id),
        },
    )
    deleted_id = target.id
    db.delete(target)
    _touch_conversation_after_version_mutation(
        db,
        message.conversation_id,
        bump_revision=not deleting_current,
    )
    db.flush()
    return MessageVersionDeleteResult(message, deleted_id, current, warnings)


def restore_message_version(
    db: Session,
    message_id: uuid.UUID,
    version_id: uuid.UUID,
    edit_reason: str | None = None,
) -> MessageEditResult:
    message = _get_editable_message(db, message_id)
    current_version = _get_current_version(db, message)
    restore_source = db.get(MessageVersion, version_id)
    if restore_source is None or restore_source.message_id != message.id:
        raise MessageEditError("Message version not found.", HTTPStatus.NOT_FOUND)
    if restore_source.id == current_version.id:
        raise MessageEditError("Version is already current.")

    reason = edit_reason or f"restore version {restore_source.version_number}"
    new_version = _create_version(
        db=db,
        message=message,
        text=restore_source.display_text,
        edit_type="restore",
        edit_reason=reason,
        created_by="user",
        based_on_version_id=restore_source.id,
        plain_text=restore_source.plain_text,
    )
    _write_event(
        db=db,
        message=message,
        event_type="message_version_restored",
        target_version_id=new_version.id,
        created_by="user",
        payload={
            "message_id": str(message.id),
            "restored_from_version_id": str(restore_source.id),
            "restored_from_version_number": restore_source.version_number,
            "previous_version_id": str(current_version.id),
            "previous_version_number": current_version.version_number,
            "new_version_id": str(new_version.id),
            "new_version_number": new_version.version_number,
            "edit_reason": reason,
        },
    )
    _refresh_conversation_stats(db, message.conversation_id)
    rebuild_search_and_toc_for_conversation(db, message.conversation_id, message_ids=[message.id])
    db.flush()
    return MessageEditResult(
        message=message,
        previous_version_id=current_version.id,
        current_version=new_version,
    )


def _get_editable_message(db: Session, message_id: uuid.UUID) -> Message:
    message = db.get(Message, message_id)
    if message is None:
        raise MessageEditError("Message not found.", HTTPStatus.NOT_FOUND)
    if message.is_deleted:
        raise MessageEditError("Deleted messages cannot be edited.")
    return message


def _get_current_version(db: Session, message: Message) -> MessageVersion:
    version = db.get(MessageVersion, message.current_version_id) if message.current_version_id else None
    _check_current_version(message, version)
    return version


def _check_current_version(message: Message, version) -> None:
    if message.current_version_id is None:
        raise MessageEditError("Message has no current version.")
    if version is None:
        raise MessageEditError("Current message version not found.", HTTPStatus.NOT_FOUND)
    if version.message_id != message.id:
        raise MessageEditError("Message version changed. Reload the conversation.", HTTPStatus.CONFLICT)


def _validate_message_text(db: Session, conversation_id: uuid.UUID, text: str) -> str:
    from app.services.feature_policies import scoped_policy
    conversation = db.get(Conversation, conversation_id)
    maximum = scoped_policy(db, conversation.owner_user_id)["message_edit_chars"]
    return _validate_text(text, maximum=maximum)


def _validate_text(text: str, *, maximum: int = MAX_EDIT_TEXT_LENGTH) -> str:
    # Whitespace may be Markdown/code content. Validate without rewriting source
    # so saved text, dirty comparisons and upload-error line numbers agree.
    if not text.strip():
        raise MessageEditError("Message content cannot be empty.")
    if maximum and len(text) > maximum:
        raise MessageEditError("Message content is too large.")
    _ensure_no_transient_upload_references(text)
    return text


def _ensure_no_transient_upload_references(text: str) -> None:
    references = find_transient_upload_references(text)
    if not references:
        return
    line_number = references[0].line_number
    raise MessageEditError(
        f"Line {line_number} contains an unresolved attachment upload.",
        HTTPStatus.UNPROCESSABLE_ENTITY,
        code="transient_upload_reference",
        line_number=line_number,
    )


def _version_blocks(db: Session, version_id: uuid.UUID) -> list[RenderBlock]:
    return (
        db.query(RenderBlock)
        .filter(RenderBlock.message_version_id == version_id)
        .order_by(RenderBlock.block_index.asc())
        .all()
    )


def _sync_message_from_version(
    db: Session,
    message: Message,
    version: MessageVersion,
    *,
    block_count: int | None = None,
) -> None:
    _ensure_no_transient_upload_references(version.display_text)
    blocks = _version_blocks(db, version.id) if block_count is None else []
    message.content_hash = version.content_hash
    message.block_count = block_count if block_count is not None else len(blocks)
    message.char_count = len(version.display_text)
    message.is_heavy = len(version.display_text) > 12000 or message.block_count > 80
    conversation = db.get(Conversation, message.conversation_id)
    if conversation is not None:
        bump_offline_revision(conversation)


def _replace_version_content(
    db: Session,
    *,
    message: Message,
    version: MessageVersion,
    text: str,
    edit_reason: str,
    timings: dict[str, float] | None = None,
    attachment_occurrences=None,
) -> None:
    import time
    _lock_unchanged_message(db, message)
    _ensure_no_transient_upload_references(text)
    parse_started = time.perf_counter()
    block_drafts = build_basic_render_blocks(text)
    if timings is not None:
        timings["markdown_parse_ms"] = round((time.perf_counter() - parse_started) * 1000, 3)
    render_started = time.perf_counter()
    db.query(RenderBlock).filter(RenderBlock.message_version_id == version.id).delete(synchronize_session=False)
    version.plain_text = text
    version.display_text = text
    # Match canonical imports. RenderBlock is written in this transaction,
    # including for historical versions, and owns the render projection.
    version.blocks = []
    version.edit_type = "manual_replace"
    version.edit_reason = edit_reason
    version.content_hash = content_hash(text, message.role)
    version.normalizer_version = NORMALIZER_VERSION
    version.markdown_parser_version = MARKDOWN_PARSER_VERSION
    version.block_builder_version = BLOCK_BUILDER_VERSION
    version.search_document_version = SEARCH_DOCUMENT_VERSION
    insert_rows(db, RenderBlock, _render_block_rows(version.id, block_drafts))
    if timings is not None:
        timings["render_block_ms"] = round((time.perf_counter() - render_started) * 1000, 3)
    occurrence_started = time.perf_counter()
    _sync_version_attachment_links(
        db,
        version.id,
        block_drafts,
        source_text=text,
        replace_existing=True,
        timings=timings,
        occurrence_declarations=attachment_occurrences,
    )
    if timings is not None:
        timings["occurrence_insert_ms"] = round((time.perf_counter() - occurrence_started) * 1000, 3)
    db.flush()
    relocate_annotations_for_new_version(
        db,
        message=message,
        version=version,
        block_texts=[block.plain_text for block in block_drafts],
    )
    _sync_message_from_version(db, message, version, block_count=len(block_drafts))


def _create_version(
    db: Session,
    message: Message,
    text: str,
    edit_type: str,
    edit_reason: str,
    created_by: str,
    based_on_version_id: uuid.UUID | None,
    plain_text: str | None = None,
    timings: dict[str, float] | None = None,
    attachment_occurrences=None,
    retained_missing_counts: dict[uuid.UUID, int] | None = None,
    relocate_existing: bool = True,
    merged_occurrences: list[MessageVersionAttachment] | None = None,
) -> MessageVersion:
    _lock_unchanged_message(db, message)
    return _persist_version(
        db, message, text, edit_type, edit_reason, created_by, based_on_version_id,
        version_number=_next_version_number(db, message.id),
        plain_text=plain_text,
        timings=timings,
        attachment_occurrences=attachment_occurrences,
        retained_missing_counts=retained_missing_counts,
        relocate_existing=relocate_existing,
        merged_occurrences=merged_occurrences,
    )


def _persist_version(
    db: Session,
    message: Message,
    text: str,
    edit_type: str,
    edit_reason: str,
    created_by: str,
    based_on_version_id: uuid.UUID | None,
    *,
    version_number: int,
    relocate_existing: bool,
    plain_text: str | None = None,
    timings: dict[str, float] | None = None,
    attachment_occurrences=None,
    retained_missing_counts: dict[uuid.UUID, int] | None = None,
    merged_occurrences: list[MessageVersionAttachment] | None = None,
) -> MessageVersion:
    """Write the projection for a row just inserted or locked by this transaction."""
    import time
    _ensure_no_transient_upload_references(text)
    parse_started = time.perf_counter()
    plain = plain_text if plain_text is not None else text
    block_drafts = build_basic_render_blocks(text)
    if timings is not None:
        timings["markdown_parse_ms"] = round((time.perf_counter() - parse_started) * 1000, 3)
    new_hash = content_hash(text, message.role)
    version = MessageVersion(
        id=uuid.uuid4(),
        message_id=message.id,
        version_number=version_number,
        plain_text=plain,
        display_text=text,
        # The legacy paired-export repair also exposes a self-contained
        # version snapshot. Build it from the same parse as RenderBlock.
        # All normal edits and attachment repairs keep a single projection.
        blocks=[
            {"block_index": index, "block_type": block.block_type, "plain_text": block.plain_text,
             "data": block.data, "char_count": block.char_count}
            for index, block in enumerate(block_drafts)
        ] if created_by == "system" and edit_type == "import_markdown_repair" else [],
        edit_type=edit_type,
        edit_reason=edit_reason,
        created_by=created_by,
        based_on_version_id=based_on_version_id,
        content_hash=new_hash,
        normalizer_version=NORMALIZER_VERSION,
        markdown_parser_version=MARKDOWN_PARSER_VERSION,
        block_builder_version=BLOCK_BUILDER_VERSION,
        search_document_version=SEARCH_DOCUMENT_VERSION,
    )
    db.add(version)
    db.flush()

    render_started = time.perf_counter()
    insert_rows(db, RenderBlock, _render_block_rows(version.id, block_drafts))

    if timings is not None:
        timings["render_block_ms"] = round((time.perf_counter() - render_started) * 1000, 3)
    occurrence_started = time.perf_counter()
    _sync_version_attachment_links(
        db,
        version.id,
        block_drafts,
        source_text=text,
        replace_existing=False,
        timings=timings,
        occurrence_declarations=attachment_occurrences,
        retained_missing_counts=retained_missing_counts,
        merged_occurrences=merged_occurrences,
    )
    if timings is not None:
        timings["occurrence_insert_ms"] = round((time.perf_counter() - occurrence_started) * 1000, 3)

    if relocate_existing:
        relocate_annotations_for_new_version(
            db, message=message, version=version, block_texts=[block.plain_text for block in block_drafts],
        )
    message.current_version_id = version.id
    message.content_hash = new_hash
    message.block_count = len(block_drafts)
    message.char_count = len(text)
    message.is_heavy = len(text) > 12000 or len(block_drafts) > 80
    conversation = db.get(Conversation, message.conversation_id)
    if conversation is not None:
        bump_offline_revision(conversation)
    db.flush()
    return version


def _lock_unchanged_message(db: Session, message: Message) -> None:
    """Serialize source writes without mistaking lineage for the current base."""
    source = db.get(MessageVersion, message.current_version_id) if message.current_version_id else None
    if source is not None and source.message_id != message.id:
        raise MessageEditError("Message version changed. Reload the conversation.", HTTPStatus.CONFLICT)
    expected = (message.current_version_id, message.content_hash, message.is_deleted, source.display_text if source else None)
    with db.no_autoflush:
        current = db.query(Message.current_version_id, Message.content_hash, Message.is_deleted, MessageVersion.display_text).outerjoin(
            MessageVersion, MessageVersion.id == Message.current_version_id
        ).filter(
            Message.id == message.id
        # NO KEY UPDATE still serializes source writers, while allowing the
        # search rebuild's FK KEY SHARE checks on other messages to proceed.
        ).with_for_update(of=Message, key_share=True).one_or_none()
    if current is None or tuple(current) != expected or current.is_deleted:
        raise MessageEditError("Source changed while saving. Reload before trying again.", HTTPStatus.CONFLICT)


def _sync_version_attachment_links(
    db: Session,
    version_id: uuid.UUID,
    block_drafts,
    *,
    source_text: str,
    replace_existing: bool,
    timings: dict[str, float] | None = None,
    occurrence_declarations=None,
    retained_missing_counts: dict[uuid.UUID, int] | None = None,
    merged_occurrences: list[MessageVersionAttachment] | None = None,
) -> None:
    import time
    version = db.get(MessageVersion, version_id)
    message = db.get(Message, version.message_id)
    previous_links = []
    if message.current_version_id is not None:
        previous_links = db.query(MessageVersionAttachment).filter(
            MessageVersionAttachment.message_version_id == message.current_version_id,
        ).order_by(MessageVersionAttachment.display_order).all()
    previous_counts = Counter(link.attachment_id for link in previous_links)
    if replace_existing:
        db.query(MessageVersionAttachment).filter(
            MessageVersionAttachment.message_version_id == version_id
        ).delete(synchronize_session=False)
    references: list[tuple[int, uuid.UUID, object]] = []
    source_references = attachment_source_references(source_text)
    for index, block in enumerate(block_drafts):
        # Attachment URLs may be standalone image/file blocks or inline inside
        # a paragraph. Keep one row per URL occurrence, including repeated URLs
        # in a single block; code blocks are intentionally treated as code.
        ids: list[uuid.UUID] = []
        if block.source_start is not None and block.source_end is not None:
            for ref in source_references:
                if block.source_start <= ref.start < block.source_end:
                    try:
                        ids.append(uuid.UUID(ref.identifier))
                    except ValueError as exc:
                        raise MessageEditError("Invalid attachment identity.", 422, code="attachment_reference_invalid", line_number=ref.line_number) from exc
        elif block.block_type in {"image", "attachment"} and isinstance(block.data, dict):
            raw_id = str(block.data.get("attachmentId") or "")
            try:
                ids.append(uuid.UUID(raw_id))
            except ValueError as exc:
                line_number = _attachment_reference_line(source_text, raw_id)
                raise MessageEditError(f"Line {line_number} contains an invalid attachment reference.", 422) from exc
        elif block.block_type != "code" and isinstance(block.plain_text, str):
            ids.extend(uuid.UUID(ref.identifier) for ref in attachment_source_references(block.plain_text)
                       if ASSET_REFERENCE_RE.fullmatch(f"cr-asset://{ref.identifier}"))
        for attachment_id in ids:
            references.append((index, attachment_id, block))
    # Compare the actual render projection, including duplicates and the
    # empty case, before accepting a merge or granting attachment access.
    if merged_occurrences is not None and (
        [link.attachment_id for link in merged_occurrences] != [aid for _, aid, _ in references]
    ):
        raise _attachment_order_error()
    # Every attachment URL in canonical source must be represented by a
    # rendered attachment block/occurrence.  Previously inline or malformed
    # references could be silently dropped during merge, leaving the files in
    # storage but unusable from Reader/Files. Fail closed instead.
    text_attachment_ids = {uuid.UUID(ref.identifier) for ref in source_references
                           if ASSET_REFERENCE_RE.fullmatch(f"cr-asset://{ref.identifier}")}
    block_attachment_ids = {attachment_id for _index, attachment_id, _block in references}
    missing_block_ids = text_attachment_ids - block_attachment_ids
    if missing_block_ids:
        missing_id = next(iter(missing_block_ids))
        line_number = _attachment_reference_line(source_text, str(missing_id))
        raise MessageEditError(
            f"Line {line_number} contains an attachment reference that could not be mapped to a rendered block.",
            422,
            code="attachment_reference_unmapped",
            line_number=line_number,
        )
    if not references:
        if timings is not None:
            timings["attachment_validation_ms"] = 0.0
        return
    attachment_ids = {item[1] for item in references}
    validation_started = time.perf_counter()
    available_rows = (
        db.query(Attachment, AssetObject)
        .join(AssetObject, AssetObject.id == Attachment.asset_object_id)
        .filter(
            uuid_members(db, Attachment.id, attachment_ids),
            Attachment.conversation_id == db.query(Message.conversation_id).join(
                MessageVersion, MessageVersion.message_id == Message.id
            ).filter(MessageVersion.id == version_id).scalar_subquery(),
            Attachment.deleted_at.is_(None),
            Attachment.resolution_status == "resolved",
            Attachment.status.in_(("available", "detached")),
            Attachment.scan_status.in_(allowed_scan_statuses()),
            AssetObject.status == "available",
            AssetObject.deleted_at.is_(None),
            AssetObject.storage_deleted_at.is_(None),
            AssetObject.scan_status.in_(allowed_scan_statuses()),
        )
        .order_by(Attachment.id)
        .with_for_update(of=Attachment, key_share=True)
        .all()
    )
    available = {attachment.id for attachment, _ in available_rows}
    # Retaining an already-owned missing reference is not granting file access.
    # Do not allow new missing references, additional copies, foreign owners,
    # deleted metadata or quarantined objects through this compatibility path.
    requested_counts = Counter(item[1] for item in references)
    retained_missing = {
        row.id for row in db.query(Attachment).filter(
            uuid_members(db, Attachment.id, attachment_ids - available),
            Attachment.conversation_id == message.conversation_id,
            Attachment.deleted_at.is_(None),
            Attachment.resolution_status == "missing",
            Attachment.status == "missing",
            Attachment.asset_object_id.is_(None),
        )
        if requested_counts[row.id] <= (
            retained_missing_counts.get(row.id, 0) if retained_missing_counts is not None else previous_counts[row.id]
        )
    }
    available |= retained_missing
    if available != attachment_ids:
        unavailable_id = next(iter(attachment_ids - available))
        line_number = _attachment_reference_line(source_text, str(unavailable_id))
        raise MessageEditError(
            f"Line {line_number} references an unavailable attachment or an attachment from another conversation.",
            422,
            code="attachment_unavailable",
            line_number=line_number,
        )
    for attachment, _asset in available_rows:
        attachment.status = "available"
    if timings is not None:
        timings["attachment_validation_ms"] = round((time.perf_counter() - validation_started) * 1000, 3)
    rows: list[dict] = []
    if merged_occurrences is not None:
        # Keys are scoped to a version. Retain the first use of each key and
        # give later collisions a fresh identity without editing the originals.
        used_keys = set()
        for ordinal, (link, (block_index, _, _)) in enumerate(zip(merged_occurrences, references, strict=True)):
            key = link.occurrence_key
            if key in used_keys:
                key = uuid.uuid4().hex
            used_keys.add(key)
            rows.append({
                "id": uuid.uuid4(), "message_version_id": version_id, "attachment_id": link.attachment_id,
                "occurrence_key": key, "display_order": ordinal, "block_index": block_index,
                "placement": link.placement, "relation_type": link.relation_type,
                "display_mode": link.display_mode, "alt_text": link.alt_text, "caption": link.caption,
            })
        insert_rows(db, MessageVersionAttachment, rows)
        return
    declaration_queues: dict[uuid.UUID, list] = {}
    previous_keys: dict[uuid.UUID, list[str]] = {}
    for link in previous_links:
        previous_keys.setdefault(link.attachment_id, []).append(link.occurrence_key)
    for declaration in occurrence_declarations or []:
        declaration_queues.setdefault(declaration.attachment_id, []).append(declaration)
    for ordinal, (block_index, attachment_id, block) in enumerate(references):
        data = block.data
        declaration = declaration_queues.get(attachment_id, []).pop(0) if declaration_queues.get(attachment_id) else None
        previous_key = previous_keys[attachment_id].pop(0) if previous_keys.get(attachment_id) else None
        display_order = declaration.display_order if declaration is not None else ordinal
        rows.append({
            "id": uuid.uuid4(),
            "message_version_id": version_id,
            "attachment_id": attachment_id,
            "occurrence_key": str(
                declaration.occurrence_key
                if declaration is not None
                else data.get("occurrenceKey") or previous_key or f"block-{block_index}-{uuid.uuid4().hex[:8]}"
            )[:255],
            "placement": str(declaration.placement if declaration is not None else data.get("placement") or "inline")[:50],
            "relation_type": str(data.get("relationType") or ("inline" if block.block_type == "image" else "file")),
            "display_order": display_order,
            "block_index": block_index,
            "display_mode": str(data.get("displayMode") or ("inline" if block.block_type == "image" else "card")),
            "alt_text": (
                declaration.alt_text
                if declaration is not None and declaration.alt_text is not None
                else str(data.get("alt") or "") or None
            ),
            "caption": str(data.get("caption") or "") or None,
        })
    insert_rows(db, MessageVersionAttachment, rows)


def _render_block_rows(version_id: uuid.UUID, block_drafts) -> list[dict]:
    return [
        {
            "id": uuid.uuid4(),
            "message_version_id": version_id,
            "block_index": index,
            "block_type": block.block_type,
            "plain_text": block.plain_text,
            "data": block.data,
            "char_count": block.char_count,
            "collapsed_by_default": block.collapsed_by_default,
            "render_priority": block.render_priority,
        }
        for index, block in enumerate(block_drafts)
    ]


def _attachment_reference_line(source_text: str, attachment_id: str) -> int:
    return next(
        (ref.line_number for ref in attachment_source_references(source_text)
         if ref.identifier.lower() == attachment_id.lower()),
        1,
    )


def _attachment_reference_ids_outside_code(source_text: str) -> set[uuid.UUID]:
    """Compatibility helper; use the same semantics as editing and copying."""
    return attachment_markdown_ids(source_text)


def _create_message_with_version(
    db: Session,
    conversation_id: uuid.UUID,
    role: str,
    text: str,
    order_key: str,
    turn_index: int | None,
    created_at,
    edit_type: str,
    edit_reason: str,
    created_by: str,
    source_type: str,
    based_on_version_id: uuid.UUID | None,
    retained_missing_counts: dict[uuid.UUID, int] | None = None,
    author_label: str | None = None,
) -> tuple[Message, MessageVersion]:
    clean_text = _validate_message_text(db, conversation_id, text)
    new_hash = content_hash(clean_text, role)
    message = Message(
        id=uuid.uuid4(),
        conversation_id=conversation_id,
        role=role,
        author_label=author_label,
        order_key=order_key,
        turn_index=turn_index,
        created_at=created_at,
        created_by=created_by,
        source_type=source_type,
        content_hash=new_hash,
    )
    db.add(message)
    db.flush()
    # This UUID was inserted above. A split may have lineage in a different
    # message, but no version or annotation can predate this new row.
    version = _persist_version(
        db=db,
        message=message,
        text=clean_text,
        version_number=1,
        relocate_existing=False,
        edit_type=edit_type,
        edit_reason=edit_reason,
        created_by=created_by,
        based_on_version_id=based_on_version_id,
        retained_missing_counts=retained_missing_counts,
    )
    return message, version


def _active_messages(db: Session, conversation_id: uuid.UUID) -> list[Message]:
    return (
        db.query(Message)
        .filter(Message.conversation_id == conversation_id, Message.is_deleted.is_(False))
        .order_by(Message.order_key.asc())
        .all()
    )


def _message_index(messages: list[Message], message_id: uuid.UUID | None) -> int:
    for index, message in enumerate(messages):
        if message.id == message_id:
            return index
    raise MessageEditError("Message not found in conversation.", HTTPStatus.NOT_FOUND)


def _renumber_conversation(db: Session, conversation_id: uuid.UUID) -> None:
    all_messages = (
        db.query(Message)
        .filter(Message.conversation_id == conversation_id)
        .order_by(Message.order_key.asc(), Message.created_in_system_at.asc())
        .all()
    )
    for index, message in enumerate(all_messages):
        message.order_key = f"__tmp_{index:06d}_{message.id.hex[:8]}"
    db.flush()

    active = [message for message in all_messages if not message.is_deleted]
    for index, (message, turn_index) in enumerate(zip(active, renumbered_turns(active), strict=True), start=1):
        message.order_key = f"{index:06d}"
        message.turn_index = turn_index

    deleted = [message for message in all_messages if message.is_deleted]
    for index, message in enumerate(deleted, start=1):
        message.order_key = f"deleted-{index:06d}-{message.id.hex[:8]}"
    db.flush()


def _read_conversation_stats(db: Session, conversation_id: uuid.UUID) -> tuple[int, int, str | None, str | None]:
    # Preserve the historical canonical hash exactly. Only its plain-text
    # projection is required: loading each ORM version also loaded display
    # Markdown and the complete blocks JSON, with one query per message.
    from app.services.canonical.stream_persistence import conversation_hash, ordered_hash_rows
    rows = ordered_hash_rows(db, conversation_id)
    count = 0
    turns = TurnCounter()
    first_user = None
    def texts():
        nonlocal count, first_user
        for row in rows:
            if row.current_version_id is None:
                raise MessageEditError("Message has no current version.")
            if row.resolved_version_id is None:
                raise MessageEditError("Current message version not found.", HTTPStatus.NOT_FOUND)
            count += 1
            turns.add(row)
            if row.role == "user" and first_user is None:
                first_user = row.plain_text
            yield row
    try:
        digest = conversation_hash(texts())
    finally:
        rows.close()
    return count, turns.count, first_user, digest if count else None


def _refresh_conversation_stats(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    bump_revision: bool = True,
) -> None:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        return
    db.flush()
    check_revision = not bump_revision and db.get_bind().dialect.name == "postgresql"
    revision = conversation.offline_revision if check_revision else None
    values = _read_conversation_stats(db, conversation_id)
    if check_revision:
        # A rebuild's KEY SHARE protects deletion, but permits edits while
        # streaming the digest. Serialize only publication on the usual path.
        # If a writer won the race, take one fresh pass under NO KEY UPDATE.
        locked = (db.query(Conversation.offline_revision).filter(
            Conversation.id == conversation_id, Conversation.deleted_at.is_(None),
        ).with_for_update(key_share=True).one_or_none())
        if locked is None:
            raise MessageEditError("Conversation not found.", HTTPStatus.NOT_FOUND)
        if locked.offline_revision != revision:
            db.refresh(conversation)
            values = _read_conversation_stats(db, conversation_id)
    count, turn_count, first_user, digest = values
    conversation.message_count = count
    conversation.turn_count = turn_count
    conversation.first_user_message = first_user
    conversation.content_hash = digest
    # Materialization still updates the library's established activity order.
    # Only the offline revision is suppressed for an asynchronous follow-up.
    conversation.updated_at = utc_now()
    conversation.sort_time = conversation.updated_at
    if bump_revision:
        bump_offline_revision(conversation)
    db.flush()


def _touch_conversation_after_version_mutation(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    bump_revision: bool,
) -> None:
    """Update mutation metadata without synchronously scanning the conversation."""
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        return
    conversation.updated_at = utc_now()
    conversation.sort_time = conversation.updated_at
    if bump_revision:
        bump_offline_revision(conversation)


def refresh_conversation_stats(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    bump_revision: bool = True,
) -> None:
    _refresh_conversation_stats(db, conversation_id, bump_revision=bump_revision)


def _get_active_conversation(db: Session, conversation_id: uuid.UUID, *, lock: bool = False) -> Conversation:
    conversation = (db.get(Conversation, conversation_id, with_for_update=True, populate_existing=True)
                    if lock else db.get(Conversation, conversation_id))
    if conversation is None or conversation.deleted_at is not None:
        raise MessageEditError("Conversation not found.", HTTPStatus.NOT_FOUND)
    return conversation


def _create_empty_conversation(
    db: Session,
    title: str,
    source_type: str,
    source_profile: str,
    status: str = "active",
    owner_user_id: uuid.UUID | None = None,
) -> Conversation:
    conversation = Conversation(
        id=uuid.uuid4(),
        owner_user_id=owner_user_id,
        title=title,
        display_title=title,
        source_type=source_type,
        source_profile=source_profile,
        status=status,
        imported_at=utc_now(),
        parser_version=PARSER_VERSION,
        render_version=1,
        sort_time=utc_now(),
    )
    db.add(conversation)
    db.flush()
    return conversation


def create_manual_conversation(
    db: Session,
    *,
    title: str,
    user_text: str,
    assistant_text: str,
    project_id: uuid.UUID | None = None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> ConversationCreateResult:
    title = title.strip() or "New conversation"
    now = utc_now()
    conversation = _create_empty_conversation(
        db,
        title=title,
        source_type="manual",
        source_profile="chat_reader_manual",
        owner_user_id=ownership_scope.owner_user_id,
    )
    conversation.created_at = now
    conversation.updated_at = now
    conversation.sort_time = now
    # A new active conversation has no prior placement to move. The placement
    # operation locks the order and validates the owner and destination.
    place_conversation(
        db,
        conversation_id=conversation.id,
        target_project_id=project_id,
        target_section="normal",
        before_conversation_id=None,
        after_conversation_id=None,
        expected_offline_revision=None,
        added_by="user",
        ownership_scope=ownership_scope,
    )
    messages: list[Message] = []
    for index, (role, text) in enumerate((("user", user_text), ("assistant", assistant_text)), start=1):
        message, _version = _create_message_with_version(
            db=db,
            conversation_id=conversation.id,
            role=role,
            text=text,
            order_key=_format_message_order_key(index * 1_000_000),
            turn_index=1,
            created_at=now,
            edit_type="manual_create",
            edit_reason="manual conversation creation",
            created_by="user",
            source_type="manual",
            based_on_version_id=None,
        )
        messages.append(message)
    _refresh_conversation_stats(db, conversation.id)
    # Manual conversations must be searchable as soon as their creation
    # transaction commits, just like imported and subsequently edited content.
    rebuild_search_and_toc_for_conversation(db, conversation.id)
    return ConversationCreateResult(conversation=conversation, messages=messages)


def _tail_positions(
    db: Session, conversation_id: uuid.UUID, anchor_id: uuid.UUID, count: int,
) -> tuple[str, int, list[str]] | None:
    """Preserve an established import's position convention on pure appends.

    The caller holds the conversation lock. Check a bounded cursor of just the
    navigation fields. Mixed formats, answer-only histories and exhausted key
    widths still need the general insertion/renumbering path.
    """
    rows = db.query(Message.id, Message.role, Message.author_label, Message.turn_index, Message.order_key).filter(
        Message.conversation_id == conversation_id, Message.is_deleted.is_(False),
    ).order_by(Message.order_key)
    last = rows.order_by(None).order_by(Message.order_key.desc()).first()
    if (last is None or last.id != anchor_id or last.turn_index is None
            or last.author_label == STANDALONE_ANSWER):
        return None
    width = len(last.order_key)
    manual = width == MESSAGE_ORDER_INTEGER_WIDTH + 7

    def compatible(key: str) -> bool:
        if len(key) != width or not key.isascii():
            return False
        if manual:
            return key[-7] == "." and key[:-7].isdigit() and key[-6:].isdigit()
        return width in (6, 8) and key.isdigit()

    if not compatible(last.order_key):
        return None
    if not manual:
        keys = [str(int(last.order_key) + n).zfill(width) for n in range(1, count + 1)]
    else:
        keys = [_format_message_order_key(_order_value(last.order_key) + MESSAGE_ORDER_SCALE * n)
                for n in range(1, count + 1)]
    if len(keys[-1]) != width:
        return None
    base = None
    turns = TurnCounter()
    for row in rows.yield_per(128):
        if not compatible(row.order_key) or row.role not in {"user", "assistant"}:
            return None
        if base is None:
            if row.role != "user" or row.turn_index not in (0, 1):
                return None
            base = row.turn_index
        if row.turn_index != turns.add(row) - 1 + base:
            return None
    return last.role, last.turn_index, keys


def insert_manual_messages(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    anchor_message_id: uuid.UUID,
    position: str,
    mode: str,
    messages: list[tuple[str, str]],
    expected_offline_revision: int | None = None,
) -> MessageInsertResult:
    # Serialize with tail imports and other inserts before reading the revision
    # or calculating order keys. The ownership check may already have loaded
    # this row into the session before another writer committed.
    conversation = _get_active_conversation(db, conversation_id, lock=True)
    if expected_offline_revision is not None and conversation.offline_revision != expected_offline_revision:
        raise MessageEditError("Conversation changed since it was loaded.", HTTPStatus.CONFLICT)
    if position not in {"before", "after"} or mode not in {"single", "pair"}:
        raise MessageEditError("Unsupported message insertion mode.", HTTPStatus.UNPROCESSABLE_ENTITY)
    if mode == "pair":
        if len(messages) != 2 or [role for role, _text in messages] != ["user", "assistant"]:
            raise MessageEditError("A message pair must contain user then assistant content.", HTTPStatus.UNPROCESSABLE_ENTITY)
    elif len(messages) != 1:
        raise MessageEditError("A single insertion must contain exactly one message.", HTTPStatus.UNPROCESSABLE_ENTITY)

    tail = _tail_positions(db, conversation_id, anchor_message_id, len(messages)) if position == "after" else None
    if tail:
        previous_role, turn, keys = tail
    else:
        active = _active_messages(db, conversation_id)
        anchor_index = _message_index(active, anchor_message_id)
        previous_role = active[anchor_index - 1 if position == "before" and anchor_index else anchor_index].role
    if mode == "single" and not messages[0][0]:
        messages = [("assistant" if previous_role == "user" else "user", messages[0][1])]
    for role, text in messages:
        if role not in {"user", "assistant"}:
            raise MessageEditError("Only user and assistant messages can be inserted.", HTTPStatus.UNPROCESSABLE_ENTITY)
        _validate_message_text(db, conversation_id, text)

    if not tail:
        keys = _insertion_keys(db, active, conversation_id, anchor_message_id, position, len(messages))
    now = utc_now()
    created: list[Message] = []
    for (role, text), key in zip(messages, keys, strict=True):
        if tail and role == "user":
            turn += 1
        message, _version = _create_message_with_version(
            db=db,
            conversation_id=conversation_id,
            role=role,
            text=text,
            order_key=key,
            turn_index=turn if tail else None,
            created_at=now,
            edit_type="manual_insert",
            edit_reason="manual message insertion",
            created_by="user",
            source_type="manual",
            based_on_version_id=None,
        )
        created.append(message)
    if not tail:
        _refresh_turn_indexes(db, conversation_id)
    _refresh_conversation_stats(db, conversation_id)
    return MessageInsertResult(conversation=conversation, messages=created)


def _insertion_keys(db, active, conversation_id, anchor_message_id, position, count):
    _ensure_gapped_order_keys(db, active)
    active = _active_messages(db, conversation_id)
    anchor_index = _message_index(active, anchor_message_id)
    left = _order_value(active[anchor_index - 1].order_key) if position == "before" and anchor_index > 0 else (
        _order_value(active[anchor_index].order_key) if position == "after" else Decimal(0)
    )
    right = _order_value(active[anchor_index].order_key) if position == "before" else (
        _order_value(active[anchor_index + 1].order_key) if anchor_index + 1 < len(active) else None
    )
    if right is None:
        right = left + MESSAGE_ORDER_SCALE * (count + 1)
    step = (right - left) / Decimal(count + 1)
    if step < Decimal("0.000001"):
        _rebalance_active_order_keys(db, active)
        active = _active_messages(db, conversation_id)
        return _insertion_keys(db, active, conversation_id, anchor_message_id, position, count)
    return [_format_message_order_key(left + step * index) for index in range(1, count + 1)]


def _message_for_delete_or_restore(
    db: Session, message_id: uuid.UUID, expected_offline_revision: int | None,
) -> Message:
    # Serialize order changes with insertion and append. Ownership checks may
    # have cached both rows before a competing writer acquired the lock.
    conversation_id = db.query(Message.conversation_id).filter(Message.id == message_id).scalar()
    if conversation_id is None:
        raise MessageEditError("Message not found.", HTTPStatus.NOT_FOUND)
    conversation = _get_active_conversation(db, conversation_id, lock=True)
    if expected_offline_revision is not None and conversation.offline_revision != expected_offline_revision:
        raise MessageEditError("Conversation changed since it was loaded.", HTTPStatus.CONFLICT)
    message = db.get(Message, message_id, populate_existing=True)
    if message is None or message.conversation_id != conversation_id:
        raise MessageEditError("Message not found.", HTTPStatus.NOT_FOUND)
    return message


def soft_delete_message(
    db: Session,
    message_id: uuid.UUID,
    *,
    reason: str | None = None,
    expected_offline_revision: int | None = None,
) -> MessageDeleteResult:
    message = _message_for_delete_or_restore(db, message_id, expected_offline_revision)
    if message.is_deleted:
        raise MessageEditError("Message not found.", HTTPStatus.NOT_FOUND)
    original_order = message.order_key
    message.order_key = f"deleted-{original_order}-{message.id.hex[:8]}"
    message.is_deleted = True
    message.deleted_at = utc_now()
    message.deleted_by = "user"
    message.delete_reason = reason or "user deleted message"
    db.flush()
    _refresh_turn_indexes(db, message.conversation_id)
    _refresh_conversation_stats(db, message.conversation_id)
    return MessageDeleteResult(message=message, was_deleted=True)


def restore_soft_deleted_message(
    db: Session,
    message_id: uuid.UUID,
    *,
    expected_offline_revision: int | None = None,
) -> MessageDeleteResult:
    message = _message_for_delete_or_restore(db, message_id, expected_offline_revision)
    # Restore is intentionally idempotent so a double click or retry cannot
    # create a second message or reorder the conversation again.
    if not message.is_deleted:
        return MessageDeleteResult(message=message, was_deleted=False)
    # Reader sorts text. Split, import and manual keys have different widths,
    # and legacy tombstones may still hold the original key verbatim.
    original = message.order_key
    suffix = f"-{message.id.hex[:8]}"
    if original.startswith("deleted-") and original.endswith(suffix):
        original = original.removeprefix("deleted-").removesuffix(suffix)
    if db.query(Message.id).filter(
        Message.conversation_id == message.conversation_id,
        Message.order_key == original,
        Message.id != message.id,
    ).first() is not None:
        raise MessageEditError(
            "The original message position is occupied. Reload the conversation before restoring.",
            HTTPStatus.CONFLICT,
            code="message_order_conflict",
        )
    message.order_key = original
    message.is_deleted = False
    message.deleted_at = None
    message.deleted_by = None
    db.flush()
    _refresh_turn_indexes(db, message.conversation_id)
    _refresh_conversation_stats(db, message.conversation_id)
    return MessageDeleteResult(message=message, was_deleted=False)


def _order_value(value: str) -> Decimal:
    return Decimal(value)


def _format_message_order_key(value: Decimal | int) -> str:
    # order_key is stored and queried as text, so every numeric key must have
    # the same integer width. A minimum-width format silently overflowed at
    # 1,000,000 and made lexical order disagree with numeric placement.
    return f"{Decimal(value):0{MESSAGE_ORDER_INTEGER_WIDTH + 7}.6f}"


def _ensure_gapped_order_keys(db: Session, active: list[Message]) -> None:
    if not active:
        return
    parsed: list[Decimal] = []
    try:
        parsed = [_order_value(message.order_key) for message in active]
    except InvalidOperation:
        parsed = []
    canonical = bool(parsed) and all(
        message.order_key == _format_message_order_key(value)
        for message, value in zip(active, parsed)
    )
    if parsed and not canonical:
        active.sort(key=lambda message: _order_value(message.order_key))
        parsed = [_order_value(message.order_key) for message in active]
    if not parsed or not canonical or any(
        right - left < MESSAGE_ORDER_SCALE
        for left, right in zip(parsed, parsed[1:])
    ):
        _rebalance_active_order_keys(db, active)


def _rebalance_active_order_keys(db: Session, active: list[Message]) -> None:
    for index, message in enumerate(active, start=1):
        message.order_key = f"__tmp_manual_{index:08d}_{message.id.hex[:8]}"
    db.flush()
    for index, message in enumerate(active, start=1):
        message.order_key = _format_message_order_key(index * 1_000_000)
    _refresh_turn_indexes(db, active[0].conversation_id if active else None)
    db.flush()


def _refresh_turn_indexes(db: Session, conversation_id: uuid.UUID | None) -> None:
    if conversation_id is None:
        return
    active = _active_messages(db, conversation_id)
    for message, turn_index in zip(active, renumbered_turns(active), strict=True):
        message.turn_index = turn_index


def _verified_transform_reference_counts(db: Session, messages, versions) -> dict[uuid.UUID, int]:
    """Server-only copy allowance, never inferred from client declarations.

    A transform may retain known missing references in its new version/message,
    but cannot manufacture a new missing binding or borrow another conversation.
    """
    try:
        validate_source_attachment_integrity(
            db, {message.id: message.conversation_id for message in messages}, [version.id for version in versions],
        )
    except ValueError as exc:
        raise MessageEditError(str(exc), 422, code="attachment_integrity_invalid") from exc
    counts = Counter()
    for offset in range(0, len(versions), 50):
        counts.update(
            identity for identity, in db.query(MessageVersionAttachment.attachment_id)
            .filter(MessageVersionAttachment.message_version_id.in_([version.id for version in versions[offset:offset + 50]]))
            .yield_per(200)
        )
    return counts


def _attach_conversation_to_project(
    db: Session,
    conversation_id: uuid.UUID,
    project_id: uuid.UUID | None,
) -> None:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise MessageEditError("Conversation not found.", HTTPStatus.NOT_FOUND)
    ownership_scope = OwnershipScope(
        conversation.owner_user_id,
        include_legacy_unowned=conversation.owner_user_id is None,
    )
    if project_id is not None and get_owned(db, Project, project_id, ownership_scope) is None:
        raise MessageEditError("Project not found.", HTTPStatus.NOT_FOUND)
    target_project_id = project_id if project_id is not None else ensure_default_project(db, ownership_scope).id
    add_conversation_to_project(
        db,
        target_project_id,
        conversation_id,
        added_by="system",
        ownership_scope=ownership_scope,
    )


def _next_version_number(db: Session, message_id: uuid.UUID) -> int:
    current_max = (
        db.query(func.max(MessageVersion.version_number))
        .filter(MessageVersion.message_id == message_id)
        .scalar()
    )
    return int(current_max or 0) + 1


def _write_event(
    db: Session,
    message: Message,
    event_type: str,
    target_version_id: uuid.UUID,
    payload: dict,
    created_by: str,
) -> None:
    db.add(
        ConversationEvent(
            id=uuid.uuid4(),
            conversation_id=message.conversation_id,
            event_type=event_type,
            target_message_id=message.id,
            target_version_id=target_version_id,
            payload=payload,
            created_by=created_by,
        )
    )
