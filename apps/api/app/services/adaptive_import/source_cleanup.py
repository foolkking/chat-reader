"""Durable, retryable cleanup for import originals and parser-derived storage."""
import hashlib
import logging
import os
import re
import shutil
import stat
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.observability import structured_event
from app.models.import_record import ImportRecord
from app.services.adaptive_import.contracts import APPEND_RECEIPT
from app.services.worker_maintenance import bound_worker_transaction

KEY = "_source_cleanup"
SOURCE_RETENTION_KEY = "_source_retention"
APPEND_DECISION_DIGEST_KEY = "_append_decision_digest"
UNFINISHED = ("pending", "running", "failed", "blocked")
SOURCE_RETENTION = timedelta(hours=24)
_CLEANUP_BATCH = 20
_SPOOL_PREFIXES = (
    "records", "conversations", "exporter-json-messages", "exporter-combo",
    "json-messages", "json-markdown-messages", "headers", "enriched",
    "context-canjson-messages", "canjson-v1-messages", "reader-source",
    "native", "messages",
)
_SPOOL_FILE = re.compile(
    rf"^(?:{'|'.join(_SPOOL_PREFIXES)})-[0-9a-f]{{32}}"
    r"(?:\.jsonl|\.idx|-text\.tmp|-text-[0-9a-f]{64}\.utf8)$"
)
_DRAFT_FILE = re.compile(
    r"^canonical-draft(?:-v2-[0-9a-f]{32}|-[0-9a-f]{32})?\.(?:json|jsonl)$"
)
_APPEND_CHOICES = re.compile(r"^choices-[0-9a-f]{32}-[0-9]+\.json$")
_DRAFT_TEMP = re.compile(
    r"^\.canonical-draft(?:-v2-[0-9a-f]{32}|-[0-9a-f]{32})?"
    r"\.(?:json|jsonl)\.[0-9a-f]{32}\.tmp$"
)
_ARCHIVE_CATALOG_TEMP = re.compile(
    r"^\.archive-[0-9a-f]{32}(?:-[0-9a-f]{32})?\.json\.[0-9a-f]{32}\.tmp$"
)
_NORMALIZATION_CACHE = re.compile(r"^\.normalized-[0-9a-f]{64}\.json$")
_CANJSON_SCRATCH = re.compile(
    r"^\.canjson-v2-[0-9a-f]{32}\.sqlite3(?:-(?:journal|wal|shm))?$"
)
_HEADING_COUNTS = re.compile(
    r"^\.heading-counts-[0-9a-f]{32}\.sqlite(?:-(?:journal|wal|shm))?$"
)
_VERIFIED_PREFIX = re.compile(
    r"^\.verified-(?:context-)?[0-9a-f]{32}-[0-9a-f]{64}\.count$"
)
_ASSET_PROGRESS_TEMP = re.compile(r"^\.asset-progress-[0-9a-f]{32}\.tmp$")
_COMMIT_UNITS_DIRECTORY = re.compile(r"^\.commit-units-[A-Za-z0-9_-]{1,32}$")
logger = logging.getLogger(__name__)


class SourceCleanupBlocked(ValueError):
    """The configured target cannot be proven to be the discarded directory."""


def root_digest(root: Path) -> str:
    return hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()


def eligible(record: ImportRecord, receipt: dict | None = None) -> bool:
    receipt = receipt or {}
    reason = receipt.get("reason", "abandoned")
    if reason == "committed":
        return record.status == "committed" and record.committed_at is not None
    if reason in {"expired", "draft_expired"}:
        # A retained stop stays READY for review but still has both deadlines.
        retained = record.status == "cancelled" and record.session_state == "READY" and record.phase == "cancelled"
        return (
            (retained or record.status not in {"queued", "processing", "committed", "canceled", "cancelled"})
            and record.committed_at is None
            and (reason == "expired" or record.draft_expires_at is not None)
        )
    return (
        record.status in {"canceled", "cancelled"}
        and record.session_state == "CANCELED"
        and record.committed_at is None
        and record.conversation_id is None
    )


def public_receipt(record: ImportRecord) -> dict | None:
    receipt = (record.analysis_summary or {}).get(KEY)
    if not isinstance(receipt, dict) or receipt.get("version") != 1 or not eligible(record, receipt):
        return None
    if receipt.get("state") not in {*UNFINISHED, "completed"}:
        return None
    try:
        revision = str(uuid.UUID(receipt["revision"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return {
        "state": receipt["state"],
        "revision": revision,
        "retryable": receipt["state"] in UNFINISHED,
    }


def schedule_receipt(record: ImportRecord, root: Path, *, reason: str = "abandoned") -> str:
    if reason not in {"abandoned", "committed", "expired", "draft_expired"}:
        raise ValueError("Unsupported import source cleanup reason.")
    previous = (record.analysis_summary or {}).get(KEY)
    digest = (previous.get("root_digest") if isinstance(previous, dict) and previous.get("version") == 1 else None)
    revision = str(uuid.uuid4())
    receipt = {
        "version": 1,
        "state": "pending",
        "revision": revision,
        "root_digest": digest or root_digest(root),
        "reason": reason,
        "requested_at": datetime.now(timezone.utc).isoformat(),
    }
    operation = committed_operation_receipt(record)
    if reason == "committed" and record.warnings:
        # Preserve only the API result needed to make a repeated commit
        # idempotent. The import row itself still drops its source warnings
        # with the rest of its operational metadata below.
        operation = {
            **(operation or {}),
            "_commit_result": {"warnings": list(record.warnings)},
        }
    if operation is not None:
        receipt["terminal_operation"] = operation
    record.analysis_summary = {
        **(record.analysis_summary or {}),
        KEY: receipt,
    }
    return revision


def committed_operation_receipt(record: ImportRecord) -> dict | None:
    """Retain only bounded receipts needed after import source retirement.

    Source files, drafts, message indexes and the submitted selection are
    retired. The fixed-size selection digest still makes a repeated confirm
    idempotent without preserving the selection payload.
    """
    summary = record.analysis_summary or {}
    retained: dict = {}
    analysis_task_id = _uuid_string(summary.get("analysis_task_id"))
    if analysis_task_id:
        retained["analysis_task_id"] = analysis_task_id
    device = _uuid_string(summary.get("extension_device"))
    if device:
        retained["extension_device"] = device

    transfer = _safe_transfer(summary.get("extension_transfer"))
    if transfer is not None:
        retained["extension_transfer"] = transfer

    outcome = summary.get("extension_outcome")
    if outcome in {"unchanged", "separate_copy", "created", "appended"}:
        retained["extension_outcome"] = outcome

    result = _safe_extension_result(summary.get("extension_result"))
    if result is not None:
        retained["extension_result"] = result

    source_digest = summary.get("extension_source_digest")
    if isinstance(source_digest, str) and re.fullmatch(r"[0-9a-f]{64}", source_digest):
        retained["extension_source_digest"] = source_digest

    mode = summary.get("append_only")
    append_result = summary.get("append_result")
    if (mode or summary.get(APPEND_RECEIPT) is True) and not append_result:
        # Keep the route for terminal task/device receipts without retaining
        # a target or any authority to reopen a discarded selection.
        retained[APPEND_RECEIPT] = True
    if isinstance(mode, dict) and isinstance(append_result, dict):
        target = _uuid_string(append_result.get("target")) or _uuid_string(mode.get("target"))
        if target:
            safe_mode = {"target": target}
            for key in ("device", "source"):
                value = _uuid_string(mode.get(key))
                if value:
                    safe_mode[key] = value
            native_source = mode.get("native_source")
            if isinstance(native_source, str) and len(native_source) <= 128 and native_source.isascii():
                safe_mode["native_source"] = native_source
            safe_result = {"target": target}
            for key in ("added", "skipped"):
                value = append_result.get(key)
                if type(value) is int and 0 <= value <= 2**53 - 1:
                    safe_result[key] = value
            for key in ("partial", "created"):
                value = append_result.get(key)
                if type(value) is bool:
                    safe_result[key] = value
            retained["append_only"] = safe_mode
            retained["append_result"] = safe_result
            from app.services.selective_append import decision_digest, submitted_decision
            decision = submitted_decision(summary)
            if decision:
                retained[APPEND_DECISION_DIGEST_KEY] = decision_digest(decision)

    options = summary.get("commit_options")
    lane = options.get("image_lane_width") if isinstance(options, dict) else None
    if type(lane) is int and 44 <= lane <= 8192:
        retained["commit_options"] = {"image_lane_width": lane}
    return retained or None


def _uuid_string(value) -> str | None:
    try:
        parsed = uuid.UUID(value) if isinstance(value, str) else None
    except (TypeError, ValueError, AttributeError):
        return None
    return str(parsed) if parsed is not None else None


def _safe_transfer(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    size, digest = value.get("size"), value.get("sha256")
    if (type(size) is not int or not 0 <= size <= 2**63 - 1
            or not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None
            or type(value.get("excerpt", False)) is not bool
            or type(value.get("accepted", False)) is not bool):
        return None
    project = value.get("project")
    if project is not None and _uuid_string(project) is None:
        return None
    return {
        "size": size,
        "sha256": digest,
        "project": project,
        "excerpt": value.get("excerpt", False),
        "accepted": value.get("accepted", False),
    }


def _safe_extension_result(value) -> dict | None:
    if not isinstance(value, dict) or value.get("version") != 1:
        return None
    action = value.get("action")
    added = value.get("added_messages")
    completeness = value.get("completeness")
    if (action not in {"unchanged", "separate_copy", "created", "appended"}
            or type(added) is not int or not 0 <= added <= 2**53 - 1
            or completeness not in {"partial", "complete", "unknown"}):
        return None
    result = {"version": 1, "action": action, "added_messages": added, "completeness": completeness}
    project = value.get("saved_project")
    if isinstance(project, dict) and project.get("state") in {"project", "unclassified", "unavailable"}:
        state = project["state"]
        safe_project = {"state": state}
        if state == "project":
            project_id, name = _uuid_string(project.get("id")), project.get("name")
            if project_id and isinstance(name, str) and len(name) <= 200:
                safe_project.update(id=project_id, name=name)
            else:
                safe_project = {"state": "unavailable"}
        result["saved_project"] = safe_project
    return result


def preserve_first_upload_timestamp(record: ImportRecord) -> dict | None:
    """Keep the original upload deadline when a user removes an older source.

    The source-artifact rows are the normal timestamp authority. An explicit
    exclusion deletes a row, though, so persist its earliest timestamp before
    deleting it rather than silently extending the session's 24-hour window.
    """
    summary = dict(record.analysis_summary or {})
    existing = (summary.get(SOURCE_RETENTION_KEY) or {}).get("first_uploaded_at_ms")
    if isinstance(existing, int) and existing > 0:
        return dict(summary[SOURCE_RETENTION_KEY])
    timestamps = [
        _utc(artifact.created_at)
        for artifact in record.artifacts
        if artifact.created_at is not None
    ]
    if not timestamps:
        return None
    retention = {
        "version": 1,
        "first_uploaded_at_ms": _epoch_millis(min(timestamps)),
    }
    summary[SOURCE_RETENTION_KEY] = retention
    record.analysis_summary = summary
    return retention


def _cleanup_summary(record: ImportRecord, receipt: dict) -> dict:
    if receipt.get("reason") == "draft_expired":
        # The source session is still live. Keep its bindings through the
        # running and failed writes too, but never carry consent to a new draft.
        return {key: value for key, value in (record.analysis_summary or {}).items() if key in {
            SOURCE_RETENTION_KEY, "source_order", "target_project_id", "commit_options", "append_only",
            "analysis_task_id", "repair_profile_id", "admitted_format_revisions", "pause", "failure",
            "extension_device", "extension_transfer", "extension_target", "bounded_plugin_source",
        }}
    operation = receipt.get("terminal_operation") or receipt.get("committed_operation")
    return dict(operation) if isinstance(operation, dict) else {}


def finish_receipt(bind, import_id: uuid.UUID, root: Path, revision: str, remove_files) -> None:
    """Delete a terminal import's owned files, then retire derived DB metadata.

    The short first transaction fences retries and concurrent cleanup. File
    deletion happens outside a database lock; a crash leaves a durable
    ``running`` receipt that maintenance can retry. Missing directories are
    accepted by the remover only when its storage root is still provable.
    """
    receipt: dict = {}
    try:
        with Session(bind=bind) as db:
            bound_worker_transaction(db)
            record = db.query(ImportRecord).filter_by(id=import_id).with_for_update().one_or_none()
            if record is None:
                return
            receipt = dict((record.analysis_summary or {}).get(KEY) or {})
            if (
                receipt.get("version") != 1
                or receipt.get("revision") != revision
                or not eligible(record, receipt)
                or receipt.get("state") not in {*UNFINISHED, "completed"}
            ):
                return
            if receipt.get("reason") == "draft_expired" and _source_expired(
                record, datetime.now(timezone.utc),
            ):
                # The source TTL is an absolute ceiling from the first upload.
                # A failed derived-file cleanup must not extend it.
                receipt["reason"] = "expired"
            has_source_files = record.source_profile != "native_conversation_append_v1"
            protected_source_names = {
                artifact.safe_filename for artifact in record.artifacts
                if isinstance(artifact.safe_filename, str)
            }
            record.analysis_summary = {
                **_cleanup_summary(record, receipt),
                KEY: {**receipt, "state": "running", "checked_at": datetime.now(timezone.utc).isoformat()},
            }
            db.commit()
        if receipt.get("root_digest") != root_digest(root):
            raise SourceCleanupBlocked()
        # Native conversation append sources are paged from canonical database
        # rows and never create an import directory. Do not mistake the absent
        # imports mount for an unprovable cleanup target.
        reason = receipt.get("reason")
        if has_source_files and reason == "draft_expired":
            remove_derived_session_files(
                import_id, storage_root=root, protected_filenames=protected_source_names,
            )
        elif has_source_files:
            remove_files(import_id, storage_root=root)
        with Session(bind=bind) as db:
            bound_worker_transaction(db)
            record = db.query(ImportRecord).filter_by(id=import_id).with_for_update().one_or_none()
            if record is None:
                return
            current = dict((record.analysis_summary or {}).get(KEY) or {})
            if current.get("version") != 1 or current.get("revision") != revision:
                return
            if not eligible(record, current):
                return
            from app.services.assets.lifecycle import finish_local_asset_cleanup, release_import_assets
            if current.get("reason") == "committed":
                # A successfully imported Attachment is canonical even when it
                # is not currently linked from a message version. Only release
                # the operational import lease; do not reclaim its asset.
                pending_assets = []
            else:
                pending_assets = release_import_assets(db, record.id)
            if current.get("reason") == "draft_expired":
                _retire_expired_draft_metadata(record, current)
            else:
                _retire_import_metadata(db, record, current)
            record.analysis_summary = {
                **(record.analysis_summary or {}),
                KEY: {**current, "state": "completed", "completed_at": datetime.now(timezone.utc).isoformat()}
            }
            db.commit()
            finish_local_asset_cleanup(db, pending_assets)
    except Exception as exc:
        # An unknown receipt write or file operation never restarts the import.
        # Keep enough state to retry without retaining source contents.
        try:
            with Session(bind=bind) as db:
                bound_worker_transaction(db)
                record = db.query(ImportRecord).filter_by(id=import_id).with_for_update().one_or_none()
                current = dict((record.analysis_summary or {}).get(KEY) or {}) if record else {}
                if record and current.get("version") == 1 and current.get("revision") == revision:
                    state = "blocked" if isinstance(exc, SourceCleanupBlocked) else "failed"
                    record.analysis_summary = {
                        **_cleanup_summary(record, current),
                        KEY: {**current, "state": state, "checked_at": datetime.now(timezone.utc).isoformat()}
                    }
                    db.commit()
        except Exception:
            pass
        structured_event(logger, logging.WARNING, "adaptive_import_cleanup_receipt_failed",
                         error_class=type(exc).__name__)


def _retire_import_metadata(db: Session, record: ImportRecord, receipt: dict) -> None:
    from app.models.import_profile import ImportInputGroup, ImportStructureFamily
    from app.models.source_artifact import SourceArtifact
    from app.models.attachment import Attachment, AssetObjectLease

    db.query(ImportInputGroup).filter(ImportInputGroup.import_id == record.id).delete(synchronize_session=False)
    db.query(ImportStructureFamily).filter(ImportStructureFamily.import_id == record.id).delete(synchronize_session=False)
    db.query(SourceArtifact).filter(SourceArtifact.import_id == record.id).delete(synchronize_session=False)
    # Import provenance is operational state, not canonical attachment truth.
    # A committed attachment must remain backupable without an imports FK.
    if receipt.get("reason") == "committed":
        db.query(Attachment).filter(Attachment.import_id == record.id).update(
            {Attachment.import_id: None}, synchronize_session=False,
        )
    db.query(AssetObjectLease).filter(
        AssetObjectLease.holder_type == "import", AssetObjectLease.holder_id == str(record.id),
    ).delete(synchronize_session=False)
    record.draft_storage_uri = None
    record.draft_sha256 = None
    record.draft_summary = {}
    record.draft_expires_at = None
    operation = receipt.get("terminal_operation") or receipt.get("committed_operation")
    record.analysis_summary = dict(operation) if isinstance(operation, dict) else {}
    record.warnings = []
    if receipt.get("reason") != "committed":
        record.source_profile = "discarded-cleanup"
        record.source_fingerprint = ""
        record.json_filename = None
        record.md_filename = None
        record.csv_filename = None
        record.detected_title = None
        record.file_count = 0
        record.total_bytes = 0
        record.total_messages = 0
        record.processed_messages = 0
        if receipt.get("reason") == "expired":
            record.phase = "source_expired"
            record.status = "failed"
            record.session_state = "FAILED"
            record.error_message = "IMPORT_SOURCE_EXPIRED"


def _retire_expired_draft_metadata(record: ImportRecord, receipt: dict) -> None:
    """Retire an expired preview while preserving uploads for explicit rebuild."""
    record.draft_storage_uri = None
    record.draft_sha256 = None
    record.draft_summary = {}
    # Keep the deadline so the API continues to report an expired preview and
    # offers an explicit rebuild instead of misreporting it as a new session.
    record.analysis_summary = _cleanup_summary(record, receipt)
    record.warnings = []


def transfer_discarded_receipts(db: Session, previous_owner: uuid.UUID, cleanup_owner: uuid.UUID) -> None:
    """Keep only minimal disposal receipts when the approved account is deleted."""
    from app.models.import_profile import ImportInputGroup, ImportStructureFamily
    from app.models.source_artifact import SourceArtifact

    while True:
        rows = db.query(ImportRecord).filter(
            ImportRecord.owner_user_id == previous_owner,
            ImportRecord.status.in_(("canceled", "cancelled")), ImportRecord.session_state == "CANCELED",
            ImportRecord.committed_at.is_(None), ImportRecord.conversation_id.is_(None),
            ImportRecord.analysis_summary[KEY]["version"].as_integer() == 1,
            ImportRecord.analysis_summary[KEY]["state"].as_string().in_(UNFINISHED),
        ).order_by(ImportRecord.id).limit(50).with_for_update().all()
        if not rows:
            return
        ids = [row.id for row in rows]
        for model in (ImportInputGroup, ImportStructureFamily, SourceArtifact):
            db.query(model).filter(model.import_id.in_(ids)).delete(synchronize_session=False)
        for row in rows:
            receipt = row.analysis_summary[KEY]
            row.owner_user_id = cleanup_owner
            row.analysis_summary = {KEY: receipt}
            row.source_profile, row.source_fingerprint = "discarded-cleanup", ""
            row.json_filename = row.md_filename = row.csv_filename = row.detected_title = None
            row.draft_storage_uri = row.draft_sha256 = row.error_message = None
            row.warnings, row.draft_summary = [], {}
            row.file_count = row.total_bytes = row.total_messages = row.processed_messages = row.progress = 0
        db.flush()


def cleanup_terminal_import_sources(session_factory, root: Path, *, now: datetime | None = None,
                                   limit: int = _CLEANUP_BATCH, should_continue=lambda: True,
                                   remove_files=None) -> dict[str, int]:
    """Expire abandoned sources/drafts and retry durable cleanup receipts.

    Only terminal records are candidates. Queued or running imports are never
    reclaimed, and ``SKIP LOCKED`` keeps concurrent workers from sharing a
    cleanup obligation.
    """
    from sqlalchemy import BigInteger, case, func, or_, select
    from app.models.import_profile import ImportInputGroup, ImportStructureFamily  # noqa: F401
    from app.models.source_artifact import SourceArtifact

    timestamp = now or datetime.now(timezone.utc)
    root = Path(root).resolve()
    active_job = db_job_active_subquery()
    first_upload_at = select(func.min(SourceArtifact.created_at)).where(
        SourceArtifact.import_id == ImportRecord.id,
    ).scalar_subquery()
    # PostgreSQL JSON.as_integer() overflows before any outer BIGINT cast.
    stored_first_upload_ms = ImportRecord.analysis_summary[SOURCE_RETENTION_KEY][
        "first_uploaded_at_ms"
    ].as_string().cast(BigInteger)
    retention_cutoff = timestamp - SOURCE_RETENTION
    retention_cutoff_ms = _epoch_millis(retention_cutoff)
    has_upload_timestamp = or_(stored_first_upload_ms.is_not(None), first_upload_at.is_not(None))
    upload_deadline_reached = case(
        (stored_first_upload_ms.is_not(None), stored_first_upload_ms <= retention_cutoff_ms),
        else_=first_upload_at <= retention_cutoff,
    )
    with session_factory() as db:
        bound_worker_transaction(db)
        due_receipt = ImportRecord.analysis_summary[KEY]["state"].as_string().in_(UNFINISHED)
        can_expire = or_(
            ImportRecord.status.notin_(("queued", "processing", "committed", "canceled", "cancelled")),
            (ImportRecord.status == "cancelled") & (ImportRecord.session_state == "READY")
            & (ImportRecord.phase == "cancelled") & ImportRecord.committed_at.is_(None),
        )
        due_expired_source = (
            can_expire
            # Staging can already contain a completed first file. Its upload
            # lease is based on the last acknowledged chunk, not that file.
            & (ImportRecord.phase != "receiving")
            & has_upload_timestamp
            & upload_deadline_reached
        )
        due_abandoned = (
            ImportRecord.status.in_(("cancelled", "canceled"))
            & (ImportRecord.session_state == "CANCELED")
            & ImportRecord.committed_at.is_(None)
            & ImportRecord.conversation_id.is_(None)
            & has_upload_timestamp
            & upload_deadline_reached
        )
        due_draft = (
            can_expire
            & ImportRecord.draft_expires_at.is_not(None)
            & (ImportRecord.draft_expires_at <= timestamp)
            & ImportRecord.draft_storage_uri.is_not(None)
        )
        missing_success_cleanup = (
            (ImportRecord.status == "committed")
            & ImportRecord.committed_at.is_not(None)
            & db.query(SourceArtifact.id).filter(SourceArtifact.import_id == ImportRecord.id).exists()
        )
        candidates = db.query(ImportRecord).filter(
            ~active_job,
            or_(due_receipt, due_expired_source, due_abandoned, due_draft, missing_success_cleanup),
        ).order_by(ImportRecord.created_at, ImportRecord.id).limit(max(1, min(limit, 100))).with_for_update(
            skip_locked=True,
        ).all()
        selected = []
        for record in candidates:
            receipt = dict((record.analysis_summary or {}).get(KEY) or {})
            if receipt.get("version") == 1 and receipt.get("state") in UNFINISHED:
                selected.append((record.id, str(receipt.get("revision") or "")))
                continue
            if record.status == "committed" and record.committed_at is not None:
                reason = "committed"
            elif record.status in {"cancelled", "canceled"} and record.session_state == "CANCELED":
                reason = "abandoned"
            elif (
                record.draft_expires_at is not None
                and _utc(record.draft_expires_at) <= timestamp
                and _source_expired(record, timestamp)
            ):
                reason = "expired"
            elif record.draft_expires_at is not None and _utc(record.draft_expires_at) <= timestamp:
                reason = "draft_expired"
            else:
                reason = "expired"
            revision = schedule_receipt(record, root, reason=reason)
            selected.append((record.id, revision))
        if selected:
            db.commit()
        else:
            db.rollback()

    result = {"completed": 0, "failed": 0, "deferred": 0}
    if not selected:
        return result
    if remove_files is None:
        from app.services.adaptive_import.session_disposal import remove_session_files
        remove_files = remove_session_files
    for import_id, revision in selected:
        if not should_continue():
            result["deferred"] += 1
            break
        bind = getattr(session_factory, "kw", {}).get("bind", session_factory)
        finish_receipt(bind, import_id, root, revision, remove_files)
        with session_factory() as db:
            row = db.get(ImportRecord, import_id)
            value = public_receipt(row) if row is not None else None
            state = value["state"] if value else "completed"
        if state == "completed":
            result["completed"] += 1
        elif state in {"failed", "blocked"}:
            result["failed"] += 1
        else:
            result["deferred"] += 1
    return result


def remove_derived_session_files(
    import_id: uuid.UUID,
    *,
    storage_root: Path,
    protected_filenames: set[str],
) -> None:
    """Remove expired parser/draft files without touching staged source bytes.

    This deliberately leaves ZIP catalogs and extracted archive members until
    source expiry: the catalog currently carries the owner's archive
    classifications and reference choices, which must remain rebuildable.
    """
    try:
        identity = str(uuid.UUID(str(import_id)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise SourceCleanupBlocked() from exc
    root = Path(storage_root).resolve()
    if root.is_symlink() or not root.is_dir():
        raise SourceCleanupBlocked()
    target = root / identity
    try:
        metadata = target.lstat()
    except FileNotFoundError:
        return
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or target.is_symlink()
        or target.resolve().parent != root
        or target.resolve() != target
    ):
        raise SourceCleanupBlocked()

    protected = {Path(name).name for name in protected_filenames}
    for path in target.iterdir():
        if path.name in protected:
            continue
        metadata = path.lstat()
        if _is_expired_derived_directory(path.name):
            _remove_owned_derived_directory(path, target, metadata)
            continue
        if not _is_expired_derived_name(path.name):
            continue
        if (not stat.S_ISREG(metadata.st_mode) or path.is_symlink()
                or getattr(metadata, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                or path.resolve().parent != target):
            raise SourceCleanupBlocked()
        path.unlink()
    # Re-resolve after unlinking; storage roots may be remounted or replaced
    # while the bounded cleanup pass is running.
    try:
        current = target.lstat()
    except FileNotFoundError:
        return
    if (
        root.resolve() != root
        or not stat.S_ISDIR(current.st_mode)
        or target.is_symlink()
        or target.resolve().parent != root
        or target.resolve() != target
    ):
        raise SourceCleanupBlocked()


def _is_expired_derived_name(name: str) -> bool:
    if (
        _DRAFT_FILE.fullmatch(name)
        or _APPEND_CHOICES.fullmatch(name)
        or _DRAFT_TEMP.fullmatch(name)
        or _ARCHIVE_CATALOG_TEMP.fullmatch(name)
        or _NORMALIZATION_CACHE.fullmatch(name)
        or _SPOOL_FILE.fullmatch(name)
        or _VERIFIED_PREFIX.fullmatch(name)
        or _ASSET_PROGRESS_TEMP.fullmatch(name)
        or _HEADING_COUNTS.fullmatch(name)
    ):
        return True
    if _CANJSON_SCRATCH.fullmatch(name):
        return True
    if re.fullmatch(r"\.json-index-[A-Za-z0-9_-]+\.sqlite3(?:-(?:journal|wal|shm))?", name):
        return True
    if re.fullmatch(r"\.json-markdown-join-[A-Za-z0-9_-]+\.sqlite3(?:-(?:journal|wal|shm))?", name):
        return True
    if re.fullmatch(r"\.append-assets-[A-Za-z0-9_-]+\.sqlite(?:-(?:journal|wal|shm))?", name):
        return True
    return bool(
        re.fullmatch(r"\.checkpoint-[0-9a-f]{32}\.tmp", name)
        or re.fullmatch(r"\.upload-[0-9a-f]{32}\.part", name)
    )


def _is_expired_derived_directory(name: str) -> bool:
    return bool(_COMMIT_UNITS_DIRECTORY.fullmatch(name))


def _remove_owned_derived_directory(path: Path, session_root: Path, metadata) -> None:
    """Remove only a private commit scratch tree, refusing links and reparse points."""
    if (not stat.S_ISDIR(metadata.st_mode) or path.is_symlink()
            or getattr(metadata, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            or path.resolve().parent != session_root):
        raise SourceCleanupBlocked()

    # This tree is made by tempfile.TemporaryDirectory inside this exact import
    # session. Inspect every entry before recursive deletion so a replaced path,
    # link, or reparse point cannot redirect cleanup outside the session.
    for current, directories, files in os.walk(path, followlinks=False):
        parent = Path(current)
        for name in directories:
            child = parent / name
            child_info = child.lstat()
            if (not stat.S_ISDIR(child_info.st_mode) or child.is_symlink()
                    or getattr(child_info, "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                    or child.resolve().parent != parent.resolve()):
                raise SourceCleanupBlocked()
        for name in files:
            child = parent / name
            child_info = child.lstat()
            if (not stat.S_ISREG(child_info.st_mode) or child.is_symlink()
                    or getattr(child_info, "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                    or child.resolve().parent != parent.resolve()):
                raise SourceCleanupBlocked()

    current = path.lstat()
    if (not stat.S_ISDIR(current.st_mode) or path.is_symlink()
            or path.resolve().parent != session_root):
        raise SourceCleanupBlocked()
    shutil.rmtree(path)


def _source_expired(record: ImportRecord, timestamp: datetime) -> bool:
    summary = record.analysis_summary if isinstance(record.analysis_summary, dict) else {}
    retention = summary.get(SOURCE_RETENTION_KEY)
    stored = retention.get("first_uploaded_at_ms") if isinstance(retention, dict) else None
    if type(stored) is int and stored > 0:
        return stored <= _epoch_millis(timestamp - SOURCE_RETENTION)
    uploaded = [_utc(item.created_at) for item in record.artifacts if item.created_at is not None]
    return bool(uploaded and min(uploaded) <= timestamp - SOURCE_RETENTION)


def db_job_active_subquery():
    from sqlalchemy import String, cast, exists, func, select
    from app.models.background_job import BackgroundJob

    return exists(select(BackgroundJob.id).where(
        BackgroundJob.job_type == "adaptive_import_analysis",
        func.replace(BackgroundJob.payload["import_id"].as_string(), "-", "")
        == func.replace(cast(ImportRecord.id, String), "-", ""),
        BackgroundJob.status.in_(("queued", "processing", "cancelling")),
    ))


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _epoch_millis(value: datetime) -> int:
    delta = _utc(value) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return delta.days * 86_400_000 + delta.seconds * 1_000 + delta.microseconds // 1_000
