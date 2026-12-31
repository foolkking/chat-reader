from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable
from urllib.parse import unquote, urlsplit

from sqlalchemy.orm import Session

from app.services.processing_quotas import get_settings, processing_quota
from app.models.import_record import ImportRecord
from app.models.source_artifact import SourceArtifact
from app.schemas.source_profile import SourceProfile
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.storage.local_storage import save_import_file, save_import_file_stream
from app.services.adaptive_import.context_parts import open_archive


CATALOG_VERSION = 1
MAX_REFERENCE_EXAMPLES = 20
ARCHIVE_SOURCE_TYPE = "adaptive_archive"
ARCHIVE_DOCUMENT_SOURCE_TYPE = "adaptive_archive_document"
CANJSON_BATCH = "canjson_batch"
_MARKDOWN_EXTENSIONS = {".md", ".markdown"}
_REFERENCE_RE = re.compile(
    r"""(?P<prefix>!?\[[^\]\r\n]*\]\(\s*|^\s*\[[^\]\r\n]+\]:\s*|(?:src|href)\s*=\s*["'])
        (?P<target>[^"'\s)>]+)
        (?P<suffix>\s*(?:["'][^"']*["'])?\s*\)|(?:\s+["'(].*)?$|["'])""",
    re.IGNORECASE | re.MULTILINE | re.VERBOSE,
)
_ROLE_HEADING_RE = re.compile(
    r"^ {0,3}#{2}[ \t]+(?:[*_]{0,3})?(?:我|用户|user|human|chatgpt|assistant|助手)(?:[*_]{0,3})?(?:\s|$)",
    re.IGNORECASE,
)


def prepare_archive_sources(db: Session, record: ImportRecord) -> list[Path]:
    """Inspect newly staged ZIPs and materialize their selected documents.

    The returned paths belong to superseded derived sources. Callers that
    replace/reclassify an already analyzed archive remove them only after the
    database transaction commits.
    """

    stale_paths: list[Path] = []
    from app.services.adaptive_import.ordering import ordered_artifacts
    from app.services.adaptive_import.memory_budget import analysis_unit, processing_unit
    archives = [artifact for artifact in ordered_artifacts(record) if artifact.source_type == ARCHIVE_SOURCE_TYPE]
    from app.services.adaptive_import.context_parts import bind_parts
    bind_parts(record, archives)
    original_count = sum(artifact.source_type != ARCHIVE_DOCUMENT_SOURCE_TYPE for artifact in record.artifacts)
    for index, artifact in enumerate(archives, 1):
        summary = artifact.parsed_summary or {}
        if summary.get("context_part_of"):
            continue
        if summary.get("archive_catalog_version") == CATALOG_VERSION:
            continue
        try:
            with processing_unit("archives", index, len(archives)), analysis_unit(record, [artifact]):
                catalog = inspect_archive(record, artifact)
                _require_importable_catalog(catalog)
                stale_paths.extend(_replace_materialized_documents(db, record, artifact, catalog))
                _write_catalog(record.id, artifact.id, catalog)
                artifact.parsed_summary = {**_artifact_summary(catalog), "source_revision": int(summary.get("source_revision") or 0),
                    **({"context_parts": summary["context_parts"]} if summary.get("context_parts") else {})}
                del catalog
        except AdaptiveImportError as exc:
            # Isolate an unreadable *independent* source as a blocking unit.
            # Never downgrade integrity, scanner, filesystem, resource or
            # unsafe-member failures, nor publish a usable partial ZIP.
            if original_count <= 1 or exc.code not in {
                "ZIP_INVALID", "ZIP_MARKDOWN_REQUIRED", "MARKDOWN_ENCODING_INVALID",
            }:
                raise
            artifact.parsed_summary = {
                "source_failure": exc.diagnostic(),
                "classification_version": int(summary.get("classification_version") or 0),
                "source_revision": int(summary.get("source_revision") or 0),
            }
    db.flush()
    db.expire(record, ["artifacts"])
    return stale_paths


def inspect_archive(record: ImportRecord, artifact: SourceArtifact) -> dict[str, Any]:
    archive_path = _artifact_path(record, artifact)
    from app.services.adaptive_import.memory_budget import streaming_budget, preflight_directory, validate_catalog_budget
    if streaming_budget():
        with archive_path.open("rb") as source:
            preflight_directory(source)
    try:
        archive = open_archive(record, artifact)
    except (OSError, zipfile.BadZipFile) as exc:
        raise AdaptiveImportError("ZIP_INVALID", "The ZIP file is damaged or unsupported.", layer="archive") from exc

    with archive:
        infos, wrapper = _validated_members(archive, record=record)
        # _validated_members already checked canonical file names. Reuse
        # those strings for a root archive instead of allocating a second set.
        effective = {(_effective_path(info.filename, wrapper) if wrapper else info.filename): info
                     for info in infos if not info.is_dir()}
        del infos
        from app.services.adaptive_import.context_archive import candidate, declares_context, inspect_context
        if candidate(effective, getattr(artifact, "filename", artifact.safe_filename)) or declares_context(archive, effective):
            return inspect_context(archive, effective, artifact, wrapper, archive_path=archive_path)
        batch_paths = _canjson_batch_paths(effective)
        lowered = {key: path for path in effective if (key := path.casefold()) in {"conversation.md", "manifest.json"}}
        primary_path = lowered.get("conversation.md")
        manifest_path = lowered.get("manifest.json")
        manifest = _read_manifest(archive, effective[manifest_path]) if primary_path and manifest_path else None
        dedicated = bool(primary_path and manifest_path and _is_exporter_manifest(manifest))
        archive_kind = CANJSON_BATCH if batch_paths else "conversation_export" if dedicated else "markdown_zip"
        from app.services.adaptive_import.reader_package import PROFILE, INDEX, package_header, require
        reader_profile = (manifest or {}).get("version") == PROFILE
        if reader_profile:
            require(dedicated and not wrapper and INDEX in effective)
            package_header(archive)

        manifest_assets: dict[str, dict[str, Any]] = {}
        invalid_manifest_asset_count = 0
        manifest_messages = 0
        if manifest:
            raw_messages = manifest.get("messages")
            manifest_messages = int(manifest.get("message_count", len(raw_messages) if isinstance(raw_messages, list) else 0))
            for item in manifest.get("assets") or []:
                if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                    continue
                normalized = _effective_reference_path(item["path"], wrapper)
                if normalized:
                    manifest_assets[normalized] = item
                else:
                    invalid_manifest_asset_count += 1
            del raw_messages
        del manifest

        members: list[dict[str, Any]] = []
        by_path: dict[str, dict[str, Any]] = {}
        for path in batch_paths or sorted(effective):
            info = effective.pop(path)
            extension = Path(path).suffix.casefold()
            member_id = str(uuid.uuid5(artifact.id, path))
            metadata = manifest_assets.pop(path, None)
            member = {
                "member_id": member_id,
                "path": path,
                "zip_path": info.filename,
                "extension": extension,
                "byte_size": info.file_size,
                "compressed_size": info.compress_size,
                "crc": info.CRC,
                "kind": "canjson" if batch_paths else "markdown" if extension in _MARKDOWN_EXTENSIONS else "file",
                "use": "excluded",
                "classification_explicit": False,
                "references_inspected": False,
                "owner_document_ids": [],
                "referenced_by": [],
                "reference_count": 0,
                "manifest_kind": str(metadata.get("kind"))[:80] if metadata and metadata.get("kind") else None,
                "width": _positive_int(metadata.get("width")) if metadata else None,
                "height": _positive_int(metadata.get("height")) if metadata else None,
            }
            if dedicated and metadata is not None and path != primary_path and path.casefold() != "manifest.json":
                member["use"] = "attachment"
            members.append(member)
            by_path[path] = member
        del effective

        documents = members if batch_paths else [by_path[path] for path in _conversation_document_paths(by_path)]
        if not documents:
            raise AdaptiveImportError(
                "ZIP_MARKDOWN_REQUIRED",
                "Choose a Markdown ZIP, a Context package or an intact Reader batch export.",
                layer="archive",
            )

        if dedicated:
            for member in members:
                if member["path"] == primary_path:
                    member["use"] = "conversation"
                elif member["use"] == "attachment":
                    member["owner_document_ids"] = [by_path[primary_path]["member_id"]]
            documents = [by_path[primary_path]]
        else:
            for member in documents:
                member["use"] = "conversation"

        catalog = {
            "version": CATALOG_VERSION,
            "source_sha256": getattr(artifact, "sha256", None),
            "artifact_id": str(artifact.id),
            "archive_kind": archive_kind,
            **({"reader_profile": PROFILE} if reader_profile else {}),
            "wrapper_prefix": wrapper,
            "classification_version": int((getattr(artifact, "parsed_summary", None) or {}).get("classification_version") or 0) + 1,
            "materialization_token": uuid.uuid4().hex,
            "members": members,
            "issues": [],
            "manifest_message_count": manifest_messages,
            "unresolved_references": [],
        }
        missing_manifest_assets = sorted(manifest_assets)
        del manifest_assets
        if dedicated:
            for path in missing_manifest_assets:
                _catalog_missing_member(catalog, by_path, path)["owner_document_ids"] = [by_path[primary_path]["member_id"]]
        # JSON strings (including Markdown examples) are not ZIP resource links.
        if batch_paths:
            _refresh_catalog_summary(catalog)
            validate_catalog_budget(catalog)
            return catalog
        visible_messages, missing_references = _inspect_document_references(
            record, archive, documents, catalog, by_path, primary_path=primary_path if dedicated else None,
        )

        issues: list[dict[str, Any]] = []
        if dedicated and manifest_messages:
            if visible_messages and visible_messages != manifest_messages:
                issues.append({
                    "code": "MANIFEST_MESSAGE_COUNT_MISMATCH",
                    "severity": "warning",
                    "message": (
                        f"The manifest lists {manifest_messages} message references, while the Markdown "
                        f"contains {visible_messages} visible message boundaries. Markdown boundaries will be used."
                    ),
                })
        if missing_manifest_assets:
            issues.append({
                "code": "MANIFEST_ASSET_MISSING",
                "severity": "warning",
                "message": f"The manifest references {len(missing_manifest_assets)} missing archive resources.",
            })
        if invalid_manifest_asset_count:
            issues.append({
                "code": "MANIFEST_ASSET_PATH_INVALID",
                "severity": "error",
                "message": f"The manifest contains {invalid_manifest_asset_count} unsafe asset paths.",
            })
        if missing_references:
            issues.append({
                "code": "MARKDOWN_RESOURCE_MISSING",
                "severity": "warning",
                "message": f"Markdown references {len(missing_references)} missing relative resources.",
            })

        catalog["issues"] = issues
        _refresh_catalog_summary(catalog)
        validate_catalog_budget(catalog)
        return catalog


def archive_catalog(record: ImportRecord, artifact_id: uuid.UUID) -> dict[str, Any]:
    """Mutable JSON snapshot for classification edits and rollback of legacy catalogs."""
    catalog = archive_catalog_view(record, artifact_id)
    catalog["members"] = list(catalog["members"])
    catalog["unresolved_references"] = list(catalog.get("unresolved_references", []))
    return catalog


def archive_catalog_view(record: ImportRecord, artifact_id: uuid.UUID) -> dict[str, Any]:
    artifact = next(
        (item for item in record.artifacts if item.id == artifact_id and item.source_type == ARCHIVE_SOURCE_TYPE),
        None,
    )
    if artifact is None:
        raise AdaptiveImportError("ARCHIVE_NOT_FOUND", "The ZIP source was not found.", layer="archive")
    return _read_catalog(record.id, artifact.id, (artifact.parsed_summary or {}).get("catalog_file"))


def restore_archive_catalog(import_id: uuid.UUID, artifact_id: uuid.UUID, catalog: dict[str, Any]) -> None:
    """Restore the last known catalog after a database-side failure.

    The catalog is a derived preview, not canonical data.  Keeping the old
    snapshot on disk when a classification transaction rolls back prevents a
    later preview request from presenting choices that the database did not
    accept.
    """

    _write_catalog(import_id, artifact_id, catalog)


def update_archive_classification(
    db: Session,
    record: ImportRecord,
    artifact: SourceArtifact,
    *,
    expected_version: int,
    changes: list[dict[str, Any]],
    reference_changes: list[dict[str, Any]] | None = None,
) -> list[Path]:
    catalog = archive_catalog(record, artifact.id)
    if catalog.get("archive_kind") == "context_package":
        raise AdaptiveImportError("CONTEXT_CLASSIFICATION_FIXED",
            "Context 包按清单恢复，不将批注、Current 或附件改作对话正文。", layer="archive")
    if catalog.get("archive_kind") == CANJSON_BATCH:
        raise AdaptiveImportError("CANJSON_BATCH_CLASSIFICATION_FIXED",
            "Each file in a Reader batch export is a separate conversation.", layer="archive")
    if int(catalog.get("classification_version") or 0) != expected_version:
        raise AdaptiveImportError(
            "ARCHIVE_CLASSIFICATION_STALE",
            "The ZIP preview changed. Refresh it before saving classifications.",
            layer="archive",
        )
    if reference_changes:
        # An explicit alias selects only a member of this verified generation;
        # client-supplied filenames and source flags are never authority.
        from app.services.adaptive_import.bounded_io import file_hash
        digest = file_hash(_artifact_path(record, artifact))
        if digest != artifact.sha256 or digest != catalog.get("source_sha256"):
            raise AdaptiveImportError("ZIP_SOURCE_CHANGED", "The retained ZIP source changed; review a replacement.", layer="archive")
    members = {str(item.get("member_id")): item for item in catalog.get("members") or [] if isinstance(item, dict)}
    for member in members.values():
        # Older generic catalogs inspected every Markdown member. Preserve
        # prior explicit choices conservatively when optional flags are absent.
        member.setdefault("classification_explicit", expected_version > 1)
        member.setdefault("references_inspected", member.get("kind") == "markdown" and (
            catalog["archive_kind"] == "markdown_zip" or str(member.get("path")).casefold() == "conversation.md"
        ))
    for change in changes:
        member = members.get(str(change.get("member_id") or ""))
        if member is None:
            raise AdaptiveImportError("ARCHIVE_MEMBER_NOT_FOUND", "A ZIP member is no longer available.", layer="archive")
        use = str(change.get("use") or "")
        if use not in {"conversation", "attachment", "excluded"}:
            raise AdaptiveImportError("ARCHIVE_CLASSIFICATION_INVALID", "ZIP member classification is invalid.", layer="archive")
        if use == "conversation" and member.get("kind") != "markdown":
            raise AdaptiveImportError("ARCHIVE_CONVERSATION_NOT_MARKDOWN", "Only Markdown can be imported as a conversation.", layer="archive")
        owners = [str(value) for value in change.get("owner_document_ids") or []]
        if len(owners) != len(set(owners)) or any(
            owner not in members or members[owner].get("kind") != "markdown"
            for owner in owners
        ):
            raise AdaptiveImportError("ARCHIVE_ATTACHMENT_OWNER_INVALID", "An attachment owner is invalid.", layer="archive")
        member["use"] = use
        member["owner_document_ids"] = owners if use == "attachment" else []
        member["classification_explicit"] = True

    conversations = {member_id for member_id, member in members.items() if member.get("use") == "conversation"}
    if not conversations:
        raise AdaptiveImportError("ARCHIVE_CONVERSATION_REQUIRED", "Keep at least one Markdown conversation.", layer="archive")
    references = {item["reference_id"]: item for item in catalog.get("unresolved_references", [])}
    for change in reference_changes or []:
        reference = references.get(str(change.get("reference_id") or ""))
        target_id = change.get("target_member_id")
        if reference is None or reference["document_member_id"] not in conversations:
            raise AdaptiveImportError("ARCHIVE_REFERENCE_INVALID", "The source reference is no longer available.", layer="archive")
        if target_id is not None:
            target = members.get(str(target_id))
            if target is None or target.get("availability") == "missing" or target.get("use") == "conversation":
                raise AdaptiveImportError("ARCHIVE_REFERENCE_TARGET_INVALID", "Choose an available file in this ZIP, not an imported conversation.", layer="archive")
            target["use"] = "attachment"
            target["classification_explicit"] = True
            if reference["document_member_id"] not in target["owner_document_ids"]:
                target["owner_document_ids"].append(reference["document_member_id"])
        reference["target_member_id"] = str(target_id) if target_id is not None else None
    newly_selected = [
        member for member in members.values()
        if member.get("use") == "conversation" and not member["references_inspected"]
    ]
    if newly_selected:
        from app.services.adaptive_import.bounded_io import file_hash
        if not reference_changes:
            digest = file_hash(_artifact_path(record, artifact))
            if digest != artifact.sha256 or (catalog.get("source_sha256") and digest != catalog["source_sha256"]):
                raise AdaptiveImportError("ZIP_SOURCE_CHANGED", "The retained ZIP source changed; review a replacement.", layer="archive")
        with open_archive(record, artifact) as archive:
            infos, wrapper = _validated_members(archive, record=record)
            present = {_effective_path(info.filename, wrapper): info for info in infos}
            if wrapper != catalog.get("wrapper_prefix") or any(
                member["path"] not in present or present[member["path"]].filename != member["zip_path"]
                for member in newly_selected
            ):
                raise AdaptiveImportError("ZIP_SOURCE_CHANGED", "The retained ZIP no longer matches its preview.", layer="archive")
            _, missing = _inspect_document_references(
                record, archive, newly_selected, catalog,
                {member["path"]: member for member in catalog["members"]},
            )
        # Old available-only catalogs may not have a source digest. New
        # missing identities must be bound to the bytes just verified above,
        # never to client flags or an attachment verification cache.
        catalog["source_sha256"] = digest
        if missing:
            count = sum(
                member.get("availability") == "missing" and bool(conversations.intersection(member.get("referenced_by") or []))
                for member in catalog["members"]
            )
            catalog["issues"] = [item for item in catalog.get("issues", []) if item.get("code") != "MARKDOWN_RESOURCE_MISSING"]
            catalog["issues"].append({
                "code": "MARKDOWN_RESOURCE_MISSING", "severity": "warning",
                "message": f"Markdown references {count} missing relative resources.",
            })
        members = {member["member_id"]: member for member in catalog["members"]}
    link_count = 0
    link_limit = processing_quota("archive_catalog_links")
    for member in members.values():
        if member.get("use") != "attachment":
            continue
        owners = [owner for owner in member.get("owner_document_ids") or [] if owner in conversations]
        if not owners:
            raise AdaptiveImportError(
                "ARCHIVE_ATTACHMENT_OWNER_REQUIRED",
                "Every included attachment must belong to at least one imported Markdown conversation.",
                layer="archive",
                pointer=str(member.get("member_id") or ""),
            )
        link_count += len(owners)
        if link_limit and link_count > link_limit:
            raise AdaptiveImportError("ZIP_METADATA_LIMIT", "The ZIP ownership index exceeds its bounded limit.", layer="archive")
        member["owner_document_ids"] = owners

    catalog["classification_version"] = expected_version + 1
    catalog["materialization_token"] = uuid.uuid4().hex
    _refresh_catalog_summary(catalog)
    _require_importable_catalog(catalog)
    stale_paths = _replace_materialized_documents(db, record, artifact, catalog)
    _write_catalog(record.id, artifact.id, catalog)
    artifact.parsed_summary = {**(artifact.parsed_summary or {}), **_artifact_summary(catalog),
        "source_revision": int((artifact.parsed_summary or {}).get("source_revision") or 0)}
    db.flush()
    db.expire(record, ["artifacts"])
    return stale_paths


def archive_enrichment_for_artifact(
    record: ImportRecord,
    artifact: SourceArtifact,
) -> list[dict[str, Any]]:
    summary = artifact.parsed_summary or {}
    archive_id = summary.get("archive_artifact_id")
    member_id = summary.get("archive_member_id")
    if not archive_id or not member_id:
        return []
    catalog = archive_catalog_view(record, uuid.UUID(str(archive_id)))
    return list(archive_attachment_records(catalog, archive_id, str(member_id)))


def archive_attachment_records(catalog, archive_id, document_id):
    """Stream the selected document's metadata in catalog order."""
    for member in catalog.get("members") or []:
        if (not isinstance(member, dict) or member.get("use") != "attachment"
                or document_id not in (member.get("owner_document_ids") or [])):
            continue
        source_id = str(member["member_id"])
        metadata = {
            "archive_artifact_id": str(archive_id),
            "archive_member_id": source_id,
            "archive_path": member["path"],
            "archive_classification_version": catalog["classification_version"],
            **({"width": member["width"]} if member.get("width") else {}),
            **({"height": member["height"]} if member.get("height") else {}),
            **({"manifest_kind": member["manifest_kind"]} if member.get("manifest_kind") else {}),
        }
        yield {
            "record_type": "attachment",
            "id": source_id,
            "byte_size": member.get("byte_size"),
            "original_filename": Path(str(member["path"])).name,
            "display_name": Path(str(member["path"])).name,
            "declared_mime_type": None,
            "detected_mime_type": None,
            "metadata": metadata,
        }


class ArchiveMemberCursor:
    """Pin only the active ZIP directory and member index for one canonical write."""
    def __init__(self, record):
        self.record = record
        self.identity = self.catalog = self.archive = None
        self.members = {}
        self._last_member = None

    def select(self, identity):
        if identity != self.identity:
            self.close()
            self.catalog = archive_catalog_view(self.record, identity)
            rows = self.catalog["members"]
            self.members = rows.lookup() if hasattr(rows, "lookup") else {item["member_id"]: item for item in rows}
            self.identity = identity
        return self.catalog

    def member(self, member_id):
        # Authorization and streaming visit the same immutable index row in
        # succession. Retain just that row, scoped to this catalog and cursor.
        if self._last_member is None or self._last_member[0] != member_id:
            self._last_member = (member_id, self.members.get(member_id))
        return self._last_member[1]

    def reader(self, artifact):
        self.select(artifact.id)
        if self.archive is None:
            self.archive = open_archive(self.record, artifact)
        return self.archive

    def close(self):
        if self.archive is not None:
            self.archive.close()
            self.archive = None
        self.identity = self.catalog = None
        self._last_member = None
        self.members.clear()


def archive_missing_member(record: ImportRecord, attachment: dict[str, Any], verified: set[str] | None = None, *, cursor=None) -> bool:
    """Verify every ZIP attachment's source before authorizing its availability.

    Never use an imported metadata flag as evidence, or catch a failed read as
    'missing'. The canonical commit shares verification across conversations;
    available files cannot bypass source proof with a stale small-ZIP receipt.
    """
    metadata = attachment.get("metadata") or {}
    try:
        archive_id = uuid.UUID(str(metadata["archive_artifact_id"]))
        member_id = str(metadata["archive_member_id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AdaptiveImportError("ARCHIVE_MEMBER_NOT_FOUND", "Invalid ZIP resource identity.", layer="archive") from exc
    catalog = cursor.select(archive_id) if cursor else archive_catalog_view(record, archive_id)
    revision = metadata.get("archive_classification_version")
    if revision is not None and revision != catalog["classification_version"]:
        raise AdaptiveImportError("ARCHIVE_CLASSIFICATION_STALE", "The ZIP classification changed.", layer="archive")
    member = cursor.member(member_id) if cursor else next((item for item in catalog["members"] if item["member_id"] == member_id), None)
    if member is None or member.get("use") != "attachment":
        raise AdaptiveImportError("ARCHIVE_MEMBER_NOT_FOUND", "The ZIP resource is unavailable.", layer="archive")
    artifact = next(item for item in record.artifacts if item.id == archive_id and item.source_type == ARCHIVE_SOURCE_TYPE)
    _verify_archive_source(record, artifact, catalog, verified)
    return member.get("availability") == "missing"


def verify_archive_sources(record: ImportRecord, verified: set[str]) -> None:
    """Validate retained ZIPs before the first canonical write, including fileless ones."""
    for artifact in record.artifacts:
        if artifact.source_type == ARCHIVE_SOURCE_TYPE and not (artifact.parsed_summary or {}).get("context_part_of"):
            _verify_archive_source(record, artifact, archive_catalog_view(record, artifact.id), verified)


def _verify_archive_source(
    record: ImportRecord,
    artifact: SourceArtifact,
    catalog: dict[str, Any],
    verified: set[str] | None,
    *,
    on_bytes=None,
) -> None:
    # Check placeholder authority even if this source was already verified.
    # A legacy available-only catalog can use its SourceArtifact SHA, but an
    # unbound missing identity cannot borrow the available member's cache key.
    if not catalog.get("source_sha256") and any(
        member.get("availability") == "missing" for member in catalog["members"]
    ):
        raise AdaptiveImportError("ZIP_INVALID", "The retained ZIP source changed.", layer="archive")
    archive_id = artifact.id
    key = f"{archive_id}:{catalog['classification_version']}"
    if verified is None or key not in verified:
        from app.services.adaptive_import.bounded_io import file_hash
        path = _artifact_path(record, artifact)
        digest = file_hash(path, on_bytes=on_bytes) if on_bytes is not None else file_hash(path)
        # Old available-only v1 catalogs predate source_sha256. The owned
        # SourceArtifact still binds their bytes; missing identities require
        # the stronger source-bound catalog introduced with placeholders.
        if digest != artifact.sha256 or (catalog.get("source_sha256") and digest != catalog["source_sha256"]):
            raise AdaptiveImportError("ZIP_INVALID", "The retained ZIP source changed.", layer="archive")
        with open_archive(record, artifact) as archive:
            infos, wrapper = _validated_members(archive, record=record)
            # Complete exports need no second copy of every validated path.
            present = None
            for item in catalog["members"]:
                if item.get("availability") != "missing":
                    continue
                if present is None:
                    present = {_effective_path(info.filename, wrapper) for info in infos}
                if item["path"] in present:
                    raise AdaptiveImportError("ZIP_INVALID", "The ZIP resource index changed.", layer="archive")
        if verified is not None:
            verified.add(key)


def archive_member_stream(record: ImportRecord, attachment: dict[str, Any], *, cursor=None):
    metadata = attachment.get("metadata") if isinstance(attachment.get("metadata"), dict) else {}
    try:
        archive_id = uuid.UUID(str(metadata["archive_artifact_id"]))
        member_id = str(metadata["archive_member_id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AdaptiveImportError(
            "ARCHIVE_MEMBER_NOT_FOUND",
            "The ZIP attachment reference is invalid.",
            layer="archive",
        ) from exc
    archive_artifact = next(
        (item for item in record.artifacts if item.id == archive_id and item.source_type == ARCHIVE_SOURCE_TYPE),
        None,
    )
    if archive_artifact is None:
        raise AdaptiveImportError("ARCHIVE_NOT_FOUND", "The ZIP source is unavailable.", layer="archive")
    catalog = cursor.select(archive_id) if cursor else archive_catalog_view(record, archive_id)
    member = cursor.member(member_id) if cursor else next(
        (item for item in catalog.get("members") or [] if isinstance(item, dict) and item.get("member_id") == member_id),
        None,
    )
    if member is None or member.get("use") != "attachment":
        raise AdaptiveImportError("ARCHIVE_MEMBER_NOT_FOUND", "The ZIP attachment is unavailable.", layer="archive")
    zip_path = member.get("zip_path")
    if not isinstance(zip_path, str) or not zip_path:
        raise AdaptiveImportError("ARCHIVE_MEMBER_NOT_FOUND", "The ZIP attachment is unavailable.", layer="archive")
    try:
        archive = cursor.reader(archive_artifact) if cursor else open_archive(record, archive_artifact)
    except (OSError, zipfile.BadZipFile) as exc:
        raise AdaptiveImportError("ZIP_INVALID", "The ZIP file is damaged or unavailable.", layer="archive") from exc
    try:
        source = archive.open(zip_path, "r")
    except (KeyError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
        if cursor is None:
            archive.close()
        raise AdaptiveImportError("ARCHIVE_MEMBER_NOT_FOUND", "The ZIP attachment is unavailable.", layer="archive") from exc
    from app.services.adaptive_import.memory_budget import BudgetedArchiveStream, current_budget
    if current_budget() is not None:
        source = BudgetedArchiveStream(source, getattr(archive, "fp", None))
    return archive, source, member


def remove_archive_sidecar(import_id: uuid.UUID, artifact_id: uuid.UUID) -> None:
    _catalog_path(import_id, artifact_id).unlink(missing_ok=True)


@contextmanager
def archive_file_recovery(record: ImportRecord):
    """Restore overwritten derived files if a ZIP mutation/DB commit fails.

    The caller holds the ImportRecord row lock until this context has restored
    files, then rolls the DB transaction back. Source files are never removed;
    only files newly created by this serialized mutation are cleaned up.
    """
    root = _session_root(record.id)
    before = {path for path in root.iterdir() if path.is_file()}
    from app.services.adaptive_import.memory_budget import streaming_budget
    # V2 publication uses fresh filenames. Backing up a possibly very large
    # legacy conversation file here would defeat the disk-backed lane.
    overwritten = [] if streaming_budget() else [
        root / "canonical-draft.jsonl",
        *[_catalog_path(record.id, artifact.id) for artifact in record.artifacts
          if artifact.source_type == ARCHIVE_SOURCE_TYPE],
    ]
    with tempfile.TemporaryDirectory(prefix="adaptive-zip-recovery-") as temporary:
        backups: list[tuple[Path, Path]] = []
        for index, path in enumerate(overwritten):
            if path.is_symlink() or path.resolve().parent != root:
                raise AdaptiveImportError("SOURCE_PATH_INVALID", "The import session storage path is invalid.", layer="file")
            if path.is_file():
                backup = Path(temporary) / str(index)
                shutil.copyfile(path, backup)
                backups.append((path, backup))
        try:
            yield
        except Exception:
            for path, backup in backups:
                shutil.copyfile(backup, path)
            for path in root.iterdir():
                if path not in before and not path.is_symlink() and path.is_file() and path.resolve().parent == root:
                    path.unlink(missing_ok=True)
            raise


def _replace_materialized_documents(
    db: Session,
    record: ImportRecord,
    archive_artifact: SourceArtifact,
    catalog: dict[str, Any],
) -> list[Path]:
    from app.services.adaptive_import.memory_budget import validate_catalog_budget
    validate_catalog_budget(catalog)
    old = [
        artifact for artifact in record.artifacts
        if artifact.source_type == ARCHIVE_DOCUMENT_SOURCE_TYPE
        and str((artifact.parsed_summary or {}).get("archive_artifact_id")) == str(archive_artifact.id)
    ]
    old_paths = [_artifact_path(record, artifact) for artifact in old]
    created_paths: list[Path] = []
    created: list[SourceArtifact] = []
    try:
        with open_archive(record, archive_artifact) as archive:
            members = {
                str(item["member_id"]): item
                for item in catalog.get("members") or []
                if isinstance(item, dict)
            }
            references = ArchiveReferenceIndex(members, catalog.get("unresolved_references"))
            importable = [item for item in members.values() if item.get("use") == "conversation"]
            materialization_token = str(
                catalog.get("materialization_token")
                or f"v{catalog.get('classification_version', 1)}"
            )[:12]
            is_jsonl = catalog["archive_kind"] in {"context_package", CANJSON_BATCH}
            for member_order, member in enumerate(importable):
                _small_import_checkpoint()
                filename = (
                        f"{archive_artifact.id.hex[:8]}-"
                        f"{str(member['member_id'])[:8]}-"
                        f"{materialization_token}-"
                        f"{Path(str(member['path'])).name}"
                )
                from app.services.adaptive_import.memory_budget import streaming_budget
                if catalog.get("reader_profile") or is_jsonl:
                    # Keep the actual source, without guessing boundaries or rewriting
                    # parts of one long message. The indexed reader rewrites each verified row.
                    try:
                        with archive.open(str(member["zip_path"])) as raw:
                            stored, digest = save_import_file_stream(record.id, filename, raw,
                                max_bytes=get_settings().bundle_max_object_bytes, chunk_size=64 * 1024)
                    except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
                        raise AdaptiveImportError(
                            "ZIP_CRC_INVALID", "A ZIP member failed integrity validation.",
                            layer="archive", action="replace_source",
                        ) from exc
                elif streaming_budget():
                    from app.services.adaptive_import.stream_markdown import resource_chunks
                    with _disk_member(record, archive, archive.getinfo(str(member["zip_path"]))) as text_path:
                        chunks = (_rewrite_document_references(text, str(member["path"]), references).encode("utf-8")
                                  for text in resource_chunks(text_path))
                        stored, digest = save_import_file_stream(
                            record.id, filename, _ChunkReader(chunks),
                            max_bytes=get_settings().bundle_max_expanded_bytes, chunk_size=64 * 1024,
                        )
                else:
                    raw = _read_member_bytes(archive, archive.getinfo(str(member["zip_path"])), get_settings().bundle_max_object_bytes)
                    rewritten = _rewrite_document_references(
                        raw.decode("utf-8-sig"), str(member["path"]), references,
                    ).encode("utf-8")
                    stored = save_import_file(record.id, filename, rewritten)
                    digest = hashlib.sha256(rewritten).hexdigest()
                path = _session_root(record.id) / stored.safe_filename
                created_paths.append(path)
                if streaming_budget():
                    from app.services.adaptive_import.analysis_output import created as track_created
                    track_created(path)
                derived = SourceArtifact(
                    id=uuid.uuid4(),
                    import_id=record.id,
                    source_type=ARCHIVE_DOCUMENT_SOURCE_TYPE,
                    source_profile=SourceProfile.unknown.value,
                    filename=str(member["path"]),
                    safe_filename=stored.safe_filename,
                    sha256=digest,
                    byte_size=stored.byte_size,
                    mime_guess="application/jsonl" if is_jsonl else "text/markdown",
                    file_extension=".jsonl" if is_jsonl else Path(str(member["path"])).suffix.casefold(),
                    raw_storage_uri=stored.raw_storage_uri,
                    parsed_summary={
                        "archive_artifact_id": str(archive_artifact.id),
                        "archive_member_id": str(member["member_id"]),
                        "archive_kind": catalog["archive_kind"],
                        "source_member_order": member_order,
                    },
                )
                db.add(derived)
                created.append(derived)
            db.flush()
        for artifact in old:
            db.delete(artifact)
        db.flush()
        return old_paths
    except Exception:
        for path in created_paths:
            path.unlink(missing_ok=True)
        for artifact in created:
            try:
                db.expunge(artifact)
            except Exception:
                pass
        raise


class ArchiveReferenceIndex:
    """Build once per classification snapshot, not once per message or IO chunk."""
    def __init__(self, members, unresolved_references=None):
        self.members = members
        self.by_path = {str(item["path"]): item for item in members.values()}
        self.paths = set(self.by_path)
        self.bindings = {item["reference_id"]: item.get("target_member_id") for item in unresolved_references or []}


def _rewrite_document_references(
    text: str,
    document_path: str,
    members: dict[str, dict[str, Any]] | ArchiveReferenceIndex,
    unresolved_references: list[dict[str, Any]] | None = None,
) -> str:
    index = members if isinstance(members, ArchiveReferenceIndex) else ArchiveReferenceIndex(members, unresolved_references)
    by_path = index.by_path
    output: list[str] = []
    cursor = 0
    document = by_path.get(document_path)
    document_id = str(document["member_id"]) if document else None
    for match in archive_reference_matches(text):
        try:
            resolved = _resolve_reference(document_path, match.group("target"), index.paths)
        except AdaptiveImportError as exc:
            if exc.code != "ZIP_PATH_UNSAFE":
                raise
            # This opaque identity is deliberately NOT an attachment or a path.
            # The source remains untouched. Only derived display Markdown is
            # made inert, using the Reader/Share/Offline exclusion contract.
            identity = _unresolved_identity(document_id, document_path, match.group("target"))
            bound = index.members.get(index.bindings.get(identity, ""))
            if bound is None:
                output.append(text[cursor:match.start("target")])
                output.append(f"cr-archive-member://{identity}")
                cursor = match.end("target")
                continue
            resolved = str(bound["path"])
        member = by_path.get(resolved or "")
        if member is None:
            continue
        output.append(text[cursor:match.start("target")])
        # An attachment assigned to another document is not available here.
        # Do not leave an unresolved cr-asset identity in this conversation.
        included = member.get("use") == "attachment" and document_id in (member.get("owner_document_ids") or [])
        scheme = "cr-asset" if included else "cr-archive-member"
        output.append(f"{scheme}://{member['member_id']}")
        cursor = match.end("target")
    output.append(text[cursor:])
    return "".join(output)


def _unresolved_identity(document_id: str | None, document_path: str, target: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{document_id}:{document_path}:{target}"))


def _document_references(
    text: str,
    document_path: str,
    member_paths: set[str],
    *,
    on_blocked: Callable[[int, str, str], None] | None = None,
) -> tuple[set[str], set[str]]:
    result: set[str] = set()
    missing: set[str] = set()
    line = 1
    counted_until = 0
    for match in archive_reference_matches(text):
        try:
            candidate = _reference_candidate(document_path, match.group("target"))
        except AdaptiveImportError as exc:
            if exc.code != "ZIP_PATH_UNSAFE":
                raise
            if on_blocked:
                # Disjoint ranges keep diagnostics linear even in dense text.
                line += text.count("\n", counted_until, match.start("target"))
                counted_until = match.start("target")
                on_blocked(line, (exc.details or {}).get("reason", "noncanonical"), match.group("target"))
            continue
        if candidate in member_paths:
            result.add(candidate)
        elif candidate:
            missing.add(candidate)
    return result, missing


def _catalog_missing_member(
    catalog: dict[str, Any], by_path: dict[str, dict[str, Any]], path: str,
) -> dict[str, Any]:
    if path in by_path:
        return by_path[path]
    members = catalog["members"]
    if len(members) >= get_settings().bundle_max_entries:
        raise AdaptiveImportError("ZIP_METADATA_LIMIT", "The ZIP resource index exceeds its bounded limit.", layer="archive")
    member = {
        "member_id": str(uuid.uuid5(uuid.UUID(catalog["artifact_id"]), path)),
        "path": path, "zip_path": None, "extension": Path(path).suffix.casefold(),
        "byte_size": None, "compressed_size": None, "crc": None,
        "kind": "file", "availability": "missing", "use": "attachment",
        "classification_explicit": False, "references_inspected": False,
        "owner_document_ids": [], "referenced_by": [], "reference_count": 0,
        # Manifest geometry is not evidence of a decoded original.
        "width": None, "height": None, "manifest_kind": None,
    }
    members.append(member)
    by_path[path] = member
    return member


def _inspect_document_references(
    record: ImportRecord,
    archive: zipfile.ZipFile,
    documents: list[dict[str, Any]],
    catalog: dict[str, Any],
    by_path: dict[str, dict[str, Any]],
    *,
    primary_path: str | None = None,
) -> tuple[int, set[str]]:
    """Use the same bounded scanner for initial and newly selected transcripts."""
    from app.services.adaptive_import.memory_budget import streaming_budget

    settings = get_settings()
    catalog_links = sum(len(member.get("referenced_by") or []) for member in catalog["members"])
    if catalog_links > processing_quota("archive_catalog_links"):
        raise AdaptiveImportError("ZIP_METADATA_LIMIT", "The ZIP ownership index exceeds its bounded limit.", layer="archive")
    visible_messages = 0
    missing_references: set[str] = set()
    unresolved = {item["reference_id"]: item for item in catalog.get("unresolved_references") or []}
    indices = {
        member["member_id"]: index for index, member in enumerate(
            (item for item in catalog["members"] if item.get("use") == "conversation"), 1,
        )
    }
    def register_references(text: str, document: dict[str, Any], line_offset: int) -> None:
        nonlocal catalog_links

        def blocked(line: int, reason: str, target: str) -> None:
            identity = _unresolved_identity(document["member_id"], document["path"], target)
            if identity not in unresolved:
                if len(unresolved) >= settings.bundle_max_entries:
                    raise AdaptiveImportError("ZIP_METADATA_LIMIT", "The ZIP reference index exceeds its bounded limit.", layer="archive")
                unresolved[identity] = {
                    "reference_id": identity, "document_member_id": document["member_id"],
                    "document_index": indices[document["member_id"]], "reason": reason,
                    # Display-only text, never an IO path or binding authority.
                    "target_display": re.sub(r"[\x00-\x1f\x7f]", lambda m: f"\\u{ord(m[0]):04x}", target[:1024]),
                    "target_truncated": len(target) > 1024,
                    "reference_count": 0, "lines": [], "target_member_id": None,
                }
            reference = unresolved[identity]
            reference["reference_count"] += 1
            if len(reference["lines"]) < 8:
                reference["lines"].append(line_offset + line)

        references, missing = _document_references(
            text, document["path"], by_path.keys(), on_blocked=blocked,
        )
        for path in missing:
            _catalog_missing_member(catalog, by_path, path)
        for reference in references | missing:
            target = by_path[reference]
            if target.get("availability") == "missing":
                missing_references.add(reference)
            target["reference_count"] += 1
            if document["member_id"] not in target["referenced_by"]:
                catalog_links += 1
                if catalog_links > processing_quota("archive_catalog_links"):
                    raise AdaptiveImportError("ZIP_METADATA_LIMIT", "The ZIP ownership index exceeds its bounded limit.", layer="archive")
                target["referenced_by"].append(document["member_id"])
            # Extension does not determine use. Explicit exclusions/owners
            # must not be overwritten while inspecting a newly selected body.
            if not target.get("classification_explicit"):
                if target["use"] == "excluded":
                    target["use"] = "attachment"
                if target["use"] == "attachment" and document["member_id"] not in target["owner_document_ids"]:
                    target["owner_document_ids"].append(document["member_id"])

    for document in documents:
        _small_import_checkpoint()
        info = archive.getinfo(str(document["zip_path"]))
        if catalog.get("reader_profile"):
            from app.services.adaptive_import.reader_package import package_header, messages
            line_offset = 0
            for _, text, _ in messages(archive, package_header(archive)):
                visible_messages += 1
                register_references(text, document, line_offset)
                line_offset += text.count("\n") + 4
        elif streaming_budget():
            from app.services.adaptive_import.stream_markdown import resource_chunks
            with _disk_member(record, archive, info) as text_path:
                line_offset = 0
                for text in resource_chunks(text_path):
                    if document["path"] == primary_path:
                        visible_messages += _visible_role_heading_count(text)
                    register_references(text, document, line_offset)
                    line_offset += text.count("\n")
        else:
            raw = _read_member_bytes(archive, info, settings.bundle_max_object_bytes)
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise AdaptiveImportError(
                    "MARKDOWN_ENCODING_INVALID", "Markdown members in a ZIP must use UTF-8.",
                    layer="archive", pointer=document["member_id"],
                ) from exc
            if document["path"] == primary_path:
                visible_messages += _visible_role_heading_count(text)
            register_references(text, document, 0)
        document["references_inspected"] = True
    catalog["unresolved_references"] = list(unresolved.values())
    return visible_messages, missing_references


def archive_reference_matches(text: str):
    """Yield source matches without interpreting code examples as resources.

    The same source offsets drive inspection, rewriting and occurrence
    creation. This is a bounded resource scanner, not a Markdown renderer.
    """
    # Store excluded intervals, not an object per input character or multiple
    # full masked copies of a potentially large Markdown member.
    hidden: list[tuple[int, int]] = []

    def hide_line(start: int, end: int) -> None:
        if hidden and hidden[-1][1] == start:
            hidden[-1] = (hidden[-1][0], end)
        else:
            hidden.append((start, end))

    fence: tuple[str, int, int] | None = None
    for line_match in re.finditer(r"[^\n]+(?:\n|$)|\n", text):
        line = line_match.group(0)
        prefix = re.match(r"^(?: {0,3}>[ \t]?)*", line).group(0)
        quote_depth = prefix.count(">")
        body = line[len(prefix):]
        body = re.sub(r"^ {0,3}(?:[-+*]|\d+[.)])[ \t]+", "", body)
        stripped = body.lstrip()
        marker = re.match(r"(`{3,}|~{3,})(.*)", stripped)
        if fence and quote_depth < fence[2]:
            fence = None
        if fence:
            hide_line(*line_match.span())
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= fence[1] and not marker[2].strip():
                fence = None
        elif marker:
            fence = (marker[1][0], len(marker[1]), quote_depth)
            hide_line(*line_match.span())
        elif body.startswith(("    ", "\t")):
            hide_line(*line_match.span())
    hidden = _merge_source_ranges(hidden)
    html_code_tag = re.compile(r"<(/?)(code|pre)\b[^<>]*>", re.IGNORECASE)
    html_hidden: list[tuple[int, int]] = []
    for start, end in _visible_source_ranges(len(text), hidden):
        openings: dict[str, int] = {}
        for match in html_code_tag.finditer(text, start, end):
            tag = match[2].casefold()
            if match[1]:
                opening = openings.pop(tag, None)
                if opening is not None:
                    html_hidden.append((opening, match.end()))
            elif not match.group(0).endswith("/>"):
                openings.setdefault(tag, match.start())
    hidden = _merge_source_ranges([*hidden, *html_hidden])
    inline_hidden: list[tuple[int, int]] = []
    backticks = re.compile(r"`+")

    def hide_inline(start: int, end: int) -> None:
        # Only the last position per run length is needed to tell whether an
        # opener has a closer. Two linear scans avoid both quadratic searches
        # and retaining a match object for every backtick in the document.
        last_run = {
            run.end() - run.start(): run.start()
            for run in backticks.finditer(text, start, end)
        }
        opening: tuple[int, int] | None = None
        for run in backticks.finditer(text, start, end):
            length = run.end() - run.start()
            if opening is None:
                if last_run[length] > run.start():
                    opening = (run.start(), length)
            elif length == opening[1]:
                inline_hidden.append((opening[0], run.end()))
                opening = None

    paragraph_break = re.compile(r"\n[ \t\r]*\n")
    for start, end in _visible_source_ranges(len(text), hidden):
        cursor = start
        for boundary in paragraph_break.finditer(text, start, end):
            hide_inline(cursor, boundary.start())
            cursor = boundary.end()
        hide_inline(cursor, end)
    hidden = _merge_source_ranges([*hidden, *inline_hidden])
    index = 0
    matched_count = 0
    for match in _REFERENCE_RE.finditer(text):
        start, end = match.span("target")
        while index < len(hidden) and hidden[index][1] <= start:
            index += 1
        if index < len(hidden) and hidden[index][0] < end:
            continue
        matched_count += 1
        from app.services.adaptive_import.memory_budget import MAX_REFERENCES, enforce_limit
        enforce_limit(matched_count, MAX_REFERENCES)
        yield match


def _merge_source_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def _visible_source_ranges(length: int, hidden: list[tuple[int, int]]):
    cursor = 0
    for start, end in hidden:
        if cursor < start:
            yield cursor, start
        cursor = end
    if cursor < length:
        yield cursor, length


def _resolve_reference(document_path: str, raw_target: str, member_paths: set[str]) -> str | None:
    normalized = _reference_candidate(document_path, raw_target)
    return normalized if normalized in member_paths else None


def _reference_candidate(document_path: str, raw_target: str) -> str | None:
    def rejected(reason: str) -> AdaptiveImportError:
        return AdaptiveImportError(
            "ZIP_PATH_UNSAFE", "A local resource reference cannot resolve inside this archive.",
            layer="archive", details={"reason": reason},
        )

    if "\\" in raw_target:
        raise rejected("backslash")
    if "\x00" in raw_target:
        raise rejected("nul")
    if re.match(r"^[a-zA-Z]:", raw_target) or raw_target.casefold().startswith("file:"):
        raise rejected("local_filesystem")
    try:
        split = urlsplit(raw_target)
    except ValueError:
        raise rejected("invalid_url") from None
    if split.scheme or split.netloc or raw_target.startswith("#"):
        return None
    decoded = split.path
    # Missing-member identities must pass the same portability boundary as
    # real members. Decoding must not turn an absent relative asset into an
    # absolute/drive/NUL path that could later be mistaken for a readable file.
    for _ in range(3):
        for invalid, reason in (
            (decoded.startswith("/"), "absolute"), ("\\" in decoded, "backslash"),
            (":" in decoded, "local_filesystem"), ("\x00" in decoded, "nul"),
        ):
            if invalid:
                raise rejected(reason)
        unquoted = unquote(decoded)
        if unquoted == decoded:
            break
        decoded = unquoted
    else:
        raise rejected("excessive_encoding")
    if not decoded:
        return None
    base = PurePosixPath(document_path).parent
    candidate = base.joinpath(decoded)
    parts: list[str] = []
    for part in candidate.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not parts:
                raise rejected("outside_archive")
            parts.pop()
        else:
            parts.append(part)
    return PurePosixPath(*parts).as_posix()


def _validated_members(
    archive: zipfile.ZipFile, *, record: ImportRecord | None = None,
) -> tuple[list[zipfile.ZipInfo], str | None]:
    settings = get_settings()
    infos = archive.infolist()
    if len(infos) > settings.bundle_max_entries:
        raise AdaptiveImportError("ZIP_ENTRY_LIMIT", "The ZIP contains too many entries.", layer="archive")
    # Only the authenticated upload routes set extension_device. A manual upload
    # of the very same package still has the ordinary archive object budget.
    extension = bool((getattr(record, "analysis_summary", None) or {}).get("extension_device"))
    object_limit = settings.bundle_max_object_bytes
    attachment_limit = None
    if extension:
        from app.services.feature_policies import quota_bytes
        attachment_limit = quota_bytes(processing_quota("attachment_size_mb"))
    common_limit = min(object_limit, attachment_limit) if attachment_limit is not None else object_limit
    pending_assets: list[zipfile.ZipInfo] = []
    expanded = 0
    names: set[str] = set()
    files: list[zipfile.ZipInfo] = []
    for member_index, info in enumerate(infos):
        if member_index % 16 == 0:
            _small_import_checkpoint()
        path = PurePosixPath(info.filename)
        reason = next((reason for invalid, reason in (
            (not info.filename, "empty"),
            (info.orig_filename != info.filename or "\x00" in info.filename, "nul"),
            (path.is_absolute(), "absolute"), (".." in path.parts, "parent_segment"),
            ("\\" in info.filename, "backslash"), (":" in info.filename, "local_filesystem"),
            (path.as_posix() != info.filename.rstrip("/"), "noncanonical"),
        ) if invalid), None)
        details = {"entry_index": member_index + 1}
        if reason:
            raise AdaptiveImportError(
                "ZIP_PATH_UNSAFE", "The ZIP contains an unsafe member path.", layer="archive",
                details={**details, "reason": reason},
            )
        normalized = path.as_posix()
        if normalized in names:
            raise AdaptiveImportError("ZIP_PATH_DUPLICATE", "The ZIP contains duplicate normalized paths.",
                                      layer="archive", details={**details, "reason": "duplicate"})
        names.add(normalized)
        mode = stat.S_IFMT(info.external_attr >> 16)
        if info.flag_bits & 1 or mode not in {0, stat.S_IFREG, stat.S_IFDIR}:
            raise AdaptiveImportError(
                "ZIP_MEMBER_UNSUPPORTED", "The ZIP contains an encrypted or linked member.", layer="archive",
                details={**details, "reason": "encrypted" if info.flag_bits & 1 else "special_file"},
            )
        if not processing_quota("bundle_object_mb") and info.file_size > settings.bundle_max_expanded_bytes:
            raise AdaptiveImportError("ZIP_EXPANDED_LIMIT", "The ZIP exceeds the expanded size limit.", layer="archive")
        if extension and info.file_size > common_limit and not info.is_dir() and info.filename.startswith("assets/"):
            pending_assets.append(info)
        elif info.file_size > object_limit:
            raise AdaptiveImportError("ZIP_MEMBER_TOO_LARGE", "A ZIP member exceeds the configured object limit.", layer="archive")
        expanded += info.file_size
        if expanded > settings.bundle_max_expanded_bytes:
            raise AdaptiveImportError("ZIP_EXPANDED_LIMIT", "The ZIP exceeds the expanded size limit.", layer="archive")
        if info.compress_size and info.file_size / info.compress_size > settings.bundle_max_compression_ratio:
            raise AdaptiveImportError("ZIP_COMPRESSION_UNSAFE", "The ZIP contains an unsafe compression ratio.", layer="archive")
        if not info.is_dir():
            files.append(info)
    wrapper = _common_wrapper(files)
    for info in files:
        effective = PurePosixPath(_effective_path(info.filename, wrapper))
        if len(effective.parts) > settings.bundle_max_path_depth:
            raise AdaptiveImportError("ZIP_PATH_DEPTH_LIMIT", "A ZIP member path is too deeply nested.", layer="archive")
    if pending_assets:
        from app.services.adaptive_import.reader_package import INDEX, package_header
        # Validate paths, metadata sizes and aggregate budgets before reading
        # any header. package_header binds the exact set of files to the
        # manifest. The indexed reader also verifies references and hash chains.
        declared: set[str] = set()
        if isinstance(archive, zipfile.ZipFile) and {"manifest.json", "conversation.md", INDEX} <= {i.filename for i in files}:
            declared = {asset["path"] for asset in package_header(archive)["assets"]}
        for info in pending_assets:
            limit = attachment_limit if info.filename in declared else object_limit
            if limit is not None and info.file_size > limit:
                raise AdaptiveImportError("ZIP_MEMBER_TOO_LARGE", "A ZIP member exceeds its configured size limit.", layer="archive")
    return files, wrapper


def _common_wrapper(infos: list[zipfile.ZipInfo]) -> str | None:
    if not infos:
        return None
    parts = (PurePosixPath(info.filename).parts for info in infos)
    head = next(parts)
    first = head[0] if len(head) > 1 else None
    if first and all(len(item) > 1 and item[0] == first for item in parts):
        return first
    return None


def _effective_path(path: str, wrapper: str | None) -> str:
    parts = PurePosixPath(path).parts
    return PurePosixPath(*parts[1:]).as_posix() if wrapper and parts and parts[0] == wrapper else PurePosixPath(path).as_posix()


def _canjson_batch_paths(paths: Iterable[str]) -> list[str]:
    """Recognize only a complete numbered series, including ordinals above 999.

    Names establish order only. Each document still goes through the full
    CanJSON v2 parser, just like a loose export. Never silently skip extras.
    """
    by_number: dict[str, str] = {}
    for path in paths:
        number, sep, name = path.partition("-")
        if (not sep or "/" in path or not name.endswith(".canonical.jsonl")
                or name == ".canonical.jsonl" or number in by_number):
            return []
        by_number[number] = path
    try:
        return [by_number[f"{n:03}"] for n in range(1, len(by_number) + 1)]
    except KeyError:
        return []


def _conversation_document_paths(member_paths: Iterable[str]) -> list[str]:
    """Select generic transcripts from already validated, wrapper-relative paths.

    Only the outermost Markdown layer is a default transcript candidate.
    Arbitrarily named deeper directories are resources, not more transcripts.
    Equal-depth independent documents retain the existing mapping/review flow.
    Dedicated exports and later explicit classifications have their own authority.
    """
    markdown = [
        path for path in member_paths
        if PurePosixPath(path).suffix.casefold() in _MARKDOWN_EXTENSIONS
    ]
    if not markdown:
        return []
    depth = min(len(PurePosixPath(path).parts) for path in markdown)
    return [path for path in markdown if len(PurePosixPath(path).parts) == depth]


def _read_manifest(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> dict[str, Any] | None:
    from app.services.adaptive_import.memory_budget import streaming_budget
    if streaming_budget():
        from app.services.adaptive_import.manifest_stream import read_manifest
        if info.file_size > processing_quota("archive_catalog_mb") * 1024**2:
            raise AdaptiveImportError("ZIP_METADATA_LIMIT", "The manifest exceeds its size limit.", layer="archive")
        try:
            with archive.open(info) as source:
                return read_manifest(source, get_settings().bundle_max_entries)
        except (ValueError, UnicodeError) as exc:
            raise AdaptiveImportError("ZIP_MANIFEST_INVALID", "The manifest is invalid or exceeds its bounded metadata limit.", layer="archive") from exc
    try:
        payload = json.loads(_read_member_bytes(archive, info, min(get_settings().bundle_max_object_bytes, processing_quota("archive_catalog_mb") * 1024**2)))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None
    return payload if isinstance(payload, dict) else None


def _is_exporter_manifest(manifest: dict[str, Any] | None) -> bool:
    return bool(
        manifest
        and isinstance(manifest.get("version"), str)
        and isinstance(manifest.get("assets"), list)
        and isinstance(manifest.get("messages"), list)
    )


def _read_member_bytes(archive: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int) -> bytes:
    try:
        with archive.open(info, "r") as source:
            chunks: list[bytes] = []
            size = 0
            while chunk := source.read(1024 * 1024):
                _small_import_checkpoint()
                size += len(chunk)
                if size > max_bytes:
                    raise AdaptiveImportError("ZIP_MEMBER_TOO_LARGE", "A ZIP member exceeds the configured object limit.", layer="archive")
                chunks.append(chunk)
            return b"".join(chunks)
    except zipfile.BadZipFile as exc:
        raise AdaptiveImportError("ZIP_CRC_INVALID", "A ZIP member failed integrity validation.", layer="archive") from exc


def _small_import_checkpoint() -> None:
    from app.services.adaptive_import.memory_budget import checkpoint

    checkpoint()


@contextmanager
def _disk_member(record, archive, info):
    """Transient derived file, never the retained user's source ZIP."""
    from app.services.adaptive_import.bounded_io import copy_stream
    path = _session_root(record.id) / f".member-{uuid.uuid4().hex}.md"
    try:
        from app.services.adaptive_import.memory_budget import BudgetedArchiveStream
        with archive.open(info) as source, path.open("xb") as target:
            copy_stream(BudgetedArchiveStream(source, getattr(archive, "fp", None)), target,
                        maximum=get_settings().bundle_max_object_bytes)
        yield path
    except zipfile.BadZipFile as exc:
        raise AdaptiveImportError("ZIP_CRC_INVALID", "A ZIP member failed integrity validation.", layer="archive") from exc
    finally:
        path.unlink(missing_ok=True)


class _ChunkReader:
    def __init__(self, chunks):
        self.chunks, self.pending = iter(chunks), b""

    def read(self, size):
        if size < 0:
            raise ValueError("Unbounded reads are not allowed.")
        while not self.pending:
            self.pending = next(self.chunks, None)
            if self.pending is None:
                return b""
        output, self.pending = self.pending[:size], self.pending[size:]
        return output


def _visible_role_heading_count(text: str) -> int:
    count = 0
    fence: tuple[str, int] | None = None
    for line in text.splitlines():
        stripped = line.lstrip()
        match = re.match(r"(`{3,}|~{3,})", stripped)
        if fence:
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= fence[1]:
                fence = None
            continue
        if match:
            fence = (match.group(1)[0], len(match.group(1)))
            continue
        if _ROLE_HEADING_RE.match(line):
            count += 1
    return count


def _refresh_catalog_summary(catalog: dict[str, Any]) -> None:
    members = [item for item in catalog.get("members") or [] if isinstance(item, dict)]
    by_id = {item["member_id"]: item for item in members}
    if "unresolved_references" in catalog:
        document_indices = {
            item["member_id"]: index for index, item in enumerate(
                (member for member in members if member.get("use") == "conversation"), 1,
            )
        }
        unresolved = []
        for reference in catalog["unresolved_references"]:
            if reference["document_member_id"] not in document_indices:
                continue
            reference["document_index"] = document_indices[reference["document_member_id"]]
            target = by_id.get(reference.get("target_member_id"))
            if not target or target.get("use") != "attachment" or reference["document_member_id"] not in target.get("owner_document_ids", []):
                unresolved.append(reference)
        catalog["blocked_reference_count"] = sum(item["reference_count"] for item in unresolved)
        catalog["issues"] = [item for item in catalog.get("issues", []) if item.get("code") != "ZIP_REFERENCE_BLOCKED"]
        if unresolved:
            catalog["issues"].append({
                "code": "ZIP_REFERENCE_BLOCKED", "severity": "warning",
                "message": (
                    f"ZIP blocked references: {catalog['blocked_reference_count']}. Link text is retained; "
                    "unresolved local targets cannot be opened. Other content can be imported."
                ),
                "examples": [
                    {"document_index": item["document_index"], "line": line, "reason": item["reason"]}
                    for item in unresolved[:MAX_REFERENCE_EXAMPLES] for line in item["lines"]
                ][:MAX_REFERENCE_EXAMPLES],
            })
    catalog["document_count"] = sum(item.get("use") == "conversation" for item in members)
    catalog["attachment_count"] = sum(item.get("use") == "attachment" for item in members)
    catalog["missing_attachment_count"] = sum(
        item.get("use") == "attachment" and item.get("availability") == "missing" for item in members
    )
    # One stable warning also survives the existing task/commit warning API.
    catalog["issues"] = [item for item in catalog.get("issues", []) if item.get("code") != "ZIP_MISSING_ATTACHMENTS"]
    if catalog["missing_attachment_count"]:
        catalog["issues"].append({
            "code": "ZIP_MISSING_ATTACHMENTS", "severity": "warning",
            "message": f"ZIP missing attachments: {catalog['missing_attachment_count']}. Text and missing references are retained.",
        })
    catalog["excluded_count"] = sum(item.get("use") == "excluded" for item in members)
    catalog["unreferenced_count"] = sum(
        item.get("use") == "excluded" and not item.get("reference_count")
        and (item.get("kind") != "markdown" or not item.get("references_inspected", True))
        for item in members
    )


def _artifact_summary(catalog: dict[str, Any]) -> dict[str, Any]:
    return {
        **({"reader_profile": catalog["reader_profile"]} if catalog.get("reader_profile") else {}),
        **({"catalog_file": catalog["catalog_file"]} if catalog.get("catalog_file") else {}),
        "archive_catalog_version": CATALOG_VERSION,
        "archive_kind": catalog["archive_kind"],
        "classification_version": catalog["classification_version"],
        "document_count": catalog["document_count"],
        "attachment_count": catalog["attachment_count"],
        "missing_attachment_count": catalog.get("missing_attachment_count", 0),
        "blocked_reference_count": catalog.get("blocked_reference_count", 0),
        "excluded_count": catalog["excluded_count"],
        "unreferenced_count": catalog["unreferenced_count"],
        "issue_count": len(catalog.get("issues") or []),
        "blocking_issue_count": sum(
            str(item.get("severity") or "").casefold() == "error"
            for item in catalog.get("issues") or []
            if isinstance(item, dict)
        ),
    }


def _require_importable_catalog(catalog: dict[str, Any]) -> None:
    errors = [
        item for item in catalog.get("issues") or []
        if isinstance(item, dict) and str(item.get("severity") or "").casefold() == "error"
    ]
    if errors:
        raise AdaptiveImportError(
            str(errors[0].get("code") or "ZIP_CONTENT_INVALID"),
            str(errors[0].get("message") or "The ZIP contains invalid import resources."),
            layer="archive",
        )

    # Check only included, present attachments. Excluded files, documents and
    # missing references must not consume a per-attachment quota. Recheck on
    # commit because the owner policy can change after preview.
    limit = processing_quota("attachment_size_mb") * 1024**2
    if limit and any(item.get("use") == "attachment" and item.get("availability") != "missing"
                     and int(item.get("byte_size") or 0) > limit for item in catalog.get("members") or []):
        raise AdaptiveImportError("IMPORT_ATTACHMENT_TOO_LARGE", "An attachment exceeds its configured limit.", layer="archive")


def _write_catalog(import_id: uuid.UUID, artifact_id: uuid.UUID, catalog: dict[str, Any]) -> None:
    path = _catalog_path(import_id, artifact_id)
    from app.services.adaptive_import.memory_budget import streaming_budget
    if streaming_budget():
        path = path.with_name(f"archive-{artifact_id}-{uuid.uuid4().hex}.json")
        catalog["catalog_file"] = path.name
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        if streaming_budget():
            from app.services.adaptive_import.catalog_index import write_index
            write_index(temporary, catalog)
        else:
            with temporary.open("x", encoding="utf-8") as handle:
                json.dump(catalog, handle, ensure_ascii=False, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
        temporary.replace(path)
        if streaming_budget():
            from app.services.adaptive_import.analysis_output import created
            created(path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_catalog(import_id: uuid.UUID, artifact_id: uuid.UUID, filename=None) -> dict[str, Any]:
    path = _catalog_path(import_id, artifact_id)
    if filename:
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise AdaptiveImportError("ARCHIVE_CATALOG_INVALID", "The ZIP preview is invalid.", layer="archive")
        selected = (path.parent / filename).resolve()
        if selected.parent != path.parent.resolve() or selected.is_symlink():
            raise AdaptiveImportError("ARCHIVE_CATALOG_INVALID", "The ZIP preview is invalid.", layer="archive")
        path = selected
    try:
        import sqlite3
        with path.open("rb") as handle:
            if handle.read(16) == b"SQLite format 3\0":
                from app.services.adaptive_import.catalog_index import read_index
                payload = read_index(path, artifact_id)
            else:
                if path.stat().st_size > processing_quota("archive_catalog_mb") * 1024**2:
                    raise AdaptiveImportError("ZIP_METADATA_LIMIT", "The ZIP metadata exceeds its bounded limit.", layer="archive")
                handle.seek(0)
                payload = json.load(handle)
    except (OSError, UnicodeError, ValueError, RecursionError, sqlite3.Error) as exc:
        raise AdaptiveImportError("ARCHIVE_CATALOG_UNAVAILABLE", "The ZIP preview is unavailable. Reanalyze the source.", layer="archive") from exc
    if not isinstance(payload, dict) or payload.get("version") != CATALOG_VERSION:
        raise AdaptiveImportError("ARCHIVE_CATALOG_INVALID", "The ZIP preview is invalid. Reanalyze the source.", layer="archive")
    return payload


def _catalog_path(import_id: uuid.UUID, artifact_id: uuid.UUID) -> Path:
    return _session_root(import_id) / f"archive-{artifact_id}.json"


def _artifact_path(record: ImportRecord, artifact: SourceArtifact) -> Path:
    root = _session_root(record.id)
    path = (root / artifact.safe_filename).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise AdaptiveImportError("SOURCE_MISSING", "A source file is missing from import storage.", layer="file")
    return path


def _session_root(import_id: uuid.UUID) -> Path:
    root = Path(get_settings().import_storage_dir).resolve()
    target = (root / str(import_id)).resolve()
    if target.parent != root or target.name != str(import_id):
        raise AdaptiveImportError("SOURCE_PATH_INVALID", "The import session storage path is invalid.", layer="file")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _normalize_member_reference(value: str) -> str | None:
    raw = value
    # Validate before normalizing; absolute and platform-specific paths must
    # never be "repaired" into a different archive member's identity.
    for _ in range(3):
        if not raw or raw.startswith("/") or any(char in raw for char in ("\\", ":", "\x00")):
            return None
        if ".." in PurePosixPath(raw).parts:
            return None
        decoded = unquote(raw)
        if decoded == raw:
            break
        raw = decoded
    else:
        return None
    path = PurePosixPath(raw)
    if not raw or path.is_absolute() or ".." in path.parts or path.as_posix() != raw:
        return None
    return path.as_posix()


def _effective_reference_path(value: str, wrapper: str | None) -> str | None:
    normalized = _normalize_member_reference(value)
    if not normalized:
        return None
    if wrapper:
        prefix = f"{wrapper}/"
        if normalized == wrapper:
            return None
        if normalized.startswith(prefix):
            return normalized[len(prefix):]
    return normalized


def _positive_int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number <= 100_000 else None
