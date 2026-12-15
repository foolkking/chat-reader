"""Source cursor and Reader edition are independent. Never rewrite an old message."""
import hashlib
import json
import zipfile
from dataclasses import replace
from itertools import islice

from sqlalchemy import func, select

from app.models.append_item import AppendItem
from app.models.attachment import Attachment, AssetObject
from app.models.message import Message, STANDALONE_ANSWER
from app.models.message_version import MessageVersion
from app.models.source_message_ref import SourceMessageRef
from app.services.adaptive_import.append_choices import Units, digest
from app.services.adaptive_import.bounded_io import checkpoint
from app.services.adaptive_import.reader_package import INDEX, PROFILE, index_rows, package_header


def items(db, cid, path, start):
    """Bounded identity comparison, including receipts for locally removed messages."""
    with zipfile.ZipFile(path) as z:
        head = package_header(z)
        roots = {a["path"]: a["root"] for a in head["assets"]}
        source = digest(["chatgpt", head["source_id"]])

        def rows():
            question = None
            with z.open(INDEX) as index:
                for i, r in enumerate(index_rows(index)):
                    if r["role"] == "user":
                        question = r["id"]
                    if i < start:
                        continue
                    assets = [(p, roots[p]) for p in r["assets"]]
                    signature = hashlib.sha256(json.dumps([r["role"], r["sha256"], assets],
                        ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
                    fingerprint = hashlib.sha256(json.dumps([r["id"], r["parent"], r["source_path"],
                        r["role"], r["at"], r["sha256"], assets],
                        ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
                    yield dict(index=i, native=r["id"], item=digest(["id", r["id"]]), signature=signature,
                        fingerprint=fingerprint, source=source, chat=head["source_id"],
                        assets=r["assets"], question=question)
        pending = iter(rows())
        while page := list(islice(pending, 64)):
            by_item = {r["item"]: r for r in page}
            by_native = {r["native"]: r for r in page}
            seen, equal = set(), set()
            for key, signature in db.execute(select(AppendItem.item_key, AppendItem.signature).where(
                    AppendItem.conversation_id == cid, AppendItem.source_key == source,
                    AppendItem.item_key.in_(by_item))):
                seen.add(key)
                if signature == by_item[key]["signature"]:
                    equal.add(key)
            for native, signature, fingerprint in db.execute(select(SourceMessageRef.source_message_id,
                    SourceMessageRef.raw_metadata["item_digest"].as_string(),
                    SourceMessageRef.raw_metadata["fingerprint"].as_string()).join(Message)
                    .where(Message.conversation_id == cid, SourceMessageRef.source_type == "chatgpt",
                        SourceMessageRef.source_profile == PROFILE,
                        SourceMessageRef.source_conversation_id == head["source_id"],
                        SourceMessageRef.source_message_id.in_(by_native))):
                row = by_native[native]
                seen.add(row["item"])
                if signature == row["signature"] or fingerprint == row["fingerprint"]:
                    equal.add(row["item"])
            for row in page:
                yield row, row["item"] in equal, row["item"] in seen
            checkpoint()


def counts(db, cid, path, start):
    added = changed = 0
    for _, duplicate, known in items(db, cid, path, start):
        added += not duplicate
        changed += known and not duplicate
    return added, changed


def _assets(db, record, target, draft, path, needed, verified):
    """A local replacement at the same path is NOT the source asset."""
    if not needed:
        return {}
    from app.services.canonical import persistence as cp
    from app.services.assets.scanner import scan_status_allows_use
    candidates = {}
    for attachment, asset in db.execute(select(Attachment, AssetObject).join(AssetObject,
            Attachment.asset_object_id == AssetObject.id).where(Attachment.conversation_id == target.id,
                Attachment.deleted_at.is_(None), Attachment.status == "available",
                AssetObject.deleted_at.is_(None), AssetObject.storage_deleted_at.is_(None), AssetObject.status == "available")
            .with_for_update(of=Attachment, read=True, skip_locked=True).execution_options(yield_per=64)):
        if scan_status_allows_use(asset.scan_status) and scan_status_allows_use(attachment.scan_status):
            candidates[(attachment.metadata_ or {}).get("archive_path"), asset.sha256, asset.byte_size] = attachment.id
    reused, fresh = {}, []
    with zipfile.ZipFile(path) as z:
        for raw in draft.attachments:
            if raw.get("record_type") != "attachment":
                continue
            member = raw.get("metadata", {}).get("archive_path")
            if member not in needed:
                continue
            h, size = hashlib.sha256(), 0
            with z.open(member) as stream:
                while part := stream.read(256 * 1024):
                    h.update(part)
                    size += len(part)
                    checkpoint()
            old = candidates.get((member, h.hexdigest(), size))
            if old:
                reused[str(raw["id"])] = old
            else:
                fresh.append(raw)
    return {**reused, **cp._persist_canjson_attachments(db, record, target,
        replace(draft, attachments=fresh), verified_archives=verified)}


def append(db, record, target, draft, path, start, progress, verified):
    from app.services.canonical import persistence as cp
    from app.services.canonical.stream_persistence import _persist_one, conversation_hash
    from app.services.selective_append import next_key

    needed = set()
    for row, duplicate, known in items(db, target.id, path, start):
        if known and not duplicate:
            raise cp.CommitImportError("A previously appended source message changed.")
        if not duplicate:
            needed.update(row["assets"])
    assets = _assets(db, record, target, draft, path, needed, verified)
    rewrites = cp.AttachmentRewrites(assets) if assets else None
    units = Units(draft)
    active = select(Message).where(Message.conversation_id == target.id, Message.is_deleted.is_(False))
    last = db.scalar(active.order_by(Message.order_key.desc()).limit(1))
    previous = last.order_key if last else None
    turn = db.scalar(select(func.max(Message.turn_index)).where(
        Message.conversation_id == target.id, Message.is_deleted.is_(False)))
    turn = turn if turn is not None else -1
    last_question = db.scalar(active.where(Message.role == "user").with_only_columns(Message.id)
                              .order_by(Message.order_key.desc()).limit(1))
    added, standalone = 0, bool(last and last.author_label == STANDALONE_ANSWER)
    for row, duplicate, known in items(db, target.id, path, start):
        if duplicate:
            continue
        if known:
            raise cp.CommitImportError("A previously appended source message changed.")
        msg, refs, links = units.get(row["index"])
        if msg.source_message_id != row["native"]:
            raise cp.CommitImportError("The verified source index changed.")
        question_ids = set(db.scalars(select(Message.id).join(SourceMessageRef).where(
            Message.conversation_id == target.id, Message.is_deleted.is_(False), Message.role == "user",
            SourceMessageRef.source_profile == PROFILE, SourceMessageRef.source_conversation_id == row["chat"],
            SourceMessageRef.source_message_id == row["question"])))
        orphan = msg.role == "assistant" and (not last_question or question_ids != {last_question})
        if msg.role == "user" or orphan or standalone:
            turn += 1
        standalone = orphan
        previous = next_key(previous)
        # Normal deletion moves keys to "deleted-…". Older tombstones can keep
        # numeric keys: skip those without changing their undo/history data.
        while db.scalar(select(Message.id).where(Message.conversation_id == target.id,
                                                Message.order_key == previous)) is not None:
            previous = next_key(previous)
            checkpoint()
        msg = replace(msg, order_key=previous, turn_index=max(turn, 0),
                      author_label=STANDALONE_ANSWER if orphan else msg.author_label)
        if rewrites:
            msg = cp._rewrite_persistable_attachment_ids([msg], rewrites)[0]
        identity = _persist_one(db, target, msg)
        unit = replace(draft, messages=[msg], stream_records=None, source_refs=refs,
                       attachments=links, annotations=[], notebooks=[])
        cp._persist_canjson_private_content(db, target, unit, identity, assets)
        mid = identity[msg.source_message_id][0]
        if msg.role == "user":
            last_question = mid
        db.add(AppendItem(conversation_id=target.id, source_key=row["source"], item_key=row["item"],
                         signature=row["signature"], message_id=mid))
        db.flush()
        added += 1
        cp._report(progress, "persisting", min(75, 10 + round(65 * (start + added) / max(1, len(draft.messages)))),
                   start + added, len(draft.messages))
        checkpoint()
    if added:
        target.message_count = db.scalar(active.with_only_columns(func.count()).order_by(None))
        target.turn_count = db.scalar(active.with_only_columns(func.count(func.distinct(Message.turn_index))).order_by(None))
        target.content_hash = conversation_hash(db.execute(select(MessageVersion.plain_text).join(Message,
            Message.current_version_id == MessageVersion.id).where(Message.conversation_id == target.id,
                Message.is_deleted.is_(False)).order_by(Message.order_key).execution_options(yield_per=8)))
        target.first_user_message = db.scalar(select(func.substr(MessageVersion.plain_text, 1, 2000)).join(Message,
            Message.current_version_id == MessageVersion.id).where(Message.conversation_id == target.id,
                Message.is_deleted.is_(False), Message.role == "user").order_by(Message.order_key).limit(1))
    return added
