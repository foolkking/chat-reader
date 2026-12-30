from __future__ import annotations

import hashlib
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from struct import Struct
from tempfile import SpooledTemporaryFile

from sqlalchemy import LargeBinary, Text, case, func, or_, select
from sqlalchemy.orm import Session

from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.services.canonical.block_builder import build_basic_render_blocks
from app.services.import_pipeline.canonical_draft import (
    BLOCK_BUILDER_VERSION,
    MARKDOWN_PARSER_VERSION,
    NORMALIZER_VERSION,
    SEARCH_DOCUMENT_VERSION,
    content_hash,
)
from app.services.search.search_indexer import rebuild_search_and_toc_for_conversation
from app.services.editing.message_edit_service import refresh_conversation_stats

_KEY = Struct('!16sQ')
_PAGE_BYTES = 512 * 1024
YIELD_SECONDS = 2.0


@dataclass(frozen=True)
class DerivedRebuildResult:
    conversation_id: uuid.UUID
    rebuilt_versions: int
    rebuilt_blocks: int
    indexed_messages: int = 0
    stage_ms: dict = field(default_factory=dict)


def _lock_rebuild_target(db: Session, conversation_id: uuid.UUID) -> int:
    # Take the parent lock before touching children. KEY SHARE lets deletion
    # mark the conversation deleted, while its FOR UPDATE cascade waits for
    # this transaction to release the message and index rows.
    target = select(Conversation.offline_revision).where(
        Conversation.id == conversation_id, Conversation.deleted_at.is_(None),
    ).with_for_update(read=True, key_share=True)
    revision = db.scalar(target)
    if revision is None:
        raise ValueError("Conversation not found.")
    return revision


@contextmanager
def _version_pages(db, conversation_id, enabled, revision, resume):
    """Freeze the work list before the first commit, without retaining all IDs.

    A server-side cursor cannot survive the worker's commit boundaries. Only
    fixed-width keys and lengths, never message bodies, enter the spool.
    """
    if not enabled:
        yield 0, (), None, 0, 0, 0
        return
    from app.services.adaptive_import.memory_budget import checkpoint

    body = MessageVersion.display_text
    size = (func.octet_length(body) if db.get_bind().dialect.name == "postgresql"
            else func.length(body.cast(LargeBinary)))
    stmt = (select(MessageVersion.id, size)
            .join(Message, Message.id == MessageVersion.message_id)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.order_key, MessageVersion.version_number))
    # The cursor is meaningful only for this exact ordered work list and
    # builder generation. A revision also catches same-size in-place edits.
    signature = hashlib.sha256(repr((str(conversation_id), revision, NORMALIZER_VERSION,
        MARKDOWN_PARSER_VERSION, BLOCK_BUILDER_VERSION, SEARCH_DOCUMENT_VERSION)).encode())
    with SpooledTemporaryFile(max_size=64 * 1024) as spool:
        with db.execute(stmt, execution_options={"yield_per": 256}) as keys:
            for n, (vid, length) in enumerate(keys):
                if n % 256 == 0:
                    checkpoint()
                record = _KEY.pack(vid.bytes, length)
                signature.update(record)
                spool.write(record)
        total = spool.tell() // _KEY.size
        fingerprint = signature.hexdigest()
        offset = blocks = elapsed = 0
        if (isinstance(resume, dict) and resume.get("fingerprint") == fingerprint
                and type(resume.get("done")) is int and 0 < resume["done"] <= total
                and type(resume.get("blocks")) is int and resume["blocks"] >= 0
                and type(resume.get("elapsed_us")) is int and resume["elapsed_us"] >= 0):
            spool.seek((resume["done"] - 1) * _KEY.size)
            if _KEY.unpack(spool.read(_KEY.size))[0].hex() == resume.get("last"):
                offset, blocks, elapsed = resume["done"], resume["blocks"], resume["elapsed_us"]
        spool.seek(offset * _KEY.size)

        def pages():
            batch, used = [], 0
            while record := spool.read(_KEY.size):
                key, length = _KEY.unpack(record)
                if batch and (len(batch) == 50 or used + length > _PAGE_BYTES):
                    yield batch
                    batch, used = [], 0
                batch.append(uuid.UUID(bytes=key))
                used += length
            if batch:
                yield batch

        yield total, pages(), fingerprint, offset, blocks, elapsed


def _sync_blocks(db, projections):
    """Keep the ID for each surviving version/index pair, writing only changes."""
    from app.services.adaptive_import.memory_budget import checkpoint

    postgres = db.get_bind().dialect.name == "postgresql"
    if postgres:
        from sqlalchemy.dialects.postgresql import JSONB, insert
        comparison_type = JSONB
    else:
        from sqlalchemy.dialects.sqlite import insert
        comparison_type = Text
    table = RenderBlock.__table__
    old = table.c
    stmt = insert(table)
    new = stmt.excluded
    fields = ("block_type", "plain_text", "char_count", "collapsed_by_default", "render_priority")
    changed = or_(*(old[name].is_distinct_from(new[name]) for name in fields),
                  old.data.cast(comparison_type).is_distinct_from(new.data.cast(comparison_type)))
    stmt = stmt.on_conflict_do_update(
        index_elements=[old.message_version_id, old.block_index],
        set_={**{name: new[name] for name in fields}, "data": new.data, "sanitized_html": None,
              "estimated_height": None, "measured_height": None},
        where=changed,
    )
    batch, size, lengths = [], 0, {}
    for version_id, blocks in projections:
        lengths[version_id] = len(blocks)
        for index, block in enumerate(blocks):
            batch.append({"id": uuid.uuid4(), "message_version_id": version_id, **_block_payload(index, block)})
            size += len((block.plain_text or "").encode())
            if size >= _PAGE_BYTES or len(batch) == 128:
                db.execute(stmt, batch)
                checkpoint()
                batch, size = [], 0
    if batch:
        db.execute(stmt, batch)
    keep = case(*((RenderBlock.message_version_id == vid, length) for vid, length in lengths.items()))
    db.query(RenderBlock).filter(RenderBlock.message_version_id.in_(lengths), or_(
        RenderBlock.block_index < 0, RenderBlock.block_index >= keep,
    )).delete(synchronize_session=False)


def rebuild_conversation_derived_data(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    progress_callback=None,
    rebuild_versions: bool = True,
    message_ids: list[uuid.UUID] | None = None,
    commit_batches: bool = False,
    resume=None,
    save_batch=None,
) -> DerivedRebuildResult | None:
    if save_batch and (not commit_batches or not rebuild_versions):
        raise ValueError("Version checkpoints require committed version batches.")
    revision = _lock_rebuild_target(db, conversation_id)

    stage_ms = {}
    started = time.perf_counter()
    next_turn_check = time.monotonic() + YIELD_SECONDS
    with _version_pages(db, conversation_id, rebuild_versions, revision, resume if save_batch else None) as work:
        total, pages, fingerprint, rebuilt_versions, rebuilt_blocks, prior_us = work
        # An edit during every pause used to invalidate the cursor and leave
        # the worker repeating the same prefix indefinitely. Rebuild that
        # prefix from scratch, but double the next yield point on invalidation.
        # This affects scheduling only. Every batch still commits under its
        # own claim and checks for deletion, cancellation and memory pressure.
        yield_after = 0
        if not rebuilt_versions and isinstance(resume, dict) and type(resume.get("done")) is int:
            yield_after = max(0, 2 * resume["done"])
        for batch_ids in pages:
            rows = (db.query(MessageVersion, Message)
                    .join(Message, Message.id == MessageVersion.message_id)
                    .filter(Message.conversation_id == conversation_id, MessageVersion.id.in_(batch_ids))
                    .order_by(Message.order_key, MessageVersion.version_number)
                    .populate_existing().with_for_update(of=Message, key_share=True)
                    .all())
            if len(rows) != len(batch_ids):
                raise ValueError("Conversation versions changed during rebuild.")
            projections = []
            for version, message in rows:
                blocks = build_basic_render_blocks(version.display_text)
                # Manual edits and raw-text imports index the exact Markdown.
                # Flattening it on a later rebuild drops headings' markers,
                # fence languages and link destinations. A rewritten archive
                # body no longer equals its original text and must be rederived.
                if version.plain_text != version.display_text:
                    version.plain_text = "\n\n".join(block.plain_text or "" for block in blocks).strip()
                version.content_hash = content_hash(version.display_text, message.role)
                version.blocks = []
                version.normalizer_version = NORMALIZER_VERSION
                version.markdown_parser_version = MARKDOWN_PARSER_VERSION
                version.block_builder_version = BLOCK_BUILDER_VERSION
                version.search_document_version = SEARCH_DOCUMENT_VERSION
                projections.append((version.id, blocks))
                if message.current_version_id == version.id:
                    message.content_hash = version.content_hash
                    message.block_count = len(blocks)
                    message.char_count = len(version.display_text)
                    message.is_heavy = message.char_count > 12000 or message.block_count > 80
                rebuilt_versions += 1
                rebuilt_blocks += len(blocks)
            _sync_blocks(db, projections)
            del projections, rows, blocks
            db.flush()
            progress = min(85, 10 + round(75 * rebuilt_versions / max(total, 1)))
            if save_batch:
                # Flush the cursor in the same transaction as its block writes.
                # Never pause an open cursor or publish a completion at a yield.
                now = time.monotonic()
                check_turn = now >= next_turn_check and rebuilt_versions >= yield_after
                if check_turn:
                    next_turn_check = now + YIELD_SECONDS
                state = dict(fingerprint=fingerprint, last=batch_ids[-1].hex, done=rebuilt_versions,
                             blocks=rebuilt_blocks, elapsed_us=prior_us + round((time.perf_counter() - started) * 1e6))
                yielded = save_batch(state, total, progress, check_turn)
                db.commit()
                if yielded:
                    return None
            # Let interactive deletion cancel at a committed batch boundary.
            elif commit_batches:
                db.commit()
            if progress_callback and not save_batch:
                progress_callback("rebuilding_versions", progress, rebuilt_versions, total)
            if commit_batches:
                _lock_rebuild_target(db, conversation_id)
    if rebuild_versions:
        for obj in list(db.identity_map.values()):
            if isinstance(obj, RenderBlock):
                db.expire(obj)

    # Derived indexes and render blocks are rebuilt asynchronously after the
    # user mutation has committed. They must not create a second conversation
    # revision, otherwise the mutation response becomes stale immediately.
    stage_ms["versions"] = round(prior_us / 1000 + (time.perf_counter() - started) * 1000, 3)
    started = time.perf_counter()
    refresh_conversation_stats(db, conversation_id, bump_revision=False)
    stage_ms["statistics"] = round((time.perf_counter() - started) * 1000, 3)
    if commit_batches:
        # Separate the statistics write from the index rebuild as well.  This
        # gives a pending conversation delete a transaction boundary before
        # the comparatively expensive search/TOC derivation begins.
        db.commit()
    if progress_callback:
        progress_callback("rebuilding_indexes", 90, rebuilt_versions, total)
    if commit_batches:
        _lock_rebuild_target(db, conversation_id)
    started = time.perf_counter()
    if message_ids is None:
        rebuild_search_and_toc_for_conversation(db, conversation_id)
    else:
        rebuild_search_and_toc_for_conversation(db, conversation_id, message_ids=message_ids)
    stage_ms["indexes"] = round((time.perf_counter() - started) * 1000, 3)
    indexed_messages = len(message_ids) if message_ids is not None else db.query(Message.id).filter(
        Message.conversation_id == conversation_id, Message.is_deleted.is_(False)).count()
    if progress_callback:
        progress_callback("rebuilding_indexes", 98, indexed_messages, indexed_messages)
    db.add(
        ConversationEvent(
            id=uuid.uuid4(),
            conversation_id=conversation_id,
            event_type="derived_data_rebuilt",
            payload={
                "normalizer_version": NORMALIZER_VERSION,
                "markdown_parser_version": MARKDOWN_PARSER_VERSION,
                "block_builder_version": BLOCK_BUILDER_VERSION,
                "search_document_version": SEARCH_DOCUMENT_VERSION,
                "rebuilt_versions": rebuilt_versions,
                "rebuilt_blocks": rebuilt_blocks,
                "rebuild_versions": rebuild_versions,
                "indexed_messages": indexed_messages,
                "scope": "messages" if message_ids is not None else "conversation",
                "stage_ms": stage_ms,
            },
            created_by="system",
        )
    )
    db.flush()
    return DerivedRebuildResult(conversation_id, rebuilt_versions, rebuilt_blocks, indexed_messages, stage_ms)


def _block_payload(index, block) -> dict:
    return {
        "block_index": index,
        "block_type": block.block_type,
        "plain_text": block.plain_text,
        "data": block.data,
        "char_count": block.char_count,
        "collapsed_by_default": block.collapsed_by_default,
        "render_priority": block.render_priority,
    }
