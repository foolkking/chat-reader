"""Route recovery by the original import and bind retained stops to that draft."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import uuid

from app.services.adaptive_import.contracts import APPEND_RECEIPT, AdaptiveImportError


RETAINED = "_retained_commit"
REVIEW_EPOCH = "_review_epoch"
NATIVE = "native_conversation_append_v1"


def recovery_mode(record):
    summary = record.analysis_summary or {}
    transfer = summary.get("extension_transfer") or {}
    if (record.source_profile == NATIVE or summary.get("append_only") or summary.get("append_result")
            or summary.get(APPEND_RECEIPT) is True or transfer.get("excerpt") is True):
        return "selective_append"
    if summary.get("extension_device") or transfer:
        return "extension"
    return "standard"


def matches_upload_action(record, *, device, append_only):
    """Compare the action at upload time, before Reader selected a destination."""
    summary = record.analysis_summary or {}
    if summary.get("extension_device") != (str(device) if device else None):
        return False
    if device:
        # An excerpt starts with just a device. Cleanup adds the chosen target
        # on success and keeps only a route marker on discard. Neither changes
        # the original action or permits a whole-conversation upload to claim it.
        expected = "selective_append" if append_only else "extension"
        return recovery_mode(record) == expected
    # Web append already has a fixed destination at upload time. Do not
    # accept a terminal append marker as an ordinary Web upload.
    if append_only:
        return summary.get("append_only") == append_only
    return recovery_mode(record) == "standard"


def require_standard(record):
    mode = recovery_mode(record)
    if mode != "standard":
        from fastapi import HTTPException

        code = "APPEND_REVIEW_REQUIRED" if mode == "selective_append" else "EXTENSION_REVIEW_REQUIRED"
        raise HTTPException(409, detail={"code": code, "recovery_mode": mode})


def native_sources(db, records):
    """Read only revision inputs, once per page. Never trust a saved source ID alone."""
    ids = set()
    for record in records:
        if record.source_profile == NATIVE:
            try:
                ids.add((record.owner_user_id, uuid.UUID(str((record.analysis_summary or {})["append_only"]["source"]))))
            except (KeyError, TypeError, ValueError):
                continue
    if not ids or db is None:
        return {}
    from sqlalchemy import select, tuple_
    from app.models.conversation import Conversation

    rows = db.execute(select(
        Conversation.id, Conversation.owner_user_id, Conversation.offline_revision,
        Conversation.updated_at, Conversation.content_hash, Conversation.message_count, Conversation.turn_count,
    ).where(tuple_(Conversation.owner_user_id, Conversation.id).in_(ids),
            Conversation.status == "active", Conversation.deleted_at.is_(None)))
    return {(row.owner_user_id, str(row.id)): row for row in rows}


def native_status(record, sources):
    from app.services.adaptive_import.native_append_source import revision_for
    from app.services.adaptive_import.append_choices import digest

    mode = (record.analysis_summary or {}).get("append_only") or {}
    source = sources.get((record.owner_user_id, mode.get("source")))
    if source is None:
        return False, "missing"
    revision = revision_for(source)
    books = (record.draft_summary or {}).get("append_choices") or []
    current = (mode.get("native_source") is True and mode.get("source_revision") == revision
               and len(books) == 1 and books[0].get("native_conversation") == str(source.id)
               and books[0].get("native_revision") == revision
               and record.draft_sha256 == digest(["native-append-edition-v1", str(record.id), revision]))
    return True, "ready" if current else "expired"


def _binding(record):
    summary = record.analysis_summary or {}
    draft = record.draft_summary or {}
    # The artifact carries the original duplicate policy and project choice.
    # Keep a fixed-size receipt, never a second copy of selection coordinates.
    artifacts = []
    for artifact in record.artifacts:
        parsed = artifact.parsed_summary or {}
        artifacts.append((str(artifact.id), artifact.source_type, artifact.safe_filename,
                          artifact.sha256, artifact.byte_size, parsed.get("source_revision"),
                          parsed.get("classification_version"), parsed.get("commit_options")))
    values = [str(record.id), str(record.owner_user_id), record.source_fingerprint,
              record.draft_storage_uri, record.draft_sha256, sorted(artifacts),
              draft.get("format_version"), draft.get("conversation_count"), draft.get("message_count"),
              summary.get("source_order"),
              summary.get("commit_options"), summary.get("target_project_id"),
              summary.get("append_only"), summary.get("extension_device"), summary.get(REVIEW_EPOCH)]
    if ordinary_preview(record):
        # Keep existing adaptive receipts stable. A stopped ordinary preview
        # must not be resumed under another parser's profile.
        values.append(record.source_profile)
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def ordinary_preview(record):
    from app.schemas.source_profile import SourceProfile

    return record.source_profile in {
        SourceProfile.chatgpt_exporter_json, SourceProfile.chatgpt_exporter_combo,
        SourceProfile.chat_reader_canjson_v1, SourceProfile.chat_reader_canjson_v2,
    } and recovery_mode(record) == "standard"


def ordinary_commit_blocker(db, record):
    """Check a direct preview at both queue admission and actual execution."""
    if not ordinary_preview(record):
        return None
    from app.services.feature_policies import get_feature_policy

    if not get_feature_policy(db).allow_user_import:
        return "IMPORT_DISABLED"
    # Draft cleanup may already have removed the URI. Its remaining deadline
    # must never turn an expired preview into a draftless legacy import.
    if (record.draft_storage_uri or record.draft_expires_at) and retained_expired(record):
        return "IMPORT_SOURCE_EXPIRED"
    return None


def require_ordinary_commit(db, record):
    blocker = ordinary_commit_blocker(db, record)
    if blocker:
        from fastapi import HTTPException

        raise HTTPException(403 if blocker == "IMPORT_DISABLED" else 409, detail={"code": blocker})


def _staged_file(root, path, size=None):
    return (path.parent == root and not path.is_symlink() and path.resolve().parent == root
            and path.is_file() and (size is None or path.stat().st_size == size))


def ordinary_commit_can_wait(record):
    """Only defer a live, uncommitted preview with its original staged files."""
    if (not ordinary_preview(record) or record.status != "processing" or record.committed_at is not None
            or record.conversation_id is not None or (record.analysis_summary or {}).get("_source_cleanup")
            or not record.draft_storage_uri or not record.draft_sha256 or retained_expired(record)):
        return False
    from app.core.config import get_settings

    # A pressure check must not stream a multi-GiB input again. Manual
    # resumption still verifies hashes, current policy and project ownership.
    try:
        base = Path(get_settings().import_storage_dir).resolve()
        root = base / str(record.id)
        originals = record.artifacts
        return (root.resolve() == root and _staged_file(root, base / record.draft_storage_uri)
                and bool(originals) and len(originals) == record.file_count
                and ",".join(sorted(a.sha256 for a in originals)) == record.source_fingerprint
                and all(_staged_file(root, root / a.safe_filename, a.byte_size) for a in originals))
    except (OSError, ValueError, RuntimeError):
        return False


def retain_stopped_commit(record):
    """Bind the unchanged draft under the claim lock after a user stop.

    A running writer must have rolled back and released its lease (or be
    reconciling under that lease) before this snapshot can authorize a retry.
    """
    summary = dict(record.analysis_summary or {})
    summary.pop("resource_wait", None)
    if recovery_mode(record) != "standard":
        # An old tab must not replay pre-stop consent, even for an unchanged tail.
        summary[REVIEW_EPOCH] = uuid.uuid4().hex
        summary.pop("extension_decision", None)
    record.analysis_summary = summary
    record.analysis_summary = {**summary, RETAINED: _binding(record)}


def retained_wait(record):
    summary = record.analysis_summary or {}
    return (record.status == "cancelled" and record.phase == "cancelled" and record.session_state == "READY"
            and (record.source_profile == "adaptive_json_markdown" or ordinary_preview(record))
            and record.committed_at is None
            and record.conversation_id is None and not summary.get("_source_cleanup")
            and bool(record.draft_sha256 and record.draft_storage_uri and record.draft_expires_at)
            and summary.get(RETAINED) == _binding(record))


def retained_expired(record):
    from app.services.adaptive_import.source_cleanup import _source_expired
    now = datetime.now(timezone.utc)
    expires = record.draft_expires_at
    return (expires is None or (expires if expires.tzinfo else expires.replace(tzinfo=timezone.utc)) <= now
            or _source_expired(record, now))


def retained_review_available(record):
    """Check presence on reads. A write still requires the full source checks below."""
    from app.services.adaptive_import.service import session_recovery_status
    if record.status != "cancelled" or record.session_state != "READY" or record.source_profile != "adaptive_json_markdown":
        return False
    state = session_recovery_status(record)
    return state["source_available"] and state["draft_status"] == "ready"


def verify_retained_commit(db, record):
    """Validate a stopped commit before reuse. The worker still validates and settles actual writes."""
    from fastapi import HTTPException
    from app.models.project import Project
    from app.services.adaptive_import.bounded_io import file_hash
    from app.services.adaptive_import.service import _session_root, source_byte_limits
    from app.services.adaptive_import.source_preview import verify_preview_bindings
    from app.services.feature_policies import get_feature_policy, scoped_policy
    from app.services.ownership import OwnershipScope, get_owned

    if not retained_wait(record) or record.alignment_status in {"conflict_detected", "failed"}:
        raise HTTPException(409, detail={"code": "SESSION_STATE_INVALID"})
    if not get_feature_policy(db).allow_user_import:
        raise HTTPException(403, detail={"code": "IMPORT_DISABLED"})
    if retained_expired(record):
        raise HTTPException(409, detail={"code": "IMPORT_SOURCE_EXPIRED"})
    summary = record.analysis_summary
    project = (summary.get("commit_options") or {}).get("project_id", summary.get("target_project_id"))
    if project:
        try:
            project_id = uuid.UUID(str(project))
        except ValueError as exc:
            raise HTTPException(409, detail={"code": "IMPORT_PROJECT_INVALID"}) from exc
        target = get_owned(db, Project, project_id, OwnershipScope(
            record.owner_user_id, include_legacy_unowned=record.owner_user_id is None))
        if target is None:
            raise HTTPException(404, detail={"code": "IMPORT_PROJECT_NOT_FOUND"})
        if target.is_archived:
            raise HTTPException(409, detail={"code": "IMPORT_PROJECT_ARCHIVED"})
    originals = [a for a in record.artifacts if a.source_type != "adaptive_archive_document"]
    if not originals or ",".join(sorted(a.sha256 for a in originals)) != record.source_fingerprint:
        raise HTTPException(409, detail={"code": "PREVIEW_SOURCE_MISMATCH"})
    count_limit = scoped_policy(db, record.owner_user_id)["import_files"]
    per_file, total = source_byte_limits(db, record)
    if count_limit and len(originals) > count_limit:
        raise HTTPException(422, detail={"code": "FILE_COUNT_LIMIT", "max_files": count_limit})
    if per_file and any(a.byte_size > per_file for a in originals):
        raise HTTPException(413, detail={"code": "FILE_TOO_LARGE"})
    if total and sum(a.byte_size for a in originals) > total:
        raise HTTPException(413, detail={"code": "SESSION_TOO_LARGE"})
    try:
        verify_preview_bindings(record)
        root = _session_root(record.id)
        draft = root.parent / Path(record.draft_storage_uri)
        files = [(root / a.safe_filename, a.sha256, a.byte_size) for a in record.artifacts]
        files.append((draft, record.draft_sha256, None))
        for path, digest, size in files:
            if not _staged_file(root, path, size) or file_hash(path) != digest:
                raise HTTPException(409, detail={"code": "PREVIEW_SOURCE_MISMATCH"})
        if (record.draft_summary or {}).get("format_version") == 2:
            from app.services.import_pipeline.stream_draft import owned_stream_draft_paths
            paths = owned_stream_draft_paths(
                draft, expected_sha256=record.draft_sha256, owner=str(record.owner_user_id),
                source_fingerprint=record.source_fingerprint, summary=record.draft_summary,
            )
            if any(not path.is_file() for path in paths):
                raise HTTPException(409, detail={"code": "PREVIEW_SOURCE_MISMATCH"})
    except AdaptiveImportError as exc:
        raise HTTPException(409, detail={"code": exc.code}) from exc
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(409, detail={"code": "PREVIEW_SOURCE_MISMATCH"}) from exc
