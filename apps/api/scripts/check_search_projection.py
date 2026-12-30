"""Host maintenance. Read one stable page or repair a freshly confirmed page."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import hmac
from itertools import groupby
import json
from pathlib import Path
import time
import uuid

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import engine
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.models.render_block import RenderBlock
from app.services.import_pipeline.canonical_draft import SEARCH_DOCUMENT_VERSION
from app.services.search.projection_check import inspect_projection
from app.services.search.search_indexer import (
    rebuild_search_and_toc_for_conversation,
    rebuild_search_documents_for_conversation,
)


class ReviewError(RuntimeError):
    pass


def _hash(value):
    return hashlib.sha256(json.dumps(value, default=str, sort_keys=True).encode()).hexdigest()


def _attachment_placements(db, cid, drift, totals):
    """Independently compare source uses, actual blocks and links, one version at a time.

    A join starting at the links cannot find a version that lost every link.
    Read the three streams by version, including historical and deleted messages.
    """
    from app.services.editing.attachment_reference_rewriter import (
        attachment_block_ids, attachment_source_references, markdown_reference_context,
    )
    from app.services.editing.merge_attachment_recovery import _occurrence_counts

    link = MessageVersionAttachment
    candidates = (select(MessageVersion.id)
                  .join(Message, Message.id == MessageVersion.message_id)
                  .where(Message.conversation_id == cid, or_(
                      MessageVersion.display_text.ilike('%cr-asset://%'),
                      select(RenderBlock.id).where(RenderBlock.message_version_id == MessageVersion.id,
                          RenderBlock.block_type.in_(('image', 'attachment'))).correlate(MessageVersion).exists(),
                      select(link.id).where(link.message_version_id == MessageVersion.id,
                          link.block_index.is_not(None)).correlate(MessageVersion).exists())))
    versions = db.execute(select(MessageVersion.id, MessageVersion.message_id, MessageVersion.display_text)
                          .where(MessageVersion.id.in_(candidates)).order_by(MessageVersion.id)
                          .execution_options(yield_per=2))
    blocks = db.execute(select(RenderBlock.message_version_id, RenderBlock.block_index, RenderBlock.block_type,
                               RenderBlock.plain_text, RenderBlock.data, RenderBlock.sanitized_html)
                        .where(RenderBlock.message_version_id.in_(candidates))
                        .order_by(RenderBlock.message_version_id, RenderBlock.block_index)
                        .execution_options(yield_per=8))
    links = db.execute(select(link.message_version_id, link.attachment_id, link.block_index)
                       .where(link.message_version_id.in_(candidates))
                       .order_by(link.message_version_id, link.display_order, link.id)
                       .execution_options(yield_per=128))

    def groups(rows):
        stream = groupby(rows, key=lambda row: row.message_version_id)
        current = next(stream, None)

        def take(vid):
            nonlocal current
            if current is None or current[0] != vid:
                return []
            data = list(current[1])
            current = next(stream, None)
            return data
        return take

    take_blocks, take_links = groups(blocks), groups(links)
    for vid, mid, body in versions:
        rows, actual = take_blocks(vid), take_links(vid)
        projections = [dict(row._mapping) for row in rows]
        context = markdown_reference_context(body, blocks=projections)
        projected = {b['block_index']: attachment_block_ids(b, context) for b in projections}
        expected, uses = _occurrence_counts(rows, projected, context)
        actual_ids = [row.attachment_id for row in actual]
        totals['source_occurrences'] += sum(uses.values())
        by_block = Counter((row.block_index, row.attachment_id) for row in actual)
        for row in actual:
            if (row.block_index in projected
                    and row.attachment_id not in projected[row.block_index]):
                drift.add('source.attachment_placement', mid)
        needed = Counter()
        for index, counts in expected.items():
            needed.update(counts)
            for asset, count in counts.items():
                if by_block[index, asset] > count:
                    drift.add('source.attachment_placement', mid)
        missing = (needed | uses) - Counter(actual_ids)
        for _ in range(sum(missing.values())):
            drift.add('source.attachment_missing_link', mid)
        if uses and uses == Counter(actual_ids):
            ordered = []
            for occurrence in attachment_source_references(body):
                try:
                    ordered.append(uuid.UUID(occurrence.identifier))
                except ValueError:
                    continue
            if ordered != actual_ids:
                drift.add('source.attachment_order', mid)


def _sources(db, conversation, drift, totals, *, verify_files):
    """Check business references independently. Never derive new business rows."""
    cid = conversation.id
    link = (db.query(Project.owner_user_id).select_from(ProjectConversation)
            .join(Project, Project.id == ProjectConversation.project_id)
            .filter(ProjectConversation.conversation_id == cid).one_or_none())
    if link and link[0] != conversation.owner_user_id:
        drift.add('source.project_owner')
    totals['projects_linked'] += int(link is not None)
    versions = (db.query(Message.id, Message.current_version_id, Message.is_deleted, Message.block_count,
                         MessageVersion.id, MessageVersion.search_document_version, func.count(RenderBlock.id),
                         func.min(RenderBlock.block_index), func.max(RenderBlock.block_index))
                .select_from(Message).join(MessageVersion, MessageVersion.message_id == Message.id)
                .outerjoin(RenderBlock, RenderBlock.message_version_id == MessageVersion.id)
                .filter(Message.conversation_id == cid).group_by(Message.id, MessageVersion.id))
    for mid, current, deleted, count, vid, revision, n, low, high in versions.yield_per(128):
        active = not deleted and current == vid
        totals['current_versions' if active else 'historical_versions'] += 1
        totals['older_index_version'] += int(revision != SEARCH_DOCUMENT_VERSION)
        totals['render_blocks'] += n
        if (n and (low != 0 or high != n - 1)) or (active and count != n):
            drift.add('source.block_sequence', mid)
    refs = (db.query(Message.id, Message.current_version_id, Message.is_deleted,
                     MessageVersionAttachment.message_version_id, MessageVersionAttachment.display_order,
                     MessageVersionAttachment.block_index, RenderBlock.id, MessageVersionAttachment.occurrence_key,
                     Attachment.conversation_id, Attachment.asset_object_id, Attachment.deleted_at,
                     AssetObject.id, AssetObject.status, AssetObject.storage_key, AssetObject.byte_size,
                     AssetObject.sha256).select_from(Message)
            .join(MessageVersion, MessageVersion.message_id == Message.id)
            .join(MessageVersionAttachment, MessageVersionAttachment.message_version_id == MessageVersion.id)
            .outerjoin(RenderBlock, and_(RenderBlock.message_version_id == MessageVersion.id,
                                         RenderBlock.block_index == MessageVersionAttachment.block_index))
            .outerjoin(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
            .outerjoin(AssetObject, AssetObject.id == Attachment.asset_object_id)
            .filter(Message.conversation_id == cid)
            .order_by(AssetObject.id, MessageVersion.id, MessageVersionAttachment.display_order,
                      MessageVersionAttachment.id))
    last_object = None
    root = Path(get_settings().asset_storage_dir).resolve()
    for (mid, current, deleted, vid, position, block_index, block, occurrence, owner, asset, removed,
         oid, state, key, size, digest) in refs.yield_per(64):
        totals['current_references' if not deleted and current == vid else 'historical_references'] += 1
        if owner != cid or position < 0 or not occurrence:
            drift.add('source.attachment_reference', mid)
        if block_index is not None and block is None:
            drift.add('source.attachment_block', mid)
        if block_index is None:
            totals['unanchored_references'] += 1
        if asset and not oid:
            drift.add('source.missing_object', mid)
        if removed or not asset or state != 'available':
            totals['unavailable_references'] += 1
        if not oid or last_object == oid:
            continue
        last_object = oid
        totals['objects_per_conversation'] += 1
        if not verify_files or state != 'available':
            continue
        path = root / key
        try:
            if (not key or Path(key).anchor or '\\' in key or not path.is_relative_to(root)
                    or path.resolve(strict=True) != path
                    or not path.is_file() or path.stat().st_size != size):
                raise OSError
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                    raise OSError
        except (OSError, ValueError):
            drift.add('source.object_bytes', mid)
        else:
            totals['verified_objects'] += 1
    _attachment_placements(db, cid, drift, totals)


def _busy(db, conversation):
    return db.query(BackgroundJob.id).filter(
        BackgroundJob.job_type.in_(('conversation_derived_rebuild', 'toc_refresh')),
        BackgroundJob.status.in_(('queued', 'processing', 'cancelling')),
        or_(BackgroundJob.payload['conversation_id'].as_string() == str(conversation.id),
            and_(BackgroundJob.owner_user_id == conversation.owner_user_id,
                 BackgroundJob.job_type == 'toc_refresh',
                 BackgroundJob.payload['section_scope'].as_string() == 'all_conversations')),
    ).first() is not None


def _checkpoint(db, offset):
    """Bind an offset to a stable ordered prefix without emitting any IDs."""
    if not offset:
        return None
    rows = db.scalars(select(Conversation.id).where(Conversation.deleted_at.is_(None))
                      .order_by(Conversation.id).limit(offset).execution_options(yield_per=1024))
    digest = hashlib.sha256()
    count = 0
    for cid in rows:
        digest.update(cid.bytes)
        count += 1
    if count != offset:
        raise ReviewError('Page boundary moved. Restart the scan.')
    return digest.hexdigest()


def _repair_revision(db, cid):
    """Bind approval to the actual row revisions of the proposed repair.

    Replacing text in the same version, or corrupting the same document again,
    can leave both the canonical version and every difference count unchanged.
    Read only row identities and PostgreSQL versions, in bounded batches.
    """
    rows = db.execute(text("""
        SELECT kind, id, revision FROM (
            SELECT 0 AS kind,id,xmin::text AS revision FROM conversations WHERE id=:cid
            UNION ALL SELECT 1,id,xmin::text FROM messages WHERE conversation_id=:cid
            UNION ALL SELECT 2,v.id,v.xmin::text FROM message_versions v
                JOIN messages m ON m.id=v.message_id WHERE m.conversation_id=:cid
            UNION ALL SELECT 3,b.id,b.xmin::text FROM render_blocks b
                JOIN message_versions v ON v.id=b.message_version_id
                JOIN messages m ON m.id=v.message_id WHERE m.conversation_id=:cid
            UNION ALL SELECT 4,id,xmin::text FROM headings WHERE conversation_id=:cid
            UNION ALL SELECT 5,id,xmin::text FROM search_documents WHERE conversation_id=:cid
            UNION ALL SELECT 6,id,xmin::text FROM attachments WHERE conversation_id=:cid
            UNION ALL SELECT 7,x.id,x.xmin::text FROM message_version_attachments x
                JOIN message_versions v ON v.id=x.message_version_id
                JOIN messages m ON m.id=v.message_id WHERE m.conversation_id=:cid
            UNION ALL SELECT 8,id,xmin::text FROM project_conversations WHERE conversation_id=:cid
            UNION ALL SELECT 9,id,xmin::text FROM asset_objects
                WHERE id IN (SELECT asset_object_id FROM attachments WHERE conversation_id=:cid)
            UNION ALL SELECT 10,id,xmin::text FROM asset_derivatives
                WHERE source_asset_object_id IN (SELECT asset_object_id FROM attachments WHERE conversation_id=:cid)
            UNION ALL SELECT 11,id,xmin::text FROM conversation_annotations WHERE conversation_id=:cid
            UNION ALL SELECT 12,id,xmin::text FROM conversation_notebooks WHERE conversation_id=:cid
        ) AS versions ORDER BY kind,id
    """), {'cid': cid}, execution_options={'yield_per': 1024})
    digest = hashlib.sha256()
    for kind, row_id, revision in rows:
        digest.update(bytes([kind]) + row_id.bytes + int(revision).to_bytes(4, 'big'))
    return digest.hexdigest()


def review_page(bind, *, offset=0, limit=10, resume=None, confirm=None, verify_files=False, cancelled=None):
    if bind.dialect.name != 'postgresql' or offset < 0 or not 1 <= limit <= 50:
        raise ReviewError('Use PostgreSQL, a nonnegative offset and pages of 1 to 50 conversations.')
    if get_settings().asset_storage_backend != 'local':
        raise ReviewError('Review requires a local object store. Remote objects are not fetched.')
    start = time.monotonic()
    totals, problems, pending = Counter(), Counter(), []
    scope = []
    with Session(bind, autoflush=False) as db, db.begin():
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ' +
                        (' READ ONLY' if confirm is None else ' READ WRITE')))
        db.execute(text("SET LOCAL lock_timeout='3s'"))
        revision, database, snapshot = db.execute(text(
            'SELECT version_num, current_database(), pg_current_snapshot()::text FROM public.alembic_version'
        )).one()
        if _checkpoint(db, offset) != resume:
            raise ReviewError('Page boundary moved. Restart the scan.')
        ids = db.scalars(select(Conversation.id).where(Conversation.deleted_at.is_(None))
                         .order_by(Conversation.id).offset(offset).limit(limit + 1)).all()
        for cid in ids[:limit]:
            if cancelled and cancelled():
                raise ReviewError('Cancelled.')
            conversation = db.get(Conversation, cid)
            totals['scanned'] += 1
            scope.append((cid, conversation.owner_user_id, conversation.status, conversation.offline_revision,
                          conversation.content_hash))
            if conversation.status not in ('active', 'archived') or _busy(db, conversation):
                totals['pending'] += 1
                scope.append('pending')
                continue
            totals[conversation.status] += 1
            drift = inspect_projection(db, cid)
            _sources(db, conversation, drift, totals, verify_files=verify_files)
            if not drift.counts:
                continue
            problems.update(drift.counts)
            scope.append((drift.counts, sorted(drift.messages), drift.whole))
            if drift.invalid_source:
                totals['blocked'] += 1
            else:
                scope.append(_repair_revision(db, cid))
                totals['conversation_repairs' if drift.whole else 'local_repairs'] += 1
                pending.append((cid, drift))
        token = _hash([database, revision, SEARCH_DOCUMENT_VERSION, offset, resume, limit, verify_files, scope])
        if confirm is not None:
            if not pending or not hmac.compare_digest(token, confirm):
                raise ReviewError('Scope or revision changed. Repeat the read-only review.')
            # Never lock healthy or blocked conversations. Under REPEATABLE
            # READ, a competing edit of a selected target aborts this page.
            targets = [cid for cid, _ in pending]
            locked = db.scalars(select(Conversation.id).where(Conversation.id.in_(targets))
                                .order_by(Conversation.id).with_for_update(nowait=True)).all()
            if locked != targets:
                raise ReviewError('Scope or revision changed. Repeat the read-only review.')
            for cid, drift in pending:
                if cancelled and cancelled():
                    raise ReviewError('Cancelled.')
                repair = (rebuild_search_and_toc_for_conversation if drift.headings
                          else rebuild_search_documents_for_conversation)
                repair(db, cid, message_ids=None if drift.whole else sorted(drift.messages))
                db.flush()
                db.expire_all()
                if inspect_projection(db, cid).counts:
                    raise ReviewError('Projection is still inconsistent. Repair rolled back.')
                totals['repaired'] += 1
            if cancelled and cancelled():
                raise ReviewError('Cancelled.')
        next_offset = offset + limit if len(ids) > limit else None
        result = dict(dry_run=confirm is None, schema=revision, index_version=SEARCH_DOCUMENT_VERSION,
                      snapshot_digest=_hash(snapshot), totals=dict(totals), differences=dict(problems),
                      next_offset=next_offset, resume=_checkpoint(db, next_offset) if next_offset else None,
                      confirmation=token if pending and confirm is None else None)
    result['elapsed_ms'] = round((time.monotonic() - start) * 1000)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--limit', type=int, default=10)
    parser.add_argument('--resume')
    parser.add_argument('--verify-files', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--confirm-token')
    args = parser.parse_args()
    if args.apply != bool(args.confirm_token):
        parser.error('--apply and --confirm-token from the same preview are required together')
    try:
        report = review_page(engine, offset=args.offset, limit=args.limit, resume=args.resume,
                             confirm=args.confirm_token, verify_files=args.verify_files)
    except ReviewError as exc:
        parser.error(str(exc))
    except (SQLAlchemyError, OSError, ValueError):
        parser.error('Review unavailable or interrupted. Check storage, schema and locks. Repeat the preview.')
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    main()
