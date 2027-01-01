"""Disk-indexed normalization for standalone and paired ChatGPT Exporter imports."""
from __future__ import annotations

from pathlib import Path

from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.import_pipeline.canonical_draft import (
    PARSER_VERSION,
    CanonicalDraftConversation,
    CanonicalDraftMessage,
    content_hash,
    normalize_text,
)
from app.services.import_pipeline.exporter_json_parser import (
    EXPORTER_PRIVATE_ERROR,
    EXPORTER_PRIVATE_FIELDS,
    ExporterJsonParseError,
)


def has_indexed_private_fields(index, root: int) -> bool:
    """Inspect only the field type and presence of a first item, never its body."""
    for key in EXPORTER_PRIVATE_FIELDS:
        node = index.child(root, key)
        if node is not None and (
            index.node_kind(node) != "array" or next(index.iter_children(node), None) is not None
        ):
            return True
    return False


def normalize_exporter_json_path(
    path: Path, profile_name: str, *, markdown_path: Path | None = None, require_structure: bool = False,
) -> CanonicalDraftConversation:
    """Read metadata and one message at a time; spool canonical records to disk."""
    from app.services.adaptive_import.json_disk_index import JsonIndexError, open_json_index
    from app.services.adaptive_import.stream_markdown import decode_message
    from app.services.import_pipeline.exporter_json_parser import (
        ExporterJsonParseResult,
        _is_supported_powered_by,
        _map_role,
        _optional_str,
        extract_conversation_id,
    )
    from app.services.import_pipeline.record_spool import MappedSequence, RecordSpool

    parser_warnings: list[str] = []
    filtered_warnings: list[str] = []
    counts = {"message": 0, "empty": 0, "user": 0, "assistant": 0, "turn": 0, "first_user": None}
    try:
        with open_json_index(path) as index:
            root = index.root_id
            if root is None or index.node_kind(root) != "object":
                raise ExporterJsonParseError("ChatGPT Exporter JSON must be a JSON object.")
            if has_indexed_private_fields(index, root):
                raise ExporterJsonParseError(EXPORTER_PRIVATE_ERROR)

            metadata_node = index.child(root, "metadata")
            metadata_is_object = (
                metadata_node is not None and index.node_kind(metadata_node) == "object"
            )
            if not metadata_is_object:
                parser_warnings.append("metadata is missing or not an object.")

            def metadata_value(key: str):
                if not metadata_is_object:
                    return None
                child = index.child(metadata_node, key)
                return index.read(child) if child is not None else None

            powered_by = str(metadata_value("powered_by") or "")
            if not _is_supported_powered_by(powered_by):
                parser_warnings.append("metadata.powered_by is not ChatGPT Exporter.")

            messages_node = index.child(root, "messages")
            if messages_node is None or index.node_kind(messages_node) != "array":
                raise ExporterJsonParseError("messages is missing or not a list.")

            raw_title = metadata_value("title")
            title = str(raw_title) if raw_title is not None else None
            dates_node = index.child(metadata_node, "dates") if metadata_is_object else None
            dates_is_object = dates_node is not None and index.node_kind(dates_node) == "object"

            def date_value(key: str):
                if not dates_is_object:
                    return None
                child = index.child(dates_node, key)
                return index.read(child) if child is not None else None

            created_at = _optional_str(date_value("created"))
            updated_at = _optional_str(date_value("updated"))
            exported_at = _optional_str(date_value("exported"))
            raw_link = metadata_value("link")
            link = str(raw_link) if raw_link is not None else None
            external_id = extract_conversation_id(link)

            from functools import lru_cache
            from app.services.import_pipeline.exporter_pair_stream import MessageRef, align_paths

            @lru_cache(maxsize=1)
            def read_text(node):
                return (index.read(node) or "") if node is not None else ""

            def validated_messages():
                for source_index, raw_message_id in enumerate(index.iter_children(messages_node)):
                    if index.node_kind(raw_message_id) != "object":
                        parser_warnings.append(f"message {source_index} is not an object and was skipped.")
                        continue

                    role_node = index.child(raw_message_id, "role")
                    raw_role = index.read(role_node) if role_node is not None else None
                    source_role = str(raw_role or "unknown")
                    role = _map_role(source_role)
                    say_node = index.child(raw_message_id, "say")
                    kind = index.node_kind(say_node) if say_node is not None else "null"
                    if kind not in {"null", "string"}:
                        received = {"object": "dict", "array": "list", "integer": "int",
                                    "number": "float", "boolean": "bool"}.get(kind, kind)
                        raise ExporterJsonParseError(
                            f"message {source_index}.say must be a string (received {received})."
                        )
                    raw_text = read_text(say_node) if kind == "string" else None
                    if raw_text is None:
                        parser_warnings.append(
                            f"message {source_index}.say is missing or null; preserved as empty text."
                        )
                        text = ""
                    else:
                        text = raw_text

                    time_node = index.child(raw_message_id, "time")
                    raw_time = index.read(time_node) if time_node is not None else None
                    created = str(raw_time) if raw_time is not None else None
                    is_empty = normalize_text(text) == ""
                    yield MessageRef(role, created, source_index, is_empty, read_text, say_node)

            def records():
                for reference in validated_messages():
                    role, source_index, created = reference.role, reference.index, reference.time
                    text = reference.text
                    if reference.is_empty:
                        counts["empty"] += 1
                        filtered_warnings.append(f"Filtered empty JSON message at index {source_index}.")
                        continue

                    if role == "user":
                        counts["user"] += 1
                        counts["turn"] += 1
                        if counts["first_user"] is None:
                            counts["first_user"] = text
                    elif role == "assistant":
                        counts["assistant"] += 1
                    counts["message"] += 1

                    message = CanonicalDraftMessage(
                        role=role,
                        order_key=f"{counts['message']:06d}",
                        turn_index=counts["turn"] if role in {"user", "assistant"} else None,
                        created_at=created,
                        plain_text=text,
                        display_text=text,
                        content_hash=content_hash(text, role),
                        source_json_index=source_index,
                        source_markdown_index=None,
                        display_source="json",
                        alignment_status="json_only",
                    )
                    yield {"message": message, "source_refs": [], "attachments": []}

            if markdown_path is not None:
                references = list(validated_messages())
                parsed = ExporterJsonParseResult(
                    title, {}, created_at, updated_at, exported_at, link, external_id, references, parser_warnings,
                    empty_message_count=sum(item.is_empty for item in references),
                    prompt_count=sum(item.role == "user" for item in references),
                    response_count=sum(item.role == "assistant" for item in references), message_count=len(references),
                )
                return align_paths(parsed, markdown_path, path.parent, require_structure=require_structure)
            spool = RecordSpool.write(
                path.parent, records(), prefix="exporter-json-messages", spill_text=True,
            )
    except AdaptiveImportError:
        raise
    except ExporterJsonParseError:
        raise
    except JsonIndexError as exc:
        raise ExporterJsonParseError("ChatGPT Exporter JSON could not be indexed safely.") from exc

    warnings = [*parser_warnings, *filtered_warnings]
    conversation = CanonicalDraftConversation(
        title=title or "Untitled import preview",
        display_title=title or "Untitled import preview",
        source_type="chatgpt_exporter_json",
        source_profile="chatgpt_exporter_json",
        external_source_id=external_id,
        created_at=created_at,
        updated_at=updated_at,
        imported_at=exported_at,
        message_count=len(spool),
        turn_count=counts["user"],
        first_user_message=counts["first_user"],
        parser_version=PARSER_VERSION,
        render_version=1,
        warnings=warnings,
        alignment_status="json_only",
        prompt_count=counts["user"],
        response_count=counts["assistant"],
        empty_message_count=counts["empty"],
        cleaned_thinking_summary_count=0,
        messages=MappedSequence(spool, lambda raw: decode_message(raw["message"])),
        stream_records=spool,
    )
    return conversation
