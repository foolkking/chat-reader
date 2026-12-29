"""Prove a minimum charge before scanning, promoting or indexing a new conversation."""
from contextlib import closing
import hashlib

from sqlalchemy import select

from app.models.attachment import AssetObject
from app.services import account_storage as storage
from app.services.adaptive_import.bounded_io import CHUNK_BYTES, checkpoint


def _utf8_size(value):
    if value.isascii():
        return len(value)
    return sum(len(value[pos:pos + CHUNK_BYTES].encode()) for pos in range(0, len(value), CHUNK_BYTES))


def message_bytes(message, *, rewrites):
    # Arbitrary legacy CanJSON ids may shrink during remapping. Do not infer a
    # charge for those versions until the actual post-rewrite text is known.
    return sum(_utf8_size(version.display_text) for version in message.versions or (message,)
               if not rewrites or "cr-asset://" not in version.display_text)


def _members(attachments):
    for row in attachments:
        if not isinstance(row, dict) or row.get("record_type") != "attachment":
            continue
        meta = row.get("metadata")
        if isinstance(meta, dict) and meta.get("archive_artifact_id") and meta.get("archive_member_id"):
            yield row


def _new_objects(db, record, attachments, verified):
    from app.services.adaptive_import.append_scratch import attachment_scratch
    from app.services.adaptive_import.archive_sources import (
        ArchiveMemberCursor, _artifact_path, archive_member_stream, archive_missing_member,
    )

    # Do not trust the ZIP directory, manifest digest, original upload size or
    # preview for a denial. Only hash the selected, source-verified payloads.
    archive = next(a for a in record.artifacts if a.source_type == "adaptive_archive")
    with attachment_scratch(_artifact_path(record, archive).parent) as (index, _), \
            closing(ArchiveMemberCursor(record)) as cursor:
        index.execute("CREATE TABLE incoming(digest TEXT, size INTEGER, PRIMARY KEY(digest,size)) WITHOUT ROWID")
        for row in _members(attachments):
            checkpoint()
            if archive_missing_member(record, row, verified, cursor=cursor):
                continue
            _, source, _ = archive_member_stream(record, row, cursor=cursor)
            digest, size = hashlib.sha256(), 0
            with closing(source):
                while chunk := source.read(CHUNK_BYTES):
                    checkpoint()
                    digest.update(chunk)
                    size += len(chunk)
            index.execute("INSERT OR IGNORE INTO incoming VALUES (?,?)", (digest.hexdigest(), size))
        # One streamed owner-scoped query, including retained historical links.
        refs = storage.asset_refs([record.owner_user_id])
        owned = select(AssetObject.sha256, AssetObject.byte_size).join(refs, refs.c.asset == AssetObject.id)
        with db.execute(owned.execution_options(yield_per=256)) as objects:
            for page in objects.partitions(256):
                checkpoint()
                index.executemany("DELETE FROM incoming WHERE digest=? AND size=?", map(tuple, page))
        # Python integers also handle totals outside SQLite's signed sum range.
        return sum(size for size, in index.execute("SELECT size FROM incoming"))


def check_new_conversation(db, record, draft, verified):
    budget = storage.import_budget(db, record.owner_user_id)
    if not budget:
        return
    used, limit = budget
    text = draft.minimum_message_bytes
    if text is None:
        text = sum(message_bytes(m, rewrites=bool(draft.attachments)) for m in draft.messages)
    text += _utf8_size(draft.description_markdown or "")
    if text and used + text > limit:
        raise storage.StorageExceeded(used, text, limit)

    # A hint can skip work, never reject. Successful fits do not incur another
    # payload pass. Later conversations can only add to this locked baseline.
    hint = 0
    for row in _members(draft.attachments):
        size = row.get("byte_size")
        if type(size) is not int or size < 0:
            break
        hint += size
        if hint + text + used > limit:
            break
    else:
        return
    if not any(a.source_type == "adaptive_archive" for a in record.artifacts):
        return
    minimum = text + _new_objects(db, record, draft.attachments, verified)
    if minimum and used + minimum > limit:
        raise storage.StorageExceeded(used, minimum, limit)
