import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import LargeBinary, bindparam, case, func, update
from sqlalchemy.orm import Session, joinedload

from app.models.annotation import ConversationAnnotation
from app.models.attachment import Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.heading import Heading
from app.services.conversation_revision import bump_offline_revision
from app.models.import_record import utc_now
from app.models.message import Message
from app.services.canonical.stream_persistence import conversation_hash, ordered_hash_rows
from app.services.editing.history_index import Identities, Plans, history_index
from app.services.editing.history_locations import copy_position, copy_subjects, remap_locator
from app.services.editing.errors import MessageEditError
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.models.source_message_ref import SourceMessageRef
from app.services.database.bulk_insert import insert_rows
from app.services.execution_control import business_progress
from app.services.assets.scanner import scan_status_allows_use
from app.services.editing.merge_attachment_recovery import MergeAttachmentRecovery, copied_versions, recover_occurrence_batch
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
# Indexed pages are also capped by bytes. In-place editing has no size
# index and retains the smaller validation batch.
INDEXED_VERSION_BATCH_SIZE = 200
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


def copy_conversation_history(
    db: Session,
    *,
    target: Conversation,
    sources: Sequence[Conversation],
    progress_callback: MergeProgressCallback | None = None,
    index_progress: Callable[[int], None] | None = None,
    selected_ids: Sequence[uuid.UUID] | None = None,
    operation: str = "conversation_merge",
) -> MergeCopyResult:
    with history_index() as plans:
        _message_plans(db, sources, plans, selected_ids)
        total = len(plans)
        _report(progress_callback, "creating", 5, 0, total)
        _version_mapping(db, plans, progress_callback)
        recovery = MergeAttachmentRecovery(
            target_id=target.id, maps_by_source={source.id: plans.attachment_map(source.id) for source in sources},
            missing_attachment_ids=plans.missing,
        )
        if selected_ids is None:
            _insert_attachments(db, target, recovery, operation)
        linked_versions = _prepare_attachment_recovery(db, plans, recovery, progress_callback, target, operation)
        _insert_messages(db, target, plans, plans.versions, progress_callback, operation)
        _insert_source_refs(db, target, plans, progress_callback, operation)
        version_count = _insert_versions(db, plans=plans, version_id_map=plans.versions,
                                         recovery=recovery, progress_callback=progress_callback)
        block_count = _insert_render_blocks(
            db, plans=plans, version_id_map=plans.versions, block_id_map=plans.blocks,
            recovery=recovery, total_messages=total, progress_callback=progress_callback,
        )
        attachment_count = _insert_attachment_links(
            db, plans.versions, linked_versions, recovery, progress_callback, total,
            exact=selected_ids is not None,
        )
        annotation_count = _insert_annotations(
            db, target=target, sources=sources, plans=plans, recovery=recovery,
            total_messages=total, progress_callback=progress_callback, operation=operation,
        )
        _validate_attachment_copy(db, target, plans.versions, plans.blocks, plans.attachments, progress_callback, total)
        copy_position(db, target, sources, plans, recovery)
        heading_count = _insert_headings(db, target, plans, plans.versions, progress_callback)
        _update_target_stats(db, target, plans)
        db.flush()
    _report(progress_callback, "search", 88, total, total)
    rebuild_search_documents_for_conversation(db, target.id, on_indexed=index_progress, new_copy=True)
    _report(progress_callback, "publishing", 98, total, total)
    return MergeCopyResult(total, version_count, block_count, annotation_count, heading_count,
                           attachment_count, recovery.summary())


def _insert_attachment_links(
    db: Session,
    version_id_map: Identities,
    linked_versions: Identities,
    recovery: MergeAttachmentRecovery,
    progress_callback: MergeProgressCallback | None,
    total_messages: int,
    *,
    exact: bool,
) -> int:
    copied = 0
    for version_ids in linked_versions.pages(INDEXED_VERSION_BATCH_SIZE):
        if exact:
            source_id, = recovery.maps_by_source
            copied += _copy_split_links(db, version_ids, version_id_map, recovery.mapping_for(source_id))
        else:
            copied += recover_occurrence_batch(db, recovery, [
                (identity, version_id_map[identity], recovery.mapping_for(linked_versions[identity]))
                for identity in version_ids
            ])
        business_progress(("attachment_links", copied))
        _report(progress_callback, "blocks", 65, total_messages, total_messages)
    return copied


def _copy_split_links(db, version_ids, versions, attachments):
    """Copy verified occurrences verbatim. A version-only link has no inferred block."""
    link = MessageVersionAttachment
    fields = ("occurrence_key", "placement", "relation_type", "display_order", "block_index",
              "display_mode", "alt_text", "caption")
    rows = db.query(link).filter(link.message_version_id.in_(version_ids)).order_by(
        link.message_version_id, link.display_order, link.id).yield_per(64)
    copied, batch, size = 0, [], 0
    for row in rows:
        detail = {name: getattr(row, name) for name in fields}
        batch.append(dict(id=uuid.uuid4(), message_version_id=versions[row.message_version_id],
                          attachment_id=attachments[row.attachment_id], **detail))
        size += sum(len(value.encode()) for value in detail.values() if isinstance(value, str))
        copied += 1
        if len(batch) >= MERGE_BATCH_SIZE or size >= 256 * 1024:
            insert_rows(db, link, batch)
            batch, size = [], 0
    insert_rows(db, link, batch)
    return copied


def _prepare_attachment_recovery(db, plans, recovery, progress_callback, target, operation):
    """Splits require intact owned references. Merges allow target-only placeholders."""
    linked_versions = plans.mapping("linked")
    checked = 0
    for version_ids in plans.versions.pages(INDEXED_VERSION_BATCH_SIZE):
        checked += len(version_ids)
        if operation != "conversation_merge":
            # Only copy the selected messages' referenced assets, including history.
            owners = {mid: plans.by_message(mid).source_conversation_id for mid, in db.query(
                MessageVersion.message_id).filter(MessageVersion.id.in_(version_ids)).distinct()}
            try:
                validate_source_attachment_integrity(
                    db, owners, version_ids, batch_size=INDEXED_VERSION_BATCH_SIZE, preserve_unlocated=True,
                )
            except ValueError as exc:
                raise MessageEditError(str(exc), 422, code="attachment_integrity_invalid") from exc
            source_id, = recovery.maps_by_source
            mapping = recovery.mapping_for(source_id)
            pending = set()
            for vid, aid in db.query(MessageVersionAttachment.message_version_id,
                                     MessageVersionAttachment.attachment_id).filter(
                    MessageVersionAttachment.message_version_id.in_(version_ids)).yield_per(MERGE_BATCH_SIZE):
                if vid not in linked_versions:
                    linked_versions.put(vid, source_id, plans.versions.size_of(vid))
                if aid not in mapping:
                    pending.add(aid)
                if len(pending) == MERGE_BATCH_SIZE:
                    _insert_attachments(db, target, recovery, operation, pending)
                    pending.clear()
            if pending:
                _insert_attachments(db, target, recovery, operation, pending)
            business_progress(("split_references", checked))
            _report(progress_callback, "creating", 10, 0, len(plans))
            continue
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
            source_id = plans.by_message(version.message_id).source_conversation_id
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
                linked_versions.put(version.id, source_id, plans.versions.size_of(version.id))
        business_progress(("merge_references", checked))
        _report(progress_callback, "creating", 10, 0, len(plans))
    db.flush()
    return linked_versions


def validate_source_attachment_integrity(
    db: Session,
    source_conversation_by_message: dict[uuid.UUID, uuid.UUID],
    source_version_ids: list[uuid.UUID],
    *,
    batch_size: int = VERSION_BATCH_SIZE,
    preserve_unlocated: bool = False,
) -> None:
    """Reject broken source references before cloning them into a merge target.

    Target-side validation cannot detect an occurrence from source A that
    points at an Attachment owned by source B when both sources participate in
    the merge. Validate ownership and block identity against each source
    MessageVersion before any target messages, versions, blocks, or links are
    inserted.
    """
    for version_ids in _batches(source_version_ids, batch_size):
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
        blocks_by_version: dict[uuid.UUID, list] = {}
        for block in blocks:
            blocks_by_version.setdefault(block.message_version_id, []).append(block)

        owners = {}
        references_by_version: dict[uuid.UUID, set[uuid.UUID]] = {}
        block_references_by_version: dict[uuid.UUID, dict[int, set[uuid.UUID]]] = {}
        for version in versions:
            owner = source_conversation_by_message.get(version.message_id)
            if owner is None:
                raise ValueError("Source message version is outside the selected merge conversations.")
            owners[version.id] = owner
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

        # Check the owner on every occurrence, even on dense file-only messages.
        # A split keeps legacy links without a location. Operations rewriting the
        # source still require a real block for every link.
        link = MessageVersionAttachment
        links = (db.query(link.message_version_id, link.attachment_id, link.block_index,
                          Attachment.conversation_id, Attachment.deleted_at)
                 .outerjoin(Attachment, Attachment.id == link.attachment_id)
                 .filter(link.message_version_id.in_(version_ids)).yield_per(MERGE_BATCH_SIZE))
        for vid, aid, index, owner, deleted in links:
            if owner != owners[vid] or deleted is not None:
                raise ValueError("Source attachment is missing, inactive, or belongs to another conversation.")
            references_by_version[vid].discard(aid)
            if index is None and preserve_unlocated:
                continue
            if index not in block_references_by_version[vid]:
                raise ValueError("Source attachment occurrence points to a missing render block.")
            if aid not in block_references_by_version[vid][index]:
                raise ValueError("Source attachment occurrence does not match its render block reference.")
        if any(references_by_version.values()):
            raise ValueError("Source message attachment reference has no occurrence link.")


def _validate_attachment_copy(
    db: Session,
    target: Conversation,
    version_id_map: Identities,
    block_id_map: Identities,
    target_attachment_ids,
    progress_callback,
    total_messages,
) -> None:
    """Prove exact coverage without materializing the target graph in memory."""
    checked = 0
    for identity, in db.query(Attachment.id).filter(Attachment.conversation_id == target.id).yield_per(MERGE_BATCH_SIZE):
        if identity not in target_attachment_ids:
            raise ValueError("Merged attachment mapping is incomplete for the target conversation.")
        checked += 1
    if checked != len(target_attachment_ids):
        raise ValueError("Merged attachment mapping is incomplete for the target conversation.")
    validated_blocks = 0

    # A long Markdown conversation can contain far more RenderBlocks than
    # messages. Keep every validation query bounded by version batch so a
    # successful copy never ends with a PostgreSQL 65,535-bind-parameter
    # failure during its final integrity check.
    for version_batch in version_id_map.pages(INDEXED_VERSION_BATCH_SIZE, targets=True):
        versions = copied_versions(db, target.id, version_batch)
        if len(versions) != len(version_batch):
            raise ValueError("Merged message version mapping is incomplete.")
        blocks = db.query(
            RenderBlock.id, RenderBlock.message_version_id, RenderBlock.block_index, RenderBlock.block_type,
            RenderBlock.plain_text, RenderBlock.data, RenderBlock.sanitized_html,
        ).filter(
            RenderBlock.message_version_id.in_(version_batch)
        ).all()

        missing, positions = {}, {}
        blocks_by_version: dict[uuid.UUID, list] = {}
        for block in blocks:
            if not block_id_map.owns(block.id):
                raise ValueError("Merged render block mapping contains an unexpected block.")
            validated_blocks += 1
            blocks_by_version.setdefault(block.message_version_id, []).append(block)

        for version in versions:
            context = markdown_reference_context(
                version.display_text or "", blocks=version.blocks or [
                    _block_projection(block) for block in sorted(blocks_by_version.get(version.id, []), key=lambda b: b.block_index)
                ],
            )
            referenced_ids = attachment_markdown_ids(version.display_text) | attachment_blocks_ids(version.blocks or [], context)
            if any(identity not in target_attachment_ids for identity in referenced_ids):
                raise ValueError("Merged message contains an attachment reference outside the target conversation.")
            missing[version.id] = referenced_ids
            block_references: dict[int, set] = {}
            positions[version.id] = block_references
            for block in blocks_by_version.get(version.id, []):
                block_references[block.block_index] = attachment_block_ids(_block_projection(block), context)
                if any(identity not in target_attachment_ids for identity in block_references[block.block_index]):
                    raise ValueError("Merged render block contains an attachment reference outside the target conversation.")
                referenced_ids.update(block_references[block.block_index])

        link = MessageVersionAttachment
        links = db.query(link.message_version_id, link.attachment_id, link.block_index).filter(
            link.message_version_id.in_(version_batch)).yield_per(MERGE_BATCH_SIZE)
        for vid, aid, index in links:
            if aid not in target_attachment_ids:
                raise ValueError("Merged attachment occurrence points outside the target conversation.")
            missing[vid].discard(aid)
            if index is not None and index not in positions[vid]:
                raise ValueError("Merged attachment occurrence points to a missing render block.")
            if index is not None and aid not in positions[vid][index]:
                raise ValueError("Merged attachment occurrence does not match its render block reference.")
        if any(missing.values()):
            raise ValueError("Merged message attachment reference has no occurrence link on its current version.")

        business_progress(("validate_copy", version_batch[-1]))
        _report(progress_callback, "blocks", 74, total_messages, total_messages)
    if validated_blocks != len(block_id_map):
        raise ValueError("Merged render block mapping is incomplete.")


def _insert_attachments(db, target, recovery, operation, selected=None):
    copied = 0
    output = []
    for batch in _batches(list(recovery.maps_by_source), MERGE_BATCH_SIZE):
        rows = (
            db.query(Attachment)
            .options(joinedload(Attachment.asset_object))
            .filter(Attachment.conversation_id.in_(batch), Attachment.deleted_at.is_(None))
            .order_by(Attachment.created_at, Attachment.id)
            .yield_per(MERGE_BATCH_SIZE)
        )
        if selected is not None:
            rows = rows.filter(Attachment.id.in_(selected))
        for row in rows:
            copied += 1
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
                "source_type": operation,
                "source_attachment_id": str(row.id),
                "metadata_": {**(row.metadata_ or {}), ("merged_from_source_type" if selected is None else "copied_from_source_type"): row.source_type},
                "resolution_status": row.resolution_status,
                "created_at": row.created_at,
                "deleted_at": None,
            })
            if len(output) >= MERGE_BATCH_SIZE:
                insert_rows(db, Attachment, output)
                output.clear()
    if output:
        insert_rows(db, Attachment, output)
    if selected is not None and copied != len(selected):
        raise ValueError("A selected attachment is no longer available.")


def _ordered_sources(sources: Sequence[Conversation], column):
    for batch in _batches(sources, MERGE_BATCH_SIZE):
        ranks = {source.id: index for index, source in enumerate(batch)}
        yield column.in_(list(ranks)), case(ranks, value=column)


def _message_plans(db, sources, plans, selected_ids):
    if selected_ids is None:
        conditions = _ordered_sources(sources, Message.conversation_id)
    else:
        if len(sources) != 1 or not selected_ids:
            raise ValueError("A split must have one source and a non-empty selection.")
        # The split planner has sorted these keys in canonical source order.
        conditions = (((Message.conversation_id == sources[0].id) & Message.id.in_(batch), None)
                      for batch in _batches(selected_ids, MERGE_BATCH_SIZE))
    for selected, ordering in conditions:
        rows = db.query(
            Message.id, Message.conversation_id, Message.current_version_id, Message.role, Message.author_label,
            Message.turn_index, Message.created_at, Message.content_hash, Message.estimated_height,
            Message.block_count, Message.char_count, Message.is_heavy, Message.order_key,
        ).filter(selected, Message.is_deleted.is_(False))
        if ordering is not None:
            rows = rows.order_by(ordering)
        for row in rows.order_by(Message.order_key, Message.created_in_system_at, Message.id).yield_per(MERGE_BATCH_SIZE):
            if row.current_version_id is None:
                raise ValueError("Source message has no current version.")
            plans.append(row)
            if len(plans) % MERGE_BATCH_SIZE == 0:
                business_progress(("plan_messages", len(plans)))
    if selected_ids is not None and len(plans) != len(selected_ids):
        raise MessageEditError("Split source changed. Review the selection and retry.", 409,
                               code="SPLIT_SOURCE_CHANGED")


def _version_mapping(db, plans, progress_callback):
    body = MessageVersion.display_text
    size = (func.octet_length(body) + func.coalesce(func.pg_column_size(MessageVersion.blocks), 0)
            if db.get_bind().dialect.name == 'postgresql'
            else func.length(body.cast(LargeBinary)) + func.coalesce(func.length(MessageVersion.blocks.cast(LargeBinary)), 0))
    for batch in plans.pages(MERGE_BATCH_SIZE):
        current = {plan.source_id: plan.source_current_version_id for plan in batch}
        rows = (db.query(MessageVersion.id, MessageVersion.message_id, size)
                .filter(MessageVersion.message_id.in_(list(current)))
                .order_by(MessageVersion.message_id, MessageVersion.version_number).yield_per(MERGE_BATCH_SIZE))
        for vid, mid, length in rows:
            plans.versions.put(vid, uuid.uuid4(), length)
            if current.get(mid) == vid:
                del current[mid]
        if current:
            raise ValueError("Current version is missing for a source message.")
        business_progress(("map_versions", len(plans.versions)))
        _report(progress_callback, "creating", 7, 0, len(plans))


def _insert_messages(
    db: Session,
    target: Conversation,
    plans: Plans,
    version_id_map: Identities,
    progress_callback: MergeProgressCallback | None,
    operation: str,
) -> None:
    now = utc_now()
    processed = 0
    for batch in plans.pages(MERGE_BATCH_SIZE):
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
                    "source_type": operation,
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
        processed += len(batch)
        progress = 10 + round(12 * processed / max(len(plans), 1))
        _report(progress_callback, "messages", progress, processed, len(plans))


def _insert_source_refs(db, target, plans, progress_callback, operation):
    copied = 0
    for batch in plans.pages(MERGE_BATCH_SIZE):
        _copy_source_batch(db, target, batch, operation)
        copied += len(batch)
        business_progress(("source_refs", copied))
        _report(progress_callback, "source_refs", 24, len(plans), len(plans))


def _copy_source_batch(
    db: Session,
    target: Conversation,
    plans,
    operation: str,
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
            if operation == "conversation_merge":
                metadata["merged_from_message_id"] = str(plan.source_id)
            else:
                metadata.update(source_operation=operation, source_order_key=plan.source_order_key,
                                source_version_id=str(plan.source_current_version_id),
                                split_from_message_id=str(plan.source_id))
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
                    "raw_metadata": {"source_operation": operation, "source_order_key": plan.source_order_key,
                                     "source_version_id": str(plan.source_current_version_id)},
                    "created_at": now,
                }
                for plan in batch
            ],
        )


def _insert_versions(
    db: Session,
    *,
    plans: Plans,
    version_id_map: Identities,
    recovery: MergeAttachmentRecovery,
    progress_callback: MergeProgressCallback | None,
) -> int:
    current_count = 0
    changed = []
    copied = 0
    for source_ids in version_id_map.pages(INDEXED_VERSION_BATCH_SIZE):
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
            plan = plans.by_message(row.message_id)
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
        if changed:
            db.execute(update(Message.__table__).where(
                Message.id.in_(changed), Message.current_version_id == MessageVersion.id,
                Message.id == MessageVersion.message_id,
            ).values(content_hash=MessageVersion.content_hash))
            changed.clear()
        copied += len(output)
        progress = 24 + round(24 * copied / max(len(version_id_map), 1))
        business_progress(("copy_versions", copied))
        _report(progress_callback, "versions", progress, len(plans), len(plans))
    if copied != len(version_id_map) or current_count != len(plans):
        raise ValueError("Merge sources changed during version copy.")
    return copied


def _insert_render_blocks(
    db: Session,
    *,
    plans: Plans,
    version_id_map: Identities,
    block_id_map: Identities,
    recovery: MergeAttachmentRecovery,
    total_messages: int,
    progress_callback: MergeProgressCallback | None,
) -> int:
    copied = 0
    for version_ids in version_id_map.pages(INDEXED_VERSION_BATCH_SIZE):
        versions = db.query(MessageVersion.id, MessageVersion.message_id, MessageVersion.display_text, MessageVersion.blocks).filter(
            MessageVersion.id.in_(version_ids),
        ).all()
        contexts = _version_reference_contexts(db, versions)
        mappings = {row.id: recovery.mapping_for(plans.by_message(row.message_id).source_conversation_id) for row in versions}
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
        business_progress(("copy_blocks", version_ids[-1]))
    _report(progress_callback, "blocks", 65, total_messages, total_messages)
    return copied


def _insert_annotations(
    db: Session,
    *,
    target: Conversation,
    sources: Sequence[Conversation],
    plans: Plans,
    recovery: MergeAttachmentRecovery,
    operation: str,
    total_messages: int,
    progress_callback: MergeProgressCallback | None,
) -> int:
    selection = operation != "conversation_merge"
    source_conversation_ids = [source.id for source in sources]
    annotation_id_map, message_id_map, version_id_map = plans.annotations, plans.messages, plans.versions
    conflicts = plans.mapping("annotation-conflict")
    for batch in _batches(source_conversation_ids, MERGE_BATCH_SIZE):
        for row in db.query(ConversationAnnotation.id, ConversationAnnotation.message_id,
                            ConversationAnnotation.conversation_id).filter(
            ConversationAnnotation.conversation_id.in_(batch), ConversationAnnotation.is_deleted.is_(False),
            ConversationAnnotation.subject_key.in_(copy_subjects(target)),
        ).yield_per(MERGE_BATCH_SIZE):
            if ((row.message_id is None and not selection) or
                    (row.message_id in message_id_map
                     and plans.by_message(row.message_id).source_conversation_id == row.conversation_id)):
                annotation_id_map[row.id] = uuid.uuid4()
    if not annotation_id_map:
        _report(progress_callback, "annotations", 72, total_messages, total_messages)
        return 0

    rows = (
        row for batch in annotation_id_map.pages(MERGE_BATCH_SIZE)
        for row in db.query(
            ConversationAnnotation.id,
            ConversationAnnotation.conversation_id,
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
        .filter(ConversationAnnotation.id.in_(batch),
                ConversationAnnotation.subject_key.in_(copy_subjects(target)),
                ConversationAnnotation.is_deleted.is_(False))
        .yield_per(MERGE_BATCH_SIZE)
    )
    output: list[dict] = []
    copied = 0
    for row in rows:
        mapping = recovery.mapping_for(row.conversation_id)
        # A note can be the only remaining reference to an object. Its
        # attachment must belong to this source even when the text is copied.
        references = attachment_markdown_ids(row.comment_markdown or "")
        if selection:
            missing = [identity for identity in references if identity not in mapping]
            for batch in _batches(missing, MERGE_BATCH_SIZE):
                _insert_attachments(db, target, recovery, operation, batch)
            if any(identity not in mapping for identity in references):
                raise MessageEditError("An annotation attachment is unavailable.", 422,
                                       code="attachment_integrity_invalid")
        elif references:
            recovery.ensure_references(db, row.conversation_id, references)
        metadata = remap_locator(row.metadata_ or {}, plans, target.id, row.conversation_id, mapping)
        metadata["split_from_annotation_id" if selection else "merged_from_annotation_id"] = str(row.id)
        if row.conflict_of_id in annotation_id_map:
            conflicts[annotation_id_map[row.id]] = annotation_id_map[row.conflict_of_id]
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
                "comment_markdown": rewrite_attachment_markdown(row.comment_markdown, mapping),
                "anchor_status": row.anchor_status,
                "revision": row.revision,
                "is_deleted": False,
                "conflict_of_id": None,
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
    if copied != len(annotation_id_map):
        raise ValueError("Source annotations changed during copy.")
    # An annotation may refer to a conflict parent in a later batch.
    table = ConversationAnnotation.__table__
    for batch in conflicts.pages(MERGE_BATCH_SIZE):
        db.execute(update(table).where(table.c.id == bindparam("child_id"),
                                       table.c.conversation_id == target.id)
                   .values(conflict_of_id=bindparam("parent_id")),
                   [{"child_id": child, "parent_id": conflicts[child]} for child in batch])
    _report(progress_callback, "annotations", 72, total_messages, total_messages)
    return copied


def _merged_heading_rows(db, target, plans):
    """Read rewritten current blocks in destination order, even with a stale source TOC."""
    for batch in plans.pages(MERGE_BATCH_SIZE):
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
                business_progress(("copy_headings", count))
                _report(progress_callback, "headings", 78, len(plans), len(plans))
    if output:
        insert_rows(db, Heading, output)
    _report(progress_callback, "headings", 80, len(plans), len(plans))
    return count


def _update_target_stats(
    db: Session,
    target: Conversation,
    plans: Plans,
) -> None:
    # Hash the target in reader order. Versions were copied in source UUID
    # order, and attachment rewrites may have changed their normalized text.
    rows = ordered_hash_rows(db, target.id)
    first_user = None
    count = 0

    def texts():
        nonlocal first_user, count
        for row in rows:
            if row.plain_text is None:
                raise ValueError("Merged conversation has a missing current version.")
            if row.role == "user" and first_user is None:
                first_user = row.plain_text
            count += 1
            yield row

    try:
        target.content_hash = conversation_hash(texts()) if plans else None
    finally:
        rows.close()
    if count != len(plans):
        raise ValueError("Merged conversation has a missing current version.")
    now = utc_now()
    target.message_count = len(plans)
    target.turn_count = plans.turns.count
    target.first_user_message = first_user
    target.updated_at = now
    target.sort_time = now
    bump_offline_revision(target)


def _batches(items: Sequence, size: int):
    for offset in range(0, len(items), size):
        yield items[offset : offset + size]


def _report(
    callback: MergeProgressCallback | None,
    phase: str,
    progress: int,
    processed: int,
    total: int,
) -> None:
    if callback is not None:
        callback(phase, progress, processed, total)
