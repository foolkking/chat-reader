"""Disk-indexed CanJSON v1 parser; message bodies are spooled one at a time."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from app.services.adaptive_import.bounded_io import checkpoint
from app.services.adaptive_import.json_disk_index import JsonIndexError, open_json_index
from app.services.adaptive_import.stream_markdown import decode_message
from app.services.import_pipeline.canonical_draft import (
    CanonicalDraftMessage,
    content_hash,
)
from app.services.import_pipeline.canjson_parser import (
    CanJsonLimitError,
    CanJsonParseError,
    CanJsonParseResult,
    _content_markdown,
    _conversation_draft,
    _optional_int,
    _optional_str,
    _plain_text,
    _role,
    _v1_versions,
)
from app.services.import_pipeline.record_spool import MappedSequence, RecordSpool
from app.services.processing_quotas import get_settings


def parse_canjson_v1_path(path: Path) -> CanJsonParseResult:
    original = Path(path)
    if original.is_symlink():
        raise CanJsonParseError("CanJSON v1 source is unavailable.")
    source = original.resolve()
    root_path = Path(get_settings().import_storage_dir).resolve()
    if not source.is_relative_to(root_path) or not source.is_file():
        raise CanJsonParseError("CanJSON v1 source is unavailable.")

    settings = get_settings()
    try:
        with open_json_index(source) as index:
            root = index.root_id
            if root is None or index.node_kind(root) != "object":
                raise CanJsonParseError("CanJSON v1 manifest is invalid.")
            format_node = index.child(root, "format")
            version_node = index.child(root, "version")
            conversation_node = index.child(root, "conversation")
            messages_node = index.child(root, "messages")
            if (
                format_node is None or version_node is None or conversation_node is None
                or messages_node is None
                or index.read(format_node) != "chat-reader-canonical-export"
                or index.read(version_node) != 1
                or index.node_kind(conversation_node) != "object"
                or index.node_kind(messages_node) != "array"
            ):
                raise CanJsonParseError("CanJSON v1 manifest is invalid.")
            if index.max_depth() > settings.canjson_max_json_depth:
                raise CanJsonLimitError("CANJSON_DEPTH_LIMIT", "CanJSON v1 exceeds the configured JSON depth.")
            count = index.array_size(messages_node)
            if count > settings.canjson_max_messages:
                raise CanJsonLimitError("CANJSON_MESSAGE_LIMIT", "CanJSON message count exceeds the configured limit.")

            conversation: dict[str, Any] = index.read(conversation_node)
            exported_at_node = index.child(root, "exported_at")
            exported_at = _optional_str(index.read(exported_at_node)) if exported_at_node is not None else None
            notebook_node = index.child(root, "notebook")
            notebooks = (
                [index.read(notebook_node)]
                if notebook_node is not None and index.node_kind(notebook_node) == "object"
                else []
            )
            annotations_node = index.child(root, "annotations")
            annotation_table = False
            if annotations_node is not None and index.node_kind(annotations_node) == "array":
                assert index.db is not None
                index.db.execute(
                    "CREATE TEMP TABLE annotation_nodes(message_id TEXT NOT NULL, node_id INTEGER NOT NULL, ordinal INTEGER NOT NULL)"
                )
                index.db.execute(
                    "CREATE INDEX annotation_nodes_message ON annotation_nodes(message_id, ordinal)"
                )
                for ordinal, annotation_node in enumerate(index.iter_children(annotations_node)):
                    if index.node_kind(annotation_node) != "object":
                        continue
                    message_id_node = index.child(annotation_node, "message_id")
                    if message_id_node is None or index.node_kind(message_id_node) != "string":
                        continue
                    identity = index.read(message_id_node)
                    index.db.execute(
                        "INSERT INTO annotation_nodes(message_id, node_id, ordinal) VALUES (?, ?, ?)",
                        (identity, annotation_node, ordinal),
                    )
                    if ordinal % 256 == 255:
                        index.db.commit()
                        checkpoint()
                index.db.commit()
                annotation_table = True

            counts = {"user": 0, "assistant": 0, "empty": 0, "first_user": None}
            warnings = ["CanJSON v1 derived blocks, TOC, and plain text were ignored and will be rebuilt."]

            def records():
                for ordinal, message_node in enumerate(index.iter_children(messages_node)):
                    if index.node_kind(message_node) != "object":
                        raise CanJsonParseError(f"CanJSON v1 message {ordinal} is not an object.")
                    raw_message = index.read(message_node)
                    raw_current = raw_message.get("current_version")
                    if not isinstance(raw_current, dict):
                        raise CanJsonParseError(f"CanJSON v1 message {ordinal} has no current version.")
                    role = _role(raw_message.get("role"))
                    markdown = _content_markdown(raw_current)
                    versions = _v1_versions(raw_message, role)
                    current_source_id = _optional_str(raw_current.get("id")) or (
                        versions[0].source_id if versions else None
                    )
                    message = CanonicalDraftMessage(
                        role=role,
                        order_key=str(raw_message.get("order_key") or f"{ordinal + 1:06d}"),
                        turn_index=_optional_int(raw_message.get("turn_index")),
                        created_at=_optional_str(raw_message.get("created_at")),
                        plain_text=_plain_text(markdown),
                        display_text=markdown,
                        content_hash=content_hash(markdown, role),
                        source_json_index=ordinal,
                        source_markdown_index=None,
                        display_source="canjson_v1",
                        alignment_status="exact",
                        source_message_id=_optional_str(raw_message.get("id")),
                        source_current_version_id=current_source_id,
                        versions=versions,
                    )
                    annotations = []
                    message_id = raw_message.get("id")
                    if annotation_table and isinstance(message_id, str):
                        rows = index.db.execute(
                            "SELECT node_id FROM annotation_nodes WHERE message_id = ? ORDER BY ordinal",
                            (message_id,),
                        )
                        annotations = [index.read(int(row[0])) for row in rows]
                    counts["user"] += int(role == "user")
                    counts["assistant"] += int(role == "assistant")
                    counts["empty"] += int(not message.plain_text.strip())
                    if role == "user" and counts["first_user"] is None:
                        counts["first_user"] = message.plain_text
                    yield {
                        "message": message,
                        "source_refs": [],
                        "attachments": [],
                        "annotations": annotations,
                    }
                    del raw_message, raw_current, markdown, versions, annotations
                    checkpoint()

            spool = RecordSpool.write(source.parent, records(), prefix="canjson-v1-messages", spill_text=True)
    except CanJsonParseError:
        raise
    except JsonIndexError as exc:
        raise CanJsonParseError("CanJSON v1 is not valid UTF-8 JSON.") from exc
    except sqlite3.IntegrityError as exc:
        raise CanJsonParseError("CanJSON v1 annotations could not be indexed.") from exc
    except sqlite3.OperationalError as exc:
        if "full" in str(exc).casefold():
            from app.services.adaptive_import.contracts import AdaptiveImportError
            raise AdaptiveImportError(
                "IMPORT_STORAGE_FULL",
                "Import storage is full. Saved source files are retained.",
                layer="file",
                action="retry",
            ) from exc
        raise CanJsonParseError("CanJSON v1 could not be indexed safely.") from exc
    except sqlite3.Error as exc:
        raise CanJsonParseError("CanJSON v1 could not be indexed safely.") from exc

    draft = _conversation_draft(
        conversation=conversation,
        messages=[],
        source_profile="chat_reader_canjson_v1",
        exported_at=exported_at,
        warnings=warnings,
        annotations=[],
        notebooks=notebooks,
        source_refs=[],
    )
    from dataclasses import replace
    return CanJsonParseResult(
        conversation=replace(
            draft,
            messages=MappedSequence(spool, lambda raw: decode_message(raw["message"])),
            stream_records=spool,
            message_count=len(spool),
            turn_count=counts["user"],
            prompt_count=counts["user"],
            response_count=counts["assistant"],
            empty_message_count=counts["empty"],
            first_user_message=counts["first_user"],
        ),
        warnings=warnings,
    )
