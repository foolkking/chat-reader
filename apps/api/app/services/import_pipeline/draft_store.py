from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from collections.abc import Iterable
from contextlib import ExitStack, closing
from dataclasses import fields, is_dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.services.processing_quotas import get_settings
from app.core.observability import structured_event
from app.models.import_record import ImportRecord
from app.services.import_pipeline.canonical_draft import (
    CanonicalDraftConversation,
    CanonicalDraftMessage,
    CanonicalDraftVersion,
)
from app.services.uploads import UploadLimitError, bounded_analysis_admission_sync


class ImportDraftError(ValueError):
    pass


def _draft_json_default(value):
    if is_dataclass(value) and not isinstance(value, type):
        # JSONEncoder traverses the existing lists lazily. asdict() would first
        # clone every message/version container in this conversation.
        return {field.name: getattr(value, field.name) for field in fields(value) if field.name != "stream_records"}
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def write_import_draft(
    import_id: uuid.UUID,
    conversations: Iterable[CanonicalDraftConversation],
    *,
    fresh_publication: bool = False,
) -> tuple[str, str, dict, datetime]:
    root = Path(get_settings().import_storage_dir).resolve()
    directory = (root / str(import_id)).resolve()
    if not directory.is_relative_to(root):
        raise ImportDraftError("Invalid import draft path.")
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / (f"canonical-draft-{uuid.uuid4().hex}.jsonl" if fresh_publication else "canonical-draft.jsonl")
    temporary = directory / f".{destination.name}.{uuid.uuid4().hex}.tmp"
    digest = hashlib.sha256()
    message_count = 0
    conversation_count = 0
    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), default=_draft_json_default)
    try:
        with temporary.open("xb") as handle:
            for conversation in conversations:
                from app.services.adaptive_import.memory_budget import (
                    MAX_DRAFT_BYTES, MAX_MESSAGES, checkpoint, enforce_limit,
                )
                enforce_limit(conversation_count + 1, 1)
                enforce_limit(len(conversation.messages), MAX_MESSAGES)
                checkpoint()
                record_bytes = 0
                for chunk in encoder.iterencode(conversation):
                    encoded = chunk.encode("utf-8")
                    record_bytes += len(encoded)
                    enforce_limit(record_bytes + 1, MAX_DRAFT_BYTES)
                    handle.write(encoded)
                    digest.update(encoded)
                handle.write(b"\n")
                digest.update(b"\n")
                conversation_count += 1
                message_count += len(conversation.messages)
                del encoded, conversation
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError as exc:
            # Publication is atomic. Failure to remove a private temporary
            # file must not replace the parser/limit/write exception or claim
            # that the previous published draft was successfully replaced.
            structured_event(logging.getLogger(__name__), logging.WARNING,
                             "import_draft_temporary_cleanup_failed", error_class=type(exc).__name__)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=get_settings().import_draft_ttl_hours)
    summary = {"conversation_count": conversation_count, "message_count": message_count}
    return str(destination.relative_to(root)), digest.hexdigest(), summary, expires_at


def attach_import_draft(record: ImportRecord, conversations: Iterable[CanonicalDraftConversation]) -> None:
    from app.services.adaptive_import.memory_budget import streaming_budget
    if streaming_budget():
        from app.services.import_pipeline.stream_draft import attach_stream_draft
        attach_stream_draft(record, conversations)
        return
    storage_uri, sha256, summary, expires_at = write_import_draft(
        record.id, conversations, **({"fresh_publication": True} if getattr(record, "_fresh_import_draft", False) else {}),
    )
    record.draft_storage_uri = storage_uri
    record.draft_sha256 = sha256
    record.draft_summary = summary
    record.draft_expires_at = expires_at


def read_import_draft(record: ImportRecord) -> list[CanonicalDraftConversation]:
    return list(iter_import_draft(record))


def iter_import_draft(record: ImportRecord, *, db=None, verified_archives=None, progress=None):
    if (record.draft_summary or {}).get("format_version") == 2:
        from app.services.import_pipeline.stream_draft import iter_stream_draft
        yield from iter_stream_draft(record, db=db, verified_archives=verified_archives, progress=progress)
        return
    if not record.draft_storage_uri or not record.draft_sha256:
        raise ImportDraftError("Import preview has no durable canonical draft.")
    root = Path(get_settings().import_storage_dir).resolve()
    stored_path = Path(record.draft_storage_uri)
    path = stored_path.resolve() if stored_path.is_absolute() else (root / stored_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ImportDraftError("Import draft is missing.")
    if record.draft_expires_at is not None:
        expires_at = record.draft_expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise ImportDraftError("Import draft has expired.")
    from app.services.processing_quotas import processing_quota
    max_line_bytes = processing_quota("draft_line_mb") * 1024**2

    # Legacy ZIP drafts have their own source-qualified small-ZIP policy.
    if db is None or any(item.source_type == "adaptive_archive" for item in record.artifacts):
        yield from _materialized_drafts(path, record, db, max_line_bytes)
        return

    from app.services import uploads
    from app.services.adaptive_import.memory_budget import materialized_input_bytes, owns_materializing_lane
    if owns_materializing_lane(db, record, stage="commit"):
        # Selective append still needs its normal slot after this iterator. Its
        # existing per-line recheck must not compete for a second slot.
        yield from _materialized_drafts(path, record, db, max_line_bytes)
        return
    size = materialized_input_bytes(record, [min(path.stat().st_size, max_line_bytes)])
    required = uploads._required_analysis_memory_bytes([size], get_settings())
    available = uploads.available_memory_bytes()
    tried_units = available is not None and available < required
    if tried_units and (yield from _try_indexed_drafts(path, record, db, max_line_bytes)):
        return

    delivered = False
    try:
        with closing(_materialized_drafts(path, record, db, max_line_bytes)) as drafts:
            for draft in drafts:
                delivered = True
                yield draft
                del draft
    except ImportDraftError as exc:
        # The estimate is not a reservation. If the first real materialization
        # was refused, a separately admitted, fully validated bounded reader may
        # still fit. Never restart after returning a conversation or retry a write.
        if (delivered or tried_units or not isinstance(exc.__cause__, UploadLimitError)
                or exc.__cause__.code != "UPLOAD_MEMORY_PRESSURE"):
            raise
        first_refusal = exc
    else:
        return
    # Do not attach a stale memory exception to a new integrity/storage error.
    if not (yield from _try_indexed_drafts(path, record, db, max_line_bytes)):
        raise first_refusal


def _try_indexed_drafts(path, record, db, max_line_bytes):
    from app.services.import_pipeline.draft_units import NotUnitCompatible, indexed_drafts
    try:
        with ExitStack() as stack:
            try:
                drafts = stack.enter_context(indexed_drafts(path, record, db, max_line_bytes))
            except NotUnitCompatible:
                return False  # Only pre-yield structural qualification can select another reader.
            yield from drafts
        return True
    except (KeyError, TypeError, ValueError, OSError) as exc:
        if isinstance(exc, (ImportDraftError, UploadLimitError)):
            raise
        from app.services.adaptive_import.bounded_io import storage_error
        raise ImportDraftError("Import draft unit validation failed.") from storage_error(exc)


def _materialized_drafts(path, record, db, max_line_bytes):
    expected_conversations = int((record.draft_summary or {}).get("conversation_count") or 0)
    expected_messages = int((record.draft_summary or {}).get("message_count") or 0)
    actual_conversations = actual_messages = 0
    with path.open("rb") as handle, closing(
        _admitted_draft_lines(handle, max_line_bytes, record=record, db=db)
    ) as lines:
        for line_number, raw_line in enumerate(lines, start=1):
            if not raw_line.strip():
                continue
            try:
                payload = json.loads(raw_line)
                raw_messages = payload.pop("messages")
                if not isinstance(raw_messages, list):
                    raise TypeError("messages must be a list")
                messages = []
                for raw_message in raw_messages:
                    versions = [CanonicalDraftVersion(**item) for item in raw_message.pop("versions", [])]
                    messages.append(CanonicalDraftMessage(**raw_message, versions=versions))
                conversation = CanonicalDraftConversation(**payload, messages=messages)
            except (KeyError, TypeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
                raise ImportDraftError(f"Import draft line {line_number} is invalid.") from exc
            del raw_line
            actual_conversations += 1
            actual_messages += len(messages)
            yield conversation
            del conversation, messages, payload, raw_messages

    if expected_conversations and actual_conversations != expected_conversations:
        raise ImportDraftError("Import draft conversation count does not match preview.")
    if expected_messages and actual_messages != expected_messages:
        raise ImportDraftError("Import draft message count does not match preview.")


def _admitted_draft_lines(handle, max_line_bytes: int, *, record=None, db=None):
    """Measure one record in bounded reads before materializing/parsing it.

    Preview and commit may run hours apart under different memory pressure.
    Keep admission for the current conversation through its persistence, not
    for the sum of independent conversations in a multi-file batch.
    """
    line_number = 0
    while True:
        start = handle.tell()
        size = 0
        while True:
            chunk = handle.readline(min(1024 * 1024, max_line_bytes + 1 - size))
            if not chunk:
                break
            size += len(chunk)
            if size > max_line_bytes:
                raise ImportDraftError(f"Import draft line {line_number + 1} exceeds the configured size limit.")
            if chunk.endswith(b"\n"):
                break
        if not size:
            return
        del chunk
        line_number += 1
        handle.seek(start)
        try:
            if record is not None and db is not None:
                from app.services.adaptive_import.memory_budget import import_analysis_admission

                admission = import_analysis_admission(
                    db, record, stage="commit", sizes=[size], force_memory_check=True,
                )
            else:
                admission = bounded_analysis_admission_sync([size], force_memory_check=True)
            with admission:
                from app.services.adaptive_import.memory_budget import MAX_DRAFT_BYTES, enforce_limit
                enforce_limit(size, MAX_DRAFT_BYTES)
                yield handle.read(size)
        except UploadLimitError as exc:
            raise ImportDraftError(
                "The server cannot safely commit this import under current memory pressure. "
                "Retry when other work finishes, or split the source into smaller conversations."
            ) from exc
