"""Context is a portable conversation, not an account backup or an instruction."""
from __future__ import annotations

import hashlib
import unicodedata
import uuid
import zipfile
from dataclasses import replace
from pathlib import Path

from app.services.processing_quotas import get_settings
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.context_protocol.manifest import normalize_manifest
from app.services.context_protocol.safety import load_protocol_json
from app.services.context_protocol.source import PackageError

FORMAT = "chat-reader-context-package"
PROFILE = "chat-reader-context-v1"
RAW = "conversation.canjsonl"
CONTINUATION = {"current": "continuation/current.md", "index": "continuation/index.json"}


def require(condition, message="Context 包结构或校验不完整；请重新导出，原文件已保留。"):
    if not condition:
        raise AdaptiveImportError("CONTEXT_PACKAGE_INVALID", message, layer="archive", action="replace_source")


def candidate(paths, filename=""):
    return any(str(path).casefold() == RAW for path in paths) or filename.casefold().endswith((".context.zip", ".conetxt.zip"))


def declares_context(archive, paths):
    """A bounded discriminator only; never substitutes for full JSON validation."""
    info = next((info for path, info in paths.items() if path.casefold() == "manifest.json"), None)
    if info is None:
        return False
    try:
        with archive.open(info) as source:
            return FORMAT.encode() in source.read(64 * 1024)
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return False


def materialized_size(record, artifact):
    """Select the normal CanJSON lane BEFORE admitting a materializing parser.

    Directory-only probe; validation is performed later. Expanded Raw/metadata,
    not the compressed upload size, determines the existing memory admission.
    """
    from app.services.adaptive_import.archive_sources import _artifact_path
    from app.services.adaptive_import.memory_budget import preflight_directory
    try:
        with _artifact_path(record, artifact).open("rb") as source:
            # Do not allocate an unbounded central directory just to choose a lane.
            try:
                preflight_directory(source)
            except AdaptiveImportError:
                return 0  # conservative normal admission, never the streaming lane
        from app.services.adaptive_import.context_parts import open_archive
        with open_archive(record, artifact) as archive:
            infos = archive.infolist()
            paths = {Path(i.filename).name: i for i in infos}
            if candidate(paths, getattr(artifact, "filename", artifact.safe_filename)) or declares_context(archive, paths):
                return sum(i.file_size for i in infos if "/assets/" not in "/" + i.filename)
    except (OSError, ValueError, zipfile.BadZipFile):
        pass
    return None


def _legacy_attachment_bundle(manifest):
    """Identify only the server attachment writer that preceded explicit scope."""
    attachments = manifest.get("attachments")
    extensions = manifest.get("extensions")
    if not isinstance(attachments, dict) or not isinstance(extensions, dict):
        return False
    return (
        "scope" not in manifest and "package_id" not in manifest
        and manifest.get("format_version") == "1.1" and manifest.get("entrypoint") == RAW
        and manifest.get("conversation_completeness") == "complete"
        and manifest["conversation"].get("current_versions_only") is True
        and type(manifest["conversation"].get("conversation_revision")) is int
        and "policy" not in attachments and attachments.get("requested") is True
        and attachments.get("metadata_included") is True
        and type(attachments.get("total_available_bytes")) is int
        and attachments["total_available_bytes"] == sum(
            meta["byte_size"] for path, meta in manifest["files"].items() if path.startswith("assets/objects/")
        )
        and all(type(attachments.get(key)) is int for key in ("record_count", "reference_count"))
        and isinstance(extensions.get("chat_reader_annotation_export"), dict)
        and all(path in (RAW, "annotations.md") or path.startswith("assets/objects/") for path in manifest["files"])
    )


def inspect_context(archive, effective, artifact, wrapper, *, archive_path=None):
    from app.services.adaptive_import.archive_sources import _read_member_bytes, _refresh_catalog_summary
    from app.services.adaptive_import.memory_budget import checkpoint
    require("manifest.json" in effective and RAW in effective)
    seen = set()
    for path in effective:
        key = unicodedata.normalize("NFC", path).casefold()
        require(key not in seen, "Context 包包含重名文件，无法确定应恢复的内容。")
        seen.add(key)
    try:
        manifest = normalize_manifest(load_protocol_json(_read_member_bytes(
            archive, effective["manifest.json"], get_settings().bundle_max_object_bytes,
        ).decode("utf-8")))
    except (ValueError, TypeError, AttributeError, PackageError) as exc:
        raise AdaptiveImportError("CONTEXT_PACKAGE_INVALID", "Context 清单无法读取。", layer="archive") from exc
    require(manifest.get("format") == FORMAT and str(manifest.get("format_version")) in {"1.0", "1.1"})
    require(manifest.get("entrypoint", RAW) == RAW)
    files = manifest["files"]
    require(RAW in files and set(effective) - {"manifest.json"} == set(files))
    from app.services.adaptive_import.bounded_io import VerifiedPrefix, file_hash
    from app.services.adaptive_import.memory_budget import streaming_budget
    source_digest = getattr(artifact, "sha256", None)
    receipt = None
    if (archive_path and streaming_budget() and isinstance(archive, zipfile.ZipFile)
            and isinstance(source_digest, str) and len(source_digest) == 64
            and all(c in "0123456789abcdef" for c in source_digest)):
        receipt = archive_path.with_name(f".verified-context-{artifact.id}-{source_digest}.count")
        if receipt.exists():
            require(file_hash(archive_path) == source_digest)
    for path, expected in files.items():
        require(path in effective and path != "manifest.json" and isinstance(expected, dict))
        require(isinstance(expected.get("sha256"), str) and len(expected["sha256"]) == 64)
        require(type(expected.get("byte_size")) is int and expected["byte_size"] == effective[path].file_size)
    progress = VerifiedPrefix(receipt, source_digest, "context-files-v1",
                              ((path, entry["sha256"]) for path, entry in files.items()))
    for index, (path, expected) in enumerate(files.items(), 1):
        if index <= progress.start:
            continue
        digest, size = hashlib.sha256(), 0
        try:
            with archive.open(effective[path]) as source:
                while chunk := source.read(64 * 1024):
                    checkpoint()
                    digest.update(chunk)
                    size += len(chunk)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            raise AdaptiveImportError("CONTEXT_PACKAGE_INVALID", "Context 文件校验失败。", layer="archive") from exc
        require(size == expected["byte_size"] and digest.hexdigest() == expected["sha256"],
                "Context 文件摘要不匹配，未恢复任何对话。")
        progress.verified(index, path, digest.digest(), size=size, total=len(files))
    conversation, scope = manifest["conversation"], manifest.get("scope", {})
    require(isinstance(conversation.get("id"), str) and bool(conversation["id"]))
    require(type(conversation.get("message_count")) is int and conversation["message_count"] > 0)
    # Both historical writers omitted scope/package_id. Only derive an
    # internal kind here. The Raw header must independently match it.
    if not scope and not manifest.get("package_id"):
        legacy = _legacy_attachment_bundle(manifest)
        scope = {"kind": "legacy_attachment_bundle" if legacy else "offline_snapshot",
                 "first_message_seq": 1, "last_message_seq": conversation["message_count"],
                 "is_complete_conversation": legacy}
        manifest["scope"] = scope
    else:
        require(scope.get("kind") in {"full_conversation", "reading_scope"})
    require(type(scope.get("first_message_seq")) is int and scope["first_message_seq"] >= 1)
    require(type(scope.get("last_message_seq")) is int
            and scope["last_message_seq"] - scope["first_message_seq"] + 1 == conversation["message_count"])
    attachments = manifest.get("attachments", {})
    require(isinstance(attachments, dict))
    members = []
    for path, info in sorted(effective.items()):
        members.append({
            "member_id": str(uuid.uuid5(artifact.id, path)), "path": path, "zip_path": info.filename,
            "extension": Path(path).suffix.casefold(), "byte_size": info.file_size,
            "compressed_size": info.compress_size, "crc": info.CRC,
            "kind": "file", "use": "conversation" if path == RAW else "excluded",
            "classification_explicit": True, "references_inspected": True,
            "owner_document_ids": [], "referenced_by": [], "reference_count": 0,
        })
    # Only content-addressed objects can become attachments; arbitrary sidecars
    # are never interpreted as Markdown or followed as URLs.
    raw_id = next(m["member_id"] for m in members if m["path"] == RAW)
    for member in members:
        if member["path"].startswith("assets/objects/"):
            member.update(use="attachment", owner_document_ids=[raw_id])
    issues = []
    if scope["kind"] == "offline_snapshot":
        issues.append(_warning("CONTEXT_OFFLINE_SNAPSHOT", "恢复离线包内的已保存快照；未核实导出时服务端是否有更新。"))
    elif manifest.get("conversation_completeness") != "complete" or scope.get("is_complete_conversation") is not True:
        issues.append(_warning("CONTEXT_PARTIAL", "仅恢复包内导出的阅读范围，不是完整对话。"))
    if manifest.get("asset_completeness") == "partial":
        issues.append(_warning("CONTEXT_ASSETS_PARTIAL", "包内未含全部附件原件；保留文件记录，缺件不会伪装为可用。"))
    if any(path in files for path in CONTINUATION.values()):
        issues.append(_warning("CONTEXT_CONTINUATION_UNVERIFIED", "Current/Index 原样保留；其中旧身份与外部结论未重新认证。"))
        from app.services.continuation_candidates import MEMBER_LIMITS, checked_members, ContinuationError
        try:
            checked_members({name: _read_member_bytes(archive, effective[path], MEMBER_LIMITS[name])
                             for name, path in CONTINUATION.items() if path in files})
        except ContinuationError as exc:
            raise AdaptiveImportError("CONTEXT_PACKAGE_INVALID", "Current/Index 文件无效；请修复后再导入。", layer="archive") from exc
    catalog = {
        "version": 1, "source_sha256": artifact.sha256, "artifact_id": str(artifact.id),
        "archive_kind": "context_package", "context_manifest": manifest,
        "wrapper_prefix": wrapper,
        "classification_version": int((artifact.parsed_summary or {}).get("classification_version", 0)) + 1,
        "materialization_token": uuid.uuid4().hex, "members": members, "issues": issues,
        "manifest_message_count": conversation["message_count"], "unresolved_references": [],
    }
    _refresh_catalog_summary(catalog)
    return catalog


def _warning(code, message):
    return {"code": code, "severity": "warning", "message": message}


def enrich_draft(draft, catalog):
    manifest = catalog["context_manifest"]
    members = {item["path"]: item for item in catalog["members"]}
    attachments = []
    objects = set()
    for raw in draft.attachments:
        if raw.get("record_type") != "attachment":
            attachments.append(raw)
            continue
        # Imported JSON cannot smuggle an internal archive handle or storage key.
        item = {key: value for key, value in raw.items() if key not in {"metadata", "asset_object"}}
        obj = raw.get("object")
        if obj is not None:
            require(isinstance(obj, dict))
            digest, path = obj.get("sha256"), obj.get("path")
            require(isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest))
            require(path == f"assets/objects/{digest[:2]}/{digest}")
            require(type(obj.get("byte_size")) is int and obj["byte_size"] >= 0)
            member = members.get(path)
            if member is not None:
                require(member["use"] == "attachment" and manifest["files"][path] == {
                    "sha256": digest, "byte_size": obj["byte_size"],
                })
                objects.add(path)
                item["metadata"] = {
                    "archive_artifact_id": catalog["artifact_id"],
                    "archive_member_id": member["member_id"],
                    "archive_classification_version": catalog["classification_version"],
                }
            else:
                require(manifest.get("attachments", {}).get("policy") == "metadata_only"
                        or (raw.get("omitted_by_request") is True and str(raw.get("id")) in manifest.get("attachments", {}).get("excluded_by_request_ids", []))
                        or (manifest["scope"]["kind"] == "offline_snapshot"
                            and raw.get("resolution_status") == "missing" and manifest.get("asset_completeness") == "partial"),
                        "清单声明的附件原件缺失，未恢复任何对话。")
        attachments.append(item)
    declared = {item["path"] for item in catalog["members"] if item["use"] == "attachment"}
    require(objects == declared, "Context 附件记录与原件目录不一致。")
    expected = manifest.get("attachments", {})
    count = sum(row.get("record_type") == "attachment" for row in attachments)
    refs = (
        int((draft.context_restore or {}).get("attachment_reference_count") or 0)
        if draft.stream_records is not None
        else sum(row.get("record_type") == "attachment_ref" for row in attachments)
    )
    require(expected.get("record_count", count) == count and expected.get("reference_count", refs) == refs)
    return replace(draft, source_type=PROFILE, source_profile=PROFILE, attachments=attachments,
                   warnings=[*draft.warnings, *(issue["message"] for issue in catalog["issues"])],
                   context_restore={**(draft.context_restore or {}), "archive_artifact_id": catalog["artifact_id"]})


def restore_files(db, record, conversation, descriptor):
    """Same canonical transaction; existing direct-file storage/rollback rules."""
    from app.services.adaptive_import.archive_sources import archive_catalog_view, _read_member_bytes
    from app.services.continuation_candidates import MEMBER_LIMITS, checked_members
    from app.services.continuation_files import update_files
    from app.services.ownership import OwnershipScope
    identity = descriptor.get("archive_artifact_id")
    artifact = next((a for a in record.artifacts if str(a.id) == identity and a.source_type == "adaptive_archive"), None)
    require(artifact is not None)
    catalog = archive_catalog_view(record, artifact.id)
    require(catalog.get("archive_kind") == "context_package")
    members = {m["path"]: m for m in catalog["members"]}
    payload = {}
    from app.services.adaptive_import.context_parts import open_archive
    with open_archive(record, artifact) as archive:
        for name, path in CONTINUATION.items():
            if path in members:
                payload[name] = _read_member_bytes(archive, archive.getinfo(members[path]["zip_path"]), MEMBER_LIMITS[name])
    if payload:
        checked_members(payload)
        revision, _ = update_files(db, conversation.id, OwnershipScope(record.owner_user_id), members=payload, base_generation=0)
        # A portable Index describes OLD identities. Do not infer a newly trusted
        # local binding even if a permissive index happened to omit its old ID.
        revision.source_metadata = {**revision.source_metadata, "mode": "context_restore",
                                    "guidance_index_order": None, "system_validation": "not_performed"}
