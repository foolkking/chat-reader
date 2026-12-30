"""Exact heading slug counts without retaining every title in Python memory."""
import sqlite3
import uuid
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from app.services.adaptive_import.bounded_io import checkpoint, release_file_cache
from app.services.adaptive_import.memory_budget import current_budget


@contextmanager
def heading_counts():
    budget = current_budget()
    if budget is None or not budget.streaming or budget.scratch_directory is None:
        with _bounded_counts() as counts:
            yield counts
        return
    # Most batch members have very few headings. Keep only a small prefix
    # locally, then move all counts to the same exact disk-backed counter.
    with ExitStack() as stack:
        class Counter:
            disk = None
            writes = 0

            def __init__(self):
                self.small = {}

            def get(self, key, default):
                return (self.small if self.disk is None else self.disk).get(key, default)

            def __setitem__(self, key, value):
                if self.disk is None:
                    if len(key) <= 128 and (key in self.small or len(self.small) < 64):
                        self.small[key] = value
                        self.writes += 1
                        if self.writes % 16 == 0:
                            checkpoint()
                        return
                    self.disk = stack.enter_context(_disk_counts(budget.scratch_directory))
                    for slug, count in self.small.items():
                        self.disk[slug] = count
                    self.small.clear()
                self.disk[key] = value

        yield Counter()


@contextmanager
def _bounded_counts():
    with ExitStack() as resources:
        class Counts:
            def __init__(self):
                self.cache = {}
                self.disk = None

            def get(self, key, default):
                return (self.disk or self.cache).get(sha256(key.encode()).hexdigest(), default)

            def __setitem__(self, key, value):
                if self.disk is None and len(self.cache) >= 512:
                    root = resources.enter_context(TemporaryDirectory(prefix='reader-heading-counts-'))
                    # Only fixed-width digests go to this disposable file.
                    # Keep cancellation checks independent of writeback.
                    self.disk = resources.enter_context(_disk_counts(Path(root), commit_every=2048))
                    for digest, count in self.cache.items():
                        self.disk[digest] = count
                    self.cache.clear()
                (self.disk or self.cache)[sha256(key.encode()).hexdigest()] = value

        yield Counts()


@contextmanager
def _disk_counts(directory, *, commit_every=16):
    path = directory / f".heading-counts-{uuid.uuid4().hex}.sqlite"
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA cache_size=-512")
        connection.execute("PRAGMA journal_mode=OFF")
        connection.execute("CREATE TABLE counts (key TEXT PRIMARY KEY, value INTEGER NOT NULL)")
        connection.commit()

        class Counter:
            writes = 0

            def get(self, key, default):
                row = connection.execute("SELECT value FROM counts WHERE key=?", (key,)).fetchone()
                return row[0] if row else default

            def __setitem__(self, key, value):
                connection.execute("INSERT INTO counts VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                                   (key, value))
                self.writes += 1
                if self.writes % commit_every == 0:
                    connection.commit()
                    with path.open("rb") as source:
                        release_file_cache(source)
                if self.writes % 16 == 0:
                    checkpoint()
        yield Counter()
    finally:
        connection.close()
        path.unlink(missing_ok=True)
