import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from sqlalchemy import case, update
from sqlalchemy.orm import Session, joinedload

from app.models.annotation import ConversationAnnotation
from app.models.attachment import Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.heading import Heading
from app.services.conversation_revision import bump_offline_revision
from app.models.import_record import utc_now
from app.models.message import Message
from app.services.canonical.stream_persistence import conversation_hash
from app.services.canonical.turns import count_turns, renumbered_turns
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.models.source_message_ref import SourceMessageRef
from app.services.database.bulk_insert import insert_rows
from app.services.assets.scanner import scan_status_allows_use
from app.services.editing.merge_attachment_recovery import MergeAttachmentRecovery, recover_occurrence_batch
from app.services.import_pipeline.canonical_draft import content_hash, normalize_text
from app.services.search.search_indexer import rebuild_search_documents_for_conversation
from app.services.toc.toc_builder import _heading_level, _heading_text, _unique_slug
from app.services.editing.attachment_reference_rewriter import (
    assert_attachment_ids_mapped,
    attachment_markdown_ids,
    attachment_block_ids,
    attachment_blocks_ids,
    markdown_reference_context,
    rewrite_attachment_markdown,
    rewrite_attachment_block,
)

MergeProgressCallback = Callable[[str, int, int, int], None]
MERGE_BATCH_SIZE = 200
VERSION_BATCH_SIZE = 50


def _block_projection(row) -> dict:
    return {field: getattr(row, field) for field in ("block_index", "block_type", "plain_text", "data", "sanitized_html")}


def _version_reference_contexts(db: Session, versions):
    # Bounded imports may persist only RenderBlock. Batch the fallback even
    # for ordinary text containing '<', without guessing which HTML is real.
    fallback = [v.id for v in versions if not v.blocks and "<" in (v.display_text or "")]
    projections = {}
    if fallback:
        for block in db.query(
            RenderBlock.message_version_id, RenderBlock.block_index, RenderBlock.block_type,
            RenderBlock.plain_text, RenderBlock.data, RenderBlock.sanitized_html,
        ).filter(RenderBlock.message_version_id.in_(fallback)).order_by(
            RenderBlock.message_version_id, RenderBlock.block_index,
        ):
            projections.setdefault(block.message_version_id, []).append(_block_projection(block))
    return {
        v.id: markdown_reference_context(v.display_text or "", blocks=v.blocks or projections.get(v.id, []))
        for v in versions
    }


@dataclass(frozen=True)
class MergeCopyResult:
    message_count: int
    version_count: int
    block_count: int
    annotation_count: int
    heading_count: int
    attachment_count: int
    attachment_recovery: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _MessagePlan:
    source_id: uuid.UUID
    source_conversation_id: uuid.UUID
    target_id: uuid.UUID
    source_current_version_id: uuid.UUID
    role: str
    author_label: str | None
    order_key: str
    turn_index: int | None
    created_at: object
    content_hash: str | None
    estimated_height: int | None
    block_count: int
    char_count: int
    is_heavy: bool


def copy_conversation_history(
    db: Session,
    *,
    target: Conversation,
    sources: Sequence[Conversation],
    progress_callback: MergeProgressCallback | None = None,
    index_progress: Callable[[int], None] | None = None,
) -> MergeCopyResult:
    plans = _message_plans(db, sources)
    total = len(plans)
    _report(progress_callback, "creating", 10, 0, total)

    message_id_map = {plan.source_id: plan.target_id for plan in plans}
    version_id_map = _version_mapping(db, plans)
    source_conversation_by_message = {plan.source_id: plan.source_conversation_id for plan in plans}
    recovery = _insert_attachments(db, target, sources)
    linked_versions = _prepare_attachment_recovery(
        db, source_conversation_by_message, list(version_id_map), recovery, progress_callback, total,
    )
    block_id_map: dict[uuid.UUID, uuid.UUID] = {}

    _insert_messages(db, target, plans, version_id_map, progress_callback)
    _insert_source_refs(db, target, plans, progress_callback)
    version_count = _insert_versions(
        db,
        plans=plans,
        version_id_map=version_id_map,
        recovery=recovery,
        progress_callback=progress_callback,
    )
    block_count = _insert_render_blocks(
        db,
        source_version_ids=list(version_id_map),
        version_id_map=version_id_map,
        block_id_map=block_id_map,
        source_conversation_by_message=source_conversation_by_message,
        recovery=recovery,
        total_messages=total,
        progress_callback=progress_callback,
    )
    attachment_count = _insert_attachment_links(
        db, version_id_map, linked_versions, recovery, progress_callback, total,
    )
    _validate_attachment_copy(
        db, target, version_id_map, block_id_map,
        {value for mapping in recovery.maps_by_source.values() for value in mapping.values()},
    )
    annotation_count = _insert_annotations(
        db,
        target=target,
        sources=sources,
        message_id_map=message_id_map,
        version_id_map=version_id_map,
        total_messages=total,
        progress_callback=progress_callback,
    )
    heading_count = _insert_headings(db, target, plans, version_id_map, progress_callback)

    _update_target_stats(db, target, plans)
    db.flush()
    _report(progress_callback, "search", 88, total, total)
    rebuild_search_documents_for_conversation(db, target.id, on_indexed=index_progress)
    _report(progress_callback, "publishing", 98, total, total)
    return MergeCopyResult(
        message_count=total,
        version_count=version_count,
        block_count=block_count,
        annotation_count=annotation_count,
        heading_count=heading_count,
        attachment_count=attachment_count,
        attachment_recovery=recovery.summary(),
    )


def _insert_attachment_links(
    db: Session,
    version_id_map: dict[uuid.UUID, uuid.UUID],
    linked_versions: dict[uuid.UUID, uuid.UUID],
    recovery: MergeAttachmentRecovery,
    progress_callback: MergeProgressCallback | None,
    total_messages: int,
) -> int:
    copied = 0
    for version_ids in _batches(list(linked_versions), VERSION_BATCH_SIZE):
        copied += recover_occurrence_batch(db, recovery, [
            (identity, version_id_map[identity], recovery.mapping_for(linked_versions[identity]))
            for identity in version_ids
        ])
        _report(progress_callback, "blocks", 65, total_messages, total_messages)
    return copied


def _prepare_attachment_recovery(
    db: Session,
    source_conversation_by_message: dict[uuid.UUID, uuid.UUID],
    source_version_ids: list[uuid.UUID],
    recovery: MergeAttachmentRecovery,
    progress_callback: MergeProgressCallback | None,
    total_messages: int,
) -> dict[uuid.UUID, uuid.UUID]:
    """Plan target-only placeholders; never repair or read a foreign source file."""
    linked_versions = {}
    for version_ids in _batches(source_version_ids, VERSION_BATCH_SIZE):
        blocks_by_version: dict[uuid.UUID, list] = {}
        for block in db.query(RenderBlock).filter(RenderBlock.message_version_id.in_(version_ids)).order_by(
            RenderBlock.message_version_id, RenderBlock.block_index,
        ).all():
            blocks_by_version.setdefault(block.message_version_id, []).append(block)
        linked_by_version: dict[uuid.UUID, set[uuid.UUID]] = {}
        for link in db.query(MessageVersionAttachment.message_version_id, MessageVersionAttachment.attachment_id).filter(
            MessageVersionAttachment.message_version_id.in_(version_ids),
        ).all():
            linked_by_version.setdefault(link.message_version_id, set()).add(link.attachment_id)
        for version in db.query(
            MessageVersion.id, MessageVersion.message_id, MessageVersion.display_text, MessageVersion.blocks,
        ).filter(MessageVersion.id.in_(version_ids)):
            source_id = source_conversation_by_message.get(version.message_id)
            if source_id is None:
                raise ValueError("Source message version is outside the selected merge conversations.")
            projections = [_block_projection(block) for block in blocks_by_version.get(version.id, [])]
            context = markdown_reference_context(version.display_text or "", blocks=version.blocks or projections)
            references = (
                attachment_markdown_ids(version.display_text or "")
                | attachment_blocks_ids(version.blocks or [], context)
                | attachment_blocks_ids(projections, context)
                | linked_by_version.get(version.id, set())
            )
            if references:
                recovery.ensure_references(db, source_id, references)
                linked_versions[version.id] = source_id
        _report(progress_callback, "creating", 10, 0, total_messages)
    db.flush()
    return linked_versions


def validate_source_attachment_integrity(
    db: Session,
    source_conversation_by_message: dict[uuid.UUID, uuid.UUID],
    source_version_ids: list[uuid.UUID],
) -> None:
    """Reject broken source references before cloning them into a merge target.

    Target-side validation cannot detect an occurrence from source A that
    points at an Attachment owned by source B when both sources participate in
    the merge. Validate ownership and block identity against each source
    MessageVersion before any target messages, versions, blocks, or links are
    inserted.
    """
    for version_ids in _batches(source_version_ids, VERSION_BATCH_SIZE):
        versions = (
            db.query(
                MessageVersion.id,
                MessageVersion.message_id,
                MessageVersion.display_text,
                MessageVersion.blocks,
            )
            .filter(MessageVersion.id.in_(version_ids))
            .all()
        )
        blocks = (
            db.query(
                RenderBlock.message_version_id,
                RenderBlock.block_index,
                RenderBlock.block_type,
                RenderBlock.plain_text,
                RenderBlock.data,
                RenderBlock.sanitized_html,
            )
            .filter(RenderBlock.message_version_id.in_(version_ids))
            .all()
        )
        links = (
            db.query(
                MessageVersionAttachment.message_version_id,
                MessageVersionAttachment.attachment_id,
                MessageVersionAttachment.block_index,
            )
            .filter(MessageVersionAttachment.message_version_id.in_(version_ids))
            .all()
        )

        blocks_by_version: dict[uuid.UUID, list] = {}
        for block in blocks:
            blocks_by_version.setdefault(block.message_version_id, []).append(block)
        links_by_version: dict[uuid.UUID, list] = {}
        for link in links:
            links_by_version.setdefault(link.message_version_id, []).append(link)

        referenced_attachment_ids: set[uuid.UUID] = set()
        references_by_version: dict[uuid.UUID, set[uuid.UUID]] = {}
        block_references_by_version: dict[uuid.UUID, dict[int, set[uuid.UUID]]] = {}
        for version in versions:
            context = markdown_reference_context(
                version.display_text or "", blocks=version.blocks or [
                    _block_projection(block) for block in sorted(blocks_by_version.get(version.id, []), key=lambda b: b.block_index)
                ],
            )
            version_references = (
                attachment_markdown_ids(version.display_text or "")
                | attachment_blocks_ids(version.blocks or [], context)
            )
            block_references: dict[int, set[uuid.UUID]] = {}
            for block in blocks_by_version.get(version.id, []):
                block_references[block.block_index] = attachment_block_ids(_block_projection(block), context)
                version_references.update(block_references[block.block_index])
            references_by_version[version.id] = version_references
            block_references_by_version[version.id] = block_references
            referenced_attachment_ids.update(version_references)
        referenced_attachment_ids.update(link.attachment_id for link in links)

        attachment_owner_by_id = {
            row.id: row.conversation_id
            for batch in _batches(list(referenced_attachment_ids), MERGE_BATCH_SIZE)
            for row in db.query(Attachment.id, Attachment.conversation_id).filter(
                Attachment.id.in_(batch),
                Attachment.deleted_at.is_(None),
            ).all()
        } if referenced_attachment_ids else {}

        for version in versions:
            source_conversation_id = source_conversation_by_message.get(version.message_id)
            if source_conversation_id is None:
                raise ValueError("Source message version is outside the selected merge conversations.")
            version_links = links_by_version.get(version.id, [])
            version_references = references_by_version.get(version.id, set())
            linked_ids = {link.attachment_id for link in version_links}
            for attachment_id in version_references | linked_ids:
                if attachment_owner_by_id.get(attachment_id) != source_conversation_id:
                    raise ValueError(
                        "Source attachment is missing, inactive, or belongs to another conversation."
                    )
            if not version_references.issubset(linked_ids):
                raise ValueError("Source message attachment reference has no occurrence link.")

            block_references = block_references_by_version.get(version.id, {})
            for link in version_links:
                if link.block_index is None or link.block_index not in block_references:
                    raise ValueError("Source attachment occurrence points to a missing render block.")
                if link.attachment_id not in block_references[link.block_index]:
                    raise ValueError(
                        "Source attachment occurrence does not match its render block reference."
                    )


def _validate_attachment_copy(
    db: Session,
    target: Conversation,
    version_id_map: dict[uuid.UUID, uuid.UUID],
    block_id_map: dict[uuid.UUID, uuid.UUID],
    target_attachment_ids: set[uuid.UUID],
) -> None:
    """Verify copied references and occurrence links are scoped to the target conversation."""
    actual_target_attachment_ids = {
        row.id for row in db.query(Attachment.id).filter(Attachment.conversation_id == target.id).all()
    }
    if not target_attachment_ids.issubset(actual_target_attachment_ids):
        raise ValueError("Merged attachment mapping is incomplete for the target conversation.")

    target_version_ids = list(version_id_map.values())
    target_message_ids = {
        row.id for row in db.query(Message.id).filter(Message.conversation_id == target.id).all()
    }
    expected_block_ids = set(block_id_map.values())
    validated_block_ids: set[uuid.UUID] = set()

    # A long Markdown conversation can contain far more RenderBlocks than
    # messages. Keep every validation query bounded by version batch so a
    # successful copy never ends with a PostgreSQL 65,535-bind-parameter
    # failure during its final integrity check.
    for version_batch in _batches(target_version_ids, VERSION_BATCH_SIZE):
        versions = db.query(MessageVersion).filter(MessageVersion.id.in_(version_batch)).all()
        if len(versions) != len(version_batch):
            raise ValueError("Merged message version mapping is incomplete.")
        links = db.query(MessageVersionAttachment).filter(
            MessageVersionAttachment.message_version_id.in_(version_batch)
        ).all()
        blocks = db.query(RenderBlock).filter(
            RenderBlock.message_version_id.in_(version_batch)
        ).all()

        links_by_version: dict[object, list[MessageVersionAttachment]] = {}
        for link in links:
            links_by_version.setdefault(link.message_version_id, []).append(link)
        blocks_by_version: dict[object, list[RenderBlock]] = {}
        for block in blocks:
            if block.id not in expected_block_ids:
                raise ValueError("Merged render block mapping contains an unexpected block.")
            validated_block_ids.add(block.id)
            blocks_by_version.setdefault(block.message_version_id, []).append(block)

        for version in versions:
            if version.message_id not in target_message_ids:
                raise ValueError("Merged message version is outside the target conversation.")
            context = markdown_reference_context(
                version.display_text or "", blocks=version.blocks or [
                    _block_projection(block) for block in sorted(blocks_by_version.get(version.id, []), key=lambda b: b.block_index)
                ],
            )
            referenced_ids = attachment_markdown_ids(version.display_text) | attachment_blocks_ids(version.blocks or [], context)
            if not referenced_ids.issubset(target_attachment_ids):
                raise ValueError("Merged message contains an attachment reference outside the target conversation.")
            version_links = links_by_version.get(version.id, [])
            linked_ids = {link.attachment_id for link in version_links}
            if not referenced_ids.issubset(linked_ids):
                raise ValueError("Merged message attachment reference has no occurrence link on its current version.")

            version_blocks = blocks_by_version.get(version.id, [])
            block_by_index = {block.block_index: block for block in version_blocks}
            block_references: dict[int, set] = {}
            for block in version_blocks:
                block_references[block.block_index] = attachment_block_ids(_block_projection(block), context)
                if not block_references[block.block_index].issubset(target_attachment_ids):
                    raise ValueError("Merged render block contains an attachment reference outside the target conversation.")
            for link in version_links:
                if link.attachment_id not in target_attachment_ids:
                    raise ValueError("Merged attachment occurrence points outside the target conversation.")
                if link.block_index is not None and link.block_index not in block_by_index:
                    raise ValueError("Merged attachment occurrence points to a missing render block.")
                if link.block_index is not None and link.attachment_id not in block_references.get(link.block_index, set()):
                    raise ValueError("Merged attachment occurrence does not match its render block reference.")

    if validated_block_ids != expected_block_ids:
        raise ValueError("Merged render block mapping is incomplete.")


def _insert_attachments(
    db: Session,
    target: Conversation,
    sources: Sequence[Conversation],
) -> MergeAttachmentRecovery:
    recovery = MergeAttachmentRecovery(
        target_id=target.id, maps_by_source={source.id: {} for source in sources},
        missing_attachment_ids=set(),
    )
    output = []
    for batch in _batches(list(recovery.maps_by_source), MERGE_BATCH_SIZE):
        rows = (
            db.query(Attachment)
            .options(joinedload(Attachment.asset_object))
            .filter(Attachment.conversation_id.in_(batch), Attachment.deleted_at.is_(None))
            .order_by(Attachment.created_at, Attachment.id)
            .yield_per(MERGE_BATCH_SIZE)
        )
        for row in rows:
            target_id = uuid.uuid4()
            recovery.mapping_for(row.conversation_id)[row.id] = target_id
            asset = row.asset_object
            if (
                row.status not in {"available", "detached"} or row.resolution_status != "resolved"
                or not scan_status_allows_use(row.scan_status)
                or asset is None or asset.status != "available" or asset.deleted_at is not None
                or asset.storage_deleted_at is not None or not scan_status_allows_use(asset.scan_status)
            ):
                recovery.missing_attachment_ids.add(target_id)
            output.append({
                "id": target_id,
                "conversation_id": target.id,
                "asset_object_id": row.asset_object_id,
                "import_id": row.import_id,
                "original_filename": row.original_filename,
                "display_name": row.display_name,
                "declared_mime_type": row.declared_mime_type,
                "detected_mime_type": row.detected_mime_type,
                "status": row.status,
                "scan_status": row.scan_status,
                "source_type": "conversation_merge",
                "source_attachment_id": str(row.id),
                "metadata_": {**(row.metadata_ or {}), "merged_from_source_type": row.source_type},
                "resolution_status": row.resolution_status,
                "created_at": row.created_at,
                "deleted_at": None,
            })
            if len(output) >= MERGE_BATCH_SIZE:
                insert_rows(db, Attachment, output)
                output.clear()
    if output:
        insert_rows(db, Attachment, output)
    return recovery


def _ordered_sources(sources: Sequence[Conversation], column):
    for batch in _batches(sources, MERGE_BATCH_SIZE):
        ranks = {source.id: index for index, source in enumerate(batch)}
        yield column.in_(list(ranks)), case(ranks, value=column)


def _message_plans(db: Session, sources: Sequence[Conversation]) -> list[_MessagePlan]:
    plans: list[_MessagePlan] = []
    for selected, source_order in _ordered_sources(sources, Message.conversation_id):
        rows = (
            db.query(
                Message.id,
                Message.conversation_id,
                Message.current_version_id,
                Message.role,
                Message.author_label,
                Message.turn_index,
                Message.created_at,
                Message.content_hash,
                Message.estimated_height,
                Message.block_count,
                Message.char_count,
                Message.is_heavy,
            )
            .filter(selected, Message.is_deleted.is_(False))
            .order_by(source_order, Message.order_key, Message.created_in_system_at, Message.id)
            .yield_per(MERGE_BATCH_SIZE)
        )
        for row in rows:
            if row.current_version_id is None:
                raise ValueError(f"Source message {row.id} has no current version.")
            plans.append(
                _MessagePlan(
                    source_id=row.id,
                    source_conversation_id=row.conversation_id,
                    target_id=uuid.uuid4(),
                    source_current_version_id=row.current_version_id,
                    role=row.role,
                    author_label=row.author_label,
                    order_key=f"{len(plans) + 1:06d}",
                    turn_index=row.turn_index,
                    created_at=row.created_at,
                    content_hash=row.content_hash,
                    estimated_height=row.estimated_height,
                    block_count=row.block_count,
                    char_count=row.char_count,
                    is_heavy=row.is_heavy,
                )
            )
    width = max(6, len(str(len(plans))))
    for index, turn in enumerate(renumbered_turns(plans)):
        if plans[index].turn_index != turn or width > 6:
            plans[index] = replace(plans[index], turn_index=turn, order_key=f"{index + 1:0{width}d}")
    return plans


def _version_mapping(db: Session, plans: list[_MessagePlan]) -> dict[uuid.UUID, uuid.UUID]:
    mapping = {}
    for batch in _batches(plans, MERGE_BATCH_SIZE):
        current = {plan.source_id: plan.source_current_version_id for plan in batch}
        rows = (
            db.query(MessageVersion.id, MessageVersion.message_id)
            .filter(MessageVersion.message_id.in_(list(current)))
            .order_by(MessageVersion.message_id.asc(), MessageVersion.version_number.asc())
            .yield_per(MERGE_BATCH_SIZE)
        )
        for row in rows:
            mapping[row.id] = uuid.uuid4()
            if current.get(row.message_id) == row.id:
                del current[row.message_id]
        if current:
            raise ValueError(f"Current version is missing for source message {next(iter(current))}.")
    return mapping


def _insert_messages(
    db: Session,
    target: Conversation,
    plans: list[_MessagePlan],
    version_id_map: dict[uuid.UUID, uuid.UUID],
    progress_callback: MergeProgressCallback | None,
) -> None:
    now = utc_now()
    for offset, batch in _enumerated_batches(plans, MERGE_BATCH_SIZE):
        insert_rows(
            db,
            Message,
            [
                {
                    "id": plan.target_id,
                    "conversation_id": target.id,
                    "role": plan.role,
                    "author_label": plan.author_label,
                    "order_key": plan.order_key,
                    "turn_index": plan.turn_index,
                    "created_at": plan.created_at,
                    "created_in_system_at": now,
                    "current_version_id": version_id_map[plan.source_current_version_id],
                    "is_deleted": False,
                    "deleted_at": None,
                    "deleted_by": None,
                    "delete_reason": None,
                    "created_by": "user",
                    "source_type": "conversation_merge",
                    "content_hash": plan.content_hash,
                    "estimated_height": plan.estimated_height,
                    "measured_height": None,
                    "block_count": plan.block_count,
                    "char_count": plan.char_count,
                    "is_heavy": plan.is_heavy,
                }
                for plan in batch
            ],
        )
        processed = min(offset + len(batch), len(plans))
        progress = 10 + round(12 * processed / max(len(plans), 1))
        _report(progress_callback, "messages", progress, processed, len(plans))


def _insert_source_refs(
    db: Session,
    target: Conversation,
    plans: list[_MessagePlan],
    progress_callback: MergeProgressCallback | None,
) -> None:
    plan_by_id = {plan.source_id: plan for plan in plans}
    seen_messages: set[uuid.UUID] = set()
    now = utc_now()
    for source_ids in _batches(list(plan_by_id), MERGE_BATCH_SIZE):
        rows = (
            db.query(
                SourceMessageRef.message_id,
                SourceMessageRef.source_type,
                SourceMessageRef.source_profile,
                SourceMessageRef.source_conversation_id,
                SourceMessageRef.source_node_id,
                SourceMessageRef.source_message_id,
                SourceMessageRef.source_json_index,
                SourceMessageRef.source_markdown_index,
                SourceMessageRef.parent_node_id,
                SourceMessageRef.child_node_ids,
                SourceMessageRef.is_primary_path,
                SourceMessageRef.branch_index,
                SourceMessageRef.raw_metadata,
                SourceMessageRef.created_at,
            )
            .filter(SourceMessageRef.message_id.in_(source_ids))
            .yield_per(MERGE_BATCH_SIZE)
        )
        output: list[dict] = []
        for row in rows:
            plan = plan_by_id[row.message_id]
            seen_messages.add(row.message_id)
            metadata = dict(row.raw_metadata or {})
            metadata["merged_from_message_id"] = str(plan.source_id)
            output.append(
                {
                    "id": uuid.uuid4(),
                    "message_id": plan.target_id,
                    "source_type": row.source_type,
                    "source_profile": row.source_profile,
                    "source_conversation_id": row.source_conversation_id,
                    "source_node_id": row.source_node_id,
                    "source_message_id": row.source_message_id,
                    "source_json_index": row.source_json_index,
                    "source_markdown_index": row.source_markdown_index,
                    "parent_node_id": row.parent_node_id,
                    "child_node_ids": row.child_node_ids or [],
                    "is_primary_path": row.is_primary_path,
                    "branch_index": row.branch_index,
                    "raw_metadata": metadata,
                    "created_at": row.created_at,
                }
            )
            if len(output) >= MERGE_BATCH_SIZE:
                insert_rows(db, SourceMessageRef, output)
                output.clear()
                _report(progress_callback, "source_refs", 24, len(seen_messages), len(plans))
        if output:
            insert_rows(db, SourceMessageRef, output)

    missing = [plan for plan in plans if plan.source_id not in seen_messages]
    for batch in _batches(missing, MERGE_BATCH_SIZE):
        insert_rows(
            db,
            SourceMessageRef,
            [
                {
                    "id": uuid.uuid4(),
                    "message_id": plan.target_id,
                    "source_type": target.source_type,
                    "source_profile": target.source_profile,
                    "source_conversation_id": str(plan.source_conversation_id),
                    "source_node_id": None,
                    "source_message_id": str(plan.source_id),
                    "source_json_index": None,
                    "source_markdown_index": None,
                    "parent_node_id": None,
                    "child_node_ids": [],
                    "is_primary_path": True,
                    "branch_index": None,
                    "raw_metadata": {"source_operation": "conversation_merge"},
                    "created_at": now,
                }
                for plan in batch
            ],
        )
    _report(progress_callback, "source_refs", 24, len(plans), len(plans))


def _insert_versions(
    db: Session,
    *,
    plans: list[_MessagePlan],
    version_id_map: dict[uuid.UUID, uuid.UUID],
    recovery: MergeAttachmentRecovery,
    progress_callback: MergeProgressCallback | None,
) -> int:
    by_message = {plan.source_id: plan for plan in plans}
    current_count = 0
    changed = []
    source_version_ids = list(version_id_map)
    copied = 0
    for source_ids in _batches(source_version_ids, VERSION_BATCH_SIZE):
        rows = (
            db.query(
                MessageVersion.id,
                MessageVersion.message_id,
                MessageVersion.version_number,
                MessageVersion.display_text,
                MessageVersion.blocks,
                MessageVersion.edit_type,
                MessageVersion.edit_reason,
                MessageVersion.created_at,
                MessageVersion.created_by,
                MessageVersion.based_on_version_id,
                MessageVersion.normalizer_version,
                MessageVersion.markdown_parser_version,
                MessageVersion.block_builder_version,
                MessageVersion.search_document_version,
            )
            .filter(MessageVersion.id.in_(source_ids))
            .order_by(MessageVersion.message_id.asc(), MessageVersion.version_number.asc())
            .all()
        )
        contexts = _version_reference_contexts(db, rows)
        output: list[dict] = []
        for row in rows:
            plan = by_message[row.message_id]
            attachment_id_map = recovery.mapping_for(plan.source_conversation_id)
            context = contexts[row.id]
            assert_attachment_ids_mapped(
                attachment_markdown_ids(row.display_text or "") | attachment_blocks_ids(row.blocks or [], context),
                attachment_id_map,
            )
            rewritten_display = rewrite_attachment_markdown(row.display_text, attachment_id_map)
            rewritten_plain = normalize_text(rewritten_display)
            rewritten_hash = content_hash(rewritten_display, plan.role)
            if row.id == plan.source_current_version_id:
                current_count += 1
                if plan.content_hash != rewritten_hash:
                    changed.append(plan.target_id)
            output.append(
                {
                    "id": version_id_map[row.id],
                    "message_id": plan.target_id,
                    "version_number": row.version_number,
                    "plain_text": rewritten_plain,
                    "display_text": rewritten_display,
                    "blocks": [rewrite_attachment_block(block, attachment_id_map, context) for block in row.blocks or []],
                    "edit_type": row.edit_type,
                    "edit_reason": row.edit_reason,
                    "created_at": row.created_at,
                    "created_by": row.created_by,
                    "based_on_version_id": version_id_map.get(row.based_on_version_id),
                    "content_hash": rewritten_hash,
                    "normalizer_version": row.normalizer_version,
                    "markdown_parser_version": row.markdown_parser_version,
                    "block_builder_version": row.block_builder_version,
                    "search_document_version": row.search_document_version,
                }
            )
        insert_rows(db, MessageVersion, output)
        copied += len(output)
        progress = 24 + round(24 * copied / max(len(source_version_ids), 1))
        _report(progress_callback, "versions", progress, current_count, len(plans))
    if copied != len(source_version_ids) or current_count != len(plans):
        raise ValueError("Merge sources changed during version copy.")
    # A rewritten asset identifier changes the content hash. Copy it directly
    # from the current target version, without per-message UPDATE round trips.
    for batch in _batches(changed, MERGE_BATCH_SIZE):
        db.execute(update(Message.__table__).where(
            Message.id.in_(batch),
            Message.current_version_id == MessageVersion.id,
            Message.id == MessageVersion.message_id,
        ).values(content_hash=MessageVersion.content_hash))
    return copied


def _insert_render_blocks(
    db: Session,
    *,
    source_version_ids: list[uuid.UUID],
    version_id_map: dict[uuid.UUID, uuid.UUID],
    block_id_map: dict[uuid.UUID, uuid.UUID],
    source_conversation_by_message: dict[uuid.UUID, uuid.UUID],
    recovery: MergeAttachmentRecovery,
    total_messages: int,
    progress_callback: MergeProgressCallback | None,
) -> int:
    copied = 0
    for version_ids in _batches(source_version_ids, VERSION_BATCH_SIZE):
        versions = db.query(MessageVersion.id, MessageVersion.message_id, MessageVersion.display_text, MessageVersion.blocks).filter(
            MessageVersion.id.in_(version_ids),
        ).all()
        contexts = _version_reference_contexts(db, versions)
        mappings = {row.id: recovery.mapping_for(source_conversation_by_message[row.message_id]) for row in versions}
        rows = (
            db.query(
                RenderBlock.id,
                RenderBlock.message_version_id,
                RenderBlock.block_index,
                RenderBlock.block_type,
                RenderBlock.plain_text,
                RenderBlock.data,
                RenderBlock.sanitized_html,
                RenderBlock.char_count,
                RenderBlock.estimated_height,
                RenderBlock.measured_height,
                RenderBlock.collapsed_by_default,
                RenderBlock.render_priority,
            )
            .filter(RenderBlock.message_version_id.in_(version_ids))
            .order_by(RenderBlock.message_version_id.asc(), RenderBlock.block_index.asc())
            .yield_per(MERGE_BATCH_SIZE)
        )
        output: list[dict] = []
        for row in rows:
            context = contexts[row.message_version_id]
            attachment_id_map = mappings[row.message_version_id]
            projection = _block_projection(row)
            assert_attachment_ids_mapped(attachment_block_ids(projection, context), attachment_id_map)
            rewritten = rewrite_attachment_block(projection, attachment_id_map, context)
            target_id = uuid.uuid4()
            block_id_map[row.id] = target_id
            output.append(
                {
                    "id": target_id,
                    "message_version_id": version_id_map[row.message_version_id],
                    "block_index": row.block_index,
                    "block_type": row.block_type,
                    "plain_text": rewritten["plain_text"],
                    "data": rewritten["data"],
                    "sanitized_html": rewritten["sanitized_html"],
                    "char_count": row.char_count,
                    "estimated_height": row.estimated_height,
                    "measured_height": row.measured_height,
                    "collapsed_by_default": row.collapsed_by_default,
                    "render_priority": row.render_priority,
                }
            )
            if len(output) >= MERGE_BATCH_SIZE:
                insert_rows(db, RenderBlock, output)
                copied += len(output)
                output.clear()
                _report(progress_callback, "blocks", 55, total_messages, total_messages)
        if output:
            insert_rows(db, RenderBlock, output)
            copied += len(output)
    _report(progress_callback, "blocks", 65, total_messages, total_messages)
    return copied


def _insert_annotations(
    db: Session,
    *,
    target: Conversation,
    sources: Sequence[Conversation],
    message_id_map: dict[uuid.UUID, uuid.UUID],
    version_id_map: dict[uuid.UUID, uuid.UUID],
    total_messages: int,
    progress_callback: MergeProgressCallback | None,
) -> int:
    source_conversation_ids = [source.id for source in sources]
    annotation_id_map = {
        row.id: uuid.uuid4()
        for batch in _batches(source_conversation_ids, MERGE_BATCH_SIZE)
        for row in db.query(ConversationAnnotation.id, ConversationAnnotation.message_id)
        .filter(
            ConversationAnnotation.conversation_id.in_(batch),
            ConversationAnnotation.is_deleted.is_(False),
        )
        .yield_per(MERGE_BATCH_SIZE)
        if row.message_id is None or row.message_id in message_id_map
    }
    if not annotation_id_map:
        _report(progress_callback, "annotations", 72, total_messages, total_messages)
        return 0

    rows = (
        row for batch in _batches(list(annotation_id_map), MERGE_BATCH_SIZE)
        for row in db.query(
            ConversationAnnotation.id,
            ConversationAnnotation.subject_key,
            ConversationAnnotation.message_id,
            ConversationAnnotation.message_version_id,
            ConversationAnnotation.annotation_type,
            ConversationAnnotation.color,
            ConversationAnnotation.start_block_index,
            ConversationAnnotation.start_offset,
            ConversationAnnotation.end_block_index,
            ConversationAnnotation.end_offset,
            ConversationAnnotation.quote,
            ConversationAnnotation.prefix,
            ConversationAnnotation.suffix,
            ConversationAnnotation.comment_markdown,
            ConversationAnnotation.anchor_status,
            ConversationAnnotation.revision,
            ConversationAnnotation.conflict_of_id,
            ConversationAnnotation.metadata_,
            ConversationAnnotation.created_at,
            ConversationAnnotation.updated_at,
        )
        .filter(ConversationAnnotation.id.in_(batch))
        .yield_per(MERGE_BATCH_SIZE)
    )
    output: list[dict] = []
    copied = 0
    for row in rows:
        metadata = dict(row.metadata_ or {})
        metadata["merged_from_annotation_id"] = str(row.id)
        output.append(
            {
                "id": annotation_id_map[row.id],
                "subject_key": row.subject_key,
                "conversation_id": target.id,
                "message_id": message_id_map.get(row.message_id),
                "message_version_id": version_id_map.get(row.message_version_id),
                "annotation_type": row.annotation_type,
                "color": row.color,
                "start_block_index": row.start_block_index,
                "start_offset": row.start_offset,
                "end_block_index": row.end_block_index,
                "end_offset": row.end_offset,
                "quote": row.quote,
                "prefix": row.prefix,
                "suffix": row.suffix,
                "comment_markdown": row.comment_markdown,
                "anchor_status": row.anchor_status,
                "revision": row.revision,
                "is_deleted": False,
                "conflict_of_id": annotation_id_map.get(row.conflict_of_id),
                "metadata_": metadata,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }
        )
        if len(output) >= MERGE_BATCH_SIZE:
            insert_rows(db, ConversationAnnotation, output)
            copied += len(output)
            output.clear()
            _report(progress_callback, "annotations", 70, total_messages, total_messages)
    if output:
        insert_rows(db, ConversationAnnotation, output)
        copied += len(output)
    _report(progress_callback, "annotations", 72, total_messages, total_messages)
    return copied


def _merged_heading_rows(db, target, plans):
    """Read rewritten current blocks in destination order, even with a stale source TOC."""
    for batch in _batches(plans, MERGE_BATCH_SIZE):
        order = {p.source_id: p.order_key for p in batch}
        destination = case(order, value=Heading.message_id)
        originals = (db.query(Heading, destination, MessageVersion.block_builder_version)
                     .join(Message, Message.id == Heading.message_id)
                     .join(MessageVersion, MessageVersion.id == Message.current_version_id)
                     .filter(Heading.message_id.in_(list(order)), Heading.conversation_id == Message.conversation_id,
                             Heading.message_version_id == Message.current_version_id,
                             MessageVersion.message_id == Message.id)
                     .order_by(destination, Heading.block_index, Heading.heading_index).yield_per(32))
        by_order = {p.order_key: p for p in batch}
        blocks = (db.query(Message.order_key, RenderBlock)
                  .join(RenderBlock, RenderBlock.message_version_id == Message.current_version_id)
                  .filter(Message.conversation_id == target.id, RenderBlock.block_type == 'heading',
                          Message.order_key.between(batch[0].order_key, batch[-1].order_key))
                  .order_by(Message.order_key, RenderBlock.block_index).yield_per(32))
        previous, current = iter(originals), iter(blocks)
        old, new = next(previous, None), next(current, None)
        while old or new:
            old_key = (old[1], old[0].block_index) if old else None
            new_key = (new[0], new[1].block_index) if new else None
            if not new or old and old_key < new_key:
                # Some legacy versions stored standalone headings only.
                if old[0].render_block_id is None and old[2].startswith('legacy'):
                    yield by_order[old[1]], None, old[0]
                old = next(previous, None)
            else:
                source = old[0] if old_key == new_key else None
                yield by_order[new[0]], new[1], source
                new = next(current, None)
                if source:
                    old = next(previous, None)


def _insert_headings(db, target, plans, version_id_map, progress_callback):
    from app.services.adaptive_import.disk_counter import heading_counts

    output, size, count = [], 0, 0
    with heading_counts() as counts:
        for index, (plan, block, source) in enumerate(_merged_heading_rows(db, target, plans)):
            title = _heading_text(block.data, block.plain_text) if block else source.text
            if not title:
                continue
            slug = _unique_slug(title, index, counts)
            output.append({
                "id": uuid.uuid4(), "conversation_id": target.id, "message_id": plan.target_id,
                "message_version_id": version_id_map[plan.source_current_version_id],
                "render_block_id": block.id if block else None,
                "block_index": block.block_index if block else source.block_index,
                "heading_index": count, "level": _heading_level(block.data) if block else source.level,
                "text": title, "slug": slug, "order_key": plan.order_key,
                "created_at": source.created_at if source else utc_now(),
                "metadata_": {**(source.metadata_ or {}), "merged_from_heading_id": str(source.id)} if source else {},
            })
            count += 1
            size += len(title.encode()) + len(slug.encode())
            if len(output) >= MERGE_BATCH_SIZE or size >= 256 * 1024:
                insert_rows(db, Heading, output)
                output.clear()
                size = 0
                _report(progress_callback, "headings", 78, len(plans), len(plans))
    if output:
        insert_rows(db, Heading, output)
    _report(progress_callback, "headings", 80, len(plans), len(plans))
    return count


def _update_target_stats(
    db: Session,
    target: Conversation,
    plans: list[_MessagePlan],
) -> None:
    # Hash the target in reader order. Versions were copied in source UUID
    # order, and attachment rewrites may have changed their normalized text.
    rows = (
        db.query(Message.role, MessageVersion.plain_text)
        .join(MessageVersion, (Message.current_version_id == MessageVersion.id)
              & (Message.id == MessageVersion.message_id))
        .filter(Message.conversation_id == target.id)
        .order_by(Message.order_key)
        .yield_per(8)
    )
    first_user = None
    count = 0

    def texts():
        nonlocal first_user, count
        for row in rows:
            if row.role == "user" and first_user is None:
                first_user = row.plain_text
            count += 1
            yield row

    target.content_hash = conversation_hash(texts()) if plans else None
    if count != len(plans):
        raise ValueError("Merged conversation has a missing current version.")
    now = utc_now()
    target.message_count = len(plans)
    target.turn_count = count_turns(plans)
    target.first_user_message = first_user
    target.updated_at = now
    target.sort_time = now
    bump_offline_revision(target)


def _batches(items: Sequence, size: int):
    for offset in range(0, len(items), size):
        yield items[offset : offset + size]


def _enumerated_batches(items: Sequence, size: int):
    for offset in range(0, len(items), size):
        yield offset, items[offset : offset + size]


def _report(
    callback: MergeProgressCallback | None,
    phase: str,
    progress: int,
    processed: int,
    total: int,
) -> None:
    if callback is not None:
        callback(phase, progress, processed, total)
