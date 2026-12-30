import re
import uuid
from dataclasses import dataclass

from sqlalchemy import Select, func, update
from sqlalchemy.orm import Session

from app.models.conversation import Conversation
from app.models.heading import Heading
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.services.database.bulk_insert import insert_rows


@dataclass(frozen=True)
class TocBuildResult:
    conversation_count: int
    heading_count: int


def delete_headings_for_conversation(db: Session, conversation_id: uuid.UUID) -> None:
    db.query(Heading).filter(Heading.conversation_id == conversation_id).delete(synchronize_session=False)
    db.flush()


def appended_suffix(message_ids):
    """Only a locked append can promise that no earlier ordinal changed."""
    if isinstance(message_ids, Select) and "reader_append_after" in message_ids.get_execution_options():
        return message_ids
    return None


def rebuild_headings_for_conversation(db: Session, conversation_id: uuid.UUID, *, message_ids=None) -> TocBuildResult:
    suffix = appended_suffix(message_ids)
    if message_ids is not None and suffix is None:
        if db.get_bind().dialect.name == "postgresql":
            from app.services.toc.heading_patch import patch_headings
            return TocBuildResult(1, patch_headings(db, conversation_id, message_ids))
        return _update_message_headings(db, conversation_id, message_ids)
    from app.services.adaptive_import.disk_counter import heading_counts
    with heading_counts() as counts:
        return _rebuild_headings(db, conversation_id, counts, suffix=suffix)


def _update_message_headings(db, conversation_id, message_ids):
    """Read blocks only for dirty messages; retain every other heading identity.

    Global ordinals/duplicate slugs are a lightweight projection of headings,
    not a reason to parse every answer again. Temporary negative ordinals let
    both PostgreSQL and SQLite enforce the existing unique constraint while
    insertions/deletions shift a suffix. All writes share the caller transaction.
    """
    db.query(Heading).filter(Heading.conversation_id == conversation_id,
                            Heading.message_id.in_(message_ids)).delete(synchronize_session=False)
    db.flush()
    rows = []
    for h in db.query(Heading).filter_by(conversation_id=conversation_id):
        rows.append({"id": h.id, "message_id": h.message_id, "message_version_id": h.message_version_id,
                     "render_block_id": h.render_block_id, "block_index": h.block_index,
                     "heading_index": h.heading_index, "text": h.text, "level": h.level,
                     "slug": h.slug, "order_key": h.order_key, "old": True})
    for row in _heading_source_rows(db, conversation_id).filter(Message.id.in_(message_ids)):
        title = _heading_text(row.data, row.plain_text)
        if title:
            rows.append({"id": uuid.uuid4(), "message_id": row.message_id,
                         "message_version_id": row.message_version_id, "render_block_id": row.render_block_id,
                         "block_index": row.block_index, "text": title, "level": _heading_level(row.data),
                         "order_key": row.order_key, "old": False})
    orders = dict(db.query(Message.id, Message.order_key).filter(
        Message.conversation_id == conversation_id, Message.is_deleted.is_(False)))
    rows.sort(key=lambda h: (orders.get(h["message_id"], h["order_key"]), h["block_index"]))
    fallback_ordinals = {}
    if any(not _slugify(h["text"]) for h in rows):
        # Legacy fallback slugs counted empty heading blocks too. Preserve
        # those existing anchors using a scalar-only ordinal projection.
        source = (db.query(Message.id, RenderBlock.block_index)
            .join(RenderBlock, RenderBlock.message_version_id == Message.current_version_id)
            .filter(Message.conversation_id == conversation_id, Message.is_deleted.is_(False),
                    RenderBlock.block_type == "heading")
            .order_by(Message.order_key, RenderBlock.block_index))
        fallback_ordinals = {(mid, block): ordinal for ordinal, (mid, block) in enumerate(source)}
    counts = {}
    updates, inserts = [], []
    for index, h in enumerate(rows):
        values = {"heading_index": index, "slug": _unique_slug(h["text"], fallback_ordinals.get((h["message_id"], h["block_index"]), index), counts),
                  "order_key": orders.get(h["message_id"], h["order_key"])}
        if h["old"]:
            if any(h[k] != v for k, v in values.items()):
                updates.append({"id": h["id"], **values})
        else:
            inserts.append({k: v for k, v in {**h, **values, "conversation_id": conversation_id,
                                             "metadata_": {}}.items() if k != "old"})
    if updates:
        db.execute(update(Heading), [{"id": r["id"], "heading_index": -1-r["heading_index"]}
                                     for r in updates], execution_options={"synchronize_session": False})
        db.execute(update(Heading), updates, execution_options={"synchronize_session": False})
    for start in range(0, len(inserts), 500):
        insert_rows(db, Heading, inserts[start:start+500])
    db.flush()
    # ORM instances may already be held by a navigation/repair caller.
    for obj in list(db.identity_map.values()):
        if isinstance(obj, Heading):
            db.expire(obj)
    return TocBuildResult(1, len(rows))


def _rebuild_headings(db: Session, conversation_id: uuid.UUID, slug_counts, *, suffix=None) -> TocBuildResult:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None or conversation.deleted_at is not None:
        return TocBuildResult(conversation_count=0, heading_count=0)

    rows = _heading_source_rows(db, conversation_id)
    heading_count = 0
    prefix_blocks = 0
    if suffix is None:
        delete_headings_for_conversation(db, conversation_id)
    else:
        # No prefix heading, document or message needs renumbering. Only
        # consult the old slug counts if the new messages contain headings.
        rows = rows.filter(suffix.whereclause)
        prefix = db.query(Heading).filter(Heading.conversation_id == conversation_id)
        heading_count = prefix.count()
        prefix_blocks = None

    heading_rows: list[dict] = []
    row_bytes = 0
    for heading_index, row in enumerate(rows):
        text = _heading_text(row.data, row.plain_text)
        if not text:
            continue
        if prefix_blocks is None:
            after = suffix.get_execution_options()["reader_append_after"]
            # Empty heading blocks still count towards legacy fallback slugs.
            prefix_blocks = db.query(func.count(RenderBlock.id)).select_from(Message).join(
                RenderBlock, RenderBlock.message_version_id == Message.current_version_id
            ).filter(Message.conversation_id == conversation_id, Message.is_deleted.is_(False),
                     Message.order_key <= after, RenderBlock.block_type == "heading").scalar()
            for title, slug in prefix.with_entities(Heading.text, Heading.slug).yield_per(64):
                base = _slugify(title) or "-".join(slug.split("-")[:2])
                slug_counts[base] = slug_counts.get(base, 0) + 1
        level = _heading_level(row.data)
        slug = _unique_slug(text, prefix_blocks + heading_index, slug_counts)
        heading_rows.append(
            {
                "id": uuid.uuid4(),
                "conversation_id": conversation_id,
                "message_id": row.message_id,
                "message_version_id": row.message_version_id,
                "render_block_id": row.render_block_id,
                "block_index": row.block_index,
                "heading_index": heading_count,
                "level": level,
                "text": text,
                "slug": slug,
                "order_key": row.order_key,
                "metadata_": {},
            }
        )
        row_bytes += len(text.encode("utf-8")) + len(slug.encode("utf-8"))
        if len(heading_rows) >= 500 or row_bytes >= 256 * 1024:
            insert_rows(db, Heading, heading_rows)
            heading_rows.clear()
            row_bytes = 0
            from app.services.adaptive_import.memory_budget import checkpoint
            checkpoint()
        heading_count += 1

    if heading_rows:
        insert_rows(db, Heading, heading_rows)
    db.flush()
    return TocBuildResult(conversation_count=1, heading_count=heading_count)


def rebuild_headings_for_all(db: Session, *, progress_callback=None) -> TocBuildResult:
    conversation_ids = [
        row[0]
        for row in db.query(Conversation.id).filter(Conversation.deleted_at.is_(None)).all()
    ]
    total = 0
    for index, conversation_id in enumerate(conversation_ids, start=1):
        total += rebuild_headings_for_conversation(db, conversation_id).heading_count
        if progress_callback:
            progress_callback(index, len(conversation_ids))
    return TocBuildResult(conversation_count=len(conversation_ids), heading_count=total)


def _heading_source_rows(db: Session, conversation_id: uuid.UUID):
    from app.services.adaptive_import.memory_budget import streaming_budget
    return (
        db.query(
            Message.id.label("message_id"),
            Message.order_key,
            MessageVersion.id.label("message_version_id"),
            RenderBlock.id.label("render_block_id"),
            RenderBlock.block_index,
            RenderBlock.plain_text,
            RenderBlock.data,
        )
        .join(MessageVersion, (MessageVersion.id == Message.current_version_id)
              & (MessageVersion.message_id == Message.id))
        .join(RenderBlock, RenderBlock.message_version_id == MessageVersion.id)
        .filter(
            Message.conversation_id == conversation_id,
            Message.is_deleted.is_(False),
            RenderBlock.block_type == "heading",
        )
        .order_by(Message.order_key.asc(), RenderBlock.block_index.asc())
        .yield_per(1 if streaming_budget() else 500)
    )


def _heading_text(data: dict, plain_text: str | None) -> str:
    title = data.get("title") if isinstance(data, dict) else None
    return str(title or plain_text or "").strip()


def _heading_level(data: dict) -> int:
    raw_level = data.get("level") if isinstance(data, dict) else None
    try:
        level = int(raw_level)
    except (TypeError, ValueError):
        level = 3
    return max(1, min(level, 6))


def _unique_slug(text: str, index: int, slug_counts: dict[str, int]) -> str:
    base = _slugify(text) or f"heading-{index}"
    count = slug_counts.get(base, 0) + 1
    slug_counts[base] = count
    return base if count == 1 else f"{base}-{count}"


def _slugify(text: str) -> str:
    normalized = re.sub(r"\s+", "-", text.strip().lower())
    normalized = re.sub(r"[^\w\-\u4e00-\u9fff]", "", normalized, flags=re.UNICODE)
    return normalized.strip("-")
