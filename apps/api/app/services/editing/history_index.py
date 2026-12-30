"""Transaction-local identities for copying a selection with its history.

Only message headers and UUIDs enter this file. The owning database transaction
is the sole publication boundary. A failed copy never resumes from scratch IDs.
"""
from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory

from app.services.adaptive_import.memory_budget import checkpoint
from app.services.canonical.turns import QUESTION_ROLES, TurnCounter


@contextmanager
def history_index():
    with TemporaryDirectory(prefix="reader-history-") as directory:
        scratch = sqlite3.connect(Path(directory) / "identities.sqlite")
        try:
            scratch.executescript("""
                PRAGMA cache_size=-1024;
                PRAGMA journal_mode=OFF;
                PRAGMA synchronous=OFF;
                CREATE TABLE identity_map (
                    scope TEXT, source BLOB, target BLOB, size INTEGER,
                    PRIMARY KEY(scope, source)
                );
                CREATE INDEX by_target ON identity_map(scope, target);
                CREATE TABLE plans (
                    position INTEGER PRIMARY KEY, source BLOB UNIQUE, conversation BLOB,
                    target BLOB, current_version BLOB, role TEXT, author TEXT,
                    by_question INTEGER, by_index INTEGER, created TEXT, digest TEXT,
                    height INTEGER, blocks INTEGER, chars INTEGER, heavy INTEGER, old_order TEXT
                );
            """)
            yield Plans(scratch)
        finally:
            scratch.close()


class Identities(Mapping):
    def __init__(self, db, scope, *, destinations=None):
        self.db = db
        self.scope = scope
        self.count = 0
        self.destinations = destinations

    def __len__(self):
        return self.count

    def __iter__(self):
        for source, in self.db.execute("SELECT source FROM identity_map WHERE scope=?", (self.scope,)):
            yield uuid.UUID(bytes=source)

    def __getitem__(self, key):
        if not isinstance(key, uuid.UUID):
            raise KeyError(key)
        row = self.db.execute("SELECT target FROM identity_map WHERE scope=? AND source=?",
                              (self.scope, key.bytes)).fetchone()
        if not row:
            raise KeyError(key)
        return uuid.UUID(bytes=row[0])

    def put(self, key, target, size=0):
        self.db.execute("INSERT INTO identity_map VALUES(?,?,?,?)", (self.scope, key.bytes, target.bytes, size))
        self.count += 1
        if self.destinations is not None:
            self.destinations.add(target)
        if self.count % 256 == 0:
            checkpoint()

    def __setitem__(self, key, value):
        self.put(key, value)

    def update(self, pairs):
        for key, value in pairs.items():
            self.put(key, value)

    def owns(self, target):
        return self.db.execute("SELECT 1 FROM identity_map WHERE scope=? AND target=?",
                               (self.scope, target.bytes)).fetchone() is not None

    def size_of(self, key):
        return self.db.execute("SELECT size FROM identity_map WHERE scope=? AND source=?",
                               (self.scope, key.bytes)).fetchone()[0]

    def pages(self, limit, *, targets=False):
        # Source order keeps versions of a message adjacent. The byte budget
        # controls page size, never whether an individual version can be copied.
        rows = self.db.execute(
            "SELECT source,target,size FROM identity_map NOT INDEXED WHERE scope=? ORDER BY rowid", (self.scope,))
        batch, size = [], 0
        for source, target, length in rows:
            if batch and (len(batch) == limit or size + length > 512 * 1024):
                checkpoint()
                yield batch
                batch, size = [], 0
            batch.append(uuid.UUID(bytes=target if targets else source))
            size += length
        if batch:
            yield batch


class IdentitySet(Identities):
    def add(self, key):
        if key not in self:
            self.put(key, key)

    def update(self, values):
        for value in values:
            self.add(value)


@dataclass(frozen=True, slots=True)
class MessagePlan:
    source_id: uuid.UUID
    source_conversation_id: uuid.UUID
    target_id: uuid.UUID
    source_current_version_id: uuid.UUID
    role: str
    author_label: str | None
    order_key: str
    turn_index: int | None
    created_at: datetime | None
    content_hash: str | None
    estimated_height: int | None
    block_count: int
    char_count: int
    is_heavy: bool
    source_order_key: str


class Plans:
    def __init__(self, db):
        self.db = db
        self.messages = self.mapping("message")
        self.versions = self.mapping("version")
        self.blocks = self.mapping("block")
        self.attachments = IdentitySet(db, "attachment-target")
        self.missing = IdentitySet(db, "missing")
        self.annotations = self.mapping("annotation")
        self.turns = TurnCounter()
        self.has_question = False
        self.previous = None

    def mapping(self, name):
        return Identities(self.db, name)

    def attachment_map(self, conversation_id):
        return Identities(self.db, "attachment:" + conversation_id.hex, destinations=self.attachments)

    def __len__(self):
        return len(self.messages)

    def append(self, row):
        target = uuid.uuid4()
        self.messages[row.id] = target
        new_source = self.previous != row.conversation_id
        self.has_question |= row.role.lower() in QUESTION_ROLES
        ordinal = self.turns.add(row, new_source=new_source)
        self.previous = row.conversation_id
        # Before the first prompt the fallback count is the answer-only rule.
        # Once a prompt appears this column is ignored for every message.
        self.db.execute("INSERT INTO plans VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            len(self), row.id.bytes, row.conversation_id.bytes, target.bytes, row.current_version_id.bytes,
            row.role, row.author_label, ordinal if row.role in {"user", "assistant"} else None,
            self.turns.count, row.created_at.isoformat() if row.created_at else None,
            row.content_hash, row.estimated_height, row.block_count, row.char_count, row.is_heavy, row.order_key,
        ))

    def _decode(self, row):
        return MessagePlan(
            *(uuid.UUID(bytes=key) for key in row[1:5]), row[5], row[6],
            str(row[0]).zfill(max(6, len(str(len(self))))), row[7 if self.has_question else 8],
            datetime.fromisoformat(row[9]) if row[9] else None, *row[10:14], bool(row[14]), row[15],
        )

    def by_message(self, key):
        row = self.db.execute("SELECT * FROM plans WHERE source=?", (key.bytes,)).fetchone()
        if row is None:
            raise ValueError("Source message is outside the selected conversations.")
        return self._decode(row)

    def pages(self, size) -> Iterator[list[MessagePlan]]:
        rows = self.db.execute("SELECT * FROM plans ORDER BY position")
        while page := list(islice(rows, size)):
            checkpoint()
            yield [self._decode(row) for row in page]
