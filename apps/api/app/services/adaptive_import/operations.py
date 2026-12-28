"""Reuse the existing owned analysis job for potentially expensive ZIP edits."""
import re
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from app.services.adaptive_import.contracts import AdaptiveImportError


def __getattr__(name: str):
    # These compatibility exports belong to API queuing, not worker admission.
    if name in {"HTTPException", "jsonable_encoder", "JSONResponse"}:
        from fastapi import HTTPException
        from fastapi.encoders import jsonable_encoder
        from fastapi.responses import JSONResponse

        globals().update(HTTPException=HTTPException, jsonable_encoder=jsonable_encoder,
                         JSONResponse=JSONResponse)
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def queue_operation(db, record, operation, arguments=None):
    from fastapi import HTTPException
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse
    from app.services.adaptive_import.service import (
        RECOVERABLE_SESSION_STATES, SOURCE_REPAIR_STATES, _require_session_state, queue_session_analysis, session_payload,
    )
    try:
        _require_session_state(record, SOURCE_REPAIR_STATES if operation in {"replace", "exclude_source"} else RECOVERABLE_SESSION_STATES)
    except AdaptiveImportError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    previous = record.session_state
    job = queue_session_analysis(db, record)
    job.payload = {**job.payload, "operation": operation, "arguments": arguments or {},
                   "previous_state": previous, "source_fingerprint": record.source_fingerprint}
    db.commit()
    db.refresh(record)
    return JSONResponse(jsonable_encoder({**session_payload(record), "operation_task_id": str(job.id)}), status_code=202)


def prospective_record(record, payload):
    """Admission sees replacement bytes, never the old ZIP's qualification."""
    if payload.get("operation") == "exclude_source":
        removed = payload["arguments"]["artifact_id"]
        return SimpleNamespace(id=record.id, artifacts=[
            item for item in record.artifacts if str(item.id) != removed and not (
                item.source_type == "adaptive_archive_document"
                and str((item.parsed_summary or {}).get("archive_artifact_id")) == removed
            )
        ], draft_summary={})
    if payload.get("operation") != "replace":
        return record
    arguments = payload["arguments"]
    replacement = arguments["stored"]
    originals = [item for item in record.artifacts
                 if item.source_type != "adaptive_archive_document" and str(item.id) != arguments["artifact_id"]]
    source_type = "adaptive_archive" if Path(arguments["filename"]).suffix.casefold() == ".zip" else "adaptive_source"
    source = SimpleNamespace(source_type=source_type, byte_size=replacement["byte_size"],
                             filename=arguments["filename"],
                             safe_filename=replacement["safe_filename"],
                             file_extension=Path(arguments["filename"]).suffix.casefold())
    return SimpleNamespace(id=record.id, artifacts=[*originals, source], draft_summary={})


@contextmanager
def operation_admission(db, record, payload):
    from app.services.adaptive_import.memory_budget import sequential_analysis_admission
    candidate = prospective_record(record, payload)
    with sequential_analysis_admission(
        db, candidate,
        archive_changes=payload.get("arguments") if payload.get("operation") == "classification" else None,
    ):
        yield


def execute_operation(db, record, payload):
    from app.services.adaptive_import import service
    from app.services.adaptive_import.archive_sources import archive_file_recovery
    from app.services.storage.local_storage import StoredFile
    from app.services.adaptive_import.bounded_io import file_hash
    operation = payload["operation"]
    arguments = payload.get("arguments") or {}
    if record.source_fingerprint != payload.get("source_fingerprint"):
        raise AdaptiveImportError("ANALYSIS_CHANGED", "Source changed; refresh the import session.", layer="analysis")
    record.session_state = payload["previous_state"]
    family = next((item for item in record.structure_families if str(item.id) == arguments.get("family_id")), None)
    artifact = next((item for item in record.artifacts if str(item.id) == arguments.get("artifact_id")), None)
    superseded = []
    old_catalog = (artifact.parsed_summary or {}).get("catalog_file") if artifact is not None else None
    with archive_file_recovery(record):
        if operation == "replace":
            if artifact is None:
                raise AdaptiveImportError("SOURCE_MISSING", "Source artifact is unavailable.", layer="file")
            stored = StoredFile(**arguments["stored"])
            path = (service._session_root(record.id) / stored.safe_filename).resolve()
            if path.parent != service._session_root(record.id) or file_hash(path) != arguments["sha256"]:
                raise AdaptiveImportError("SOURCE_MISSING", "Replacement source is unavailable.", layer="file")
            # The worker admitted the prospective source set, not the old ZIP.
            superseded, _ = service.replace_session_artifact(
                db, record, artifact, filename=arguments["filename"], stored_source=(stored, arguments["sha256"]),
            )
        elif operation == "exclude_source":
            if artifact is None:
                raise AdaptiveImportError("SOURCE_MISSING", "Source artifact is unavailable.", layer="file")
            service.exclude_session_source(db, record, artifact)
        elif operation == "classification":
            if artifact is None:
                raise AdaptiveImportError("SOURCE_MISSING", "Source artifact is unavailable.", layer="file")
            superseded = service.reclassify_archive(
                db, record, artifact, expected_version=arguments["expected_version"],
                changes=arguments["changes"], reference_changes=arguments.get("reference_changes"),
            )
        elif operation == "groups":
            service.resolve_grouping(db, record, arguments["groups"])
        elif operation == "exclude":
            group = next((item for item in record.input_groups if str(item.id) == arguments["group_id"]), None)
            if group is None:
                raise AdaptiveImportError("SOURCE_MISSING", "Source group is unavailable.", layer="grouping")
            superseded = service.remove_input_group(db, record, group)
        elif operation == "reanalyze":
            service.reanalyze_session(db, record)
        else:
            if family is None:
                raise AdaptiveImportError("PROFILE_NOT_FOUND", "The import family is unavailable.", layer="profile")
            if operation == "mapping":
                service.verify_family_mapping(db, record, family, mapping_spec=arguments["mapping_spec"],
                                              profile_name=arguments["profile_name"])
            elif operation == "profile":
                service.select_profile_revision(db, record, family, uuid.UUID(arguments["revision_id"]))
            elif operation == "health":
                result = service.check_family_health(db, record, family)
                _restore_read_state(record)
                return result
            elif operation == "preview":
                result = service.preview_family_mapping(
                    record, family, mapping_spec=arguments["mapping_spec"], profile_name=arguments["profile_name"],
                    sample_group_id=uuid.UUID(arguments["sample_group_id"]) if arguments.get("sample_group_id") else None)
                _restore_read_state(record)
                return result
            else:
                raise ValueError("Unknown import operation.")
        if (operation in {"classification", "replace"} and isinstance(old_catalog, str)
                and re.fullmatch(rf"archive-{artifact.id}-[0-9a-f]{{32}}\.json", old_catalog)):
            superseded.append(service._session_root(record.id) / old_catalog)
        if superseded:
            # A stop or failed publication must leave the entire previous
            # generation usable, including files reused by another artifact.
            live = {item.safe_filename for item in record.artifacts}
            live.update((item.parsed_summary or {}).get("catalog_file") for item in record.artifacts)
            service._schedule_source_cleanup(db, record, [path for path in superseded if path.name not in live])
    return None


def cleanup_failed_replacement(db, payload, *, owner_user_id) -> None:
    """Remove a queued replacement only when it is still an unreferenced staged file."""
    if payload.get("operation") != "replace":
        return
    arguments = payload.get("arguments") or {}
    stored = arguments.get("stored") or {}
    filename = stored.get("safe_filename")
    expected_digest = arguments.get("sha256")
    try:
        import_id = uuid.UUID(str(payload.get("import_id")))
    except (TypeError, ValueError):
        return
    if not isinstance(filename, str) or Path(filename).name != filename:
        return
    if not isinstance(expected_digest, str) or len(expected_digest) != 64:
        return

    from app.models.import_record import ImportRecord
    from app.models.source_artifact import SourceArtifact
    from app.services.adaptive_import.bounded_io import file_hash

    record = db.get(ImportRecord, import_id)
    if record is None or record.owner_user_id != owner_user_id:
        return
    referenced = db.query(SourceArtifact.id).filter(
        SourceArtifact.import_id == import_id,
        SourceArtifact.safe_filename == filename,
    ).first()
    if referenced is not None:
        return

    from app.services.adaptive_import import service

    root = service._session_root(import_id).resolve()
    path = root / filename
    if path.is_symlink() or path.resolve(strict=False).parent != root or not path.is_file():
        return
    if file_hash(path) != expected_digest:
        return
    path.unlink()


def _restore_read_state(record):
    record.status = "previewed" if record.session_state == "READY" else "resolving"
    record.phase = "ready" if record.session_state == "READY" else "profile_resolution"
