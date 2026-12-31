from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import BytesIO
from collections.abc import Iterator
from typing import Any

from app.services.processing_quotas import get_settings
from app.services.uploads import require_analysis_memory_headroom
from app.services.import_pipeline.canjson_errors import CanJsonLimitError, CanJsonParseError
from app.services.import_pipeline.canonical_draft import (
    BLOCK_BUILDER_VERSION,
    MARKDOWN_PARSER_VERSION,
    NORMALIZER_VERSION,
    PARSER_VERSION,
    SEARCH_DOCUMENT_VERSION,
    CanonicalDraftConversation,
    CanonicalDraftMessage,
    CanonicalDraftVersion,
    content_hash,
    normalize_text,
)


@dataclass(frozen=True)
class CanJsonParseResult:
    conversation: CanonicalDraftConversation
    warnings: list[str] = field(default_factory=list)


def parse_canjson_v1(content: bytes | str) -> CanJsonParseResult:
    try:
        payload = json.loads(content.decode("utf-8") if isinstance(content, bytes) else content)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CanJsonParseError("CanJSON v1 is not valid UTF-8 JSON.") from exc
    if not isinstance(payload, dict) or payload.get("format") != "chat-reader-canonical-export" or payload.get("version") != 1:
        raise CanJsonParseError("CanJSON v1 manifest is invalid.")
    settings = get_settings()
    if _json_depth(payload) > settings.canjson_max_json_depth:
        raise CanJsonLimitError("CANJSON_DEPTH_LIMIT", "CanJSON v1 exceeds the configured JSON depth.")
    conversation = payload.get("conversation")
    raw_messages = payload.get("messages")
    if not isinstance(conversation, dict) or not isinstance(raw_messages, list):
        raise CanJsonParseError("CanJSON v1 requires conversation and messages.")
    if len(raw_messages) > settings.canjson_max_messages:
        raise CanJsonLimitError("CANJSON_MESSAGE_LIMIT", "CanJSON message count exceeds the configured limit.")
    messages: list[CanonicalDraftMessage] = []
    warnings: list[str] = []
    for index, raw_message in enumerate(raw_messages):
        if not isinstance(raw_message, dict):
            raise CanJsonParseError(f"CanJSON v1 message {index} is not an object.")
        raw_current = raw_message.get("current_version")
        if not isinstance(raw_current, dict):
            raise CanJsonParseError(f"CanJSON v1 message {index} has no current version.")
        role = _role(raw_message.get("role"))
        markdown = _content_markdown(raw_current)
        versions = _v1_versions(raw_message, role)
        current_source_id = _optional_str(raw_current.get("id")) or (versions[0].source_id if versions else None)
        messages.append(
            CanonicalDraftMessage(
                role=role,
                order_key=str(raw_message.get("order_key") or f"{index + 1:06d}"),
                turn_index=_optional_int(raw_message.get("turn_index")),
                created_at=_optional_str(raw_message.get("created_at")),
                plain_text=_plain_text(markdown),
                display_text=markdown,
                content_hash=content_hash(markdown, role),
                source_json_index=index,
                source_markdown_index=None,
                display_source="canjson_v1",
                alignment_status="exact",
                source_message_id=_optional_str(raw_message.get("id")),
                source_current_version_id=current_source_id,
                versions=versions,
            )
        )
    warnings.append("CanJSON v1 derived blocks, TOC, and plain text were ignored and will be rebuilt.")
    return CanJsonParseResult(
        conversation=_conversation_draft(
            conversation=conversation,
            messages=messages,
            source_profile="chat_reader_canjson_v1",
            exported_at=_optional_str(payload.get("exported_at")),
            warnings=warnings,
            annotations=payload.get("annotations") if isinstance(payload.get("annotations"), list) else [],
            notebooks=[payload["notebook"]] if isinstance(payload.get("notebook"), dict) else [],
            source_refs=[],
        ),
        warnings=warnings,
    )


def _selection_matches_context(manifest: dict, selection: dict, context: dict) -> bool:
    scope = context["scope"]
    extensions = manifest.get("extensions") or {}
    if not isinstance(extensions, dict):
        return False
    marker = extensions.get("chat_reader_offline_snapshot")
    if scope["kind"] == "offline_snapshot":
        return (isinstance(marker, dict) and marker.get("version") == 1
                and selection.get("scope") == "all_current_messages")
    if "chat_reader_offline_snapshot" in extensions:
        return False
    if scope["kind"] == "legacy_attachment_bundle":
        content = manifest.get("content")
        return (
            "package_id" not in manifest and "conversation_revision" not in manifest
            and selection == {"scope": "all_current_messages", "message_count": scope["last_message_seq"]}
            and isinstance(content, dict) and content.get("format") == "markdown"
            and content.get("versions") in ("current_only", "current_plus_annotation_anchors")
            and content.get("attachments") == "metadata_only"
        )
    return (
        selection.get("first_message_seq") == scope["first_message_seq"]
        and selection.get("last_message_seq") == scope["last_message_seq"]
        and (scope["kind"] != "full_conversation" or selection.get("scope") == "all_current_messages")
        and ("conversation_revision" not in manifest
             or manifest["conversation_revision"] == context["conversation"].get("conversation_revision"))
    )


def parse_canjson_v2(content: bytes, *, compressed: bool = False, context_manifest: dict | None = None) -> CanJsonParseResult:
    settings = get_settings()
    manifest: dict[str, Any] | None = None
    messages: dict[str, dict[str, Any]] = {}
    versions_by_message: dict[str, list[dict[str, Any]]] = {}
    annotations: list[dict] = []
    notebooks: list[dict] = []
    source_refs: list[dict] = []
    attachments: list[dict] = []
    warnings: list[str] = []
    end_record: dict[str, Any] | None = None
    record_count = 0

    try:
        for line_number, line in _iter_jsonl_lines(content, compressed=compressed):
            if not line.strip():
                continue
            if end_record is not None:
                raise CanJsonParseError("CanJSON end record must be the final non-empty record.")
            try:
                if context_manifest is not None:
                    from app.services.context_protocol.safety import load_protocol_json
                    record = load_protocol_json(line.decode("utf-8"))
                else:
                    record = json.loads(line)
            except (UnicodeDecodeError, ValueError) as exc:
                raise CanJsonParseError(f"CanJSON line {line_number} is invalid JSON.") from exc
            if _json_depth(record) > settings.canjson_max_json_depth:
                raise CanJsonLimitError("CANJSON_DEPTH_LIMIT", f"CanJSON line {line_number} exceeds the configured JSON depth.")
            if not isinstance(record, dict):
                raise CanJsonParseError(f"CanJSON line {line_number} must be an object.")
            record_count += 1
            record_type = record.get("record_type")
            if manifest is None:
                if record_type != "manifest" or record.get("format") != "chat-reader-canonical-jsonl" or record.get("version") != 2:
                    raise CanJsonParseError("The first CanJSON v2 record must be a valid manifest.")
                manifest = record
                continue
            if record_type == "manifest":
                raise CanJsonParseError("CanJSON v2 contains more than one manifest record.")
            if record_type == "message":
                source_id = _required_id(record, "message", line_number)
                if source_id in messages:
                    raise CanJsonParseError(f"Duplicate CanJSON message id {source_id}.")
                messages[source_id] = record
                if len(messages) > settings.canjson_max_messages:
                    raise CanJsonLimitError("CANJSON_MESSAGE_LIMIT", "CanJSON message count exceeds the configured limit.")
            elif record_type == "message_version":
                message_id = _required_str(record, "message_id", line_number)
                versions_by_message.setdefault(message_id, []).append(record)
            elif record_type == "annotation":
                annotations.append(record)
            elif record_type == "notebook":
                notebooks.append(record)
            elif record_type == "source_ref":
                source_refs.append(record)
            elif record_type in {"attachment", "attachment_ref"}:
                attachments.append(record)
            elif record_type == "end":
                end_record = record
            elif record.get("required") is True:
                raise CanJsonParseError(f"Required CanJSON record type {record_type!r} is not supported.")
            else:
                warnings.append(f"Skipped optional CanJSON record type {record_type!r} at line {line_number}.")
    except (EOFError, OSError) as exc:
        raise CanJsonParseError("CanJSON gzip stream is invalid.") from exc

    if manifest is None:
        raise CanJsonParseError("CanJSON v2 manifest is missing.")
    conversation = manifest.get("conversation")
    if not isinstance(conversation, dict):
        raise CanJsonParseError("CanJSON v2 manifest conversation is missing.")
    _validate_v2_references(messages, versions_by_message, annotations, notebooks, source_refs, attachments,
                            allow_unbound_annotations=context_manifest is not None)

    order_keys = [str(item.get("order_key") or "") for item in messages.values()]
    if any(not value for value in order_keys) or len(order_keys) != len(set(order_keys)):
        raise CanJsonParseError("CanJSON message order_key values must be present and unique.")

    drafts: list[CanonicalDraftMessage] = []
    ordered_messages = sorted(messages.values(), key=lambda item: (str(item.get("order_key") or ""), int(item.get("seq") or 0)))
    for index, raw_message in enumerate(ordered_messages):
        source_id = str(raw_message["id"])
        current = raw_message.get("current_version")
        if not isinstance(current, dict):
            raise CanJsonParseError(f"CanJSON message {source_id} has no current_version.")
        current_source_id = _required_str(current, "id", index + 1, "current_version")
        role = _role(raw_message.get("role"))
        markdown = _content_markdown(current)
        all_versions = [current, *versions_by_message.get(source_id, [])]
        versions = _deduplicate_versions(all_versions, role)
        drafts.append(
            CanonicalDraftMessage(
                role=role,
                order_key=str(raw_message.get("order_key") or f"{index + 1:06d}"),
                turn_index=_optional_int(raw_message.get("turn_index")),
                created_at=_optional_str(raw_message.get("created_at")),
                plain_text=_plain_text(markdown),
                display_text=markdown,
                content_hash=content_hash(markdown, role),
                source_json_index=index,
                source_markdown_index=None,
                display_source="canjson_v2",
                alignment_status="exact",
                source_message_id=source_id,
                source_current_version_id=current_source_id,
                versions=versions,
                author_label=_optional_str(raw_message.get("author_label")),
            )
        )
    selection = manifest.get("selection") if isinstance(manifest.get("selection"), dict) else {}
    expected_count = selection.get("message_count")
    if isinstance(expected_count, int) and expected_count != len(drafts):
        raise CanJsonParseError("CanJSON manifest message_count does not match message records.")
    if end_record is not None:
        if isinstance(end_record.get("record_count"), int) and end_record["record_count"] != record_count:
            raise CanJsonParseError("CanJSON end record_count does not match parsed records.")
        if isinstance(end_record.get("message_count"), int) and end_record["message_count"] != len(drafts):
            raise CanJsonParseError("CanJSON end message_count does not match message records.")
    if context_manifest is not None:
        expected = context_manifest["conversation"]
        scope = context_manifest["scope"]
        if (end_record is None or end_record.get("record_count") != record_count
                or end_record.get("message_count") != len(drafts)
                or expected.get("message_count") != len(drafts)
                or expected.get("id") != conversation.get("id")
                or manifest.get("package_id") != context_manifest.get("package_id")
                or selection.get("message_count") != len(drafts)
                or not _selection_matches_context(manifest, selection, context_manifest)
                or [m.get("seq") for m in ordered_messages] != list(range(scope["first_message_seq"], scope["last_message_seq"] + 1))):
            raise CanJsonParseError("Context 清单、正文身份、顺序或结束回执不一致。")
    return CanJsonParseResult(
        conversation=_conversation_draft(
            conversation=conversation,
            messages=drafts,
            source_profile="chat_reader_canjson_v2",
            exported_at=_optional_str(manifest.get("exported_at")),
            warnings=warnings,
            annotations=annotations,
            notebooks=notebooks,
            source_refs=source_refs,
            attachments=attachments,
        ),
        warnings=warnings,
    )


def _conversation_draft(
    *,
    conversation: dict[str, Any],
    messages: list[CanonicalDraftMessage],
    source_profile: str,
    exported_at: str | None,
    warnings: list[str],
    annotations: list[dict],
    notebooks: list[dict],
    source_refs: list[dict],
    attachments: list[dict] | None = None,
) -> CanonicalDraftConversation:
    title = str(conversation.get("display_title") or conversation.get("title") or "Untitled conversation").strip()
    return CanonicalDraftConversation(
        title=title,
        display_title=title,
        source_type=source_profile,
        source_profile=source_profile,
        external_source_id=_optional_str(conversation.get("id")),
        created_at=_optional_str(conversation.get("created_at")),
        updated_at=_optional_str(conversation.get("updated_at")),
        imported_at=exported_at or datetime.now(timezone.utc).isoformat(),
        message_count=len(messages),
        turn_count=sum(message.role == "user" for message in messages),
        first_user_message=next((message.plain_text for message in messages if message.role == "user"), None),
        parser_version=PARSER_VERSION,
        render_version=2,
        warnings=warnings,
        alignment_status="exact",
        prompt_count=sum(message.role == "user" for message in messages),
        response_count=sum(message.role == "assistant" for message in messages),
        empty_message_count=sum(not message.display_text.strip() for message in messages),
        cleaned_thinking_summary_count=0,
        messages=messages,
        annotations=annotations,
        notebooks=notebooks,
        source_refs=source_refs,
        attachments=attachments or [],
        description_markdown=_optional_str(conversation.get("description_markdown")),
    )


def _v1_versions(message: dict[str, Any], role: str) -> list[CanonicalDraftVersion]:
    raw_versions = message.get("versions")
    if not isinstance(raw_versions, list):
        raw_versions = []
    return _deduplicate_versions(
        [message["current_version"], *[item for item in raw_versions if isinstance(item, dict)]],
        role,
    )


def _deduplicate_versions(raw_versions: list[dict[str, Any]], role: str) -> list[CanonicalDraftVersion]:
    versions: dict[str, CanonicalDraftVersion] = {}
    for index, raw in enumerate(raw_versions):
        markdown = _content_markdown(raw)
        source_id = _optional_str(raw.get("id")) or f"version-{index + 1}"
        version = CanonicalDraftVersion(
            source_id=source_id,
            version_number=_optional_int(raw.get("number")) or _optional_int(raw.get("version_number")) or index + 1,
            display_text=markdown,
            plain_text=_plain_text(markdown),
            content_hash=content_hash(markdown, role),
            edit_type=str(raw.get("edit_type") or "imported"),
            edit_reason=_optional_str(raw.get("edit_reason")),
            created_at=_optional_str(raw.get("created_at")),
            based_on_source_version_id=_optional_str(raw.get("based_on_version_id")),
        )
        existing = versions.get(source_id)
        if existing is not None and existing != version:
            raise CanJsonParseError(f"CanJSON version id {source_id} is duplicated with different content.")
        versions.setdefault(source_id, version)
    ordered = sorted(versions.values(), key=lambda item: item.version_number)
    version_numbers = [item.version_number for item in ordered]
    if any(number < 1 for number in version_numbers) or len(version_numbers) != len(set(version_numbers)):
        raise CanJsonParseError("CanJSON version numbers must be positive and unique within each message.")
    return ordered


def _iter_jsonl_lines(content: bytes, *, compressed: bool) -> Iterator[tuple[int, bytes]]:
    settings = get_settings()
    stream = BytesIO(content)
    reader = gzip.GzipFile(fileobj=stream) if compressed else stream
    total_uncompressed = 0
    line_number = 0
    # A small gzip must not inherit its compressed byte count as the complete
    # parser working-set estimate. Recheck before growing/decoding a large
    # record, then at most once per additional MiB of expanded source.
    next_memory_check = max(len(content), settings.upload_heavy_threshold_mb * 1024 * 1024)
    try:
        while True:
            pending = bytearray()
            while True:
                chunk = reader.readline(min(64 * 1024, settings.canjson_max_line_bytes + 1 - len(pending)))
                if not chunk:
                    break
                if len(pending) + len(chunk) > settings.canjson_max_line_bytes:
                    raise CanJsonLimitError("CANJSON_LINE_LIMIT", f"CanJSON line {line_number + 1} exceeds the configured JSONL line limit.")
                total_uncompressed += len(chunk)
                if compressed:
                    if total_uncompressed > max(len(content), 1) * settings.canjson_max_compression_ratio:
                        raise CanJsonLimitError("CANJSON_RATIO_LIMIT", "CanJSON gzip compression ratio exceeds the configured limit.")
                    if total_uncompressed > next_memory_check:
                        require_analysis_memory_headroom(total_uncompressed)
                        next_memory_check = total_uncompressed + 1024 * 1024
                pending.extend(chunk)
                if chunk.endswith(b"\n"):
                    break
            if not pending:
                break
            line_number += 1
            line = bytes(pending)
            del pending, chunk
            yield line_number, line
            del line
    finally:
        if compressed:
            reader.close()


def _validate_v2_references(
    messages: dict[str, dict[str, Any]],
    versions_by_message: dict[str, list[dict[str, Any]]],
    annotations: list[dict],
    notebooks: list[dict],
    source_refs: list[dict],
    attachments: list[dict],
    *,
    allow_unbound_annotations: bool = False,
) -> None:
    message_ids = set(messages)
    missing_version_messages = set(versions_by_message) - message_ids
    if missing_version_messages:
        raise CanJsonParseError("CanJSON message_version references an unknown message.")

    version_ids_by_message: dict[str, set[str]] = {}
    all_version_ids: set[str] = set()
    for message_id, message in messages.items():
        current = message.get("current_version")
        if not isinstance(current, dict):
            continue
        current_id = current.get("id")
        version_ids = {str(current_id)} if isinstance(current_id, str) and current_id else set()
        for version in versions_by_message.get(message_id, []):
            version_id = version.get("id")
            if not isinstance(version_id, str) or not version_id:
                raise CanJsonParseError("CanJSON message_version requires id.")
            if version_id in all_version_ids and version_id not in version_ids:
                raise CanJsonParseError(f"CanJSON version id {version_id} is reused across messages.")
            version_ids.add(version_id)
        if all_version_ids.intersection(version_ids):
            raise CanJsonParseError("CanJSON version ids must be globally unique.")
        all_version_ids.update(version_ids)
        version_ids_by_message[message_id] = version_ids
        for version in [current, *versions_by_message.get(message_id, [])]:
            based_on_id = version.get("based_on_version_id")
            if based_on_id is not None and str(based_on_id) not in version_ids:
                raise CanJsonParseError("CanJSON version references an unknown based_on_version_id.")

    annotation_ids: set[str] = set()
    for annotation in annotations:
        annotation_id = annotation.get("id")
        message_id = annotation.get("message_id")
        if not isinstance(annotation_id, str) or not annotation_id or annotation_id in annotation_ids:
            raise CanJsonParseError("CanJSON annotation ids must be present and unique.")
        annotation_ids.add(annotation_id)
        if allow_unbound_annotations and message_id is None and annotation.get("version_id") is None and annotation.get("message_version_id") is None:
            # Exported orphaned/deleted anchors remain private notes, never an
            # invented location in a newly restored conversation.
            annotation["anchor_status"] = "orphaned"
            continue
        if not isinstance(message_id, str) or message_id not in message_ids:
            raise CanJsonParseError("CanJSON annotation references an unknown message.")
        version_id = annotation.get("version_id") or annotation.get("message_version_id")
        if allow_unbound_annotations and version_id is None and annotation.get("unavailable_anchor"):
            annotation["anchor_status"] = "needs_review"
        if version_id is not None and str(version_id) not in version_ids_by_message.get(message_id, set()):
            raise CanJsonParseError("CanJSON annotation references an unknown message version.")

    for ref in source_refs:
        if not isinstance(ref.get("message_id"), str) or ref["message_id"] not in message_ids:
            raise CanJsonParseError("CanJSON source_ref references an unknown message.")

    attachment_ids: set[str] = set()
    for attachment in attachments:
        if attachment.get("record_type") == "attachment":
            attachment_id = attachment.get("id")
            if not isinstance(attachment_id, str) or not attachment_id or attachment_id in attachment_ids:
                raise CanJsonParseError("CanJSON attachment ids must be present and unique.")
            attachment_ids.add(attachment_id)
    ref_keys: set[tuple[str, str, str, int]] = set()
    for ref in attachments:
        if ref.get("record_type") != "attachment_ref":
            continue
        attachment_id = str(ref.get("attachment_id") or "")
        message_id = str(ref.get("message_id") or "")
        version_id = str(ref.get("message_version_id") or "")
        display_order = _optional_int(ref.get("display_order")) or 0
        if attachment_id not in attachment_ids or message_id not in message_ids:
            raise CanJsonParseError("CanJSON attachment_ref references an unknown attachment or message.")
        if version_id and version_id not in version_ids_by_message.get(message_id, set()):
            raise CanJsonParseError("CanJSON attachment_ref references an unknown message version.")
        key = (attachment_id, message_id, version_id, display_order)
        if key in ref_keys:
            raise CanJsonParseError("CanJSON attachment_ref records must be unique.")
        ref_keys.add(key)

    notebook_ids: set[str] = set()
    for notebook in notebooks:
        notebook_id = notebook.get("id")
        if not isinstance(notebook_id, str) or not notebook_id or notebook_id in notebook_ids:
            raise CanJsonParseError("CanJSON notebook ids must be present and unique.")
        notebook_ids.add(notebook_id)
        blocks = notebook.get("blocks")
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if not isinstance(block, dict) or not block.get("annotation_id"):
                continue
            if str(block["annotation_id"]) not in annotation_ids:
                raise CanJsonParseError("CanJSON notebook references an unknown annotation.")


def _content_markdown(value: dict[str, Any]) -> str:
    content = value.get("content_markdown")
    if content is None:
        content = value.get("display_text")
    if not isinstance(content, str):
        raise CanJsonParseError("CanJSON message version content_markdown is missing.")
    if len(content.encode("utf-8")) > get_settings().canjson_max_line_bytes:
        raise CanJsonLimitError("CANJSON_LINE_LIMIT", "CanJSON message content exceeds the configured canonical line limit.")
    return content.replace("\r\n", "\n").replace("\r", "\n")


def _plain_text(markdown: str) -> str:
    return normalize_text(markdown)


def _role(value: Any) -> str:
    role = str(value or "unknown").strip().lower()
    return role if role in {"user", "assistant", "system", "tool", "developer", "unknown"} else "unknown"


def _json_depth(value: Any) -> int:
    if isinstance(value, dict):
        return 1 + max((_json_depth(item) for item in value.values()), default=0)
    if isinstance(value, list):
        return 1 + max((_json_depth(item) for item in value), default=0)
    return 1


def _required_id(record: dict[str, Any], label: str, line_number: int) -> str:
    return _required_str(record, "id", line_number, label)


def _required_str(record: dict[str, Any], key: str, line_number: int, label: str = "record") -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value:
        raise CanJsonParseError(f"CanJSON {label} at line {line_number} requires {key}.")
    return value


def _optional_str(value: Any) -> str | None:
    return str(value) if value is not None else None


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
