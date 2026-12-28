"""Version 2 internal draft manifest, published only after all records validate."""
import hashlib
import json
import os
import re
import uuid
from contextlib import nullcontext
from dataclasses import fields
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.config import get_settings
from app.services.adaptive_import.bounded_io import file_hash
from app.services.adaptive_import.stream_markdown import decode_message
from app.services.import_pipeline.canonical_draft import CanonicalDraftConversation
from app.services.import_pipeline.record_spool import MappedSequence, RecordSpool


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate import draft key.")
        result[key] = value
    return result


def _draft_fingerprint(value: str) -> str:
    # Keep the v2 manifest bounded even with thousands of independent sources.
    # The database retains the exact original fingerprint, including repetitions.
    if len(value) <= 32 * 1024:
        return value
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _matches_fingerprint(saved, value: str) -> bool:
    # Existing manifests stored the literal fingerprint, even for long batches.
    return saved == value or saved == _draft_fingerprint(value)


def attach_stream_draft(record, conversations):
    root = Path(get_settings().import_storage_dir).resolve()
    directory = (root / str(record.id)).resolve()
    if directory.parent != root:
        raise ValueError("Invalid draft directory.")
    directory.mkdir(parents=True, exist_ok=True)
    generation = uuid.uuid4().hex
    path = directory / f"canonical-draft-v2-{generation}.json"
    counts = {"conversation_count": 0, "message_count": 0}

    def headers():
        for draft in conversations:
            spool = draft.stream_records
            if not isinstance(spool, RecordSpool):
                raise ValueError("Bounded imports require message-level spools.")
            counts["conversation_count"] += 1
            counts["message_count"] += len(spool)
            payload = {field.name: getattr(draft, field.name) for field in fields(draft)
                       if field.name not in {"messages", "stream_records"}}
            payload["records"] = spool.descriptor()
            if isinstance(draft.attachments, RecordSpool):
                # An extra header field also makes older readers reject the
                # preview rather than silently publishing without attachments.
                payload["attachments"] = []
                payload["attachment_records"] = draft.attachments.descriptor()
            yield payload
    header_spool = RecordSpool.write(directory, headers(), prefix="conversations")
    payload = {"version": 2, "owner": str(record.owner_user_id), "source_fingerprint": _draft_fingerprint(record.source_fingerprint),
               "generation": generation, "conversations": header_spool.descriptor(), **counts}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with path.open("xb") as target:
        target.write(raw)
        target.flush()
        os.fsync(target.fileno())
    from app.services.adaptive_import.analysis_output import created
    created(path)
    record.draft_storage_uri = str(path.relative_to(root))
    record.draft_sha256 = hashlib.sha256(raw).hexdigest()
    record.draft_summary = {"format_version": 2, **counts}
    record.draft_expires_at = datetime.now(timezone.utc) + timedelta(hours=get_settings().import_draft_ttl_hours)


def _attachment_descriptor(header):
    descriptor = header["attachment_records"]
    if (header.get("source_type") != "adaptive_archive" or header.get("attachments") != []
            or not isinstance(descriptor, dict)
            or set(descriptor) != {"file", "count", "sha256", "index_sha256"}
            or not isinstance(descriptor["file"], str)
            or re.fullmatch(r"enriched-[0-9a-f]{32}\.jsonl", descriptor["file"]) is None
            or descriptor["file"] == header["records"]["file"]):
        raise ValueError("Invalid ZIP attachment spool descriptor.")
    return descriptor


def owned_stream_draft_paths(
    manifest_path: Path,
    *,
    expected_sha256: str,
    owner: str,
    source_fingerprint: str,
    summary: dict,
) -> list[Path]:
    """Resolve only files owned by an exact superseded v2 draft generation.

    The manifest digest binds its descriptor list. Header records are verified
    before their message-spool filenames are used; message bodies and their
    sidecars are never loaded just to remove a superseded draft.
    """
    from app.services.import_pipeline.draft_store import ImportDraftError

    path = Path(manifest_path)
    directory = path.parent.resolve()
    if (
        directory.is_symlink()
        or path.is_symlink()
        or path.resolve().parent != directory
        or not path.is_file()
        or path.stat().st_size > 65536
        or re.fullmatch(r"canonical-draft-v2-[0-9a-f]{32}\.json", path.name) is None
    ):
        raise ImportDraftError("Import draft cleanup identity is invalid.")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ImportDraftError("Import draft cleanup identity changed.")
    manifest = json.loads(raw, object_pairs_hook=_unique_object)
    generation = manifest.get("generation")
    if (
        set(manifest) != {
            "version", "owner", "source_fingerprint", "generation",
            "conversations", "conversation_count", "message_count",
        }
        or manifest.get("version") != 2
        or not isinstance(generation, str)
        or re.fullmatch(r"[0-9a-f]{32}", generation) is None
        or path.name != f"canonical-draft-v2-{generation}.json"
        or manifest.get("owner") != owner
        or not _matches_fingerprint(manifest.get("source_fingerprint"), source_fingerprint)
        or type(manifest.get("conversation_count")) is not int
        or type(manifest.get("message_count")) is not int
        or manifest["conversation_count"] < 0
        or manifest["message_count"] < 0
        or summary.get("format_version") != 2
        or manifest["conversation_count"] != summary.get("conversation_count")
        or manifest["message_count"] != summary.get("message_count")
    ):
        raise ImportDraftError("Import draft cleanup identity is invalid.")

    headers = RecordSpool.open_verified(directory, manifest["conversations"])
    owned = {path}
    owned.update(_existing_spool_paths(directory, manifest["conversations"]))
    actual_conversations = actual_messages = 0
    for header in headers:
        descriptor = header.get("records") if isinstance(header, dict) else None
        if (
            not isinstance(descriptor, dict)
            or type(header.get("message_count")) is not int
            or header["message_count"] != descriptor.get("count")
        ):
            raise ImportDraftError("Import draft cleanup manifest is invalid.")
        spool = _existing_spool_paths(directory, descriptor)
        owned.update(spool)
        if "attachment_records" in header:
            owned.update(_existing_spool_paths(directory, _attachment_descriptor(header)))
        actual_conversations += 1
        actual_messages += descriptor["count"]
        if descriptor.get("text_sidecars") == 1:
            stem = Path(descriptor["file"]).stem
            pattern = re.compile(rf"{re.escape(stem)}-text-[0-9a-f]{{64}}\.utf8")
            for candidate in directory.glob(f"{stem}-text-*.utf8"):
                if pattern.fullmatch(candidate.name) is None:
                    raise ImportDraftError("Import draft cleanup path is invalid.")
                if candidate.is_symlink() or candidate.resolve().parent != directory or not candidate.is_file():
                    raise ImportDraftError("Import draft cleanup path is invalid.")
                owned.add(candidate)
    if (
        actual_conversations != manifest["conversation_count"]
        or actual_messages != manifest["message_count"]
    ):
        raise ImportDraftError("Import draft cleanup counts are invalid.")
    return sorted(owned)


def _existing_spool_paths(directory: Path, descriptor: dict) -> set[Path]:
    name = descriptor.get("file")
    count = descriptor.get("count")
    required = {"file", "count", "sha256", "index_sha256"}
    digest_fields = (descriptor.get("sha256"), descriptor.get("index_sha256"))
    sidecars = descriptor.get("text_sidecars")
    if (
        frozenset(descriptor) not in {frozenset(required), frozenset(required | {"text_sidecars"})}
        or not isinstance(name, str)
        or Path(name).name != name
        or not name.endswith(".jsonl")
        or "\\" in name
        or ":" in name
        or type(count) is not int
        or count < 0
        or any(not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
               for value in digest_fields)
        or ("text_sidecars" in descriptor and (type(sidecars) is not int or sidecars != 1))
    ):
        raise ValueError("Invalid import draft cleanup descriptor.")
    paths = {directory / name, directory / Path(name).with_suffix(".idx")}
    for candidate in paths:
        if candidate.is_symlink() or candidate.resolve().parent != directory:
            raise ValueError("Invalid import draft cleanup path.")
    return paths


def iter_stream_draft(record, *, db=None, verified_archives=None, progress=None):
    from app.services.adaptive_import.memory_budget import import_analysis_admission
    from app.services.import_pipeline.draft_store import ImportDraftError
    root = Path(get_settings().import_storage_dir).resolve()
    path = (root / (record.draft_storage_uri or "")).resolve()
    expiry = record.draft_expires_at
    if expiry and (expiry.replace(tzinfo=timezone.utc) if expiry.tzinfo is None else expiry) <= datetime.now(timezone.utc):
        raise ImportDraftError("Import draft has expired.")
    try:
        admission = import_analysis_admission(db, record, stage="commit") if db is not None else nullcontext()
        with admission:
            if path.parent != root / str(record.id) or not path.is_file() or path.stat().st_size > 65536:
                raise ImportDraftError("Import draft is missing.")
            if file_hash(path) != record.draft_sha256:
                raise ImportDraftError("Import draft integrity check failed.")
            manifest = json.loads(path.read_bytes(), object_pairs_hook=_unique_object)
            expected_manifest_keys = {
                "version", "owner", "source_fingerprint", "generation",
                "conversations", "conversation_count", "message_count",
            }
            generation = manifest.get("generation")
            if (
                    set(manifest) != expected_manifest_keys
                    or not isinstance(generation, str)
                    or re.fullmatch(r"[0-9a-f]{32}", generation) is None
                    or path.name != f"canonical-draft-v2-{generation}.json"
                    or type(manifest.get("conversation_count")) is not int
                    or type(manifest.get("message_count")) is not int
                    or manifest["conversation_count"] < 0
                    or manifest["message_count"] < 0
                    or manifest["version"] != 2
                    or manifest["owner"] != str(record.owner_user_id)
                    or not _matches_fingerprint(manifest["source_fingerprint"], record.source_fingerprint)):
                raise ImportDraftError("Import draft source changed.")
            headers = RecordSpool.open_verified(path.parent, manifest["conversations"])
            count = messages = 0
            expected_header_fields = {
                field.name for field in fields(CanonicalDraftConversation)
                if field.name not in {"messages", "stream_records"}
            } | {"records"}

            # Qualify every conversation and every message record before the
            # caller can begin canonical writes. This deliberately uses a
            # second disk pass rather than retaining headers or message bodies.
            for header in headers:
                if not isinstance(header, dict) or set(header) - {"attachment_records"} != expected_header_fields:
                    raise ImportDraftError("Import draft header is invalid.")
                if type(header.get("message_count")) is not int or header["message_count"] < 0:
                    raise ImportDraftError("Import draft message count is invalid.")
                spool = RecordSpool.open_verified(path.parent, header["records"])
                if "attachment_records" in header:
                    attachments = RecordSpool.open_verified(path.parent, _attachment_descriptor(header))
                    for item in attachments:
                        if not isinstance(item, dict) or item.get("record_type") != "attachment":
                            raise ImportDraftError("Invalid ZIP attachment record.")
                count += 1
                messages += len(spool)
                if header["message_count"] != len(spool):
                    raise ImportDraftError("Import draft message count does not match preview.")
                for index, item in enumerate(spool, 1):
                    if (
                            not isinstance(item, dict)
                            or not {"message"} <= set(item)
                            or set(item) - {"message", "source_refs", "attachments", "annotations", "notebooks"}
                            or not isinstance(item["message"], dict)
                            or any(
                                key in item and not isinstance(item[key], list)
                                for key in ("source_refs", "attachments", "annotations", "notebooks")
                            )):
                        raise ImportDraftError("Import draft record is invalid.")
                    decode_message(item["message"])
                    checked = messages - len(spool) + index
                    if progress is not None and checked % 256 == 0:
                        progress.checking_draft(checked, manifest["message_count"])
            summary = record.draft_summary or {}
            if (
                    count != manifest["conversation_count"]
                    or messages != manifest["message_count"]
                    or count != summary.get("conversation_count")
                    or messages != summary.get("message_count")):
                raise ImportDraftError("Import draft conversation count does not match preview.")

            # Check the retained sources once, immediately before yielding the
            # first writable draft. Only this commit can reuse the ZIP proof.
            # Other readers (including retry admission) still hash every file.
            from app.services.adaptive_import.archive_sources import (
                ARCHIVE_SOURCE_TYPE, _artifact_path, _verify_archive_source, archive_catalog_view,
            )
            on_bytes = None
            if progress is not None:
                progress.checking_draft(messages, messages)
                on_bytes = progress.source_counter(sum(item.byte_size for item in record.artifacts), messages)
            for artifact in record.artifacts:
                if (verified_archives is not None and artifact.source_type == ARCHIVE_SOURCE_TYPE
                        and not (artifact.parsed_summary or {}).get("context_part_of")):
                    _verify_archive_source(record, artifact, archive_catalog_view(record, artifact.id),
                                           verified_archives, on_bytes=on_bytes)
                else:
                    source = _artifact_path(record, artifact)
                    digest = file_hash(source, on_bytes=on_bytes) if on_bytes is not None else file_hash(source)
                    if digest != artifact.sha256:
                        raise ImportDraftError("Import source integrity check failed.")

            for header in headers:
                if "attachment_records" in header:
                    header["attachments"] = RecordSpool.open_verified(path.parent, _attachment_descriptor(header))
                    del header["attachment_records"]
                spool = RecordSpool.open_verified(path.parent, header.pop("records"))
                yield CanonicalDraftConversation(**header, stream_records=spool,
                    messages=MappedSequence(spool, lambda raw: decode_message(raw["message"])))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        from app.services.uploads import UploadLimitError
        if isinstance(exc, (ImportDraftError, UploadLimitError)):
            raise
        raise ImportDraftError("Import draft integrity check failed.") from exc
