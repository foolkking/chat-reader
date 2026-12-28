"""Disk-backed CanJSON v2 reader for verified Context packages.

Context ZIP assets are never opened as byte strings here. The CanJSON index is
validated with SQLite scratch tables and messages are converted one at a time
into the existing immutable import spool.
"""
from __future__ import annotations

import json
import gzip
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from app.services.processing_quotas import get_settings
from app.services.adaptive_import.bounded_io import checkpoint
from app.services.import_pipeline.canonical_draft import (
    PARSER_VERSION,
    CanonicalDraftConversation,
    CanonicalDraftMessage,
    content_hash,
    preview_text,
)
from app.services.import_pipeline.canjson_parser import (
    CanJsonLimitError,
    CanJsonParseError,
    CanJsonParseResult,
    _content_markdown,
    _deduplicate_versions,
    _json_depth,
    _optional_int,
    _optional_str,
    _plain_text,
    _required_id,
    _required_str,
    _role,
)
from app.services.import_pipeline.record_spool import MappedSequence, RecordSpool
from app.services.adaptive_import.stream_markdown import decode_message

_READ_CHUNK = 64 * 1024


def parse_canjson_v2_path(
    path: Path,
    context_manifest: dict[str, Any] | None = None,
    *,
    compressed: bool = False,
) -> CanJsonParseResult:
    """Validate and normalize CanJSON v2 without retaining the conversation.

    JSONL records are indexed in an import-session-owned SQLite file. Only one
    current message/version plus its associated metadata are resident while the
    final RecordSpool is produced. Context packages add their stricter
    protocol-specific validation and orphan-anchor compatibility.
    """
    settings = get_settings()
    original = Path(path)
    root = Path(settings.import_storage_dir).resolve()
    if original.is_symlink():
        raise CanJsonParseError("CanJSON source is unavailable.")
    source = original.resolve()
    if not source.is_relative_to(root) or not source.is_file():
        raise CanJsonParseError("CanJSON source is unavailable.")

    scratch = source.parent / f".canjson-v2-{uuid.uuid4().hex}.sqlite3"
    try:
        with scratch.open("xb"):
            pass
        connection = sqlite3.connect(scratch)
        try:
            connection.execute("PRAGMA journal_mode=OFF")
            connection.execute("PRAGMA synchronous=OFF")
            connection.execute("PRAGMA temp_store=FILE")
            connection.execute("PRAGMA cache_size=-8192")
            _create_schema(connection)
            manifest, warnings, end_record, record_count = _index_jsonl(
                source, connection, context_manifest=context_manifest, compressed=compressed,
            )
            _validate_index(connection, manifest, end_record, record_count, context_manifest, settings)
            return _build_spool(
                source.parent, connection, manifest, warnings, context_manifest,
            )
        finally:
            connection.close()
    except sqlite3.IntegrityError as exc:
        raise CanJsonParseError("CanJSON identifiers or references are duplicated.") from exc
    except sqlite3.OperationalError as exc:
        if "full" in str(exc).casefold():
            from app.services.adaptive_import.contracts import AdaptiveImportError
            raise AdaptiveImportError(
                "IMPORT_STORAGE_FULL",
                "Import storage is full. Saved source files are retained.",
                layer="file",
                action="retry",
            ) from exc
        raise CanJsonParseError("CanJSON v2 could not be indexed safely.") from exc
    except (sqlite3.Error, OSError) as exc:
        raise CanJsonParseError("CanJSON v2 could not be indexed safely.") from exc
    finally:
        scratch.unlink(missing_ok=True)
        Path(str(scratch) + "-journal").unlink(missing_ok=True)
        Path(str(scratch) + "-wal").unlink(missing_ok=True)
        Path(str(scratch) + "-shm").unlink(missing_ok=True)


def parse_context_canjson_v2_path(path: Path, context_manifest: dict[str, Any]) -> CanJsonParseResult:
    return parse_canjson_v2_path(path, context_manifest)


def _create_schema(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        CREATE TABLE messages (
            id TEXT PRIMARY KEY,
            sequence INTEGER,
            order_key TEXT NOT NULL,
            current_id TEXT,
            role TEXT,
            raw TEXT NOT NULL
        );
        CREATE UNIQUE INDEX messages_order_key ON messages(order_key);
        CREATE TABLE versions (
            row_id INTEGER PRIMARY KEY,
            message_id TEXT NOT NULL,
            version_id TEXT,
            based_on_id TEXT,
            raw TEXT NOT NULL
        );
        CREATE INDEX versions_message ON versions(message_id, row_id);
        CREATE TABLE version_ids (
            version_id TEXT PRIMARY KEY,
            message_id TEXT NOT NULL
        );
        CREATE TABLE attachment_defs (
            row_id INTEGER PRIMARY KEY,
            attachment_id TEXT UNIQUE,
            raw TEXT NOT NULL
        );
        CREATE TABLE attachment_refs (
            row_id INTEGER PRIMARY KEY,
            attachment_id TEXT NOT NULL,
            message_id TEXT NOT NULL,
            version_id TEXT NOT NULL,
            display_order INTEGER NOT NULL,
            raw TEXT NOT NULL,
            UNIQUE(attachment_id, message_id, version_id, display_order)
        );
        CREATE INDEX attachment_refs_message ON attachment_refs(message_id, row_id);
        CREATE TABLE source_refs (
            row_id INTEGER PRIMARY KEY,
            message_id TEXT,
            raw TEXT NOT NULL
        );
        CREATE INDEX source_refs_message ON source_refs(message_id, row_id);
        CREATE TABLE annotations (
            row_id INTEGER PRIMARY KEY,
            annotation_id TEXT UNIQUE,
            message_id TEXT,
            version_id TEXT,
            is_orphan INTEGER NOT NULL DEFAULT 0,
            raw TEXT NOT NULL
        );
        CREATE INDEX annotations_message ON annotations(message_id, row_id);
        CREATE TABLE notebooks (
            row_id INTEGER PRIMARY KEY,
            notebook_id TEXT UNIQUE,
            raw TEXT NOT NULL
        );
        """
    )


def _read_jsonl_line(source, maximum: int, line_number: int) -> bytearray | None:
    pending = bytearray()
    while True:
        remaining = maximum + 1 - len(pending)
        chunk = source.readline(min(_READ_CHUNK, remaining))
        if not chunk:
            break
        pending.extend(chunk)
        checkpoint()
        if len(pending) > maximum:
            raise CanJsonLimitError("CANJSON_LINE_LIMIT",
                f"CanJSON line {line_number} exceeds the configured JSONL line limit."
            )
        if chunk.endswith(b"\n"):
            break
    return pending or None


def _index_jsonl(path: Path, db: sqlite3.Connection, *, context_manifest=None, compressed=False):
    settings = get_settings()
    manifest: dict[str, Any] | None = None
    warnings: list[str] = []
    end_record: dict[str, Any] | None = None
    record_count = 0
    message_count = 0
    line_number = 0
    expanded_bytes = 0
    source_context = gzip.open(path, "rb") if compressed else path.open("rb")
    try:
        with source_context as source:
            while raw_line := _read_jsonl_line(source, settings.canjson_max_line_bytes, line_number + 1):
                line_number += 1
                expanded_bytes += len(raw_line)
                if compressed and expanded_bytes > max(1, path.stat().st_size) * settings.canjson_max_compression_ratio:
                    raise CanJsonLimitError("CANJSON_RATIO_LIMIT", "CanJSON gzip compression ratio exceeds the configured limit.")
                if not raw_line.strip():
                    continue
                if end_record is not None:
                    raise CanJsonParseError("CanJSON end record must be the final non-empty record.")
                try:
                    if context_manifest is not None:
                        from app.services.context_protocol.safety import load_protocol_json
                        text = raw_line.decode("utf-8")
                        record = load_protocol_json(text)
                    else:
                        record = json.loads(raw_line)
                except (UnicodeDecodeError, ValueError) as exc:
                    raise CanJsonParseError(f"CanJSON line {line_number} is invalid JSON.") from exc
                if _json_depth(record) > settings.canjson_max_json_depth:
                    raise CanJsonLimitError("CANJSON_DEPTH_LIMIT", f"CanJSON line {line_number} exceeds the configured JSON depth.")
                if not isinstance(record, dict):
                    raise CanJsonParseError(f"CanJSON line {line_number} must be an object.")
                record_count += 1
                record_type = record.get("record_type")
                if manifest is None:
                    if (record_type != "manifest"
                            or record.get("format") != "chat-reader-canonical-jsonl"
                            or record.get("version") != 2):
                        raise CanJsonParseError("The first CanJSON v2 record must be a valid manifest.")
                    manifest = record
                    continue
                if record_type == "manifest":
                    raise CanJsonParseError("CanJSON v2 contains more than one manifest record.")

                encoded = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
                if record_type == "message":
                    message_count += 1
                    source_id = _required_id(record, "message", line_number)
                    current = record.get("current_version")
                    current_id = current.get("id") if isinstance(current, dict) else None
                    sequence = record.get("seq")
                    db.execute(
                        "INSERT INTO messages(id, sequence, order_key, current_id, role, raw) VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            source_id,
                            int(sequence) if isinstance(sequence, int) else None,
                            str(record.get("order_key") or ""),
                            current_id if isinstance(current_id, str) else None,
                            _role(record.get("role")),
                            encoded,
                        ),
                    )
                    if message_count > settings.canjson_max_messages:
                        raise CanJsonLimitError("CANJSON_MESSAGE_LIMIT", "CanJSON message count exceeds the configured limit.")
                elif record_type == "message_version":
                    message_id = _required_str(record, "message_id", line_number)
                    version_id = record.get("id")
                    based_on_id = record.get("based_on_version_id")
                    db.execute(
                        "INSERT INTO versions(message_id, version_id, based_on_id, raw) VALUES (?, ?, ?, ?)",
                        (
                            message_id,
                            version_id if isinstance(version_id, str) else None,
                            str(based_on_id) if based_on_id is not None else None,
                            encoded,
                        ),
                    )
                elif record_type == "attachment":
                    attachment_id = record.get("id")
                    db.execute(
                        "INSERT INTO attachment_defs(attachment_id, raw) VALUES (?, ?)",
                        (attachment_id if isinstance(attachment_id, str) else None, encoded),
                    )
                elif record_type == "attachment_ref":
                    order = _optional_int(record.get("display_order")) or 0
                    db.execute(
                        "INSERT INTO attachment_refs(attachment_id, message_id, version_id, display_order, raw) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            str(record.get("attachment_id") or ""),
                            str(record.get("message_id") or ""),
                            str(record.get("message_version_id") or ""),
                            order,
                            encoded,
                        ),
                    )
                elif record_type == "source_ref":
                    message_id = record.get("message_id")
                    db.execute(
                        "INSERT INTO source_refs(message_id, raw) VALUES (?, ?)",
                        (message_id if isinstance(message_id, str) else None, encoded),
                    )
                elif record_type == "annotation":
                    annotation_id = record.get("id")
                    version_id = record.get("version_id") or record.get("message_version_id")
                    db.execute(
                        "INSERT INTO annotations(annotation_id, message_id, version_id, raw) VALUES (?, ?, ?, ?)",
                        (
                            annotation_id if isinstance(annotation_id, str) else None,
                            record.get("message_id") if isinstance(record.get("message_id"), str) else None,
                            str(version_id) if version_id is not None else None,
                            encoded,
                        ),
                    )
                elif record_type == "notebook":
                    notebook_id = record.get("id")
                    db.execute(
                        "INSERT INTO notebooks(notebook_id, raw) VALUES (?, ?)",
                        (notebook_id if isinstance(notebook_id, str) else None, encoded),
                    )
                elif record_type == "end":
                    end_record = record
                elif record.get("required") is True:
                    raise CanJsonParseError(f"Required CanJSON record type {record_type!r} is not supported.")
                else:
                    warnings.append(f"Skipped optional CanJSON record type {record_type!r} at line {line_number}.")
                del record, encoded, raw_line
                if record_count % 64 == 0:
                    db.commit()
                    checkpoint()
    finally:
        if compressed:
            source_context.close()
    db.commit()
    if manifest is None:
        raise CanJsonParseError("CanJSON v2 manifest is missing.")
    return manifest, warnings, end_record, record_count


def _validate_index(db, manifest, end_record, record_count, context_manifest, settings) -> None:
    conversation = manifest.get("conversation")
    if not isinstance(conversation, dict):
        raise CanJsonParseError("CanJSON v2 manifest conversation is missing.")
    count = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]

    if not count:
        raise CanJsonParseError("CanJSON v2 contains no messages.")
    if db.execute("SELECT 1 FROM messages WHERE order_key = '' LIMIT 1").fetchone():
        raise CanJsonParseError("CanJSON message order_key values must be present and unique.")

    missing_versions = db.execute(
        "SELECT 1 FROM versions v LEFT JOIN messages m ON m.id = v.message_id "
        "WHERE m.id IS NULL LIMIT 1"
    ).fetchone()
    if missing_versions:
        raise CanJsonParseError("CanJSON message_version references an unknown message.")

    rows = db.execute("SELECT id, current_id, raw FROM messages ORDER BY rowid")
    for message_id, current_id, raw in rows:
        if current_id:
            _register_version_id(db, current_id, message_id)
        message = json.loads(raw)
        current = message.get("current_version")
        if not isinstance(current, dict):
            continue
        based_on = current.get("based_on_version_id")
        if based_on is not None and str(based_on) != current_id:
            # Checked after all version ids have been indexed below.
            pass

    for message_id, version_id in db.execute(
        "SELECT message_id, version_id FROM versions ORDER BY row_id"
    ):
        if not isinstance(version_id, str) or not version_id:
            raise CanJsonParseError("CanJSON message_version requires id.")
        _register_version_id(db, version_id, message_id)

    for message_id, raw in db.execute("SELECT id, raw FROM messages ORDER BY rowid"):
        message = json.loads(raw)
        current = message.get("current_version")
        if not isinstance(current, dict):
            continue
        current_id = current.get("id")
        for version in [current, *[
            json.loads(row[0]) for row in db.execute(
                "SELECT raw FROM versions WHERE message_id = ? ORDER BY row_id", (message_id,)
            )
        ]]:
            based_on_id = version.get("based_on_version_id")
            if based_on_id is not None:
                target = db.execute(
                    "SELECT message_id FROM version_ids WHERE version_id = ?", (str(based_on_id),)
                ).fetchone()
                if target is None or target[0] != message_id:
                    raise CanJsonParseError("CanJSON version references an unknown based_on_version_id.")

    for annotation_id, message_id, raw in db.execute(
        "SELECT annotation_id, message_id, raw FROM annotations ORDER BY row_id"
    ):
        annotation = json.loads(raw)
        if not isinstance(annotation_id, str) or not annotation_id:
            raise CanJsonParseError("CanJSON annotation ids must be present and unique.")
        source_message_id = annotation.get("message_id")
        if (source_message_id is None and annotation.get("version_id") is None
                and annotation.get("message_version_id") is None):
            if context_manifest is None:
                raise CanJsonParseError("CanJSON annotation references an unknown message.")
            annotation["anchor_status"] = "orphaned"
            db.execute(
                "UPDATE annotations SET is_orphan = 1, raw = ? WHERE annotation_id = ?",
                (json.dumps(annotation, ensure_ascii=False, separators=(",", ":")), annotation_id),
            )
            continue
        if not isinstance(source_message_id, str) or not db.execute(
            "SELECT 1 FROM messages WHERE id = ?", (source_message_id,)
        ).fetchone():
            raise CanJsonParseError("CanJSON annotation references an unknown message.")
        version_id = annotation.get("version_id") or annotation.get("message_version_id")
        if context_manifest is not None and version_id is None and annotation.get("unavailable_anchor"):
            annotation["anchor_status"] = "needs_review"
            db.execute(
                "UPDATE annotations SET raw = ? WHERE annotation_id = ?",
                (json.dumps(annotation, ensure_ascii=False, separators=(",", ":")), annotation_id),
            )
        if version_id is not None:
            target = db.execute(
                "SELECT message_id FROM version_ids WHERE version_id = ?", (str(version_id),)
            ).fetchone()
            if target is None or target[0] != source_message_id:
                raise CanJsonParseError("CanJSON annotation references an unknown message version.")
    db.commit()

    if db.execute(
        "SELECT 1 FROM source_refs r LEFT JOIN messages m ON m.id = r.message_id "
        "WHERE m.id IS NULL LIMIT 1"
    ).fetchone():
        raise CanJsonParseError("CanJSON source_ref references an unknown message.")

    attachment_ids = {
        row[0] for row in db.execute("SELECT attachment_id FROM attachment_defs")
        if isinstance(row[0], str) and row[0]
    }
    attachment_count = db.execute("SELECT COUNT(*) FROM attachment_defs").fetchone()[0]
    if attachment_count != len(attachment_ids):
        raise CanJsonParseError("CanJSON attachment ids must be present and unique.")
    for attachment_id, message_id, version_id in db.execute(
        "SELECT attachment_id, message_id, version_id FROM attachment_refs ORDER BY row_id"
    ):
        if attachment_id not in attachment_ids or not db.execute(
            "SELECT 1 FROM messages WHERE id = ?", (message_id,)
        ).fetchone():
            raise CanJsonParseError("CanJSON attachment_ref references an unknown attachment or message.")
        if version_id:
            target = db.execute(
                "SELECT message_id FROM version_ids WHERE version_id = ?", (version_id,)
            ).fetchone()
            if target is None or target[0] != message_id:
                raise CanJsonParseError("CanJSON attachment_ref references an unknown message version.")

    annotation_ids = {row[0] for row in db.execute("SELECT annotation_id FROM annotations")}
    for (raw,) in db.execute("SELECT raw FROM notebooks ORDER BY row_id"):
        notebook = json.loads(raw)
        if not isinstance(notebook.get("id"), str) or not notebook["id"]:
            raise CanJsonParseError("CanJSON notebook ids must be present and unique.")
        blocks = notebook.get("blocks")
        if isinstance(blocks, list):
            for block in blocks:
                if (isinstance(block, dict) and block.get("annotation_id")
                        and str(block["annotation_id"]) not in annotation_ids):
                    raise CanJsonParseError("CanJSON notebook references an unknown annotation.")

    selection = manifest.get("selection") if isinstance(manifest.get("selection"), dict) else {}
    expected_count = selection.get("message_count")
    if isinstance(expected_count, int) and expected_count != count:
        raise CanJsonParseError("CanJSON manifest message_count does not match message records.")
    if end_record is not None:
        if isinstance(end_record.get("record_count"), int) and end_record["record_count"] != record_count:
            raise CanJsonParseError("CanJSON end record_count does not match parsed records.")
        if isinstance(end_record.get("message_count"), int) and end_record["message_count"] != count:
            raise CanJsonParseError("CanJSON end message_count does not match message records.")

    if context_manifest is not None:
        expected = context_manifest["conversation"]
        scope = context_manifest["scope"]
        offline = scope["kind"] == "offline_snapshot"
        extensions = manifest.get("extensions") if isinstance(manifest.get("extensions"), dict) else {}
        offline_marker = extensions.get("chat_reader_offline_snapshot")
        if (end_record is None or end_record.get("record_count") != record_count
                or end_record.get("message_count") != count
                or expected.get("message_count") != count
                or expected.get("id") != conversation.get("id")
                or manifest.get("package_id") != context_manifest.get("package_id")
                or selection.get("message_count") != count
                or (offline and (not isinstance(offline_marker, dict) or offline_marker.get("version") != 1
                                 or selection.get("scope") != "all_current_messages"))
                or (not offline and (
                    selection.get("first_message_seq") != scope["first_message_seq"]
                    or selection.get("last_message_seq") != scope["last_message_seq"]
                ))):
            raise CanJsonParseError("Context manifest, CanJSON data, or scope is inconsistent.")

        expected_seq = scope["first_message_seq"]
        ordered = db.execute("SELECT sequence FROM messages ORDER BY order_key, sequence")
        for row in ordered:
            if row[0] != expected_seq:
                raise CanJsonParseError("Context manifest, CanJSON data, or scope is inconsistent.")
            expected_seq += 1
        if expected_seq - 1 != scope["last_message_seq"]:
            raise CanJsonParseError("Context manifest, CanJSON data, or scope is inconsistent.")


def _register_version_id(db: sqlite3.Connection, version_id: str, message_id: str) -> None:
    existing = db.execute(
        "SELECT message_id FROM version_ids WHERE version_id = ?", (version_id,)
    ).fetchone()
    if existing is not None and existing[0] != message_id:
        raise CanJsonParseError("CanJSON version ids must be globally unique.")
    if existing is None:
        db.execute(
            "INSERT INTO version_ids(version_id, message_id) VALUES (?, ?)",
            (version_id, message_id),
        )


def _build_spool(directory, db, manifest, warnings, context_manifest) -> CanJsonParseResult:
    conversation = manifest["conversation"]
    count = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    attachments = [
        json.loads(raw) for (raw,) in db.execute(
            "SELECT raw FROM attachment_defs ORDER BY row_id"
        )
    ]
    orphan_annotations = [
        json.loads(raw) for (raw,) in db.execute(
            "SELECT raw FROM annotations WHERE is_orphan = 1 ORDER BY rowid"
        )
    ]
    notebooks = [
        json.loads(raw) for (raw,) in db.execute(
            "SELECT raw FROM notebooks ORDER BY row_id"
        )
    ]
    metadata = {
        "user": 0, "assistant": 0, "empty": 0, "first_user": None,
        "attachment_reference_count": db.execute("SELECT COUNT(*) FROM attachment_refs").fetchone()[0],
    }

    def records(rows):
        for index, (message_id, raw_message) in enumerate(rows):
            message = json.loads(raw_message)
            current = message.get("current_version")
            if not isinstance(current, dict):
                raise CanJsonParseError(f"CanJSON message {message_id} has no current_version.")
            current_source_id = _required_str(current, "id", index + 1, "current_version")
            role = _role(message.get("role"))
            markdown = _content_markdown(current)
            raw_versions = [current, *[
                json.loads(row[0]) for row in db.execute(
                    "SELECT raw FROM versions WHERE message_id = ? ORDER BY row_id", (message_id,)
                )
            ]]
            versions = _deduplicate_versions(raw_versions, role)
            draft_message = CanonicalDraftMessage(
                role=role,
                order_key=str(message.get("order_key") or f"{index + 1:06d}"),
                turn_index=_optional_int(message.get("turn_index")),
                created_at=_optional_str(message.get("created_at")),
                plain_text=_plain_text(markdown),
                display_text=markdown,
                content_hash=content_hash(markdown, role),
                source_json_index=index,
                source_markdown_index=None,
                display_source="canjson_v2",
                alignment_status="exact",
                source_message_id=message_id,
                source_current_version_id=current_source_id,
                versions=versions,
                author_label=_optional_str(message.get("author_label")),
            )
            metadata["user"] += int(role == "user")
            metadata["assistant"] += int(role == "assistant")
            metadata["empty"] += int(not markdown.strip())
            if role == "user" and metadata["first_user"] is None:
                metadata["first_user"] = preview_text(draft_message.plain_text)
            related_attachments = [
                json.loads(row[0]) for row in db.execute(
                    "SELECT raw FROM attachment_refs WHERE message_id = ? ORDER BY row_id", (message_id,)
                )
            ]
            related_sources = [
                json.loads(row[0]) for row in db.execute(
                    "SELECT raw FROM source_refs WHERE message_id = ? ORDER BY row_id", (message_id,)
                )
            ]
            related_annotations = [
                json.loads(row[0]) for row in db.execute(
                    "SELECT raw FROM annotations WHERE message_id = ? ORDER BY row_id", (message_id,)
                )
            ]
            yield {
                "message": draft_message,
                "source_refs": related_sources,
                "attachments": related_attachments,
                "annotations": related_annotations,
            }
            del draft_message, markdown, raw_versions, versions, message, raw_message
            checkpoint()

    # On Windows, an interrupted generator's traceback can keep a live SQLite
    # cursor open after Connection.close() and prevent removal of the index.
    from contextlib import closing
    with closing(db.execute("SELECT id, raw FROM messages ORDER BY order_key, sequence")) as cursor:
        spool = RecordSpool.write(directory, records(cursor), prefix="context-canjson-messages", spill_text=True)
    context_attachment_refs = metadata["attachment_reference_count"]
    draft = CanonicalDraftConversation(
        title=str(conversation.get("display_title") or conversation.get("title") or "Untitled conversation").strip(),
        display_title=str(conversation.get("display_title") or conversation.get("title") or "Untitled conversation").strip(),
        source_type="chat_reader_canjson_v2",
        source_profile="chat_reader_canjson_v2",
        external_source_id=_optional_str(conversation.get("id")),
        created_at=_optional_str(conversation.get("created_at")),
        updated_at=_optional_str(conversation.get("updated_at")),
        imported_at=_optional_str(manifest.get("exported_at")),
        message_count=count,
        turn_count=metadata["user"],
        first_user_message=metadata["first_user"],
        parser_version=PARSER_VERSION,
        render_version=2,
        warnings=warnings,
        alignment_status="exact",
        prompt_count=metadata["user"],
        response_count=metadata["assistant"],
        empty_message_count=metadata["empty"],
        cleaned_thinking_summary_count=0,
        messages=MappedSequence(spool, lambda raw: decode_message(raw["message"])),
        annotations=orphan_annotations,
        notebooks=notebooks,
        source_refs=[],
        attachments=attachments,
        description_markdown=_optional_str(conversation.get("description_markdown")),
        context_restore=(
            {"attachment_reference_count": context_attachment_refs}
            if context_manifest is not None else {}
        ),
        stream_records=spool,
    )
    return CanJsonParseResult(conversation=draft, warnings=warnings)
