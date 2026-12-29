"""Transaction-local attachment identities for appends and large ZIP imports."""
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from app.services.adaptive_import.bounded_io import checkpoint, release_file_cache


@contextmanager
def attachment_scratch(directory):
    # Only an owned file in the already verified import directory; never a
    # persistent schema, canonical state or proof of an append succeeding.
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".append-assets-", suffix=".sqlite", delete=False) as file:
        path = Path(file.name)
    connection = None
    try:
        connection = sqlite3.connect(path)
        connection.execute("PRAGMA cache_size=-512")
        connection.execute("PRAGMA journal_mode=OFF")
        yield connection, path
    except sqlite3.Error as exc:
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
            from app.services.adaptive_import.contracts import AdaptiveImportError
            raise AdaptiveImportError(
                "IMPORT_STORAGE_FULL", "Import storage is full. Saved source files are retained.",
                layer="file", action="retry",
            ) from exc
        raise
    finally:
        if connection is not None:
            connection.close()
        path.unlink(missing_ok=True)


@contextmanager
def attachment_ids(directory):
    with attachment_scratch(directory) as (connection, path):
        connection.execute("CREATE TABLE ids (source TEXT PRIMARY KEY, target TEXT NOT NULL)")
        connection.commit()

        class Mapping:
            def __bool__(self):
                return connection.total_changes > 0

            def get(self, key, default=None):
                row = connection.execute("SELECT target FROM ids WHERE source=?", (key,)).fetchone()
                return uuid.UUID(row[0]) if row else default

            def __contains__(self, key):
                return connection.execute("SELECT 1 FROM ids WHERE source=?", (key,)).fetchone() is not None

            def __getitem__(self, key):
                result = self.get(key)
                if result is None:
                    raise KeyError(key)
                return result

            def items(self):
                # Ordered fallback for non-UUID or cascading CanJSON rewrites.
                for index, (key, target) in enumerate(connection.execute("SELECT source, target FROM ids ORDER BY rowid")):
                    if index % 256 == 0:
                        checkpoint()
                    yield key, uuid.UUID(target)

            def update(self, values):
                if not values:
                    return
                connection.executemany("INSERT INTO ids VALUES (?, ?)", [(key, str(value)) for key, value in values.items()])
                connection.commit()
                with path.open("rb") as source:
                    release_file_cache(source)
                checkpoint()

        yield Mapping()
