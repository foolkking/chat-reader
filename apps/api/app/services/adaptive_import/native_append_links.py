"""Bind selected occurrences without keeping a dense message's files in memory."""
import hmac
import json
import uuid
from contextlib import ExitStack, contextmanager

from sqlalchemy import select

from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.services.adaptive_import import append_choices as choices
from app.services.adaptive_import.append_scratch import attachment_scratch
from app.services.adaptive_import.bounded_io import checkpoint
from app.services.adaptive_import.native_append_source import link_targets, occurrence_summaries
from app.services.database.bulk_insert import insert_rows

_FIELDS = ("occurrence_key", "placement", "relation_type", "display_order", "block_index",
           "display_mode", "alt_text", "caption")
_PAGE = 200
_BYTES = 256 * 1024


def _lock_parents(db, source_id, versions):
    # The conversation locks are already held. Bind only page-sized version
    # lists, even if a single version references more than 65,535 objects.
    ids = select(MessageVersionAttachment.attachment_id).where(
        MessageVersionAttachment.message_version_id.in_(versions))
    owned = (Attachment.id.in_(ids), Attachment.conversation_id == source_id)
    assets = select(Attachment.asset_object_id).where(*owned)
    for model, condition in ((Attachment, owned), (AssetObject, (AssetObject.id.in_(assets),))):
        query = (select(model.id).where(*condition).order_by(model.id)
                 .with_for_update(of=model).execution_options(yield_per=_PAGE))
        with db.execute(query) as rows:
            for _ in rows.partitions(_PAGE):
                checkpoint()


class _VersionMap:
    """UUID substitutions scoped to one version, including repeated occurrences."""
    def __init__(self, scratch, vid):
        self.db, self.version = scratch, vid.bytes

    def get(self, source, default=None):
        row = self.db.execute("SELECT target FROM links WHERE version=? AND source=? LIMIT 1",
                              (self.version, source)).fetchone()
        return row[0] if row else default

    def __contains__(self, source):
        return self.get(source) is not None

    def items(self):
        return self.db.execute("SELECT source,target FROM links WHERE version=? ORDER BY source", (self.version,))


class _Bindings:
    def __init__(self, db, stack, source, target):
        self.db, self.stack, self.source, self.target = db, stack, source, target
        self.pending = []
        self.size = 0
        self.scratch = None
        self.short = {}

    def add(self, link, attachment, asset, size):
        if self.pending and (len(self.pending) >= _PAGE or self.size + size > _BYTES):
            if self.scratch is None:
                self.scratch, _ = self.stack.enter_context(attachment_scratch(None))
                self.scratch.executescript("""
                    CREATE TABLE links(version BLOB, source TEXT, target TEXT, detail TEXT);
                    CREATE INDEX lookup ON links(version,source);
                """)
            self.flush()
        self.pending.append((link, attachment, asset))
        self.size += size

    def flush(self):
        if not self.pending:
            return
        attachments = {item.id: item for _, item, _ in self.pending}
        assets = {asset.id: asset for _, _, asset in self.pending if asset is not None}
        targets = link_targets(self.db, self.target, self.source, attachments.values(), assets)
        for link, attachment, _ in self.pending:
            vid = link.message_version_id
            source, target = str(attachment.id), str(targets[attachment.id])
            detail = {field: getattr(link, field) for field in _FIELDS}
            if self.scratch is None:
                self.short.setdefault(vid, []).append((source, target, detail))
            else:
                self.scratch.execute("INSERT INTO links VALUES (?,?,?,?)",
                                     (vid.bytes, source, target, json.dumps(detail, ensure_ascii=False)))
        self.pending.clear()
        self.size = 0

    def mapping(self, vid):
        if self.scratch is not None:
            return _VersionMap(self.scratch, vid)
        return {key: target for key, target, _ in self.short.get(vid, ())}

    def _rows(self):
        if self.scratch is not None:
            for vid, target, data in self.scratch.execute("SELECT version,target,detail FROM links ORDER BY rowid"):
                yield uuid.UUID(bytes=vid), target, json.loads(data)
        else:
            for vid, links in self.short.items():
                for _, target, data in links:
                    yield vid, target, data

    def publish(self, versions):
        # All new message/version parents have been flushed. The enclosing
        # transaction owns these rows and the idempotency receipts together.
        rows, size = [], 0
        for vid, target, data in self._rows():
            rows.append(dict(id=uuid.uuid4(), message_version_id=versions[vid],
                             attachment_id=uuid.UUID(target), **data))
            size += sum(len(v.encode()) for v in data.values() if isinstance(v, str))
            if len(rows) >= _PAGE or size >= _BYTES:
                insert_rows(self.db, MessageVersionAttachment, rows)
                rows, size = [], 0
        insert_rows(self.db, MessageVersionAttachment, rows)


@contextmanager
def verified_bindings(db, source_id, target_id, metadata, selected):
    with ExitStack() as stack:
        bindings = _Bindings(db, stack, source_id, target_id)
        _lock_parents(db, source_id, [row.current_version_id for row in metadata.values()])
        summaries = occurrence_summaries(db, source_id, metadata.values(), bind=bindings.add)
        for row in selected:
            current = metadata[uuid.UUID(row["native"])]
            if not hmac.compare_digest(summaries[current.current_version_id][0], row["signature"]):
                choices.invalid()
        bindings.flush()
        yield bindings
