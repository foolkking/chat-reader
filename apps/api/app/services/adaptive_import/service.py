from __future__ import annotations

import hashlib
import logging
import shutil
import stat
import uuid
from collections import defaultdict
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session, object_session

from app.core.config import get_settings
from app.core.observability import structured_event
from app.models.background_job import BackgroundJob
from app.models.import_profile import ImportInputGroup, ImportProfile, ImportProfilePreference, ImportProfileRevision, ImportStructureFamily
from app.services.adaptive_import.profile_access import available_revisions, canonical_profile_id, may_use_revision, personal_name, personal_profile_payload, visible_profile
from app.models.import_record import ImportRecord
from app.models.source_artifact import SourceArtifact
from app.schemas.source_profile import SourceProfile
from app.services.adaptive_import.analysis import analyze_documents, default_mapping, normalized_stem
from app.services.adaptive_import.ordering import (
    ImportOrder, indexed_sources, ordered_artifacts, ordered_families, ordered_groups, remember_source, sources_by_id,
)
from app.services.adaptive_import.archive_sources import (
    ARCHIVE_DOCUMENT_SOURCE_TYPE,
    ARCHIVE_SOURCE_TYPE,
    CANJSON_BATCH,
    archive_enrichment_for_artifact,
    archive_reference_matches,
    archive_catalog,
    archive_catalog_view,
    prepare_archive_sources,
    restore_archive_catalog,
    update_archive_classification,
)
from app.services.adaptive_import.memory_budget import analysis_unit, processing_unit, small_zip_receipt
from app.services.feature_policies import scoped_policy
from app.services.adaptive_import.bounded_io import reraise_storage_failure
from app.services.adaptive_import.contracts import APPEND_RECEIPT, AdaptiveImportError, AnalysisResult, SourceDocument
from app.services.task_errors import public_import_failure, public_task_error
from app.services.adaptive_import.normalization import normalize_group, validate_drafts
from app.services.adaptive_import.profiles import (
    BUILTINS,
    builtin_payload,
    create_verified_revision,
    match_profile,
    normalize_builtin,
)
from app.services.import_pipeline.draft_store import attach_import_draft
from app.services.import_pipeline.canonical_draft import (
    CanonicalDraftConversation,
    CanonicalDraftMessage,
)
from app.services.canonical.block_builder import build_basic_render_blocks
from app.services.storage.local_storage import save_import_file, save_import_file_stream
from app.services.uploads import UploadLimitError

RECOVERABLE_SESSION_STATES = {"NEEDS_GROUPING", "RESOLVING", "READY", "BLOCKED"}
SOURCE_REPAIR_STATES = RECOVERABLE_SESSION_STATES | {"FAILED", "PAUSED"}
_CANCELED_SESSION_CLEANUP_KEY = "adaptive_import_canceled_session_cleanup"
logger = logging.getLogger(__name__)


def create_session(db: Session, uploads: list[tuple[str, bytes]]) -> ImportRecord:
    """Compatibility wrapper for callers that already own bounded bytes.

    HTTP upload routes use ``add_session_source_stream`` so ordinary imports
    never need to materialize the multipart body in Python memory.
    """
    record = begin_session(db, len(uploads))
    try:
        for filename, content in uploads:
            add_session_source(db, record, filename, content)
        return finalize_session(db, record)
    except Exception:
        db.rollback()
        remove_session_files(record.id)
        raise


def begin_session(
    db: Session,
    file_count: int,
    *,
    repair_profile_id: uuid.UUID | None = None,
    target_project_id: uuid.UUID | None = None,
    owner_user_id: uuid.UUID | None = None,
    record_id: uuid.UUID | None = None,
) -> ImportRecord:
    if file_count < 1:
        raise AdaptiveImportError("FILES_REQUIRED", "Choose at least one JSON, Markdown, or ZIP source file.", layer="file")
    max_files = scoped_policy(db, owner_user_id)["import_files"]
    if max_files and file_count > max_files:
        raise AdaptiveImportError("FILE_COUNT_LIMIT", f"At most {max_files} files can be analyzed at once.", layer="file")
    record = ImportRecord(
        id=record_id or uuid.uuid4(),
        owner_user_id=owner_user_id,
        source_profile="adaptive_json_markdown",
        source_fingerprint="pending",
        status="analyzing",
        phase="analyzing",
        progress=5,
        alignment_status="not_applicable",
        warnings=[],
        file_count=file_count,
        total_bytes=0,
        session_state="COLLECTING",
        analysis_summary={
            **({"repair_profile_id": str(repair_profile_id)} if repair_profile_id else {}),
            "target_project_id": str(target_project_id) if target_project_id else None,
        },
    )
    db.add(record)
    db.flush()
    return record


def source_byte_limits(db: Session, record: ImportRecord) -> tuple[int | None, int | None]:
    """Use the original import lane when replacing a source; never buffer an unlimited stream."""
    policy = scoped_policy(db, getattr(record, "owner_user_id", None))
    summary = getattr(record, "analysis_summary", None) or {}
    if (summary.get("append_only") or {}).get("target") and not summary.get("extension_device"):
        return (policy["append_size_mb"] * 1024 * 1024 or None), None
    if summary.get("extension_transfer") or summary.get("extension_device"):
        return (policy["plugin_size_mb"] * 1024 * 1024 or None), None
    return (policy["import_size_mb"] * 1024 * 1024 or None), (policy["import_total_mb"] * 1024 * 1024 or None)


def add_session_source(db: Session, record: ImportRecord, filename: str, content: bytes) -> None:
    max_bytes, total_limit = source_byte_limits(db, record)
    extension = _extension(filename)
    if extension not in {".json", ".jsonl", ".gz", ".md", ".markdown", ".txt", ".html", ".htm", ".zip"}:
        raise AdaptiveImportError("SOURCE_UNSUPPORTED", f"Unsupported file extension: {extension or '(none)'}", layer="file")
    if not content:
        raise AdaptiveImportError("FILE_EMPTY", f"{filename} is empty.", layer="file")
    if max_bytes is not None and len(content) > max_bytes:
        raise AdaptiveImportError("FILE_TOO_LARGE", "The source exceeds the configured per-file limit.", layer="file")
    if total_limit is not None and record.total_bytes + len(content) > total_limit:
        raise AdaptiveImportError(
            "SESSION_TOO_LARGE",
            "The import exceeds the configured session limit.",
            layer="file",
        )
    digest = hashlib.sha256(content).hexdigest()
    stored = save_import_file(record.id, filename, content)
    artifact = SourceArtifact(
        id=uuid.uuid4(), import_id=record.id,
        source_type=ARCHIVE_SOURCE_TYPE if extension == ".zip" else "adaptive_source",
        source_profile=SourceProfile.unknown.value,
        filename=filename, safe_filename=stored.safe_filename, sha256=digest, byte_size=len(content),
        mime_guess="application/zip" if extension == ".zip" else "application/json" if extension in {".json", ".jsonl", ".gz"} else "text/plain",
        file_extension=extension, raw_storage_uri=stored.raw_storage_uri, parsed_summary={},
    )
    db.add(artifact)
    remember_source(record, artifact.id)
    record.total_bytes += len(content)
    db.flush()


def add_session_source_stream(
    db: Session,
    record: ImportRecord,
    filename: str,
    source,
    *,
    max_file_bytes: int | None,
    fixed_target: bool = False,
) -> None:
    _, total_limit = source_byte_limits(db, record)
    extension = _extension(filename)
    if extension not in {".json", ".jsonl", ".gz", ".md", ".markdown", ".txt", ".html", ".htm", ".zip"}:
        raise AdaptiveImportError("SOURCE_UNSUPPORTED", f"Unsupported file extension: {extension or '(none)'}", layer="file")
    stored, digest = save_import_file_stream(
        record.id,
        filename,
        source,
        max_bytes=max_file_bytes,
        chunk_size=64 * 1024,
        check_disk=True,
    )
    if not stored.byte_size:
        _remove_source_path(_session_root(record.id) / stored.safe_filename)
        raise AdaptiveImportError("FILE_EMPTY", f"{filename} is empty.", layer="file")
    if total_limit is not None and record.total_bytes + stored.byte_size > total_limit:
        _remove_source_path(_session_root(record.id) / stored.safe_filename)
        raise AdaptiveImportError(
            "SESSION_TOO_LARGE",
            "The import exceeds the configured session limit.",
            layer="file",
        )
    register_stored_source(db, record, filename, stored, digest)


def stored_source(record, filename, stored, digest):
    """Describe a verified, already local source without copying it again."""
    extension = _extension(filename)
    return SourceArtifact(
        id=uuid.uuid4(), import_id=record.id,
        source_type=ARCHIVE_SOURCE_TYPE if extension == ".zip" else "adaptive_source",
        source_profile=SourceProfile.unknown.value,
        filename=filename, safe_filename=stored.safe_filename, sha256=digest, byte_size=stored.byte_size,
        mime_guess="application/zip" if extension == ".zip" else "application/json" if extension in {".json", ".jsonl", ".gz"} else "text/plain",
        file_extension=extension, raw_storage_uri=stored.raw_storage_uri, parsed_summary={},
    )


def register_stored_source(db, record, filename, stored, digest):
    artifact = stored_source(record, filename, stored, digest)
    record.artifacts.append(artifact)
    remember_source(record, artifact.id)
    record.total_bytes += stored.byte_size
    db.flush()


def queue_session_analysis(db: Session, record: ImportRecord, *, rebuild_preview: bool = False) -> BackgroundJob:
    """Queue first-pass structure analysis after source files are safely staged."""
    from app.services.adaptive_import.source_cleanup import KEY as cleanup_key

    transfer = (record.analysis_summary or {}).get("extension_transfer")
    if transfer and not transfer.get("accepted"):
        raise AdaptiveImportError("IMPORT_UPLOAD_INCOMPLETE", "Finish the staged upload before analysis.", layer="file")
    previous_state = record.session_state
    _refresh_source_fingerprint(record)
    record.session_state = "ANALYZING"
    record.status = "analyzing"
    record.phase = "queued"
    record.progress = 0
    record.queued_at = datetime.now(timezone.utc)
    record.started_at = None
    record.heartbeat_at = None
    record.completed_at = None
    record.error_message = None
    summary = dict(record.analysis_summary or {})
    summary.pop("failure", None)
    summary.pop("resource_wait", None)
    # A pending retry for the old preview must not retire the rebuilt draft.
    if (summary.get(cleanup_key) or {}).get("reason") == "draft_expired":
        summary.pop(cleanup_key)
    record.analysis_summary = summary
    job = BackgroundJob(
        id=uuid.uuid4(),
        owner_user_id=record.owner_user_id,
        job_type="adaptive_import_analysis",
        status="queued",
        phase="queued",
        progress=0,
        processed_items=0,
        total_items=record.file_count,
        payload={
            "import_id": str(record.id),
            "title": "分析导入文件",
            "source_label": f"{record.file_count} 个文件 · {record.total_bytes / (1024 * 1024):.1f} MiB",
            "rebuild_preview": rebuild_preview,
            "previous_state": previous_state,
        },
        result={},
    )
    db.add(job)
    db.flush()
    record.analysis_summary = {
        **(record.analysis_summary or {}),
        "analysis_task_id": str(job.id),
    }
    db.flush()
    return job


def finalize_session(db: Session, record: ImportRecord) -> ImportRecord:
    _refresh_source_fingerprint(record)
    prepare_archive_sources(db, record)
    _build_initial_groups(db, record)
    analyze_session(db, record)
    db.commit()
    db.refresh(record)
    return record


def analyze_initial_session(
    db: Session,
    record: ImportRecord,
    *,
    progress_callback=None,
) -> None:
    """Build source groups and analyze a staged session in the background."""
    record.source_fingerprint = ",".join(
        sorted(artifact.sha256 for artifact in record.artifacts if artifact.source_type != ARCHIVE_DOCUMENT_SOURCE_TYPE)
    )
    prepare_archive_sources(db, record)
    _build_initial_groups(db, record)
    db.expire(record, ["input_groups"])
    analyze_session(db, record, progress_callback=progress_callback)


def _reraise_unrecoverable_source_error(record: ImportRecord, exc: Exception) -> None:
    reraise_storage_failure(exc)
    # Profile adapters wrap parser errors. A configured maximum is neither a
    # damaged package nor an invitation to remap columns.
    from app.services.import_pipeline.canjson_errors import CanJsonLimitError
    limit = exc if isinstance(exc, CanJsonLimitError) else exc.__cause__
    if isinstance(limit, CanJsonLimitError):
        raise AdaptiveImportError(limit.code, str(limit), layer="normalization") from limit
    # A mapping cannot repair a broken fixed-format export or extract text
    # from an unsupported HTML page. Retain the original for replacement.
    if isinstance(exc, AdaptiveImportError) and (
        exc.code in {"CANJSON_BATCH_INVALID", "READER_PACKAGE_INVALID"}
        or (exc.code == "HTML_TRANSCRIPT_INVALID" and len(record.input_groups) == 1)
    ):
        raise exc


def analyze_session(
    db: Session,
    record: ImportRecord,
    *,
    progress_callback=None,
) -> None:
    with indexed_sources(record):
        _analyze_session(db, record, progress_callback=progress_callback)


def _analyze_session(db: Session, record: ImportRecord, *, progress_callback=None) -> None:
    # Admission belongs to this owned session, not to the account library.
    # Preserve server-selected versions across source replacement/reanalysis;
    # successful canonical commit is still required for a permanent grant.
    admitted = set((record.analysis_summary or {}).get("admitted_format_revisions", []))
    admitted.update(str(family.matched_revision_id) for family in record.structure_families if family.matched_revision_id)
    summary = {**(record.analysis_summary or {}), "admitted_format_revisions": sorted(admitted)}
    summary.pop("failure", None)
    summary.pop("small_zip_profile", None)
    record.analysis_summary = summary
    _clear_import_plan(record)
    record.session_state = "ANALYZING"
    record.status = "analyzing"
    record.phase = "analyzing"
    record.progress = 15
    for group in record.input_groups:
        group.family_id = None
    db.flush()
    db.query(ImportStructureFamily).filter(ImportStructureFamily.import_id == record.id).delete(synchronize_session=False)
    db.expire(record, ["structure_families"])
    unresolved_grouping = [group for group in record.input_groups if group.grouping_status != "RESOLVED"]
    if unresolved_grouping and len(unresolved_grouping) == len(record.input_groups):
        record.session_state = "NEEDS_GROUPING"
        record.status = "needs_grouping"
        record.phase = "grouping"
        record.progress = 20
        record.analysis_summary = _summary(record)
        if progress_callback is not None:
            progress_callback(len(record.input_groups), len(record.input_groups))
        return

    # Keep only one representative analysis per structure family. Retaining
    # every AnalysisResult here makes a large multi-file upload hold duplicate
    # mapping metadata until the whole request finishes.
    buckets: dict[tuple[str, str], tuple[AnalysisResult, list[ImportInputGroup]]] = {}
    # Retaining exception objects also retains parser tracebacks and source
    # bodies. Only safe diagnostics survive the current processing unit.
    invalid: list[tuple[ImportInputGroup, dict, dict]] = []
    resolved_groups = [group for group in ordered_groups(record) if group.grouping_status == "RESOLVED"]
    total_groups = len(resolved_groups)
    for group_index, group in enumerate(resolved_groups, start=1):
        try:
            with processing_unit("recognition", group_index, total_groups), _document_unit(record, group) as documents:
                try:
                    analysis = analyze_documents(documents)
                finally:
                    del documents
            group.profile_resolution = {
                "analysis": {
                    "mode": analysis.mode,
                    "mapping_candidates": analysis.mapping_candidates,
                    "semantic": analysis.semantic,
                    "handling_class": analysis.handling_class,
                }
            }
            group.diagnostics = analysis.diagnostics
            bucket = buckets.setdefault((analysis.mode, analysis.signature_digest), (analysis, []))
            bucket[1].append(group)
        except AdaptiveImportError as exc:
            _reraise_unrecoverable_source_error(record, exc)
            group.diagnostics = [exc.diagnostic(group_id=str(group.id))]
            group.profile_resolution = {"status": "INVALID"}
            invalid.append((group, exc.diagnostic(group_id=str(group.id)), _handling_reason_for_error(exc)))
        if progress_callback is not None:
            progress_callback(group_index, total_groups)

    repair_profile: ImportProfile | None = None
    repair_profile_id = (record.analysis_summary or {}).get("repair_profile_id")
    if repair_profile_id:
        repair_profile = visible_profile(db, record.owner_user_id, uuid.UUID(str(repair_profile_id)))
        if (
            repair_profile is None
            or repair_profile.kind != "LEARNED"
            or repair_profile.status != "ACTIVE"
        ):
            raise AdaptiveImportError("REPAIR_PROFILE_UNAVAILABLE", "The learned import profile is not available for repair.", layer="profile")
        if invalid or len(buckets) != 1 or next(iter(buckets))[0] != repair_profile.source_mode:
            raise AdaptiveImportError(
                "REPAIR_REQUIRES_ONE_FAMILY",
                "Profile repair requires source files that form exactly one compatible structure family.",
                layer="profile",
            )

    for (mode, digest), entries in buckets.items():
        representative, family_groups = entries
        with _document_unit(record, family_groups[0]) as documents:
            try:
                dedicated_archive = repair_profile is None and _family_is_dedicated_archive(record, family_groups)
                # This owned, validated ZIP profile already overrides ordinary
                # matching below. Do not load unrelated parsers for a discarded
                # result; retain the real document read and admission checkpoint.
                if not dedicated_archive:
                    match = match_profile(
                        db, representative, documents, owner_user_id=record.owner_user_id,
                        admitted_revision_ids=tuple(uuid.UUID(value) for value in admitted),
                    )
            finally:
                del documents
        if dedicated_archive:
            from app.services.adaptive_import.contracts import MatchResult
            match = MatchResult(
                status="COMPATIBLE",
                profile_key="builtin:conversation-zip-markdown-v1",
                profile_id=None,
                revision_id=None,
                profile_name="Conversation export ZIP",
                evidence={"reason": "validated_conversation_export_zip"},
            )
        if repair_profile is not None:
            current_revision = next((item for profile, item in sorted(available_revisions(db, record.owner_user_id, include_disabled=True), key=lambda pair: pair[1].revision, reverse=True) if profile.id == repair_profile.id), None)
            if current_revision is None:
                raise AdaptiveImportError("REPAIR_PROFILE_INVALID", "The learned import profile has no current revision.", layer="profile")
            from app.services.adaptive_import.contracts import MatchResult
            match = MatchResult(
                status="DRIFTED",
                profile_key=None,
                profile_id=str(repair_profile.id),
                revision_id=str(current_revision.id),
                profile_name=personal_name(db, record.owner_user_id, repair_profile),
                evidence={"reason": "user_requested_remap", "revision": current_revision.revision},
            )
        family = ImportStructureFamily(
            import_id=record.id,
            source_mode=mode,
            signature=representative.signature,
            signature_digest=digest,
            resolution_status=match.status,
            display_name=match.profile_name or _unknown_name(mode),
            matched_profile_key=match.profile_key,
            matched_profile_id=uuid.UUID(match.profile_id) if match.profile_id else None,
            matched_revision_id=uuid.UUID(match.revision_id) if match.revision_id else None,
            mapping_draft=current_revision.mapping_spec if repair_profile is not None else default_mapping(representative),
            validation_result={},
            match_evidence={
                **match.evidence,
                "handling_class": "SUPPORTED" if match.status in {"EXACT_MATCH", "COMPATIBLE"} else "MAPPABLE",
                "handling_reason": _handling_reason(match.status, representative),
            },
        )
        db.add(family)
        db.flush()
        for group in family_groups:
            group.family_id = family.id
            group.profile_resolution = {**group.profile_resolution, "status": match.status, "profile_name": match.profile_name}

    for group, diagnostic, handling_reason in invalid:
        family = ImportStructureFamily(
            import_id=record.id, source_mode=group.mode, signature={}, signature_digest=hashlib.sha256(str(group.id).encode()).hexdigest(),
            resolution_status="INVALID", display_name="Invalid source", mapping_draft={}, validation_result={},
            match_evidence={
                "diagnostic": diagnostic,
                "handling_class": "NOT_MAPPABLE",
                "handling_reason": handling_reason,
            },
        )
        db.add(family)
        db.flush()
        group.family_id = family.id

    db.flush()
    db.expire(record, ["structure_families"])
    _resolve_known_families(db, record)
    _update_session_state(db, record)


def resolve_grouping(db: Session, record: ImportRecord, groups: list[dict[str, Any]]) -> None:
    _require_session_state(record, RECOVERABLE_SESSION_STATES)
    artifact_ids = {str(artifact.id) for artifact in _groupable_artifacts(record)}
    submitted = [str(item) for group in groups for item in group.get("artifact_ids", [])]
    if set(submitted) != artifact_ids or len(submitted) != len(set(submitted)):
        raise AdaptiveImportError("GROUPING_INCOMPLETE", "Every source file must appear in exactly one group.", layer="grouping")
    db.query(ImportInputGroup).filter(ImportInputGroup.import_id == record.id).delete(synchronize_session=False)
    db.flush()
    db.expire(record, ["input_groups"])
    for payload in groups:
        ids = [str(item) for item in payload["artifact_ids"]]
        artifacts = [artifact for artifact in record.artifacts if str(artifact.id) in ids]
        if len(artifacts) > 1 and any(item.source_type in {ARCHIVE_SOURCE_TYPE, ARCHIVE_DOCUMENT_SOURCE_TYPE} for item in artifacts):
            raise AdaptiveImportError("GROUP_AMBIGUOUS", "ZIP documents remain independent of loose JSON/Markdown pairs.", layer="grouping")
        mode = _mode_for_artifacts(artifacts)
        if mode is None:
            raise AdaptiveImportError("GROUP_AMBIGUOUS", "Use at most one JSON and one transcript per group.", layer="grouping")
        db.add(ImportInputGroup(
            import_id=record.id, mode=mode, artifact_ids=ids,
            display_name=payload.get("display_name") or " + ".join(item.filename for item in artifacts),
            grouping_status="RESOLVED", profile_resolution={}, diagnostics=[],
        ))
    db.flush()
    db.expire(record, ["input_groups"])
    analyze_session(db, record)


def reanalyze_session(db: Session, record: ImportRecord) -> None:
    _require_session_state(record, RECOVERABLE_SESSION_STATES)
    analyze_session(db, record)


def reclassify_archive(
    db: Session,
    record: ImportRecord,
    artifact: SourceArtifact,
    *,
    expected_version: int,
    changes: list[dict[str, Any]],
    reference_changes: list[dict[str, Any]] | None = None,
) -> list[Path]:
    _require_session_state(record, RECOVERABLE_SESSION_STATES)
    if artifact.source_type != ARCHIVE_SOURCE_TYPE:
        raise AdaptiveImportError("ARCHIVE_NOT_FOUND", "The ZIP source was not found.", layer="archive")
    from app.services.adaptive_import.memory_budget import streaming_budget
    # The bounded writer publishes a fresh, uniquely named index. Its old
    # catalog is already a rollback copy and can contain many thousands of rows.
    previous_catalog = None if streaming_budget() else archive_catalog(record, artifact.id)
    root = _session_root(record.id)
    before_paths = {path.resolve() for path in root.iterdir() if path.is_file()}
    try:
        with analysis_unit(record, [artifact]):
            stale_paths = update_archive_classification(
                db, record, artifact, expected_version=expected_version,
                changes=changes, reference_changes=reference_changes,
            )
        db.query(ImportInputGroup).filter(ImportInputGroup.import_id == record.id).delete(synchronize_session=False)
        db.query(ImportStructureFamily).filter(ImportStructureFamily.import_id == record.id).delete(synchronize_session=False)
        db.flush()
        db.expire(record, ["input_groups", "structure_families", "artifacts"])
        _build_initial_groups(db, record)
        _refresh_source_fingerprint(record)
        analyze_session(db, record)
        return stale_paths
    except Exception:
        after_paths = {path.resolve() for path in root.iterdir() if path.is_file()}
        remove_source_paths([path for path in after_paths - before_paths])
        if previous_catalog is not None:
            restore_archive_catalog(record.id, artifact.id, previous_catalog)
        raise


def replace_session_artifact(
    db: Session,
    record: ImportRecord,
    artifact: SourceArtifact,
    *,
    filename: str,
    content: bytes | None = None,
    stored_source=None,
) -> tuple[list[Path], Path]:
    _require_session_state(record, SOURCE_REPAIR_STATES)
    if record.committed_at is not None or record.status in {"queued", "processing", "committed"}:
        raise AdaptiveImportError("SESSION_STATE_INVALID", "Canonical import has already started.", layer="session")
    if artifact.source_type == ARCHIVE_DOCUMENT_SOURCE_TYPE:
        raise AdaptiveImportError("ARCHIVE_CLASSIFICATION_REQUIRED", "Replace the original ZIP rather than its derived document.", layer="archive")
    max_bytes, total_limit = source_byte_limits(db, record)
    extension = _extension(filename)
    if extension not in {".json", ".jsonl", ".gz", ".md", ".markdown", ".txt", ".html", ".htm", ".zip"}:
        raise AdaptiveImportError("SOURCE_UNSUPPORTED", f"Unsupported file extension: {extension or '(none)'}", layer="file")
    byte_size = stored_source[0].byte_size if stored_source else len(content or b"")
    if not byte_size:
        raise AdaptiveImportError("FILE_EMPTY", f"{filename} is empty.", layer="file")
    if max_bytes is not None and byte_size > max_bytes:
        raise AdaptiveImportError("FILE_TOO_LARGE", "The source exceeds the configured per-file limit.", layer="file")
    projected_total = record.total_bytes - artifact.byte_size + byte_size
    if total_limit is not None and projected_total > total_limit:
        raise AdaptiveImportError(
            "SESSION_TOO_LARGE",
            "The import exceeds the configured session limit.",
            layer="file",
        )

    # A missing old source is a reason to offer replacement, not to reject it.
    old_path = _source_location(record, artifact)
    was_archive = artifact.source_type == ARCHIVE_SOURCE_TYPE
    old_derived = [
        item
        for item in record.artifacts
        if item.source_type == ARCHIVE_DOCUMENT_SOURCE_TYPE
        and str((item.parsed_summary or {}).get("archive_artifact_id")) == str(artifact.id)
    ]
    stored, digest = stored_source or (save_import_file(record.id, filename, content), hashlib.sha256(content).hexdigest())
    new_path = _session_root(record.id) / stored.safe_filename
    try:
        artifact.filename = filename
        artifact.safe_filename = stored.safe_filename
        artifact.sha256 = digest
        artifact.byte_size = byte_size
        artifact.mime_guess = "application/zip" if extension == ".zip" else "application/json" if extension in {".json", ".jsonl", ".gz"} else "text/plain"
        artifact.file_extension = extension
        artifact.raw_storage_uri = stored.raw_storage_uri
        # Preserve the revision across ZIP -> text -> ZIP replacement too.
        # Member UUIDs intentionally keep their path identity, but an old
        # classification must never be accepted against replacement bytes.
        artifact.parsed_summary = {
            "classification_version": int((artifact.parsed_summary or {}).get("classification_version") or 0),
            "source_revision": int((artifact.parsed_summary or {}).get("source_revision") or 0) + 1,
        }
        artifact.source_type = ARCHIVE_SOURCE_TYPE if extension == ".zip" else "adaptive_source"
        record.total_bytes = projected_total

        stale_paths: list[Path] = [old_path, *[_source_location(record, item) for item in old_derived]]
        if was_archive or extension == ".zip":
            db.query(ImportInputGroup).filter(ImportInputGroup.import_id == record.id).delete(synchronize_session=False)
            db.query(ImportStructureFamily).filter(ImportStructureFamily.import_id == record.id).delete(synchronize_session=False)
            for item in old_derived:
                db.delete(item)
            db.flush()
            db.expire(record, ["input_groups", "structure_families", "artifacts"])
            if extension == ".zip":
                stale_paths.extend(prepare_archive_sources(db, record))
            _build_initial_groups(db, record)
        else:
            if not record.input_groups:
                _build_initial_groups(db, record)
                db.expire(record, ["input_groups"])
            artifacts_by_id = {str(item.id): item for item in record.artifacts}
            for group in record.input_groups:
                if str(artifact.id) not in group.artifact_ids:
                    continue
                group_artifacts = [artifacts_by_id[item_id] for item_id in group.artifact_ids if item_id in artifacts_by_id]
                mode = _mode_for_artifacts(group_artifacts)
                group.mode = mode or "UNKNOWN"
                group.display_name = " + ".join(item.filename for item in group_artifacts)
                group.grouping_status = "RESOLVED" if mode else "AMBIGUOUS"
                group.profile_resolution = {}
                group.diagnostics = [] if mode else [{
                    "code": "GROUP_AMBIGUOUS",
                    "layer": "grouping",
                    "blocking": True,
                    "message": "This replacement no longer forms one JSON/Markdown conversation group.",
                    "action": "open_group_resolver",
                    "group_id": str(group.id),
                }]
        _refresh_source_fingerprint(record)
        analyze_session(db, record)
        record.error_message = None
        record.analysis_summary = {key: value for key, value in (record.analysis_summary or {}).items()
                                   if key not in {"pause", "failure", "resource_wait"}}
        return stale_paths, new_path
    except Exception:
        if stored_source is None:
            _remove_source_path(new_path)
        raise


def remove_input_group(db: Session, record: ImportRecord, group: ImportInputGroup) -> list[Path]:
    _require_session_state(record, RECOVERABLE_SESSION_STATES)
    if len(record.input_groups) <= 1:
        raise AdaptiveImportError(
            "SESSION_WOULD_BE_EMPTY",
            "The last conversation group cannot be excluded. Replace its source file or cancel this import instead.",
            layer="grouping",
        )

    artifact_ids = set(group.artifact_ids)
    if any(artifact_ids.intersection(other.artifact_ids) for other in record.input_groups if other.id != group.id):
        raise AdaptiveImportError(
            "GROUP_ARTIFACT_SHARED",
            "This group shares a source file with another group and must be regrouped before it can be excluded.",
            layer="grouping",
        )
    artifacts = [item for item in record.artifacts if str(item.id) in artifact_ids]
    if any(item.source_type == ARCHIVE_DOCUMENT_SOURCE_TYPE for item in artifacts):
        raise AdaptiveImportError(
            "ARCHIVE_CLASSIFICATION_REQUIRED",
            "Change included conversations from the ZIP contents preview instead of deleting its generated group.",
            layer="archive",
            action="review_archive",
        )
    from app.services.adaptive_import.source_cleanup import (
        SOURCE_RETENTION_KEY,
        preserve_first_upload_timestamp,
    )
    source_retention = preserve_first_upload_timestamp(record)
    paths = [_source_path(record, item) for item in artifacts]
    record.file_count -= len(artifacts)
    record.total_bytes -= sum(item.byte_size for item in artifacts)
    for artifact in artifacts:
        db.delete(artifact)
    db.delete(group)
    db.flush()
    db.expire(record, ["artifacts", "input_groups", "structure_families"])
    _refresh_source_fingerprint(record)
    analyze_session(db, record)
    if source_retention:
        record.analysis_summary = {
            **(record.analysis_summary or {}),
            SOURCE_RETENTION_KEY: source_retention,
        }
    return paths


def validate_source_exclusion(record: ImportRecord, artifact: SourceArtifact) -> None:
    _require_session_state(record, SOURCE_REPAIR_STATES)
    if record.committed_at is not None or record.status in {"queued", "processing", "committed"}:
        raise AdaptiveImportError("SESSION_STATE_INVALID", "Canonical import has already started.", layer="session")
    if artifact.source_type == ARCHIVE_DOCUMENT_SOURCE_TYPE:
        raise AdaptiveImportError(
            "ARCHIVE_CLASSIFICATION_REQUIRED", "Exclude the original ZIP, not its generated document.", layer="archive",
        )
    if sum(item.source_type != ARCHIVE_DOCUMENT_SOURCE_TYPE for item in record.artifacts) <= 1:
        raise AdaptiveImportError(
            "SESSION_WOULD_BE_EMPTY",
            "The last source cannot be excluded. Replace it or explicitly discard this import.",
            layer="file",
        )


def exclude_session_source(db: Session, record: ImportRecord, artifact: SourceArtifact) -> None:
    """Explicitly remove one original source from the batch, never a bad ZIP entry.

    Staged bytes are removed only after the owning transaction commits.
    A failed reanalysis can therefore roll back without losing the old source.
    This action does not delete the user's local file or commit conversations.
    """
    validate_source_exclusion(record, artifact)
    from app.services.adaptive_import.bounded_io import file_hash
    from app.services.adaptive_import.source_cleanup import (
        SOURCE_RETENTION_KEY,
        preserve_first_upload_timestamp,
    )

    source_retention = preserve_first_upload_timestamp(record)
    excluded = {str(artifact.id), *(
        str(item.id) for item in record.artifacts
        if item.source_type == ARCHIVE_DOCUMENT_SOURCE_TYPE
        and str((item.parsed_summary or {}).get("archive_artifact_id")) == str(artifact.id)
    )}
    root = _session_root(record.id)
    removed_paths = [root / item.safe_filename for item in record.artifacts if str(item.id) in excluded]
    if any(path.parent != root or path.is_symlink() or path.resolve().parent != root for path in removed_paths):
        raise AdaptiveImportError("SOURCE_PATH_INVALID", "The source cleanup path is invalid.", layer="file")
    if artifact.source_type == ARCHIVE_SOURCE_TYPE:
        from app.services.adaptive_import.archive_sources import _catalog_path
        catalog_name = (artifact.parsed_summary or {}).get("catalog_file")
        if catalog_name is not None and (not isinstance(catalog_name, str) or Path(catalog_name).name != catalog_name):
            raise AdaptiveImportError("SOURCE_PATH_INVALID", "The source cleanup path is invalid.", layer="file")
        removed_paths.append(root / catalog_name if catalog_name else _catalog_path(record.id, artifact.id))
    previous_draft = record.draft_storage_uri
    previous_draft_sha256 = record.draft_sha256
    previous_draft_summary = dict(record.draft_summary or {})
    previous_source_fingerprint = record.source_fingerprint
    # The excluded source may be absent or unreadable. Only the remaining bytes
    # can authorize the new preview; a changed sibling must still fail closed.
    for item in ordered_artifacts(record):
        if str(item.id) not in excluded and item.source_type != ARCHIVE_DOCUMENT_SOURCE_TYPE:
            if file_hash(_source_path(record, item)) != item.sha256:
                raise AdaptiveImportError("SOURCE_CHANGED", "A retained source changed. Replace it before continuing.",
                                          layer="file", action="replace_source")
    by_id = {str(item.id): item for item in record.artifacts}
    for group in record.input_groups:
        retained = [key for key in group.artifact_ids if key not in excluded]
        if len(retained) == len(group.artifact_ids):
            continue
        if not retained:
            db.delete(group)
        else:
            group.artifact_ids = retained
            items = [by_id[key] for key in retained]
            mode = _mode_for_artifacts(items)
            group.mode = mode or "UNKNOWN"
            group.display_name = " + ".join(item.filename for item in items)
            group.grouping_status = "RESOLVED" if mode else "AMBIGUOUS"
            group.profile_resolution = {}
            group.diagnostics = []
    for item in record.artifacts:
        if str(item.id) in excluded:
            db.delete(item)
    record.file_count -= 1
    record.total_bytes -= artifact.byte_size
    db.flush()
    db.expire(record, ["artifacts", "input_groups", "structure_families"])
    _refresh_source_fingerprint(record)
    # First-pass failure/stop may have no groups or catalog yet. Preserve
    # unaffected explicit grouping and only create groups for uncovered inputs.
    prepare_archive_sources(db, record)
    grouped = {key for group in record.input_groups for key in group.artifact_ids}
    ungrouped = [item for item in _groupable_artifacts(record) if str(item.id) not in grouped]
    if ungrouped:
        _build_initial_groups(db, record, artifacts=ungrouped)
        db.expire(record, ["input_groups"])
    # V1 normally overwrites canonical-draft.jsonl. This edit can still lose
    # its final COMMIT/cancellation race after analysis, so keep both versions
    # addressable until the owning transaction is known to have committed.
    from app.services.adaptive_import.normalization_cache import fresh_normalization
    record._fresh_import_draft = True
    try:
        with fresh_normalization():
            analyze_session(db, record)
    finally:
        del record._fresh_import_draft
    record.error_message = None
    record.analysis_summary = {
        **{key: value for key, value in (record.analysis_summary or {}).items()
           if key not in {"pause", "failure", "resource_wait"}},
        "source_order": [str(item.id) for item in ordered_artifacts(record)
                         if item.source_type != ARCHIVE_DOCUMENT_SOURCE_TYPE],
    }
    if source_retention:
        record.analysis_summary = {
            **record.analysis_summary,
            SOURCE_RETENTION_KEY: source_retention,
        }
    if previous_draft and previous_draft != record.draft_storage_uri:
        old = Path(previous_draft)
        old = old if old.is_absolute() else Path(get_settings().import_storage_dir).resolve() / old
        if old.parent == root and not old.is_symlink():
            if previous_draft_summary.get("format_version") == 2:
                try:
                    from app.services.import_pipeline.stream_draft import owned_stream_draft_paths

                    removed_paths.extend(owned_stream_draft_paths(
                        old,
                        expected_sha256=previous_draft_sha256,
                        owner=str(record.owner_user_id),
                        source_fingerprint=previous_source_fingerprint,
                        summary=previous_draft_summary,
                    ))
                except (KeyError, TypeError, ValueError, OSError) as exc:
                    # The new preview is already authoritative. A stale or
                    # damaged old generation is retained for safe later review.
                    structured_event(logger, logging.WARNING, "adaptive_import_source_cleanup_failed",
                                     error_class=type(exc).__name__)
            elif old.suffix == ".jsonl":
                removed_paths.append(old)
    _schedule_source_cleanup(db, record, removed_paths)


_SOURCE_CLEANUP_KEY = "adaptive_import_source_cleanup"


def _schedule_source_cleanup(db: Session, record: ImportRecord, paths: list[Path]) -> None:
    transaction = db.get_nested_transaction() or db.get_transaction()
    if transaction is None:
        raise RuntimeError("Source cleanup requires the owning transaction.")
    root = _session_root(record.id)
    checked = [path for path in paths if not path.is_symlink() and path.resolve().parent == root]
    if len(checked) != len(paths):
        raise AdaptiveImportError("SOURCE_PATH_INVALID", "The source cleanup path is invalid.", layer="file")
    db.info.setdefault(_SOURCE_CLEANUP_KEY, {}).setdefault(transaction, []).append((root, checked))


@event.listens_for(Session, "after_commit")
def _source_cleanup_commit(db: Session) -> None:
    transaction = db.get_nested_transaction() or db.get_transaction()
    pending = db.info.get(_SOURCE_CLEANUP_KEY, {})
    batches = pending.pop(transaction, [])
    if transaction is not None and transaction.parent is not None:
        pending.setdefault(transaction.parent, []).extend(batches)
    else:
        for root, paths in batches:
            try:
                if root.is_symlink() or root.resolve() != root:
                    raise ValueError("Source directory changed.")
                for path in paths:
                    if path.is_symlink() or path.resolve().parent != root:
                        raise ValueError("Source path changed.")
                    path.unlink(missing_ok=True)
            except (OSError, ValueError) as exc:
                # The edit already committed; retain an orphan, not a false
                # failed-write response or a private path in telemetry.
                structured_event(logger, logging.WARNING, "adaptive_import_source_cleanup_failed",
                                 error_class=type(exc).__name__)
    if not pending:
        db.info.pop(_SOURCE_CLEANUP_KEY, None)


@event.listens_for(Session, "after_transaction_end")
def _source_cleanup_transaction_ended(db: Session, transaction) -> None:
    pending = db.info.get(_SOURCE_CLEANUP_KEY, {})
    pending.pop(transaction, None)
    if not pending:
        db.info.pop(_SOURCE_CLEANUP_KEY, None)


def verify_family_mapping(
    db: Session,
    record: ImportRecord,
    family: ImportStructureFamily,
    *,
    mapping_spec: dict[str, Any],
    profile_name: str,
) -> None:
    _require_session_state(record, {"RESOLVING"})
    _require_mappable_family(family)
    analysis = _analysis_for_family(record, family)
    verification = evaluate_family(record, family, mapping_spec, profile_name)["validation"]
    if not verification["valid"]:
        raise AdaptiveImportError("FAMILY_VALIDATION_FAILED", "Some groups do not satisfy the import contract. Preview the mapping for per-group details.", layer="validation", action="repair_mapping")
    existing_profile_id = family.matched_profile_id if family.resolution_status == "DRIFTED" else None
    profile, revision = create_verified_revision(
        db,
        analysis=analysis,
        mapping_spec=mapping_spec,
        validation_spec={"minimum_messages": 1, "content_non_empty": True, "role_coverage": True},
        verification_summary={**{key: verification[key] for key in ("valid", "conversation_count", "message_count", "issues")}, "group_count": len(family.groups)},
        name=profile_name,
        existing_profile_id=existing_profile_id,
        owner_user_id=record.owner_user_id,
    )
    family.resolution_status = "EXACT_MATCH"
    family.display_name = personal_name(db, record.owner_user_id, profile)
    family.matched_profile_key = None
    family.matched_profile_id = profile.id
    family.matched_revision_id = revision.id
    family.mapping_draft = mapping_spec
    family.validation_result = verification
    family.match_evidence = {"kind": "LEARNED", "revision": revision.revision, "verified_on_full_family": True}
    for group in family.groups:
        group.profile_resolution = {"status": "EXACT_MATCH", "profile_name": family.display_name, "revision": revision.revision}
        group.diagnostics = []
    _update_session_state(db, record)


def preview_family_mapping(
    record: ImportRecord,
    family: ImportStructureFamily,
    *,
    mapping_spec: dict[str, Any],
    profile_name: str,
    sample_group_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    _require_session_state(record, {"RESOLVING"})
    _require_mappable_family(family)
    return evaluate_family(record, family, mapping_spec, profile_name, sample_group_id=sample_group_id)


def select_profile_revision(db: Session, record: ImportRecord, family: ImportStructureFamily, revision_id: uuid.UUID) -> None:
    _require_session_state(record, {"RESOLVING"})
    _require_mappable_family(family)
    revision = db.get(ImportProfileRevision, revision_id)
    if revision is None or revision.status not in {"VERIFIED", "SUPERSEDED"}:
        raise AdaptiveImportError("PROFILE_NOT_FOUND", "The selected verified profile revision was not found.", layer="profile")
    profile = db.get(ImportProfile, canonical_profile_id(db, revision.profile_id))
    if (
        profile is None
        or profile.status != "ACTIVE"
        or profile.source_mode != family.source_mode
        or (str(revision.id) not in (record.analysis_summary or {}).get("admitted_format_revisions", [])
            and not may_use_revision(db, record.owner_user_id, revision.id))
    ):
        raise AdaptiveImportError("PROFILE_NOT_AVAILABLE", "The selected profile cannot be used for this family.", layer="profile")
    family.matched_profile_id = profile.id
    family.matched_revision_id = revision.id
    family.matched_profile_key = None
    family.display_name = personal_name(db, record.owner_user_id, profile)
    family.mapping_draft = revision.mapping_spec
    family.resolution_status = "EXACT_MATCH"
    _validate_resolved_family(record, family, revision.mapping_spec, family.display_name, revision.validation_spec)
    profile.last_used_at = datetime.now(timezone.utc)
    _update_session_state(db, record)


def session_payload(record: ImportRecord) -> dict[str, Any]:
    from app.services.adaptive_import.reentry import RETAINED, REVIEW_EPOCH
    from app.services.adaptive_import.resource_wait import public_wait
    from app.services.adaptive_import.source_cleanup import (
        APPEND_DECISION_DIGEST_KEY,
        KEY,
        SOURCE_RETENTION_KEY,
        public_receipt,
    )
    families = ordered_families(record)
    groups = ordered_groups(record)
    artifacts = ordered_artifacts(record)
    positions = {str(item.id): index for index, item in enumerate(artifacts)}

    def group_files(group):
        # A manual pairing can list the JSON first even if Markdown was
        # selected first. Preserve the original order without scanning the batch.
        indexes = {positions[key] for key in map(str, group.artifact_ids) if key in positions}
        return (artifacts[index] for index in sorted(indexes))

    return {
        "import_id": str(record.id),
        "order_basis": ImportOrder(record).basis,
        "state": record.session_state,
        "status": record.status,
        "phase": record.phase,
        "progress": record.progress,
        "resource_wait": public_wait(record.analysis_summary) if record.phase == "waiting_resources" else None,
        "source_cleanup": public_receipt(record),
        "error_message": public_task_error(record.error_message, fallback="IMPORT_FAILED"),
        "analysis_task_id": (record.analysis_summary or {}).get("analysis_task_id"),
        "failure": public_import_failure(
            (record.analysis_summary or {}).get("failure"),
            error_message=record.error_message,
            stage="commit" if record.phase == "failed" else "analysis",
        ),
        "target_project_id": (
            (record.analysis_summary or {}).get("commit_options", {}).get("project_id")
            if "project_id" in (record.analysis_summary or {}).get("commit_options", {})
            else (record.analysis_summary or {}).get("target_project_id")
        ),
        "file_count": record.file_count,
        "total_bytes": record.total_bytes,
        "group_count": len(groups),
        "family_count": len(families),
        "conversation_count": int((record.draft_summary or {}).get("conversation_count") or 0),
        "message_count": int((record.draft_summary or {}).get("message_count") or 0),
        **({"storage_preview": record.draft_summary["storage_preview"]}
           if record.session_state == "READY" and (record.draft_summary or {}).get("storage_preview") else {}),
        **session_recovery_status(record),
        "updated_at": record.updated_at.isoformat() if record.updated_at else None,
        "sources": [
            {"artifact_id": str(artifact.id), "filename": artifact.filename,
             "extension": artifact.file_extension, "byte_size": artifact.byte_size,
             "source_revision": int((artifact.parsed_summary or {}).get("source_revision") or 0)}
            for artifact in artifacts if artifact.source_type != ARCHIVE_DOCUMENT_SOURCE_TYPE
        ],
        "archives": [
            {
                "artifact_id": str(artifact.id),
                "filename": artifact.filename,
                "byte_size": artifact.byte_size,
                **(artifact.parsed_summary or {}),
            }
            for artifact in artifacts
            if artifact.source_type == ARCHIVE_SOURCE_TYPE and not (artifact.parsed_summary or {}).get("source_failure")
        ],
        "groups": [
            {
                "id": str(group.id), "mode": group.mode, "display_name": group.display_name,
                "artifact_ids": group.artifact_ids, "grouping_status": group.grouping_status,
                "family_id": str(group.family_id) if group.family_id else None,
                "profile_resolution": {key: value for key, value in (group.profile_resolution or {}).items() if key != "_source_preview"}, "diagnostics": group.diagnostics,
                "files": [
                    {"artifact_id": str(artifact.id), "filename": artifact.filename, "extension": artifact.file_extension, "byte_size": artifact.byte_size}
                    for artifact in group_files(group)
                ],
            }
            for group in groups
        ],
        "families": [
            {
                "id": str(family.id), "source_mode": family.source_mode, "display_name": family.display_name,
                "resolution_status": family.resolution_status, "group_count": len(family.groups),
                "group_ids": [str(group.id) for group in ordered_groups(record, family.groups)],
                "matched_profile_key": family.matched_profile_key,
                "matched_profile_id": str(family.matched_profile_id) if family.matched_profile_id else None,
                "matched_revision_id": str(family.matched_revision_id) if family.matched_revision_id else None,
                "mapping_draft": family.mapping_draft,
                "validation_result": family.validation_result,
                "match_evidence": family.match_evidence,
                # The persisted evidence describes the profile match at the
                # start of analysis.  Full-family validation can subsequently
                # move a family to DRIFTED, so status is authoritative for
                # the user-facing handling class/recovery action.
                "handling_class": (
                    _handling_class_for_status(family.resolution_status)
                    if family.resolution_status in {"DRIFTED", "INVALID", "AMBIGUOUS", "UNKNOWN"}
                    else family.match_evidence.get("handling_class") or _handling_class_for_status(family.resolution_status)
                ),
                "handling_reason": (
                    _handling_reason_for_status(family.resolution_status)
                    if family.resolution_status == "DRIFTED"
                    else family.match_evidence.get("handling_reason") or {}
                ),
                "diagnostics": [diagnostic for group in family.groups for diagnostic in group.diagnostics],
            }
            for family in families
        ],
        "warnings": record.warnings or [],
        "analysis_summary": {
            key: value for key, value in (record.analysis_summary or {}).items()
            if key not in {KEY, SOURCE_RETENTION_KEY, APPEND_DECISION_DIGEST_KEY, APPEND_RECEIPT, RETAINED, REVIEW_EPOCH}
            and not key.startswith(("extension_", "append_"))
        },
    }


def list_profiles(db: Session, owner_user_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    grouped = {}
    for profile, revision in available_revisions(db, owner_user_id, include_disabled=True):
        grouped.setdefault(profile.id, (profile, []))[1].append(revision)
    learned = [personal_profile_payload(db, owner_user_id, profile, revisions) for profile, revisions in grouped.values()]
    return [*(builtin_payload(item) for item in BUILTINS), *sorted(learned, key=lambda item: item["name"].casefold())]


def update_profile(db: Session, profile: ImportProfile, payload: dict[str, Any], *, owner_user_id: uuid.UUID) -> None:
    if profile.kind != "LEARNED":
        raise AdaptiveImportError("BUILTIN_READ_ONLY", "Built-in import profiles cannot be changed.", layer="profile")
    preference = db.get(ImportProfilePreference, (owner_user_id, profile.id))
    if preference is None:
        preference = ImportProfilePreference(user_id=owner_user_id, profile_id=profile.id, enabled=True, hidden=False)
        db.add(preference)
    if "name" in payload:
        name = str(payload["name"]).strip()
        if not name:
            raise AdaptiveImportError("PROFILE_NAME_REQUIRED", "Profile name cannot be empty.", layer="profile")
        preference.display_name = name[:200]
    if "status" in payload:
        status = str(payload["status"]).upper()
        if status not in {"ACTIVE", "DISABLED"}:
            raise AdaptiveImportError("PROFILE_STATUS_INVALID", "Profile status must be ACTIVE or DISABLED.", layer="profile")
        preference.enabled = status == "ACTIVE"
    if payload.get("hidden") is True:
        preference.hidden = True
        preference.enabled = False
    db.flush()


def finish_analysis_stop(record: ImportRecord, job: BackgroundJob) -> None:
    """Apply acknowledged stop to its current session, never a newer analysis."""
    if (record.owner_user_id != job.owner_user_id
            or str((record.analysis_summary or {}).get("analysis_task_id")) != str(job.id)):
        return
    if record.session_state in {"CANCELED", "COMPLETED"}:
        return
    if (job.payload or {}).get("source_disposition") != "retain":
        cancel_session(record)
        return
    if record.status in {"queued", "processing", "committed"} or record.committed_at is not None:
        raise AdaptiveImportError("SESSION_STATE_INVALID", "Canonical import has already started.", layer="session")
    previous = (job.payload or {}).get("previous_state", "COLLECTING")
    if previous not in {"COLLECTING", "NEEDS_GROUPING", "RESOLVING", "READY", "BLOCKED", "FAILED"}:
        previous = "COLLECTING"
    record.session_state = "PAUSED"
    record.status = "paused"
    record.phase = "paused"
    record.next_run_at = None
    record.error_message = None
    record.completed_at = job.completed_at
    record.analysis_summary = {
        **{key: value for key, value in (record.analysis_summary or {}).items()
           if key not in {"resource_wait", "failure"}},
        "pause": {"previous_state": previous, "task_id": str(job.id),
                  "source_fingerprint": record.source_fingerprint},
    }
    job.result = {**(job.result or {}), "import_id": str(record.id), "source_retained": True}


def resume_retained_analysis(db: Session, record: ImportRecord, *, previous_state: str,
                             progress_callback=None) -> None:
    """Verify retained bytes before reusing any saved grouping or configuration."""
    from app.services.adaptive_import.bounded_io import file_hash
    for artifact in ordered_artifacts(record):
        if artifact.source_type != ARCHIVE_DOCUMENT_SOURCE_TYPE:
            if file_hash(_source_path(record, artifact)) != artifact.sha256:
                raise AdaptiveImportError("SOURCE_CHANGED", "The retained source changed. Replace it before continuing.",
                                          layer="file", action="replace_source")
    if not record.input_groups:
        analyze_initial_session(db, record, progress_callback=progress_callback)
    elif any(group.grouping_status != "RESOLVED" for group in record.input_groups):
        record.session_state, record.status, record.phase = "NEEDS_GROUPING", "needs_grouping", "grouping"
        record.progress = 20
    elif record.structure_families and previous_state in {"READY", "RESOLVING", "BLOCKED"}:
        _update_session_state(db, record)
    else:
        analyze_session(db, record, progress_callback=progress_callback)
    record.analysis_summary = {key: value for key, value in (record.analysis_summary or {}).items() if key != "pause"}


def cancel_session(record: ImportRecord) -> None:
    if record.status == "committed" or record.committed_at is not None or record.conversation_id is not None:
        raise AdaptiveImportError("SESSION_ALREADY_COMMITTED", "A committed import session cannot be canceled.", layer="session")
    if record.status in {"queued", "processing"}:
        raise AdaptiveImportError("SESSION_STATE_INVALID", "Canonical import has already started; its source files cannot be removed.", layer="session")
    db = object_session(record)
    transaction = (db.get_nested_transaction() or db.get_transaction()) if db is not None else None
    if transaction is None:
        raise RuntimeError("Canceling an import session requires an active database transaction.")
    storage_root = Path(get_settings().import_storage_dir).resolve()
    record.session_state = "CANCELED"
    record.status = "canceled"
    record.phase = "canceled"
    record.progress = 0
    record.draft_storage_uri = None
    record.draft_sha256 = None
    record.draft_summary = {}
    from app.services.adaptive_import.source_cleanup import schedule_receipt
    revision = schedule_receipt(record, storage_root)
    db.info.setdefault(_CANCELED_SESSION_CLEANUP_KEY, {}).setdefault(transaction, {})[record.id] = (storage_root, revision)


@event.listens_for(Session, "after_commit")
def _canceled_session_commit(db: Session) -> None:
    transaction = db.get_nested_transaction() or db.get_transaction()
    pending = db.info.get(_CANCELED_SESSION_CLEANUP_KEY, {})
    sessions = pending.pop(transaction, {})
    if transaction is not None and transaction.parent is not None:
        if sessions:
            pending.setdefault(transaction.parent, {}).update(sessions)
    else:
        from app.services.adaptive_import.source_cleanup import finish_receipt
        for import_id, (storage_root, revision) in sessions.items():
            finish_receipt(db.get_bind(), import_id, storage_root, revision, remove_session_files)
    if not pending:
        db.info.pop(_CANCELED_SESSION_CLEANUP_KEY, None)


@event.listens_for(Session, "after_transaction_end")
def _canceled_session_transaction_ended(db: Session, transaction) -> None:
    # Successful savepoints transfer to their parent; rollback/close discard
    # pending deletion, preserving the sources of the unchanged database record.
    pending = db.info.get(_CANCELED_SESSION_CLEANUP_KEY, {})
    pending.pop(transaction, None)
    if not pending:
        db.info.pop(_CANCELED_SESSION_CLEANUP_KEY, None)


def _build_initial_groups(db: Session, record: ImportRecord, *, artifacts: list[SourceArtifact] | None = None) -> None:
    artifacts = _groupable_artifacts(record) if artifacts is None else artifacts
    # Only a real Markdown companion is eligible for automatic JSON pairing.
    # A text transcript or HTML page is its own source even with the same stem.
    loose_sources = []
    for artifact in artifacts:
        if (artifact.source_type not in {ARCHIVE_SOURCE_TYPE, ARCHIVE_DOCUMENT_SOURCE_TYPE}
                and (artifact.file_extension or "").casefold() not in {".txt", ".html", ".htm"}):
            loose_sources.append(artifact)
            continue
        db.add(ImportInputGroup(
            import_id=record.id, mode=_mode_for_artifacts([artifact]) or "UNKNOWN",
            artifact_ids=[str(artifact.id)], display_name=artifact.filename,
            grouping_status="RESOLVED", profile_resolution={}, diagnostics=[],
        ))
    artifacts = loose_sources
    json_artifacts = [item for item in artifacts if (item.file_extension or "").casefold() in {".json", ".jsonl", ".gz"}]
    markdown_artifacts = [item for item in artifacts if (item.file_extension or "").casefold() in {".md", ".markdown"}]
    if len(artifacts) == 2 and len(json_artifacts) == 1 and len(markdown_artifacts) == 1:
        db.add(ImportInputGroup(
            import_id=record.id,
            mode="JSON_MARKDOWN",
            artifact_ids=[str(item.id) for item in artifacts],
            display_name=" + ".join(item.filename for item in artifacts),
            grouping_status="RESOLVED",
            profile_resolution={},
            diagnostics=[],
        ))
        db.flush()
        return
    if not json_artifacts or not markdown_artifacts:
        for artifact in artifacts:
            db.add(ImportInputGroup(
                import_id=record.id,
                mode=_mode_for_artifacts([artifact]) or "UNKNOWN",
                artifact_ids=[str(artifact.id)],
                display_name=artifact.filename,
                grouping_status="RESOLVED",
                profile_resolution={},
                diagnostics=[],
            ))
        db.flush()
        return

    buckets: dict[str, list[SourceArtifact]] = defaultdict(list)
    for artifact in artifacts:
        buckets[normalized_stem(artifact.filename)].append(artifact)
    for stem, artifacts in buckets.items():
        mode = _mode_for_artifacts(artifacts)
        resolved = mode == "JSON_MARKDOWN"
        group = ImportInputGroup(
            import_id=record.id,
            mode=mode or "UNKNOWN",
            artifact_ids=[str(artifact.id) for artifact in artifacts],
            display_name=" + ".join(artifact.filename for artifact in artifacts),
            grouping_status="RESOLVED" if resolved else "AMBIGUOUS",
            profile_resolution={},
            diagnostics=[] if resolved else [{
                "code": "GROUP_AMBIGUOUS", "layer": "grouping", "blocking": True,
                "message": f"Files grouped under {stem!r} do not form one unambiguous JSON/Markdown pair.", "action": "open_group_resolver",
            }],
        )
        db.add(group)
    db.flush()


def _resolve_known_families(db: Session, record: ImportRecord) -> None:
    families = {family.id: family for family in record.structure_families
                if family.resolution_status in {"EXACT_MATCH", "COMPATIBLE"}}
    groups = [group for group in ordered_groups(record) if group.family_id in families]
    validated: dict[uuid.UUID, list[dict]] = defaultdict(list)
    for index, group in enumerate(groups, 1):
        family = families[group.family_id]
        try:
            with processing_unit("validation", index, len(groups)):
                if family.matched_profile_key:
                    validation = evaluate_family(record, family, None, family.matched_profile_key,
                        builtin_key=family.matched_profile_key, _groups=[group])["validation"]
                elif family.matched_revision_id:
                    revision = db.get(ImportProfileRevision, family.matched_revision_id)
                    if revision is None:
                        raise AdaptiveImportError("PROFILE_NOT_FOUND", "Matched profile revision is missing.", layer="profile")
                    validation = evaluate_family(record, family, revision.mapping_spec, family.display_name,
                        validation_spec=revision.validation_spec, _groups=[group])["validation"]
                    profile = db.get(ImportProfile, revision.profile_id)
                    if profile:
                        profile.last_used_at = datetime.now(timezone.utc)
                else:
                    continue
                validated[family.id].extend(validation["groups"])
        except UploadLimitError:
            raise
        except (AdaptiveImportError, ValueError) as exc:
            _reraise_unrecoverable_source_error(record, exc)
            diagnostic = exc.diagnostic(group_id=str(group.id)) if isinstance(exc, AdaptiveImportError) else {
                "code": "NORMALIZATION_FAILED", "layer": "normalization", "blocking": True,
                "message": str(exc), "group_id": str(group.id), "action": "repair_mapping",
            }
            validated[family.id].append({"group_id": str(group.id), "valid": False,
                "conversation_count": 0, "message_count": 0, "issues": [diagnostic]})
    for family_id, results in validated.items():
        family = families[family_id]
        family.validation_result = _combined_validation(results)
        if not family.validation_result["valid"]:
            family.resolution_status = "DRIFTED"
            family.match_evidence = {**(family.match_evidence or {}), "handling_class": "MAPPABLE",
                                    "handling_reason": _handling_reason_for_status("DRIFTED")}
            by_group = {item["group_id"]: item for item in results}
            for group in family.groups:
                group.diagnostics = by_group[str(group.id)]["issues"]


def _validate_resolved_family(
    record: ImportRecord,
    family: ImportStructureFamily,
    mapping_spec: dict[str, Any] | None,
    profile_name: str,
    validation_spec: dict[str, Any] | None,
) -> dict[str, Any]:
    result = evaluate_family(record, family, mapping_spec, profile_name, validation_spec=validation_spec, builtin_key=family.matched_profile_key)["validation"]
    if not result["valid"]:
        raise AdaptiveImportError("FAMILY_VALIDATION_FAILED", "Some groups do not satisfy this profile. Check the full-family results.", layer="validation", action="repair_mapping")
    return result


def evaluate_family(record: ImportRecord, family: ImportStructureFamily, mapping_spec: dict | None,
                    profile_name: str, *, validation_spec: dict | None = None,
                    builtin_key: str | None = None, sample_group_id: uuid.UUID | None = None,
                    _groups: list[ImportInputGroup] | None = None) -> dict:
    """One validation authority for recognition, learning, preview and health.

    Normalize every group, retain only bounded preview text, and attribute each
    failure to its own group. A failed selected sample never shows another file.
    """
    groups = []
    family_groups = ordered_groups(record, family.groups if _groups is None else _groups)
    sample_key = str(sample_group_id) if sample_group_id else str(family_groups[0].id) if family_groups else None
    preview = None
    for group in family_groups:
        documents = drafts = sample = None
        try:
            with _document_unit(record, group) as documents:
                drafts = normalize_builtin(builtin_key, documents) if builtin_key else normalize_group(documents, mapping_spec or {}, profile_name)
                if any(document.reader_archive is not None or document.context_manifest is not None for document in documents):
                    drafts = _enrich_archive_drafts(record, group, drafts)
                result = validate_drafts(drafts, validation_spec)
                result["valid"] = result["valid"] and bool(drafts)
                result["issues"] = [{**issue, "group_id": str(group.id)} for issue in result["issues"]]
                if str(group.id) == sample_key and drafts:
                    from itertools import islice
                    sample = drafts[0]
                    preview = {"title": sample.title, "message_count": len(sample.messages), "messages": [
                        {"role": message.role, "content": message.display_text[:2000],
                         "content_truncated": len(message.display_text) > 2000, "timestamp": message.created_at}
                        for message in islice(sample.messages, 12)]}
                documents = drafts = sample = None
        except UploadLimitError:
            raise
        except (AdaptiveImportError, OSError, ValueError) as exc:
            _reraise_unrecoverable_source_error(record, exc)
            diagnostic = exc.diagnostic(group_id=str(group.id)) if isinstance(exc, AdaptiveImportError) else {
                "code": "SOURCE_UNAVAILABLE" if isinstance(exc, OSError) else "NORMALIZATION_FAILED",
                "layer": "normalization", "blocking": True, "group_id": str(group.id),
                "message": "Source is unavailable. Upload the source again." if isinstance(exc, OSError) else "This group could not be normalized with the selected mapping.",
                "action": "replace_source" if isinstance(exc, OSError) else "repair_mapping"}
            result = {"valid": False, "conversation_count": 0, "message_count": 0, "issues": [diagnostic]}
        finally:
            documents = drafts = sample = None
        groups.append({"group_id": str(group.id), **result})
    validation = _combined_validation(groups)
    if _groups is not None:
        validation["verified_on_full_family"] = False
    return {"validation": validation, "sample_group_id": sample_key if preview else None, "preview": preview}


def _combined_validation(groups):
    return {"valid": bool(groups) and all(item["valid"] for item in groups),
        "conversation_count": sum(item["conversation_count"] for item in groups),
        "message_count": sum(item["message_count"] for item in groups),
        "issues": [], "groups": groups, "verified_on_full_family": True}


def check_family_health(db: Session, record: ImportRecord, family: ImportStructureFamily) -> dict:
    _require_session_state(record, RECOVERABLE_SESSION_STATES)
    revision = db.get(ImportProfileRevision, family.matched_revision_id) if family.matched_revision_id else None
    if revision is None and not family.matched_profile_key:
        raise AdaptiveImportError("PROFILE_NOT_FOUND", "Choose a learned or built-in format before checking its health.", layer="profile")
    # The owned session already pins this version. Checking it acquires no grant,
    # and remains available when its public offering is later withdrawn.
    result = evaluate_family(record, family, revision.mapping_spec if revision else None,
        family.display_name, validation_spec=revision.validation_spec if revision else None,
        builtin_key=family.matched_profile_key)["validation"]
    result = {**result, "checked_at": datetime.now(timezone.utc).isoformat(),
        "revision_id": str(revision.id) if revision else None,
        "revision": revision.revision if revision else None, "builtin_key": family.matched_profile_key}
    family.match_evidence = {**(family.match_evidence or {}), "health_check": result}
    return result


def _update_session_state(db: Session, record: ImportRecord) -> None:
    statuses = {family.resolution_status for family in record.structure_families}
    if any(group.grouping_status != "RESOLVED" for group in record.input_groups):
        record.session_state = "NEEDS_GROUPING"
        record.status = "needs_grouping"
        record.phase = "grouping"
        record.progress = 20
    elif statuses <= {"EXACT_MATCH", "COMPATIBLE"} and statuses:
        _prepare_plan(db, record)
    else:
        record.session_state = "RESOLVING"
        record.status = "resolving"
        record.phase = "input_recovery" if "INVALID" in statuses else "profile_resolution"
        record.progress = 45 if "INVALID" in statuses else 55
    record.analysis_summary = _summary(record)
    try:
        receipt = None if (record.draft_summary or {}).get("format_version") == 2 else small_zip_receipt(record)
    except UploadLimitError:
        raise
    except (OSError, ValueError, KeyError):
        receipt = None
    if receipt is not None:
        record.analysis_summary = {
            **record.analysis_summary,
            "small_zip_profile": receipt,
        }


def _prepare_plan(db: Session, record: ImportRecord, *, progress_callback=None) -> None:
    counters = {"conversation_count": 0, "message_count": 0}
    append_books = []
    from app.services.account_storage import ImportEstimate
    from app.services.processing_quotas import capacity_mode
    estimate = ImportEstimate() if capacity_mode() and not (record.analysis_summary or {}).get("append_only") else None

    def iter_drafts():
        families = {family.id: family for family in record.structure_families}
        for index, group in enumerate(ordered_groups(record), 1):
            family = families[group.family_id]
            revision = (
                db.get(ImportProfileRevision, family.matched_revision_id)
                if not family.matched_profile_key and family.matched_revision_id
                else None
            )
            mapping = revision.mapping_spec if revision else family.mapping_draft
            with processing_unit("draft", index, len(record.input_groups)), _document_unit(record, group) as documents:
                drafts = draft = None
                try:
                    drafts = (
                        normalize_builtin(family.matched_profile_key, documents)
                        if family.matched_profile_key
                        else normalize_group(documents, mapping, family.display_name)
                    )
                    drafts = _enrich_archive_drafts(record, group, drafts)
                    result = validate_drafts(drafts, estimate=estimate) if estimate else validate_drafts(drafts)
                    if not result["valid"]:
                        raise AdaptiveImportError("IMPORT_PLAN_INVALID", "The canonical import plan failed validation.", layer="validation")
                    from app.services.adaptive_import.source_preview import save_preview
                    save_preview(record, group, family, drafts, first_conversation=counters["conversation_count"])
                    for group_ordinal, draft in enumerate(drafts):
                        if (record.analysis_summary or {}).get("append_only"):
                            from app.services.adaptive_import.append_choices import write_choices
                            append_books.append(write_choices(record, group, draft, len(append_books), group_ordinal))
                        counters["conversation_count"] += 1
                        counters["message_count"] += len(draft.messages)
                        yield draft
                finally:
                    # No previous unit body may overlap the next source read,
                    # including when the downstream writer fails or closes.
                    documents = drafts = draft = None
            if progress_callback:
                progress_callback(counters["conversation_count"], max(len(record.input_groups), counters["conversation_count"]))

    with indexed_sources(record), closing(iter_drafts()) as drafts:
        attach_import_draft(record, drafts)
    if estimate is not None:
        record.draft_summary = {**record.draft_summary, "storage_preview": estimate.result(db, record.owner_user_id)}
    if append_books:
        record.draft_summary = {**record.draft_summary, "append_choices": append_books}
    record.session_state = "READY"
    record.status = "previewed"
    record.phase = "ready"
    record.progress = 70
    record.total_messages = counters["message_count"]
    record.alignment_status = "normalized"


def rebuild_session_preview(db: Session, record: ImportRecord, *, progress_callback=None) -> None:
    """Rebuild only the derived preview, preserving explicit grouping and mappings."""
    if not record.structure_families or any(
        family.resolution_status not in {"EXACT_MATCH", "COMPATIBLE"} for family in record.structure_families
    ):
        raise AdaptiveImportError("PREVIEW_REBUILD_UNAVAILABLE", "Resolve the saved mappings before rebuilding the preview.", layer="validation")
    if not session_sources_available(record, record.artifacts):
        raise AdaptiveImportError("SOURCE_MISSING", "The saved source files are unavailable.", layer="file")
    _prepare_plan(db, record, progress_callback=progress_callback)


def _analysis_for_family(record: ImportRecord, family: ImportStructureFamily) -> AnalysisResult:
    group = family.groups[0]
    with _document_unit(record, group) as documents:
        analysis = analyze_documents(documents)
    if analysis.signature_digest != family.signature_digest:
        raise AdaptiveImportError("ANALYSIS_CHANGED", "Source analysis changed; reanalyze before saving the mapping.", layer="analysis")
    return analysis


def _group_artifacts(record: ImportRecord, group: ImportInputGroup) -> list[SourceArtifact]:
    artifacts = sources_by_id(record)
    result = []
    for artifact_id in group.artifact_ids:
        artifact = artifacts.get(str(artifact_id))
        if artifact is None:
            raise AdaptiveImportError("SOURCE_MISSING", "An input group references a missing source file.", layer="grouping")
        result.append(artifact)
    return result


@contextmanager
def _document_unit(record: ImportRecord, group: ImportInputGroup):
    artifacts = _group_artifacts(record, group)
    with analysis_unit(record, artifacts), ExitStack() as scratch:
        documents = _group_documents(record, group)
        for index, artifact in enumerate(artifacts):
            if artifact.source_type != "adaptive_source" or not artifact.filename.casefold().endswith((".html", ".htm")):
                continue
            from app.services.adaptive_import.html_transcript import markdown_projection
            from app.services.adaptive_import.memory_budget import streaming_budget

            # Never modify the source, filename or fingerprint. The projection
            # lives through consumption of lazy drafts, including on rollback.
            source = documents[index]
            path = scratch.enter_context(markdown_projection(source.path))
            # Synchronous repairs can still use a v1 writer which requires
            # materialized messages. Match the selected Markdown reader.
            if streaming_budget():
                documents[index] = replace(source, extension=".md", path=path)
            else:
                documents[index] = replace(source, extension=".md", path=None, content=path.read_bytes())
        yield documents


def _group_documents(record: ImportRecord, group: ImportInputGroup) -> list[SourceDocument]:
    result = []
    for artifact in _group_artifacts(record, group):
        failure = (artifact.parsed_summary or {}).get("source_failure")
        if failure:
            raise AdaptiveImportError(failure["code"], failure["message"], layer=failure["layer"],
                                      action="replace_source", details=failure.get("details"))
        path = _source_path(record, artifact)
        extension = (artifact.file_extension or _extension(artifact.filename)).casefold()
        if artifact.source_type == "adaptive_source" and extension == ".txt":
            extension = ".md"
        reader_archive = None
        context_manifest = None
        source_id = (artifact.parsed_summary or {}).get("archive_artifact_id")
        batch_member = artifact.source_type == ARCHIVE_DOCUMENT_SOURCE_TYPE and (
            artifact.parsed_summary or {}
        ).get("archive_kind") == CANJSON_BATCH
        if source_id and not batch_member:
            original = sources_by_id(record).get(str(source_id))
            if original is not None and (original.parsed_summary or {}).get("reader_profile") == "reader-chat-v1":
                reader_archive = _source_path(record, original)
            if original is not None and (original.parsed_summary or {}).get("archive_kind") == "context_package":
                context_manifest = archive_catalog_view(record, original.id)["context_manifest"]
        from app.services.adaptive_import.memory_budget import streaming_budget, streaming_document
        streaming = streaming_budget()
        if (context_manifest is not None or batch_member) and not streaming:
            from app.services.uploads import require_analysis_memory_headroom
            require_analysis_memory_headroom(path.stat().st_size)
        streamed = (
            reader_archive is not None
            or (artifact.source_type == "adaptive_source" and extension in {".html", ".htm"})
            or streaming and (
                context_manifest is not None
                or artifact.source_type == ARCHIVE_DOCUMENT_SOURCE_TYPE
                or streaming_document(artifact)
            )
        )
        result.append(SourceDocument(
            artifact_id=str(artifact.id), filename=artifact.filename, extension=extension,
            content=b"" if streamed else path.read_bytes(), path=path if streamed else None, reader_archive=reader_archive,
            context_manifest=context_manifest, canjson_batch_member=batch_member,
        ))
    return result


def _mode_for_artifacts(artifacts: list[SourceArtifact]) -> str | None:
    json_count = sum((item.file_extension or "").casefold() in {".json", ".jsonl", ".gz"} for item in artifacts)
    markdown_count = sum((item.file_extension or "").casefold() in {".md", ".markdown", ".txt", ".html", ".htm"} for item in artifacts)
    if json_count > 1 or markdown_count > 1 or json_count + markdown_count != len(artifacts):
        return None
    if json_count and markdown_count:
        return "JSON_MARKDOWN"
    if json_count:
        return "JSON"
    if markdown_count:
        return "MARKDOWN"
    return None


def _summary(record: ImportRecord) -> dict[str, Any]:
    from app.services.adaptive_import.source_cleanup import SOURCE_RETENTION_KEY

    statuses = _count_statuses(family.resolution_status for family in record.structure_families)
    return {
        **{k: (record.analysis_summary or {})[k] for k in (
            "extension_device", "extension_decision", "extension_transfer", "bounded_plugin_source",
            "append_only", SOURCE_RETENTION_KEY,
        )
           if k in (record.analysis_summary or {})},
        **({"repair_profile_id": record.analysis_summary["repair_profile_id"]} if (record.analysis_summary or {}).get("repair_profile_id") else {}),
        **({"analysis_task_id": record.analysis_summary["analysis_task_id"]} if (record.analysis_summary or {}).get("analysis_task_id") else {}),
        **({"target_project_id": record.analysis_summary["target_project_id"]} if "target_project_id" in (record.analysis_summary or {}) else {}),
        **({"commit_options": record.analysis_summary["commit_options"]} if (record.analysis_summary or {}).get("commit_options") else {}),
        **({"failure": record.analysis_summary["failure"]} if (record.analysis_summary or {}).get("failure") else {}),
        "admitted_format_revisions": (record.analysis_summary or {}).get("admitted_format_revisions", []),
        **({"source_order": record.analysis_summary["source_order"]} if "source_order" in (record.analysis_summary or {}) else {}),
        "group_count": len(record.input_groups), "family_count": len(record.structure_families),
        "resolution_counts": statuses, "ready": record.session_state == "READY",
    }


def _handling_class_for_status(status: str) -> str:
    if status in {"EXACT_MATCH", "COMPATIBLE"}:
        return "SUPPORTED"
    if status in {"UNKNOWN", "DRIFTED", "AMBIGUOUS"}:
        return "MAPPABLE"
    return "NOT_MAPPABLE"


def _require_mappable_family(family: ImportStructureFamily) -> None:
    handling_class = str(
        (family.match_evidence or {}).get("handling_class")
        or _handling_class_for_status(family.resolution_status)
    )
    if handling_class != "MAPPABLE":
        action = "open_rescue" if handling_class == "NOT_MAPPABLE" else None
        raise AdaptiveImportError(
            "FAMILY_NOT_MAPPABLE",
            "This source cannot be resolved with field mapping.",
            layer="mapping",
            action=action,
        )


def _handling_reason(status: str, analysis: AnalysisResult) -> dict[str, str]:
    return _handling_reason_for_status(status)


def _handling_reason_for_status(status: str) -> dict[str, str]:
    if status in {"EXACT_MATCH", "COMPATIBLE"}:
        return {"code": "SUPPORTED_PROFILE", "title": "已识别的导入格式", "detail": "Chat Reader 已验证该格式，可以直接导入。", "recovery_action": "DIRECT_IMPORT"}
    if status == "DRIFTED":
        return {"code": "PROFILE_DRIFTED", "title": "结构发生变化", "detail": "该格式仍有可解释的消息结构，需要修复映射后才能导入。", "recovery_action": "OPEN_MAPPING"}
    if status == "AMBIGUOUS":
        return {"code": "PROFILE_AMBIGUOUS", "title": "存在多个可能的格式", "detail": "请选择一个已保存格式，或设置一次新的映射。", "recovery_action": "OPEN_MAPPING"}
    return {"code": "UNKNOWN_MESSAGE_FORMAT", "title": "未知但可设置格式", "detail": "已找到可解释的消息边界和正文来源，需要设置一次映射。", "recovery_action": "OPEN_MAPPING"}


def _handling_reason_for_error(error: AdaptiveImportError) -> dict[str, str]:
    details = {
        "NO_MESSAGE_STRUCTURE": ("NO_MESSAGE_BOUNDARY", "没有可靠的消息边界", "当前内容不足以安全分割为 Conversation 消息。", "OPEN_RESCUE"),
        "DOCUMENT_NOT_TRANSCRIPT": ("DOCUMENT_NOT_TRANSCRIPT", "这不是对话记录", "当前文件是说明文档或转换指令，不是可直接分段的 Conversation。", "OPEN_RESCUE"),
        "MARKDOWN_EMPTY": ("EMPTY_SOURCE", "文件没有可导入内容", "文件为空，无法建立 Conversation。", "OPEN_RESCUE"),
        "SOURCE_UNSUPPORTED": ("UNSUPPORTED_SOURCE_TYPE", "文件类型不属于标准导入格式", "当前文件类型没有可用的确定性解析器。", "OPEN_RESCUE"),
        "JSON_INVALID": ("INVALID_JSON", "JSON 无法解析", "语法或编码错误无法通过字段映射解决。", "OPEN_RESCUE"),
        "MARKDOWN_ENCODING_INVALID": ("INVALID_ENCODING", "文本编码无法读取", "请先转换为 UTF-8 文本，或使用 Conversation Rescue。", "OPEN_RESCUE"),
        "HTML_TRANSCRIPT_INVALID": ("INVALID_HTML", "无法分析的正文", "", "OPEN_RESCUE"),
    }
    code, title, detail, action = details.get(error.code, ("NOT_MAPPABLE", "暂不可映射", "当前结构不足以安全生成 Conversation。", "OPEN_RESCUE"))
    return {"code": code, "title": title, "detail": detail, "recovery_action": action}


def _clear_import_plan(record: ImportRecord) -> None:
    record.draft_storage_uri = None
    record.draft_sha256 = None
    record.draft_summary = {}
    record.draft_expires_at = None
    record.total_messages = 0


def _refresh_source_fingerprint(record: ImportRecord) -> None:
    record.source_fingerprint = ",".join(
        sorted(
            artifact.sha256
            for artifact in record.artifacts
            if artifact.source_type != ARCHIVE_DOCUMENT_SOURCE_TYPE
        )
    )


def _groupable_artifacts(record: ImportRecord) -> list[SourceArtifact]:
    return [
        artifact
        for artifact in ordered_artifacts(record)
        if artifact.source_type != ARCHIVE_SOURCE_TYPE or (artifact.parsed_summary or {}).get("source_failure")
    ]


def _family_is_dedicated_archive(
    record: ImportRecord,
    groups: list[ImportInputGroup],
) -> bool:
    artifacts = sources_by_id(record)
    if not groups:
        return False
    for group in groups:
        group_artifacts = [artifacts.get(str(item)) for item in group.artifact_ids]
        if len(group_artifacts) != 1 or group_artifacts[0] is None:
            return False
        artifact = group_artifacts[0]
        if (
            artifact.source_type != ARCHIVE_DOCUMENT_SOURCE_TYPE
            or (artifact.parsed_summary or {}).get("archive_kind") != "conversation_export"
        ):
            return False
    return True


def _enrich_archive_drafts(
    record: ImportRecord,
    group: ImportInputGroup,
    drafts: list[CanonicalDraftConversation],
) -> list[CanonicalDraftConversation]:
    artifacts = sources_by_id(record)
    source = next(
        (
            artifacts.get(str(artifact_id))
            for artifact_id in group.artifact_ids
            if artifacts.get(str(artifact_id)) is not None
            and artifacts[str(artifact_id)].source_type == ARCHIVE_DOCUMENT_SOURCE_TYPE
        ),
        None,
    )
    if source is None or (source.parsed_summary or {}).get("archive_kind") == CANJSON_BATCH:
        # Pure CanJSON has no ZIP media to bind. Preserve the validated stream
        # and its message/version identities exactly as with loose JSONL.
        return drafts

    from app.services.adaptive_import.reader_package import indexed_draft, require
    source_archive = (source.parsed_summary or {}).get("archive_artifact_id")
    if source_archive:
        catalog = archive_catalog_view(record, uuid.UUID(str(source_archive)))
        if catalog.get("archive_kind") == "context_package":
            from app.services.adaptive_import.context_archive import enrich_draft, require as context_require
            context_require(len(drafts) == 1)
            return [enrich_draft(drafts[0], catalog)]
        if catalog.get("reader_profile"):
            require(len(drafts) == 1)
            drafts = [indexed_draft(record, source, drafts[0], catalog)]

    result: list[CanonicalDraftConversation] = []
    for draft_index, draft in enumerate(drafts):
        if draft.stream_records is not None:
            from app.services.adaptive_import.stream_enrichment import enrich_stream
            result.append(enrich_stream(record, source, draft, draft_index))
            continue
        from app.services.adaptive_import.memory_budget import (
            MAX_BLOCKS, MAX_MESSAGES, checkpoint, enforce_limit,
        )
        enforce_limit(len(drafts), 1)
        enforce_limit(len(draft.messages), MAX_MESSAGES)
        checkpoint()
        attachment_records = archive_enrichment_for_artifact(record, source)
        messages: list[CanonicalDraftMessage] = []
        refs: list[dict[str, Any]] = []
        member_id = str((source.parsed_summary or {}).get("archive_member_id") or source.id)
        owned_ids = {str(item["id"]) for item in attachment_records}
        total_blocks = 0
        for message_index, message in enumerate(draft.messages):
            source_message_id = message.source_message_id or f"archive:{member_id}:message:{message_index + 1}"
            source_version_id = message.source_current_version_id or f"{source_message_id}:version:1"
            messages.append(replace(
                message,
                source_message_id=source_message_id,
                source_current_version_id=source_version_id,
            ))
            blocks = build_basic_render_blocks(message.display_text)
            total_blocks += len(blocks)
            enforce_limit(total_blocks, MAX_BLOCKS)
            checkpoint()
            per_block_counts: dict[tuple[int, str], int] = defaultdict(int)
            block_occurrences: list[tuple[int, str, bool]] = []
            for block_index, block in enumerate(blocks):
                if block.block_type == "code":
                    continue
                block_attachment_id = str(block.data.get("attachmentId") or "")
                if block_attachment_id in owned_ids:
                    block_occurrences.append((block_index, block_attachment_id, block.block_type == "image"))
                    continue
                block_text = str(block.data.get("text") or block.data.get("title") or "")
                for reference in archive_reference_matches(block_text):
                    target = reference.group("target")
                    source_id = target.removeprefix("cr-asset://")
                    if target == source_id or source_id not in owned_ids:
                        continue
                    image = reference.group("prefix").startswith("![") or reference.group("prefix").lower().startswith("src")
                    block_occurrences.append((block_index, source_id, image))
            for display_order, (block_index, attachment_source_id, image) in enumerate(block_occurrences):
                key = (block_index if block_index is not None else -1, attachment_source_id)
                occurrence_index = per_block_counts[key]
                per_block_counts[key] += 1
                refs.append({
                    "record_type": "attachment_ref",
                    "attachment_id": attachment_source_id,
                    "message_id": source_message_id,
                    "message_version_id": source_version_id,
                    "occurrence_key": f"{member_id}:{message_index}:{block_index}:{attachment_source_id}:{occurrence_index}",
                    "placement": "inline",
                    "relation_type": "inline" if image else "file",
                    "display_order": display_order,
                    "block_index": block_index,
                    "display_mode": "inline" if image else "card",
                })
        warnings = list(draft.warnings)
        archive_id = (source.parsed_summary or {}).get("archive_artifact_id")
        if archive_id:
            catalog = archive_catalog_view(record, uuid.UUID(str(archive_id)))
            warnings.extend(
                str(item.get("message"))
                for item in catalog.get("issues") or []
                if isinstance(item, dict)
                and str(item.get("severity") or "").casefold() == "warning"
                and item.get("message")
            )
        result.append(replace(
            draft,
            source_type="adaptive_archive",
            source_profile="conversation-zip-markdown-v1",
            messages=messages,
            warnings=warnings,
            attachments=[*draft.attachments, *attachment_records, *refs],
            source_refs=[
                *draft.source_refs,
                *[
                    {
                        "message_id": message.source_message_id,
                        "source_message_id": message.source_message_id,
                        "source_index": index,
                        "source_type": "adaptive_archive",
                        "source_profile": "conversation-zip-markdown-v1",
                        "source_metadata": {
                            "archive_member_id": member_id,
                            "conversation_index": draft_index,
                        },
                    }
                    for index, message in enumerate(messages)
                ],
            ],
        ))
    return result


def _session_root(import_id: uuid.UUID) -> Path:
    root = Path(get_settings().import_storage_dir).resolve()
    session_root = (root / str(import_id)).resolve()
    if session_root.parent != root or session_root.name != str(import_id):
        raise AdaptiveImportError("SOURCE_PATH_INVALID", "The import session storage path is invalid.", layer="file")
    return session_root


def _source_path(record: ImportRecord, artifact: SourceArtifact) -> Path:
    path = _source_location(record, artifact)
    if not path.is_file():
        raise AdaptiveImportError("SOURCE_MISSING", "A source file is missing from import storage.", layer="file")
    return path


def _source_location(record: ImportRecord, artifact: SourceArtifact) -> Path:
    session_root = _session_root(record.id)
    path = (session_root / artifact.safe_filename).resolve()
    if not path.is_relative_to(session_root):
        raise AdaptiveImportError("SOURCE_MISSING", "A source file is missing from import storage.", layer="file")
    return path


def session_sources_available(record: ImportRecord, artifacts: list[SourceArtifact]) -> bool:
    """Cheap existence check only; reopening still validates every source."""
    if not artifacts:
        return False
    try:
        return all(_source_path(record, artifact).is_file() for artifact in artifacts)
    except (AdaptiveImportError, OSError):
        return False


def session_recovery_status(record: ImportRecord, artifacts=None, *, native=None) -> dict[str, Any]:
    from app.services.adaptive_import.reentry import (
        NATIVE, native_sources, native_status, recovery_mode, retained_expired, retained_wait,
    )

    mode = recovery_mode(record)
    if record.source_profile == NATIVE:
        if native is None:
            native = native_sources(object_session(record), [record])
        available, draft = native_status(record, native)
        return {
            "recovery_mode": mode, "source_available": available,
            "source_status": "available" if available else "missing",
            "draft_status": draft, "can_import": False,
            "allowed_actions": (["resume"] if draft == "ready" else [])
            + (["discard"] if record.status in {"previewed", "failed"} else []),
        }
    sources = session_sources_available(record, record.artifacts if artifacts is None else artifacts)
    expiry = record.draft_expires_at
    if expiry is not None and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    draft_status = "missing"
    if expiry is not None and expiry <= datetime.now(timezone.utc):
        draft_status = "expired"
    elif record.draft_storage_uri:
        try:
            root = Path(get_settings().import_storage_dir).resolve()
            stored = Path(record.draft_storage_uri)
            path = stored.resolve() if stored.is_absolute() else (root / stored).resolve()
            if path.is_relative_to(root) and path.is_file() and record.draft_sha256:
                draft_status = "ready"
        except (OSError, ValueError):
            pass
    unfinished = record.session_state in {"READY", "RESOLVING", "NEEDS_GROUPING", "FAILED", "COLLECTING", "ANALYZING", "PAUSED"}
    if record.status == "cancelled" and record.session_state == "READY":
        if retained_expired(record):
            draft_status = "expired"
        elif not retained_wait(record):
            draft_status = "missing"
    # An explicit repair must also be available for a corrupt/missing sidecar.
    # Listing a batch never reads or rebuilds the sidecar/ZIP.
    can_rebuild = sources and record.session_state in {"READY", "FAILED"} and bool(record.structure_families) and all(
        family.resolution_status in {"EXACT_MATCH", "COMPATIBLE"} for family in record.structure_families
    )
    return {
        "recovery_mode": mode,
        "source_available": sources, "source_status": "available" if sources else "missing",
        "draft_status": draft_status,
        "can_import": mode == "standard" and sources and record.session_state == "READY" and draft_status == "ready",
        "allowed_actions": (["resume", "view_sources"] if unfinished else []) + (["rebuild_preview"] if can_rebuild else [])
        + (["stop_retain"] if record.session_state in {"COLLECTING", "ANALYZING"} else [])
        + (["discard"] if unfinished and record.status not in {"queued", "processing", "committed"} and record.committed_at is None and record.conversation_id is None else []),
    }


def _remove_source_path(path: Path) -> None:
    root = Path(get_settings().import_storage_dir).resolve()
    resolved = path.resolve()
    if resolved.is_relative_to(root) and resolved.parent.parent == root:
        resolved.unlink(missing_ok=True)


def remove_source_paths(paths: list[Path]) -> None:
    for path in paths:
        _remove_source_path(path)


def _count_statuses(values) -> dict[str, int]:
    result: dict[str, int] = {}
    for value in values:
        result[value] = result.get(value, 0) + 1
    return result


def _require_session_state(record: ImportRecord, allowed: set[str]) -> None:
    if record.session_state not in allowed:
        expected = ", ".join(sorted(allowed))
        raise AdaptiveImportError(
            "SESSION_STATE_INVALID",
            f"This operation requires import session state {expected}; current state is {record.session_state}.",
            layer="session",
        )


def _unknown_name(mode: str) -> str:
    return {"JSON": "Unknown JSON format", "MARKDOWN": "Unknown Markdown format", "JSON_MARKDOWN": "Unknown JSON + Markdown format"}.get(mode, "Unknown format")


def _extension(filename: str) -> str:
    lower = filename.casefold()
    if lower.endswith(".canonical.jsonl.gz"):
        return ".gz"
    if lower.endswith(".canonical.jsonl"):
        return ".jsonl"
    return Path(lower).suffix


def remove_session_files(import_id: uuid.UUID, *, storage_root: Path | None = None) -> None:
    from app.services.adaptive_import.source_cleanup import SourceCleanupBlocked
    try:
        identity = str(uuid.UUID(str(import_id)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise SourceCleanupBlocked() from exc
    if identity != str(import_id):
        raise SourceCleanupBlocked()
    root = (storage_root or Path(get_settings().import_storage_dir)).resolve()
    if not root.is_dir():
        # Creation can fail before even staging its first source. That local
        # rollback has no durable disposal receipt to confirm.
        if storage_root is None:
            return
        raise SourceCleanupBlocked()
    target = root / identity
    try:
        metadata = target.lstat()
    except FileNotFoundError:
        return
    if (not stat.S_ISDIR(metadata.st_mode) or target.is_symlink()
            or getattr(metadata, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            or target.resolve() != target):
        raise SourceCleanupBlocked()
    # shutil.rmtree does not follow child symlinks/junctions. In particular,
    # never resolve a root symlink first and silently claim it was removed.
    shutil.rmtree(target)
