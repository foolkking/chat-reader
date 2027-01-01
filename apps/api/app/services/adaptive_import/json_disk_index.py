"""Temporary SQLite index for ordinary JSON import sources.

The source remains the authoritative byte stream. The index stores only JSON
node kinds and byte ranges, so import analysis and normalization can select one
message at a time without constructing the complete document in memory.
"""
from __future__ import annotations

import codecs
import json
import os
import re
import sqlite3
import tempfile
from collections.abc import Iterable
from contextlib import ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from app.services.adaptive_import.bounded_io import checkpoint, release_file_cache, storage_error

_READ_BYTES = 64 * 1024
_STRING_STOP = re.compile(rb'["\\\x00-\x1f]')
_SEGMENT = re.compile(r"^(?P<name>[A-Za-z0-9_@-]+)(?P<array>\[\*\])?$")
_WHITESPACE = b" \t\r\n"


class JsonIndexError(ValueError):
    pass


class NoMessageStructureError(JsonIndexError):
    pass


_preview_open = ContextVar("preview_json_index", default=None)


def _file_version(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def preview_json_index(path: Path | None):
    """Own one lazy index across analysis and normalization of a single staged file."""
    with ExitStack() as stack:
        index = version = None

        def borrow(source: Path):
            nonlocal index, version
            # CanJSON validates and passes the resolved path of the staged source.
            if source != path and (index is None or source != index.path):
                return JsonDiskIndex(source)
            try:
                current = _file_version(source.lstat())
                if index is None:
                    version = current
                    index = stack.enter_context(JsonDiskIndex(source))
                # Detect replacement of the path as well as edits to the open file.
                if current != version or _file_version(os.fstat(index.source.fileno())) != version:
                    raise JsonIndexError("JSON source changed while it was being read.")
            except OSError as exc:
                converted = storage_error(exc)
                if converted is not exc:
                    raise converted from exc
                raise JsonIndexError("JSON source is unavailable.") from exc
            return nullcontext(index)

        token = _preview_open.set(borrow if path is not None else None)
        try:
            yield
        finally:
            _preview_open.reset(token)


def open_json_index(path: Path):
    borrow = _preview_open.get()
    return borrow(path) if borrow is not None else JsonDiskIndex(path)


class _Reader:
    def __init__(self, source):
        self.source = source
        self.buffer = b""
        self.position = 0
        self.base = 0
        self.eof = False

    def _fill(self) -> bool:
        if self.position < len(self.buffer):
            return True
        if self.eof:
            return False
        self.base += len(self.buffer)
        self.buffer = self.source.read(_READ_BYTES)
        self.position = 0
        self.eof = not self.buffer
        if self.buffer:
            checkpoint()
        return bool(self.buffer)

    def peek(self) -> int | None:
        return self.buffer[self.position] if self._fill() else None

    def take(self) -> int | None:
        if not self._fill():
            return None
        value = self.buffer[self.position]
        self.position += 1
        return value

    def offset(self) -> int:
        return self.base + self.position

    def whitespace(self) -> None:
        while self._fill():
            start = self.position
            while self.position < len(self.buffer) and self.buffer[self.position] in _WHITESPACE:
                self.position += 1
            if self.position < len(self.buffer):
                return
            if self.position == start:
                return
        return

    def string(self, *, keep: bool) -> tuple[int, int, str | None]:
        start = self.offset()
        if self.take() != ord('"'):
            raise JsonIndexError("Invalid JSON string.")
        raw_key: list[bytes] = []
        decoder = codecs.getincrementaldecoder("utf-8")("strict")
        pending = bytearray()
        while True:
            if not self._fill():
                raise JsonIndexError("Unterminated JSON string.")
            begin = self.position
            marker_match = _STRING_STOP.search(self.buffer, begin)
            stop = marker_match.start() if marker_match else len(self.buffer)
            if stop > begin:
                part = self.buffer[begin:stop]
                decoder.decode(part)
                if keep:
                    pending.extend(part)
                self.position = stop
            if stop == len(self.buffer):
                if keep and pending:
                    raw_key.append(bytes(pending))
                    pending.clear()
                continue
            marker = self.buffer[self.position]
            self.position += 1
            if marker == ord('"'):
                decoder.decode(b"", final=True)
                if keep:
                    if pending:
                        raw_key.append(bytes(pending))
                    try:
                        value = json.loads(b'"' + b"".join(raw_key) + b'"')
                    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
                        raise JsonIndexError("Invalid JSON object key.") from exc
                    if not isinstance(value, str):
                        raise JsonIndexError("Invalid JSON object key.")
                else:
                    value = None
                return start, self.offset(), value
            if marker < 0x20:
                raise JsonIndexError("Unescaped control character in JSON string.")
            if keep:
                pending.append(marker)
            escaped = self.take()
            if escaped is None:
                raise JsonIndexError("Incomplete JSON escape.")
            if escaped == ord("u"):
                digits = bytearray()
                for _ in range(4):
                    item = self.take()
                    if item is None or item not in b"0123456789abcdefABCDEF":
                        raise JsonIndexError("Invalid JSON Unicode escape.")
                    digits.append(item)
                if keep:
                    pending.extend(b"u" + digits)
            elif escaped in b'"\\/bfnrt':
                if keep:
                    pending.append(escaped)
            else:
                raise JsonIndexError("Invalid JSON escape.")
            # Escapes are ASCII and have already passed the UTF-8 decoder.


class JsonDiskIndex:
    """A short-lived, source-bound index with selector-compatible traversal."""

    def __init__(self, path: Path):
        original = Path(path)
        if original.is_symlink() or not original.is_file():
            raise JsonIndexError("JSON source is unavailable.")
        self.path = original.resolve()
        descriptor, name = tempfile.mkstemp(prefix=".json-index-", suffix=".sqlite3", dir=self.path.parent)
        os.close(descriptor)
        self.index_path = Path(name)
        self.db: sqlite3.Connection | None = None
        self.source = None
        self.root_id: int | None = None

    def __enter__(self):
        try:
            self.db = sqlite3.connect(self.index_path)
            self.db.execute("PRAGMA journal_mode=OFF")
            self.db.execute("PRAGMA synchronous=OFF")
            self.db.execute("PRAGMA temp_store=FILE")
            self.db.execute("PRAGMA cache_size=-8192")
            self.db.executescript(
                """
                CREATE TABLE nodes (
                    id INTEGER PRIMARY KEY,
                    parent_id INTEGER,
                    edge_kind TEXT NOT NULL,
                    edge_key TEXT,
                    edge_index INTEGER,
                    ordinal INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    start_byte INTEGER NOT NULL,
                    end_byte INTEGER
                );
                CREATE INDEX nodes_parent_key ON nodes(parent_id, edge_kind, edge_key, ordinal);
                CREATE INDEX nodes_parent_index ON nodes(parent_id, edge_kind, edge_index);
                """
            )
            self.source = self.path.open("rb")
            self._scan()
            return self
        except BaseException as exc:
            self.close()
            converted = storage_error(exc)
            if converted is not exc:
                raise converted from exc
            if isinstance(exc, JsonIndexError):
                raise
            if isinstance(exc, sqlite3.OperationalError) and "full" in str(exc).casefold():
                from app.services.adaptive_import.contracts import AdaptiveImportError
                raise AdaptiveImportError(
                    "IMPORT_STORAGE_FULL",
                    "Import storage is full. Saved source files are retained.",
                    layer="file",
                    action="retry",
                ) from exc
            if isinstance(exc, (sqlite3.Error, OSError, RecursionError)):
                raise JsonIndexError("JSON source could not be indexed.") from exc
            raise

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    def close(self) -> None:
        if self.source is not None:
            self.source.close()
            self.source = None
        if self.db is not None:
            self.db.close()
            self.db = None
        for path in (
            self.index_path,
            Path(str(self.index_path) + "-journal"),
            Path(str(self.index_path) + "-wal"),
            Path(str(self.index_path) + "-shm"),
        ):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                # Cleanup is best effort; it must not hide the parser result.
                pass

    def _scan(self) -> None:
        assert self.db is not None and self.source is not None
        # Match json.loads' ordinary UTF-8 BOM handling.
        self.source.seek(0)
        if self.source.read(3) == codecs.BOM_UTF8:
            self.source.seek(3)
        else:
            self.source.seek(0)
        reader = _Reader(self.source)
        reader.whitespace()
        self.root_id = self._value(reader, None, "root", None, 0, 0)
        reader.whitespace()
        if reader.peek() is not None:
            raise JsonIndexError("Extra data after the JSON document.")
        self.db.commit()
        release_file_cache(self.source)

    def _value(self, reader: _Reader, parent: int | None, edge_kind: str,
               edge_key: str | None, edge_index: int | None, ordinal: int) -> int:
        assert self.db is not None
        reader.whitespace()
        start = reader.offset()
        marker = reader.peek()
        if marker is None:
            raise JsonIndexError("JSON document is empty or truncated.")
        if marker == ord('"'):
            reader.string(keep=False)
            kind = "string"
        elif marker == ord("{"):
            reader.take()
            kind = "object"
        elif marker == ord("["):
            reader.take()
            kind = "array"
        else:
            kind = self._primitive(reader)
        cursor = self.db.execute(
            "INSERT INTO nodes(parent_id, edge_kind, edge_key, edge_index, ordinal, kind, start_byte) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (parent, edge_kind, edge_key, edge_index, ordinal, kind, start),
        )
        node_id = int(cursor.lastrowid)

        if kind == "object":
            reader.whitespace()
            if reader.peek() == ord("}"):
                reader.take()
            else:
                child_ordinal = 0
                while True:
                    reader.whitespace()
                    if reader.peek() != ord('"'):
                        raise JsonIndexError("Object key must be a string.")
                    _, _, key = reader.string(keep=True)
                    assert key is not None
                    reader.whitespace()
                    if reader.take() != ord(":"):
                        raise JsonIndexError("Object key must be followed by a colon.")
                    self._value(reader, node_id, "key", key, None, child_ordinal)
                    child_ordinal += 1
                    reader.whitespace()
                    separator = reader.take()
                    if separator == ord("}"):
                        break
                    if separator != ord(","):
                        raise JsonIndexError("Invalid JSON object separator.")
            end = reader.offset()
        elif kind == "array":
            reader.whitespace()
            if reader.peek() == ord("]"):
                reader.take()
            else:
                child_index = 0
                while True:
                    self._value(reader, node_id, "item", None, child_index, child_index)
                    child_index += 1
                    if child_index % 256 == 0:
                        self.db.commit()
                        checkpoint()
                    reader.whitespace()
                    separator = reader.take()
                    if separator == ord("]"):
                        break
                    if separator != ord(","):
                        raise JsonIndexError("Invalid JSON array separator.")
            end = reader.offset()
        else:
            end = reader.offset()

        self.db.execute("UPDATE nodes SET end_byte = ? WHERE id = ?", (end, node_id))
        return node_id

    @staticmethod
    def _primitive(reader: _Reader) -> str:
        start = reader.offset()
        marker = reader.peek()
        if marker in (ord("t"), ord("f"), ord("n")):
            expected = {ord("t"): b"true", ord("f"): b"false", ord("n"): b"null"}[marker]
            for item in expected:
                if reader.take() != item:
                    raise JsonIndexError(f"Invalid JSON value at byte {start}.")
            if (value := reader.peek()) is not None and value not in b",]} \t\r\n":
                raise JsonIndexError(f"Invalid JSON value at byte {start}.")
            return "null" if marker == ord("n") else "boolean"

        # Validate numbers with a finite-state walk. Do not copy a potentially
        # very long scalar token just to build the byte-range index.
        state = "start"
        floating = False
        while (value := reader.peek()) is not None and value not in b",]} \t\r\n":
            value = reader.take()
            if state == "start":
                if value == ord("-"):
                    state = "minus"
                elif value == ord("0"):
                    state = "zero"
                elif ord("1") <= value <= ord("9"):
                    state = "integer"
                else:
                    raise JsonIndexError(f"Invalid JSON value at byte {start}.")
            elif state == "minus":
                if value == ord("0"):
                    state = "zero"
                elif ord("1") <= value <= ord("9"):
                    state = "integer"
                else:
                    raise JsonIndexError(f"Invalid JSON value at byte {start}.")
            elif state == "zero":
                if value == ord("."):
                    state, floating = "fraction_start", True
                elif value in (ord("e"), ord("E")):
                    state, floating = "exponent_start", True
                else:
                    raise JsonIndexError(f"Invalid JSON value at byte {start}.")
            elif state == "integer":
                if ord("0") <= value <= ord("9"):
                    continue
                if value == ord("."):
                    state, floating = "fraction_start", True
                elif value in (ord("e"), ord("E")):
                    state, floating = "exponent_start", True
                else:
                    raise JsonIndexError(f"Invalid JSON value at byte {start}.")
            elif state == "fraction_start":
                if ord("0") <= value <= ord("9"):
                    state = "fraction"
                else:
                    raise JsonIndexError(f"Invalid JSON value at byte {start}.")
            elif state == "fraction":
                if ord("0") <= value <= ord("9"):
                    continue
                if value in (ord("e"), ord("E")):
                    state = "exponent_start"
                else:
                    raise JsonIndexError(f"Invalid JSON value at byte {start}.")
            elif state == "exponent_start":
                if value in (ord("+"), ord("-")):
                    state = "exponent_sign"
                elif ord("0") <= value <= ord("9"):
                    state = "exponent"
                else:
                    raise JsonIndexError(f"Invalid JSON value at byte {start}.")
            elif state == "exponent_sign":
                if ord("0") <= value <= ord("9"):
                    state = "exponent"
                else:
                    raise JsonIndexError(f"Invalid JSON value at byte {start}.")
            elif state == "exponent":
                if not ord("0") <= value <= ord("9"):
                    raise JsonIndexError(f"Invalid JSON value at byte {start}.")
        if state not in {"zero", "integer", "fraction", "exponent"}:
            raise JsonIndexError(f"Invalid JSON value at byte {start}.")
        return "number" if floating else "integer"

    def _node(self, node_id: int):
        assert self.db is not None
        row = self.db.execute(
            "SELECT kind, start_byte, end_byte FROM nodes WHERE id = ?", (node_id,)
        ).fetchone()
        if row is None or row[2] is None:
            raise JsonIndexError("JSON index node is unavailable.")
        return row

    def node_kind(self, node_id: int) -> str:
        return str(self._node(node_id)[0])

    def read(self, node_id: int) -> Any:
        _, start, end = self._node(node_id)
        assert self.source is not None
        self.source.seek(start)
        remaining = end - start
        raw = bytearray()
        while remaining:
            chunk = self.source.read(min(remaining, _READ_BYTES))
            if not chunk:
                raise JsonIndexError("JSON source changed while it was being read.")
            raw.extend(chunk)
            remaining -= len(chunk)
            if remaining:
                checkpoint()
        try:
            return json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise JsonIndexError("Indexed JSON value could not be decoded.") from exc

    def children(self, node_id: int) -> list[int]:
        assert self.db is not None
        return [int(row[0]) for row in self.db.execute(
            "SELECT id FROM nodes WHERE parent_id = ? AND edge_kind = 'item' ORDER BY edge_index",
            (node_id,),
        )]

    def iter_children(self, node_id: int) -> Iterable[int]:
        assert self.db is not None
        cursor = self.db.execute(
            "SELECT id FROM nodes WHERE parent_id = ? AND edge_kind = 'item' ORDER BY edge_index",
            (node_id,),
        )
        for row in cursor:
            yield int(row[0])

    def child(self, node_id: int, key: str) -> int | None:
        assert self.db is not None
        row = self.db.execute(
            "SELECT id FROM nodes WHERE parent_id = ? AND edge_kind = 'key' AND edge_key = ? "
            "ORDER BY ordinal DESC LIMIT 1",
            (node_id, key),
        ).fetchone()
        return int(row[0]) if row else None

    def select(self, starts: list[int], selector: str | None) -> list[int]:
        if not selector:
            return []
        if selector == "$":
            return list(starts)
        if not selector.startswith("$.") and selector != "$[*]":
            raise JsonIndexError(f"Unsupported selector: {selector}")
        segments = ["[*]"] if selector == "$[*]" else selector[2:].split(".")
        current = list(starts)
        for segment in segments:
            if segment == "[*]":
                current = [
                    item for node in current if self.node_kind(node) == "array"
                    for item in self.iter_children(node)
                ]
                continue
            match = _SEGMENT.fullmatch(segment)
            if match is None:
                raise JsonIndexError(f"Unsupported selector: {selector}")
            selected: list[int] = []
            for node in current:
                if self.node_kind(node) != "object":
                    continue
                child = self.child(node, match.group("name"))
                if child is None:
                    continue
                if match.group("array"):
                    if self.node_kind(child) == "array":
                        selected.extend(self.iter_children(child))
                else:
                    selected.append(child)
            current = selected
        return current

    def iter_select(self, starts: list[int], selector: str | None) -> Iterable[int]:
        """Stream every level, including repeated parents of a message array."""
        if not selector or selector == "$":
            yield from starts
            return
        if not selector.startswith("$.") and selector != "$[*]":
            raise JsonIndexError(f"Unsupported selector: {selector}")
        segments = ["[*]"] if selector == "$[*]" else selector[2:].split(".")
        current: Iterable[int] = starts
        for segment in segments:
            current = self._iter_segment(current, segment, selector)
        yield from current

    def _iter_segment(self, current: Iterable[int], segment: str, selector: str) -> Iterable[int]:
        if segment == "[*]":
            for node in current:
                if self.node_kind(node) == "array":
                    yield from self.iter_children(node)
            return
        match = _SEGMENT.fullmatch(segment)
        if match is None:
            raise JsonIndexError(f"Unsupported selector: {selector}")
        for node in current:
            if self.node_kind(node) != "object":
                continue
            child = self.child(node, match.group("name"))
            if child is None:
                continue
            if match.group("array"):
                if self.node_kind(child) == "array":
                    yield from self.iter_children(child)
            else:
                yield child

    def array_size(self, node_id: int) -> int:
        assert self.db is not None
        return int(self.db.execute(
            "SELECT COUNT(*) FROM nodes WHERE parent_id = ? AND edge_kind = 'item'", (node_id,),
        ).fetchone()[0])

    def max_depth(self) -> int:
        assert self.db is not None
        row = self.db.execute(
            """
            WITH RECURSIVE tree(id, depth) AS (
                SELECT id, 0 FROM nodes WHERE parent_id IS NULL
                UNION ALL
                SELECT child.id, tree.depth + 1
                FROM nodes AS child JOIN tree ON child.parent_id = tree.id
            )
            SELECT MAX(depth) FROM tree
            """
        ).fetchone()
        return int(row[0] or 0)

    def analyze(self):
        from app.services.adaptive_import.analysis import (
            ANALYZER_VERSION, _ROLE_KEYS, _CONTENT_KEYS, _TITLE_KEYS, _TIME_KEYS,
            _best_relative_path, signature_digest, AnalysisResult,
        )

        if self.root_id is None:
            raise JsonIndexError("JSON document is unavailable.")
        paths: dict[str, str] = {}
        arrays: list[tuple[str, int, list[str], list[int]]] = []
        self._describe(self.root_id, "$", paths, arrays, 0)
        candidates = []
        for array_path, array_id, item_paths, sample_ids in arrays:
            if not sample_ids:
                continue
            role = _best_relative_path(item_paths, _ROLE_KEYS)
            content = _best_relative_path(item_paths, _CONTENT_KEYS)
            if not role or not content:
                continue
            # Shape sampling must not hide late roles from the mapping editor.
            # Walk only role nodes, keeping the distinct labels, not all IDs.
            role_values: set[str] = set()
            items = self.iter_children(array_id)
            if array_path.startswith("$.") and "[*]" in array_path.removesuffix("[*]"):
                items = self.iter_select([self.root_id], array_path)
            for position, node_id in enumerate(items, 1):
                for selected in self.iter_select([node_id], role):
                    value = self.read(selected)
                    if value is not None:
                        role_values.add(str(value))
                if position % 256 == 0:
                    checkpoint()
            candidate = {
                "locator": array_path, "role": role, "content": content,
                "field_paths": item_paths,
                "external_id": _best_relative_path(item_paths, ("id", "message_id", "uuid")),
                "timestamp": _best_relative_path(item_paths, _TIME_KEYS),
                "title": self._title_path(_TITLE_KEYS),
                "role_values": sorted(role_values),
                "score": 100 + min(len(sample_ids), 20),
            }
            candidates.append(candidate)
        candidates.sort(key=lambda item: (-item["score"], item["locator"]))
        mapping_candidates = {
            "message_locators": candidates,
            "suggested": candidates[0] if candidates else {},
        }
        if not candidates:
            raise NoMessageStructureError("No array of message-like objects was found in this JSON file.")
        signature = {
            "version": ANALYZER_VERSION,
            "mode": "JSON",
            "root_type": self.node_kind(self.root_id),
            "paths": [{"path": path, "type": paths[path]} for path in sorted(paths)],
            "arrays": [
                {"path": path, "item_paths": item_paths}
                for path, _, item_paths, _ in sorted(arrays, key=lambda item: item[0])
            ],
        }
        from app.services.adaptive_import.analysis import _ROLE_ALIASES
        selected = mapping_candidates["suggested"]
        role_suggestions = {
            value: _ROLE_ALIASES[value.casefold()]
            for value in selected.get("role_values", [])
            if value.casefold() in _ROLE_ALIASES
        }
        diagnostics = []
        unknown_roles = sorted(set(selected.get("role_values", [])) - set(role_suggestions))
        if unknown_roles:
            diagnostics.append({
                "code": "ROLE_MAPPING_REQUIRED", "layer": "mapping", "blocking": True,
                "message": "Some source role values need an explicit canonical mapping.",
                "pointer": selected.get("role"), "values": unknown_roles, "action": "map_roles",
            })
        return AnalysisResult(
            mode="JSON", signature=signature, signature_digest=signature_digest(signature),
            mapping_candidates=mapping_candidates, diagnostics=diagnostics,
            semantic={"role_values": selected.get("role_values", []), "role_suggestions": role_suggestions},
            handling_class="MAPPABLE",
        )

    def _describe(self, node_id: int, path: str, paths: dict[str, str],
                  arrays: list[tuple[str, int, list[str], list[int]]], depth: int) -> None:
        if depth > 24:
            paths[path] = "depth_limited"
            return
        kind = self.node_kind(node_id)
        paths[path] = kind
        if kind == "object":
            assert self.db is not None
            rows = self.db.execute(
                "SELECT edge_key, id FROM nodes WHERE parent_id = ? AND edge_kind = 'key' "
                "ORDER BY edge_key, ordinal",
                (node_id,),
            )
            # dict construction in json.loads keeps the last duplicate key.
            selected = {}
            for key, child_id in rows:
                selected[str(key)] = int(child_id)
            for key in sorted(selected):
                self._describe(selected[key], f"{path}.{key}", paths, arrays, depth + 1)
        elif kind == "array":
            sample_ids = []
            item_paths: set[str] = set()
            for position, item in enumerate(self.iter_children(node_id)):
                if position >= 1000:
                    break
                if self.node_kind(item) == "object":
                    sample_ids.append(item)
                    self._relative_leaf_paths(item, "$", item_paths, 0)
            array_path = f"{path}[*]"
            arrays.append((array_path, node_id, sorted(item_paths), sample_ids))
            first = next(
                (item for item in sample_ids if self.node_kind(item) == "object"),
                next(self.iter_children(node_id), None),
            )
            if first is not None:
                self._describe(first, array_path, paths, arrays, depth + 1)

    def _relative_leaf_paths(self, node_id: int, prefix: str, paths: set[str], depth: int) -> None:
        if depth > 24:
            paths.add(prefix)
            return
        kind = self.node_kind(node_id)
        if kind == "object":
            assert self.db is not None
            rows = self.db.execute(
                "SELECT edge_key, id FROM nodes WHERE parent_id = ? AND edge_kind = 'key' "
                "ORDER BY edge_key, ordinal",
                (node_id,),
            )
            selected = {}
            for key, child_id in rows:
                selected[str(key)] = int(child_id)
            for key in sorted(selected):
                self._relative_leaf_paths(selected[key], f"{prefix}.{key}", paths, depth + 1)
        elif kind == "array":
            first = next(self.iter_children(node_id), None)
            if first is None:
                paths.add(f"{prefix}[*]")
            else:
                self._relative_leaf_paths(first, f"{prefix}[*]", paths, depth + 1)
        else:
            paths.add(prefix)

    def _title_path(self, names: tuple[str, ...]) -> str | None:
        if self.root_id is None or self.node_kind(self.root_id) != "object":
            return None
        for name in names:
            node = self.child(self.root_id, name)
            if node is not None and self.node_kind(node) in {"string", "integer", "number"}:
                return f"$.{name}"
        metadata = self.child(self.root_id, "metadata")
        if metadata is not None and self.node_kind(metadata) == "object":
            for name in names:
                if self.child(metadata, name) is not None:
                    return f"$.metadata.{name}"
        return None
