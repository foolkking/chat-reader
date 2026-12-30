"""PostgreSQL incremental TOC maintenance, in the caller's transaction."""
import uuid

from sqlalchemy import Text, and_, case, func, select, text

from app.models.heading import Heading
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.services.adaptive_import.disk_counter import heading_counts
from app.services.adaptive_import.memory_budget import checkpoint
from app.services.database.bulk_insert import insert_rows
from app.services.toc.toc_builder import _heading_level, _heading_text, _unique_slug


def _ordered_rows(db, cid, message_ids, page_size):
    # Count even empty heading blocks for the legacy symbol-only fallback.
    # Only dirty messages supply render data. Other titles come from the
    # existing TOC, including standalone anchors from older imports.
    dirty = Message.id.in_(message_ids)
    blocks = (
        select(Message.id.label("mid"), Message.order_key.label("pos"),
               Message.current_version_id.label("vid"), RenderBlock.id.label("bid"),
               RenderBlock.block_index.label("idx"), dirty.label("dirty"),
               case((dirty, RenderBlock.data)).label("data"),
               case((dirty, RenderBlock.plain_text)).label("body"),
               (func.row_number().over(order_by=[Message.order_key, RenderBlock.block_index]) - 1).label("ordinal"))
        .select_from(Message).join(MessageVersion, and_(
            MessageVersion.id == Message.current_version_id, MessageVersion.message_id == Message.id))
        .join(RenderBlock, RenderBlock.message_version_id == MessageVersion.id)
        .where(Message.conversation_id == cid, Message.is_deleted.is_(False), RenderBlock.block_type == "heading")
        .subquery()
    )
    existing = (
        select(Heading.id, Heading.message_id, Heading.message_version_id, Heading.render_block_id,
               Heading.block_index, Heading.heading_index, Heading.order_key, Heading.text, Heading.level,
               Heading.slug, Heading.message_id.in_(message_ids).label("dirty"),
               Message.order_key.label("current_order"))
        .select_from(Heading).outerjoin(Message, and_(Message.id == Heading.message_id,
            Message.conversation_id == cid, Message.is_deleted.is_(False)))
        .where(Heading.conversation_id == cid).subquery()
    )
    b, h = blocks.c, existing.c
    position = func.coalesce(b.pos, h.current_order, h.order_key)
    stmt = (
        select(h.id, h.heading_index, h.order_key, h.text, h.level, h.slug,
               h.message_version_id, h.render_block_id, b.vid, b.bid, b.data, b.body, b.ordinal,
               func.coalesce(b.dirty, h.dirty), func.coalesce(b.mid, h.message_id),
               func.coalesce(b.idx, h.block_index), position)
        .select_from(blocks.join(existing, and_(b.mid == h.message_id, b.idx == h.block_index), full=True))
        .order_by(position, func.coalesce(b.idx, h.block_index), h.heading_index)
    )
    return db.execute(stmt, execution_options={"yield_per": page_size})


def _bounds(db, cid, message_ids):
    # The usual page contains short titles. A heading can also be a whole
    # long passage. Bound the cursor by its largest payload without capping
    # the amount of text that can be indexed.
    source_bytes = (
        select(func.max(func.octet_length(RenderBlock.data.cast(Text)) +
                        func.coalesce(func.octet_length(RenderBlock.plain_text), 0)))
        .select_from(Message).join(RenderBlock, RenderBlock.message_version_id == Message.current_version_id)
        .where(Message.conversation_id == cid, Message.id.in_(message_ids), Message.is_deleted.is_(False),
               RenderBlock.block_type == "heading").scalar_subquery()
    )
    floor, previous, fresh = db.execute(
        select(func.min(Heading.heading_index),
               func.max(func.octet_length(Heading.text) + func.octet_length(Heading.slug)), source_bytes)
        .where(Heading.conversation_id == cid)
    ).one()
    return min(0, floor or 0), max(1, min(256, (256 * 1024) // (256 + (previous or 0) + (fresh or 0))))


def _write(db, cid, removals, updates, inserts):
    checkpoint()
    if removals:
        db.query(Heading).filter(Heading.conversation_id == cid, Heading.id.in_(removals)).delete(
            synchronize_session=False)
        removals.clear()
    if updates:
        # One UPDATE per batch. Avoid a pair of driver round trips per row
        # when a new heading shifts thousands of subsequent ordinals.
        fields = ("ids", "indexes", "slugs", "positions", "versions", "blocks", "levels")
        parameters = dict(zip(fields, map(list, zip(*updates))))
        db.execute(text("""
            UPDATE headings h SET heading_index=p.idx, slug=p.slug, order_key=p.pos,
                message_version_id=p.vid, render_block_id=p.bid, level=p.depth
            FROM unnest(CAST(:ids AS uuid[]), CAST(:indexes AS integer[]), CAST(:slugs AS text[]),
                        CAST(:positions AS text[]), CAST(:versions AS uuid[]), CAST(:blocks AS uuid[]),
                        CAST(:levels AS integer[])) AS p(id,idx,slug,pos,vid,bid,depth)
            WHERE h.conversation_id=:cid AND h.id=p.id
        """), {**parameters, "cid": cid})
        updates.clear()
    if inserts:
        insert_rows(db, Heading, inserts)
        inserts.clear()


def patch_headings(db, cid, message_ids):
    db.flush()
    # Every temporary position is below every existing position (including
    # a malformed negative ordinal), and distinct by final index. This also
    # handles a swap or a move across batch boundaries without deferring UNIQUE.
    floor, page_size = _bounds(db, cid, message_ids)
    removals, updates, inserts = [], [], []
    count = size = 0
    shifted = False
    previous = None
    with heading_counts() as counts, _ordered_rows(db, cid, message_ids, page_size) as rows:
        for n, row in enumerate(rows):
            if n % 256 == 0:
                checkpoint()
            if len(removals) + len(updates) + len(inserts) >= 256 or size >= 256 * 1024:
                _write(db, cid, removals, updates, inserts)
                size = 0
            (hid, old_index, old_pos, old_title, old_level, old_slug, old_vid, old_bid,
             vid, bid, data, body, ordinal, dirty, mid, idx, pos) = row
            if dirty:
                # A damaged projection can have several rows for one block.
                title = _heading_text(data, body) if bid and bid != previous else ""
                previous = bid
                if hid is not None and (old_title != title or not title):
                    removals.append(hid)
                    hid = None
                if not title:
                    continue
                level = _heading_level(data)
            elif hid is not None:
                title, level, vid, bid = old_title, old_level, old_vid, old_bid
            else:
                continue
            slug = _unique_slug(title, ordinal if ordinal is not None else count, counts)
            index = count
            if hid is None or old_index != count:
                shifted = True
                index = floor - 1 - count
            if hid is None:
                inserts.append(dict(id=uuid.uuid4(), conversation_id=cid, message_id=mid, message_version_id=vid,
                                    render_block_id=bid, block_index=idx, heading_index=index, text=title,
                                    level=level, slug=slug, order_key=pos, metadata_={}))
                size += len(title.encode()) + len(slug.encode())
            elif (old_index, old_slug, old_pos, old_vid, old_bid, old_level) != (count, slug, pos, vid, bid, level):
                updates.append((hid, index, slug, pos, vid, bid, level))
                size += len(slug.encode())
            count += 1
    _write(db, cid, removals, updates, inserts)
    if shifted:
        db.execute(text("""
            UPDATE headings SET heading_index=:floor - 1 - heading_index
            WHERE conversation_id=:cid AND heading_index < :floor
        """), {"cid": cid, "floor": floor})
    for obj in list(db.identity_map.values()):
        if isinstance(obj, Heading):
            db.expire(obj)
    return count
