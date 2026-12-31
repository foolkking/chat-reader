from __future__ import annotations

import hashlib
import json
import re
import stat
import time
import uuid
import zipfile
from copy import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from sqlalchemy import DateTime, Uuid, inspect, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.services.processing_quotas import get_settings
from app.models.annotation import ConversationAnnotation, ConversationNotebook
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.export_artifact import ExportArtifact
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.models.reading_position import ReadingPosition
from app.models.source_message_ref import SourceMessageRef
from app.models.user import User
from app.services.account_storage import watch_restore_accounts
from app.services.assets.asset_store import LocalAssetStore, get_asset_store
from app.services.assets.attachment_service import (
    ArchiveLinks, archive_reference_predicate, authorized_export_links, usable_asset_predicate,
)
from app.services.derived_rebuild import rebuild_conversation_derived_data
from app.services.artifact_lifecycle import publish_zip_artifact, staging_path, discard_owned_temporary
from app.services.exporting.archive_transaction import archive_read_snapshot, lock_archive_publication, track_archive_object
from app.services.exporting.archive_accounts import (
    IDENTITY_FIELDS, ArchiveOwnershipError, remap_account_payload, restore_account_mapping,
)


SYSTEM_ARCHIVE_FORMAT = "chat-reader-system-archive"
SYSTEM_ARCHIVE_VERSION = 6
FEATURE_CHOICES = {"adopt_features", "adopt_features_and_skills"}
CONFIGURATION_CHOICES = {"keep_target", "merge_non_conflicting", *FEATURE_CHOICES}
SYSTEM_ARCHIVE_MIME = "application/vnd.chat-reader.archive+zip"


class SystemArchiveError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


TABLE_MODELS = {
    "projects": Project,
    "conversations": Conversation,
    "project_conversations": ProjectConversation,
    "messages": Message,
    "message_versions": MessageVersion,
    "asset_objects": AssetObject,
    "attachments": Attachment,
    "attachment_occurrences": MessageVersionAttachment,
    "annotations": ConversationAnnotation,
    "notebooks": ConversationNotebook,
    "source_refs": SourceMessageRef,
    "reading_positions": ReadingPosition,
}


def _export_limit(condition: bool, setting: str) -> None:
    if condition:
        raise SystemArchiveError(
            f"Backup exceeds the configured restore limit ({setting}). "
            "Ask an administrator to review archive capacity before retrying.", 413,
        )


def _check_written_size(archive: zipfile.ZipFile) -> None:
    _export_limit(archive.fp.tell() > get_settings().bundle_max_compressed_bytes, "BUNDLE_MAX_COMPRESSED_BYTES")


def _prepare_restorable_zip(path: Path, *, progress_callback=None) -> None:
    """Keep safety limits intact when legitimate repetitive data compresses too well."""
    settings = get_settings()
    _export_limit(path.stat().st_size > settings.bundle_max_compressed_bytes, "BUNDLE_MAX_COMPRESSED_BYTES")
    repacked = staging_path(path)
    try:
        with zipfile.ZipFile(path) as source:
            infos = source.infolist()
            stored = {info.filename for info in infos if info.file_size > settings.bundle_max_compression_ratio * info.compress_size}
            if stored:
                # Copy one bounded chunk at a time. Only offending entries lose
                # compression; canonical bytes, checksums and identities stay put.
                with zipfile.ZipFile(repacked, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as target:
                    for index, info in enumerate(infos, start=1):
                        output_info = copy(info)
                        if info.filename in stored:
                            output_info.compress_type = zipfile.ZIP_STORED
                        with source.open(info) as incoming, target.open(output_info, "w", force_zip64=True) as outgoing:
                            while chunk := incoming.read(1024 * 1024):
                                outgoing.write(chunk)
                                _check_written_size(target)
                                if progress_callback:
                                    progress_callback("validating", 95, index, len(infos))
        if stored:
            repacked.replace(path)
        _export_limit(path.stat().st_size > settings.bundle_max_compressed_bytes, "BUNDLE_MAX_COMPRESSED_BYTES")
        with zipfile.ZipFile(path) as archive:
            _validate_members(archive)
            _read_manifest(archive)
        if progress_callback:
            progress_callback("validating", 96, len(infos), len(infos))
    finally:
        discard_owned_temporary(repacked, category="system_archive_repack")


def create_system_archive(
    db: Session,
    *,
    job_id: uuid.UUID,
    include_archived: bool,
    progress_callback=None,
) -> ExportArtifact:
    from app.services.exporting.system_archive_configuration import CONFIGURATION_VERSION, configuration_queries
    from app.services.exporting.system_archive_preflight import inspect_system_archive
    from app.services.exporting.archive_support import portable_support_payload
    with archive_read_snapshot(db) as snapshot:
        rows = _canonical_queries(snapshot, include_archived=include_archived)
        rows["users"] = snapshot.query(User).order_by(User.id)
        rows.update(configuration_queries(snapshot))
        from app.services.exporting.archive_context import context_queries
        rows.update(context_queries(snapshot, rows['conversations']))
        from app.services.exporting.archive_user_features import feature_queries, portable_feature_payload
        rows.update(feature_queries(snapshot, rows["conversations"]))
        conversation_ids = {str(row[0]) for row in rows["conversations"].with_entities(Conversation.id)}
        project_ids = {str(row[0]) for row in rows["projects"].with_entities(Project.id)}
        return _create_data_archive(
            db, rows=rows, job_id=job_id, include_archived=include_archived,
            archive_format=SYSTEM_ARCHIVE_FORMAT, archive_version=SYSTEM_ARCHIVE_VERSION,
            scope_type="system", restore_mode="additive", progress_callback=progress_callback,
            payload_transform=lambda name, payload: ({key: value for key, value in payload.items() if key in IDENTITY_FIELDS} if name == "users" else portable_feature_payload(name, portable_support_payload(name, payload), conversation_ids, project_ids)),
            manifest_metadata={"configuration_version": CONFIGURATION_VERSION, "skill_bundle_version": 1, "context_files_version": 1, "support_requests_version": 1, "user_features_version": 1},
            archive_validator=inspect_system_archive,
        )


def _canonical_queries(db: Session, *, include_archived: bool, ownership_scope=None, subject_keys=None):
    """Keep SQL membership on the server; never expand all message IDs into binds."""
    conversation_query = db.query(Conversation).filter(Conversation.deleted_at.is_(None))
    projects_query = db.query(Project)
    if ownership_scope is not None:
        conversation_query = conversation_query.filter(ownership_scope.predicate(Conversation))
        projects_query = projects_query.filter(ownership_scope.predicate(Project))
    if not include_archived:
        conversation_query = conversation_query.filter(Conversation.status == "active")
        projects_query = projects_query.filter(Project.is_archived.is_(False))
    conversation_ids = conversation_query.with_entities(Conversation.id)
    messages = db.query(Message).filter(Message.conversation_id.in_(conversation_ids))
    versions = db.query(MessageVersion).filter(MessageVersion.message_id.in_(messages.with_entities(Message.id)))
    attachments = db.query(Attachment).filter(Attachment.conversation_id.in_(conversation_ids))
    # Keep every historical reference, but only an eligible in-scope reference
    # may authorize embedding the underlying bytes in a migration archive.
    authorized_assets = attachments.filter(archive_reference_predicate()).with_entities(Attachment.asset_object_id)
    rows = {
        "projects": projects_query.order_by(Project.sort_order, Project.id),
        "conversations": conversation_query.order_by(Conversation.created_at, Conversation.id),
        "project_conversations": db.query(ProjectConversation).filter(
            ProjectConversation.conversation_id.in_(conversation_ids),
            ProjectConversation.project_id.in_(projects_query.with_entities(Project.id)),
        ).order_by(ProjectConversation.project_id, ProjectConversation.conversation_id),
        "messages": messages.order_by(Message.conversation_id, Message.order_key),
        "message_versions": versions.order_by(MessageVersion.message_id, MessageVersion.version_number),
        "asset_objects": db.query(AssetObject).filter(
            AssetObject.id.in_(authorized_assets), usable_asset_predicate(),
        ).order_by(AssetObject.id),
        "attachments": attachments.order_by(Attachment.id),
        "attachment_occurrences": db.query(MessageVersionAttachment).filter(MessageVersionAttachment.message_version_id.in_(versions.with_entities(MessageVersion.id))).order_by(MessageVersionAttachment.message_version_id, MessageVersionAttachment.display_order),
        "annotations": db.query(ConversationAnnotation).filter(ConversationAnnotation.conversation_id.in_(conversation_ids)).order_by(ConversationAnnotation.conversation_id, ConversationAnnotation.created_at),
        "notebooks": db.query(ConversationNotebook).filter(ConversationNotebook.conversation_id.in_(conversation_ids)).order_by(ConversationNotebook.conversation_id, ConversationNotebook.created_at),
        "source_refs": db.query(SourceMessageRef).filter(SourceMessageRef.message_id.in_(messages.with_entities(Message.id))).order_by(SourceMessageRef.message_id, SourceMessageRef.id),
        "reading_positions": db.query(ReadingPosition).filter(ReadingPosition.conversation_id.in_(conversation_ids)).order_by(ReadingPosition.conversation_id),
    }
    if subject_keys is not None:
        for name, model in (("annotations", ConversationAnnotation), ("notebooks", ConversationNotebook), ("reading_positions", ReadingPosition)):
            rows[name] = rows[name].filter(model.subject_key.in_(subject_keys))
    return rows


def _archive_rows(name, query):
    if name == "attachments":
        yield from query.add_columns(archive_reference_predicate()).yield_per(250)
        return
    if name != "messages":
        for row in query.yield_per(250):
            yield row, None
        return
    # Validate the current pointer in the same ordered scan, before copying
    # object bytes. A tombstone can legitimately have no current version.
    from app.services.exporting.export_service import _current_version_match
    rows = query.outerjoin(MessageVersion, _current_version_match()).add_columns(MessageVersion.id)
    for message, version_id in rows.yield_per(250):
        if version_id is None and (not message.is_deleted or message.current_version_id is not None):
            raise SystemArchiveError("ARCHIVE_MESSAGE_INCOMPLETE")
        yield message, None


def _create_data_archive(
    db: Session, *, rows, job_id: uuid.UUID, include_archived: bool,
    archive_format: str, archive_version: int, scope_type: str, restore_mode: str,
    progress_callback=None, payload_transform=None, manifest_metadata=None, archive_validator=None,
) -> ExportArtifact:
    settings = get_settings()
    export_root = Path(get_settings().export_storage_dir).resolve()
    export_dir = (export_root / str(job_id)).resolve()
    if not export_dir.is_relative_to(export_root):
        raise SystemArchiveError("Invalid export storage path.")
    export_dir.mkdir(parents=True, exist_ok=True)
    destination = export_dir / f"chat-reader-{scope_type}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.cr"
    temporary = staging_path(destination)
    asset_entries: dict[str, tuple[AssetObject, Path]] = {}
    missing_assets = 0
    missing_attachments = 0
    unbacked_attachments = 0
    asset_paths: dict[uuid.UUID, str | None] = {}
    for asset in rows["asset_objects"].yield_per(250):
        asset_paths[asset.id] = None
        try:
            path = get_asset_store().resolve_key(asset.storage_key)
        except (ValueError, FileNotFoundError):
            missing_assets += 1
            continue
        if path.stat().st_size != asset.byte_size:
            raise SystemArchiveError("An attachment object failed size validation.")
        _export_limit(asset.byte_size > settings.bundle_max_object_bytes, "BUNDLE_MAX_OBJECT_BYTES")
        entry = f"assets/objects/{asset.sha256[:2]}/{asset.sha256}"
        asset_paths[asset.id] = entry
        asset_entries.setdefault(entry, (asset, path))
        _export_limit(len(asset_entries) > settings.bundle_max_objects, "BUNDLE_MAX_OBJECTS")

    attachment_object_count = len(asset_entries)
    skill_paths = {}
    if "skill_file_objects" in rows:
        for obj in rows["skill_file_objects"].yield_per(250):
            path = get_asset_store().resolve_key(obj.storage_key)
            if path.stat().st_size != obj.byte_size:
                raise SystemArchiveError("A Skill member failed size validation.")
            _export_limit(obj.byte_size > settings.bundle_max_object_bytes, "BUNDLE_MAX_OBJECT_BYTES")
            entry = f"skills/objects/{obj.sha256[:2]}/{obj.sha256}"
            skill_paths[obj.sha256] = entry
            asset_entries[entry] = (obj, path)
            _export_limit(len(asset_entries) > settings.bundle_max_objects, "BUNDLE_MAX_OBJECTS")

    _export_limit(len(rows) + len(asset_entries) + 1 > settings.bundle_max_entries, "BUNDLE_MAX_ENTRIES")
    context_paths = {}
    if 'context_member_objects' in rows:
        for obj in rows['context_member_objects'].yield_per(250):
            path = get_asset_store().resolve_key(obj.storage_key)
            if path.stat().st_size != obj.byte_size:
                raise SystemArchiveError('A Context member failed size validation.')
            _export_limit(obj.byte_size > settings.bundle_max_object_bytes, 'BUNDLE_MAX_OBJECT_BYTES')
            entry = f'context/objects/{obj.sha256[:2]}/{obj.sha256}'
            context_paths[obj.sha256] = entry
            asset_entries[entry] = (obj, path)
            _export_limit(len(asset_entries) > settings.bundle_max_objects, 'BUNDLE_MAX_OBJECTS')
        _export_limit(len(rows) + len(asset_entries) + 1 > settings.bundle_max_entries, 'BUNDLE_MAX_ENTRIES')
    expanded = 0

    files: list[dict[str, Any]] = []
    counts = {}
    included_links = ArchiveLinks(temporary.parent)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=6) as archive:
            for index, (name, query) in enumerate(rows.items(), start=1):
                entry = f"data/{name}.jsonl"
                digest = hashlib.sha256()
                size = 0
                count = 0
                with archive.open(entry, "w", force_zip64=True) as output:
                    for row, eligible_link in _archive_rows(name, query):
                        payload = _model_payload(row)
                        if name == "message_versions":
                            payload.pop("blocks", None)
                        if name == "asset_objects":
                            payload.pop("storage_backend", None)
                            payload.pop("storage_key", None)
                            payload["archive_path"] = asset_paths[row.id]
                        if name == "skill_file_objects":
                            payload.pop("storage_key", None)
                            payload["archive_path"] = skill_paths[row.sha256]
                        if name == 'context_member_objects':
                            payload.pop('storage_key', None)
                            payload['archive_path'] = context_paths[row.sha256]
                        if name == "attachments":
                            payload["import_id"] = None
                            # An allowed sibling may name the very same object.
                            # Do not turn this blocked reference into an allowed
                            # one when the target deduplicates the object.
                            if row.asset_object_id not in asset_paths or not eligible_link:
                                payload["asset_object_id"] = None
                            if not payload["asset_object_id"] or not asset_paths.get(row.asset_object_id):
                                missing_attachments += 1
                                if not payload["asset_object_id"]:
                                    unbacked_attachments += 1
                            else:
                                included_links.add(row)
                        if payload_transform:
                            payload = payload_transform(name, payload)
                        if payload is None:
                            continue
                        encoded = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
                        _export_limit(len(encoded) > settings.canjson_max_line_bytes, "CANJSON_MAX_LINE_BYTES")
                        expanded += len(encoded)
                        _export_limit(expanded > settings.bundle_max_expanded_bytes, "BUNDLE_MAX_EXPANDED_BYTES")
                        output.write(encoded)
                        _check_written_size(archive)
                        digest.update(encoded)
                        size += len(encoded)
                        count += 1
                        if progress_callback and count % 250 == 0:
                            progress_callback("serializing", min(70, 5 + round(index * 65 / len(rows))), index - 1, len(rows))
                counts[name] = count
                files.append({"path": entry, "sha256": digest.hexdigest(), "byte_size": size, "record_count": count})
                if progress_callback:
                    progress_callback("serializing", min(70, 5 + index * 5), index, len(rows))

            for index, (entry, (asset, path)) in enumerate(asset_entries.items(), start=1):
                digest = hashlib.sha256()
                size = 0
                with path.open("rb") as source, archive.open(entry, "w", force_zip64=True) as output:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        expanded += len(chunk)
                        _export_limit(expanded > settings.bundle_max_expanded_bytes, "BUNDLE_MAX_EXPANDED_BYTES")
                        output.write(chunk)
                        _check_written_size(archive)
                        digest.update(chunk)
                        size += len(chunk)
                        if progress_callback and size % (16 * 1024 * 1024) == 0:
                            progress_callback("assets", min(94, 70 + round(index * 24 / max(len(asset_entries), 1))), index - 1, len(asset_entries))
                if size != asset.byte_size or digest.hexdigest() != asset.sha256:
                    raise SystemArchiveError("An attachment object failed checksum or size validation.")
                if progress_callback:
                    progress_callback("assets", min(94, 70 + round(index * 24 / max(len(asset_entries), 1))), index, len(asset_entries))

            manifest = {
                **(manifest_metadata or {}),
                "format": archive_format,
                "version": archive_version,
                "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "restore_mode": restore_mode,
                "include_archived": include_archived,
                "canonical_entries": files,
                "assets": {
                    "attachment_records": counts["attachments"],
                    "physical_object_records": counts["asset_objects"],
                    "included_objects": attachment_object_count,
                    "missing_objects": missing_assets,
                    "missing_attachments": missing_attachments,
                    "unbacked_attachments": unbacked_attachments,
                    "complete": missing_assets == 0 and missing_attachments == 0,
                },
                "excluded": [
                    "search_documents", "render_blocks", "headings", "events", "source_artifacts",
                    "temporary_uploads", "asset_derivatives", "logs", "environment", "secrets",
                ],
            }
            encoded_manifest = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            _export_limit(len(encoded_manifest) > settings.canjson_max_line_bytes, "CANJSON_MAX_LINE_BYTES")
            _export_limit(expanded + len(encoded_manifest) > settings.bundle_max_expanded_bytes, "BUNDLE_MAX_EXPANDED_BYTES")
            archive.writestr("manifest.json", encoded_manifest)

        _prepare_restorable_zip(temporary, progress_callback=progress_callback)
        if archive_validator:
            last_report = time.monotonic()
            def heartbeat():
                nonlocal last_report
                if progress_callback and time.monotonic() - last_report >= 1:
                    last_report = time.monotonic()
                    progress_callback("validating", 97, 0, 1)
            archive_validator(temporary, heartbeat=heartbeat)
            if progress_callback:
                progress_callback("validating", 98, 1, 1)
        artifact_id = uuid.uuid4()
        track_archive_object(db, LocalAssetStore(export_root), destination.relative_to(export_root).as_posix())
        published = publish_zip_artifact(
            temporary,
            destination,
            category="export",
            artifact_id=artifact_id,
            required_entries=("manifest.json",),
        )
        if not authorized_export_links(db, included_links, historical=True):
            raise SystemArchiveError("ARCHIVE_ATTACHMENT_UNAVAILABLE")
    finally:
        included_links.close()
        discard_owned_temporary(temporary, category="system_archive_export")
    artifact = ExportArtifact(
        id=artifact_id,
        job_id=job_id,
        conversation_id=None,
        scope_type=scope_type,
        format=archive_format,
        filename=destination.name,
        storage_uri=str(destination),
        sha256=published.sha256,
        byte_size=published.byte_size,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    )
    db.add(artifact)
    db.flush()
    artifact.archive_summary = {"counts": counts, "missing_attachments": missing_attachments}
    return artifact


def restore_system_archive(
    db: Session, archive_path: Path, *, target_root_id: uuid.UUID | None = None,
    owner_mapping: dict[str, str] | None = None, expected_digest: str | None = None,
    system_configuration_choice: str = "keep_target", feature_revision: str | None = None,
    progress_callback=None, heartbeat=None, preflight_storage: bool = False,
) -> dict[str, int]:
    from app.services.exporting.system_archive_preflight import open_system_archive
    from app.services.exporting.system_archive_configuration import CONFIGURATION_MODELS
    if system_configuration_choice not in CONFIGURATION_CHOICES:
        raise SystemArchiveError("Unsupported system-configuration choice.", 422)
    store = get_asset_store()
    try:
        with open_system_archive(archive_path, heartbeat=heartbeat) as checked:
            if expected_digest is not None and checked.content_digest != expected_digest:
                raise SystemArchiveError("Archive changed since preview. Preview it again.", 409)
            adopt_features = system_configuration_choice in FEATURE_CHOICES
            # Ordinary writers take storage locks before modifying content tables.
            # Include the implicit root and any explicit unowned destination.
            targets = {uuid.UUID(value) for value in (owner_mapping or {}).values() if value}
            if target_root_id:
                targets.add(target_root_id)
            watch_restore_accounts(db, targets, adopt_features=adopt_features)
            if adopt_features:
                from app.services.feature_policies import _lock_policy
                _lock_policy(db)
            if db.get_bind().dialect.name == "postgresql":
                from app.services.preferences import _lock as lock_preferences
                for target in sorted(targets):
                    lock_preferences(db, str(target))
                # Personal restores publish objects before writing graph rows.
                # Take the same lock before the table locks, never in reverse.
                if checked.counts.get("asset_objects"):
                    lock_archive_publication(db)
                tables = {model.__tablename__ for model in checked.table_models.values()}
                tables.update(model.__tablename__ for model in CONFIGURATION_MODELS.values())
                # Serialize additive graph writes against concurrent imports and
                # settings updates; the populated target is intentionally kept.
                db.execute(text(f"LOCK TABLE {', '.join(sorted(tables))} IN SHARE ROW EXCLUSIVE MODE"))
            archive, version = checked.archive, checked.version
            if version != 6:
                raise SystemArchiveError("Only the current additive system archive format can be restored.")
            existing_user_ids = {str(value) for (value,) in db.query(User.id).all()}
            mapping = restore_account_mapping(
                db, identities=list(checked.rows("users")), referenced_owners=checked.referenced_owners,
                target_root_id=target_root_id, owner_mapping=owner_mapping, legacy=False,
                allow_legacy_identity=not get_settings().auth_enabled,
            )
            mapped_user_targets = [
                target for source, target in mapping.items()
                if source != "unowned" and target is not None
            ]
            if len(mapped_user_targets) != len(set(mapped_user_targets)):
                raise ArchiveOwnershipError("Map each source account to a distinct target account.")
            # New IDs are private to this transaction until commit. Lock them as
            # a second sorted group before entering the per-source savepoints.
            new_targets = {target for target in mapping.values()
                           if target is not None and str(target) not in existing_user_ids}
            watch_restore_accounts(db, new_targets, new=True)
            merged_counts: dict[str, int] = {"users": len(mapped_user_targets)}
            # Stage the administrator's choice in the same transaction before
            # evaluating any destination. Existing overrides always take precedence.
            if adopt_features:
                from app.services.feature_policies import POLICY_FIELDS, FeaturePolicyConflict, update_feature_policy
                from app.models.support_request import UserLimitOverride
                source_policy = next(iter(checked.rows("feature_policy")), None)
                if not source_policy or not feature_revision or not target_root_id:
                    raise SystemArchiveError("Preview feature changes before adopting them.", 409)
                try:
                    _, changes = update_feature_policy(
                        db, actor_user_id=target_root_id, base_revision=feature_revision,
                        values={key: source_policy[key] for key in POLICY_FIELDS},
                    )
                except FeaturePolicyConflict as exc:
                    raise SystemArchiveError("Feature settings changed. Preview the archive again.", 409) from exc
                merged_counts["feature_changes"] = len(changes)
                # Never replace the quota of an account already on this instance.
                for grant in checked.rows("user_limit_overrides"):
                    target_id = mapping[grant["user_id"]]
                    if target_id is None or str(target_id) in existing_user_ids:
                        continue
                    payload = _decode_payload(UserLimitOverride, grant)
                    payload.update(user_id=target_id, updated_by_user_id=mapping.get(grant.get("updated_by_user_id")),
                                   last_operation_key=None, last_operation_digest=None)
                    db.add(UserLimitOverride(**payload))
                db.flush()
            if preflight_storage:
                from app.services.exporting.archive_capacity import require_restore_capacity
                require_restore_capacity(db, checked, mapping=mapping)
            shared_sources = {name: set() for name in ("profiles", "profile_revisions", "rules", "rule_revisions")}
            # Restore owners of shared learned configuration before accounts
            # that merely hold grants. Otherwise an arbitrary UUID sort can
            # make the first grantee become the new profile/rule owner, and
            # later owner imports would silently attach history to that user.
            configuration_owners = {
                str(row[field])
                for name, field in (("profiles", "owner_user_id"), ("rules", "owner_user_id"))
                for row in checked.rows(name)
                if row.get(field) is not None and str(row[field]) in mapping
            }
            user_sources = sorted(mapping, key=lambda source: (source not in configuration_owners, source))
            from app.services.exporting.personal_restore import restore_personal_archive
            from app.services.exporting.system_archive_user_view import SystemArchiveUserView
            from app.models.archive_restore import ArchivePreferenceAdoption
            from app.schemas.preferences import UserPreferenceUpdate
            from app.services.preferences import PREFERENCE_FIELDS
            for index, source_key in enumerate(user_sources, start=1):
                target_id = mapping[source_key]
                if target_id is None:
                    continue
                view = SystemArchiveUserView(checked, source_key, checked.content_digest, account_mapping=mapping)
                sub_restore_id = uuid.uuid5(
                    target_id, f"system-archive:{checked.content_digest}:{source_key}",
                )
                mapped_existing = str(target_id) in existing_user_ids
                skill_choices = [] if mapped_existing else None
                restored = restore_personal_archive(
                    db, archive_path, owner_user_id=target_id,
                    expected_digest=view.content_digest,
                    include_preferences=not mapped_existing, pending_skill_choices=skill_choices,
                    progress_callback=progress_callback, heartbeat=heartbeat,
                    archive_override=view, restore_id_override=sub_restore_id,
                    record_restore=False, allow_inactive=True,
                )
                for name, count in restored["counts"].items():
                    if name in shared_sources:
                        shared_sources[name].update(view.ids[name])
                        merged_counts[name] = len(shared_sources[name])
                    else:
                        merged_counts[name] = merged_counts.get(name, 0) + count
                merged_counts["preferences_imported"] = (
                    merged_counts.get("preferences_imported", 0)
                    + int(restored["preferences_imported"])
                )
                if mapped_existing:
                    preference_row = next(view.rows("preferences"), None)
                    proposals = {}
                    if preference_row is not None:
                        candidate = UserPreferenceUpdate.model_validate({
                            field: preference_row[field]
                            for field in PREFERENCE_FIELDS
                            if field in preference_row
                        }).model_dump(mode="json", exclude_none=True, exclude_unset=True)
                        if candidate:
                            proposals[source_key] = candidate
                    for skill in skill_choices:
                        proposals[f"skill:{skill['category']}:{source_key}"] = {"_skill": skill}
                    added_choice = False
                    for choice_key, payload in proposals.items():
                        adoption = db.query(ArchivePreferenceAdoption).filter_by(
                            owner_user_id=target_id,
                            content_digest=checked.content_digest,
                            source_key=choice_key,
                        ).with_for_update().one_or_none()
                        if adoption is None:
                            db.add(ArchivePreferenceAdoption(
                                owner_user_id=target_id,
                                content_digest=checked.content_digest,
                                source_key=choice_key,
                                preference_payload=payload,
                            ))
                            added_choice = True
                    if added_choice:
                        # The administrator sees the number of people to notify,
                        # never how many private choices each person has.
                        merged_counts["preferences_pending_choice"] = (
                            merged_counts.get("preferences_pending_choice", 0) + 1
                        )
                if progress_callback:
                    progress_callback("restoring_accounts", min(70, 25 + round(45 * index / max(len(user_sources), 1))),
                                      index, len(user_sources))

            system_skills_added = 0
            if system_configuration_choice in {"merge_non_conflicting", "adopt_features_and_skills"}:
                system_skills_added = _merge_non_conflicting_system_skills(
                    db, checked, mapping, checked.content_digest,
                )
            merged_counts["system_skills_added"] = system_skills_added
            # Access and registration policy always stay with the destination.
            db.flush()
            return merged_counts
    except ArchiveOwnershipError as exc:
        raise SystemArchiveError(str(exc), 409) from exc
    except (zipfile.BadZipFile, IntegrityError, KeyError, TypeError, ValueError, UnicodeError) as exc:
        if isinstance(exc, SystemArchiveError):
            raise
        raise SystemArchiveError("System archive is malformed or incomplete.") from exc


def _merge_non_conflicting_system_skills(db, archive, mapping, digest: str) -> int:
    """Add source system Skills without replacing any target Skill or policy."""
    from app.models.administration import SystemSkill
    from app.services.exporting.archive_skill_bundles import restore_bundle_history

    existing = db.query(SystemSkill).all()
    existing_keys = {row.skill_key for row in existing}
    existing_bundles = {row.bundled_key for row in existing if row.bundled_key}
    existing_defaults = {
        (row.category, row.locale)
        for row in existing
        if row.default_enabled and row.status == "ACTIVE"
    }
    targets: dict[str, uuid.UUID] = {}
    raw_namespace = next(iter(mapping.values()))
    namespace = raw_namespace if isinstance(raw_namespace, uuid.UUID) else uuid.UUID(str(raw_namespace))
    added = 0
    for row in archive.rows("system_skills"):
        if row["skill_key"] in existing_keys or (
            row.get("bundled_key") and row["bundled_key"] in existing_bundles
        ):
            continue
        target_id = uuid.uuid5(namespace, f"system-archive-skill:{digest}:{row['id']}")
        # A deterministic ID makes a retried in-transaction restore safe even
        # if an operator retries after an interrupted request.
        if db.get(SystemSkill, target_id) is not None:
            raise SystemArchiveError("A deterministic system Skill restore identity is already occupied.")
        payload = _decode_payload(SystemSkill, row)
        payload["id"] = target_id
        scope = (row["category"], row["locale"])
        if row["default_enabled"] and scope in existing_defaults:
            # The destination's global default wins. Keep the imported Skill
            # available to administrators, but never silently replace a
            # destination default during a non-conflicting merge.
            payload["default_enabled"] = False
        elif row["default_enabled"] and row["status"] == "ACTIVE":
            existing_defaults.add(scope)
        for field in ("created_by_user_id", "updated_by_user_id"):
            source_id = str(row.get(field)) if row.get(field) else None
            payload[field] = mapping.get(source_id) if source_id else None
        db.add(SystemSkill(**payload))
        targets[row["id"]] = target_id
        existing_keys.add(row["skill_key"])
        if row.get("bundled_key"):
            existing_bundles.add(row["bundled_key"])
        added += 1
    db.flush()
    if targets and "skill_bundle_revisions" in archive.table_models:
        bundle_view = _SystemSkillBundleView(archive, set(targets))
        restore_bundle_history(db, bundle_view, {}, system_targets=targets)
    return added


class _SystemSkillBundleView:
    """Restrict immutable bundle history to the system Skills actually added."""

    def __init__(self, archive, selected_system_skill_ids: set[str]):
        self.archive = archive.archive
        self.heartbeat = archive.heartbeat
        self.table_models = {
            name: model for name, model in archive.table_models.items()
            if name in {"system_skills", "skill_bundle_revisions", "skill_bundle_members", "skill_file_objects"}
        }
        self._selected = {name: [] for name in self.table_models}
        revisions: set[str] = set()
        for row in archive.rows("system_skills"):
            if row["id"] in selected_system_skill_ids:
                self._selected["system_skills"].append(row)
        for row in archive.rows("skill_bundle_revisions"):
            if row.get("system_skill_id") in selected_system_skill_ids:
                self._selected["skill_bundle_revisions"].append(row)
                revisions.add(row["id"])
        hashes: set[str] = set()
        for row in archive.rows("skill_bundle_members"):
            if row["revision_id"] in revisions:
                self._selected["skill_bundle_members"].append(row)
                hashes.add(row["object_sha256"])
        self._selected["skill_file_objects"] = [
            row for row in archive.rows("skill_file_objects") if row["sha256"] in hashes
        ]

    def rows(self, name):
        return iter(self._selected.get(name, ()))


def _restore_rows(db: Session, model, rows: list[dict], overrides: dict[str, Any] | None = None) -> None:
    for index, payload in enumerate(rows, start=1):
        decoded = _decode_payload(model, payload)
        decoded.update(overrides or {})
        db.add(model(**decoded))
        if index % 250 == 0:
            db.flush()
    db.flush()


def _restore_self_referencing_rows(db: Session, model, rows: list[dict], field: str) -> None:
    pending: list[tuple[uuid.UUID, uuid.UUID]] = []
    for index, payload in enumerate(rows, start=1):
        decoded = _decode_payload(model, payload)
        target = decoded.pop(field, None)
        db.add(model(**decoded, **{field: None}))
        if target:
            pending.append((decoded["id"], target))
        if index % 250 == 0:
            db.flush()
    db.flush()
    for row_id, target_id in pending:
        setattr(db.get(model, row_id), field, target_id)


def _model_payload(row) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for prop in inspect(type(row)).column_attrs:
        payload[prop.key] = _encode_value(getattr(row, prop.key))
    return payload


def _encode_value(value):
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return value


def _decode_payload(model, payload: dict[str, Any]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    mapper = inspect(model)
    properties = {prop.key: prop for prop in mapper.column_attrs}
    for key, value in payload.items():
        prop = properties.get(key)
        if prop is None:
            continue
        column_type = prop.columns[0].type
        if value is not None and isinstance(column_type, Uuid):
            value = uuid.UUID(str(value))
        elif value is not None and isinstance(column_type, DateTime):
            value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        output[key] = value
    return output


def _read_jsonl(archive: zipfile.ZipFile, name: str) -> Iterator[dict[str, Any]]:
    try:
        source = archive.open(name)
    except KeyError as exc:
        raise SystemArchiveError(f"System archive is missing {name}.") from exc
    with source:
        limit = get_settings().canjson_max_line_bytes
        while line := source.readline(limit + 1):
            if len(line) > limit:
                raise SystemArchiveError("System archive contains an oversized JSONL record.")
            if line.strip():
                value = _read_json(line)
                if not isinstance(value, dict):
                    raise SystemArchiveError("System archive JSONL records must be objects.")
                yield value


class _ArchiveRows:
    """A repeatable, bounded JSONL iterator, with the validated manifest count."""

    def __init__(self, archive: zipfile.ZipFile, path: str, count: int, heartbeat=None) -> None:
        self.archive, self.path, self.count = archive, path, count
        self.heartbeat = heartbeat

    def __iter__(self):
        for index, row in enumerate(_read_jsonl(self.archive, self.path), start=1):
            if self.heartbeat and index % 250 == 0:
                self.heartbeat()
            yield row

    def __len__(self):
        return self.count


def _validate_members(archive: zipfile.ZipFile) -> None:
    settings = get_settings()
    position = archive.fp.tell()
    size = archive.fp.seek(0, 2)
    archive.fp.seek(position)
    if size > settings.bundle_max_compressed_bytes:
        raise SystemArchiveError("System archive exceeds the upload size limit.", 413)
    infos = archive.infolist()
    if len(infos) > settings.bundle_max_entries:
        raise SystemArchiveError("System archive contains too many files.")
    # Match the exporter's physical entries, not the number of references to
    # them. Streamed JSONL tables are governed by the record and total limits.
    objects = 0
    expanded = 0
    names: set[str] = set()
    for info in infos:
        path = PurePosixPath(info.filename)
        if (
            not info.filename or info.orig_filename != info.filename
            or path.is_absolute() or ".." in path.parts
            or "\\" in info.filename or ":" in info.filename or "\x00" in info.filename
            or path.as_posix() != info.filename.rstrip("/")
        ):
            raise SystemArchiveError("System archive contains an unsafe path.")
        if path.as_posix() in names:
            raise SystemArchiveError("System archive contains duplicate paths.")
        names.add(path.as_posix())
        mode = stat.S_IFMT(info.external_attr >> 16)
        if info.flag_bits & 1 or mode not in {0, stat.S_IFREG, stat.S_IFDIR}:
            raise SystemArchiveError("System archive contains an unsupported file type.")
        expanded += info.file_size
        if expanded > settings.bundle_max_expanded_bytes:
            raise SystemArchiveError("System archive exceeds the expanded size limit.")
        if info.filename.startswith(("assets/objects/", "skills/objects/", "context/objects/")) and not info.is_dir():
            objects += 1
            if objects > settings.bundle_max_objects:
                raise SystemArchiveError("System archive exceeds the object count limit.")
            if info.file_size > settings.bundle_max_object_bytes:
                raise SystemArchiveError("System archive exceeds the object size limit.")
        if info.compress_size and info.file_size / info.compress_size > settings.bundle_max_compression_ratio:
            raise SystemArchiveError("System archive contains an unsafe compression ratio.")


def _validate_canonical_entries(
    archive: zipfile.ZipFile, manifest: dict[str, Any], *, table_names=None, heartbeat=None,
) -> None:
    entries = manifest.get("canonical_entries")
    if not isinstance(entries, list):
        raise SystemArchiveError("System archive manifest is missing canonical entries.")
    expected_paths = {f"data/{name}.jsonl" for name in (TABLE_MODELS if table_names is None else table_names)}
    declared_paths: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise SystemArchiveError("System archive manifest contains an invalid canonical entry.")
        path = entry["path"]
        if path in declared_paths or path not in expected_paths:
            raise SystemArchiveError("System archive manifest contains an unexpected canonical entry.")
        declared_paths.add(path)
        size = 0
        digest = hashlib.sha256()
        try:
            source = archive.open(path)
        except KeyError as exc:
            raise SystemArchiveError(f"System archive is missing {path}.") from exc
        with source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                size += len(chunk)
                digest.update(chunk)
                if heartbeat:
                    heartbeat()
        if size != int(entry.get("byte_size", -1)):
            raise SystemArchiveError("System archive canonical entry failed size validation.")
        if digest.hexdigest() != entry.get("sha256"):
            raise SystemArchiveError("System archive canonical entry failed checksum validation.")
        if sum(1 for _ in _ArchiveRows(archive, path, 0, heartbeat)) != entry.get("record_count"):
            raise SystemArchiveError("System archive canonical entry failed record count validation.")
    if declared_paths != expected_paths:
        raise SystemArchiveError("System archive manifest does not cover all canonical entries.")


def _read_json(data: bytes):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise SystemArchiveError("System archive contains duplicate JSON keys.")
            result[key] = value
        return result

    def invalid_constant(_):
        raise SystemArchiveError("System archive contains an invalid JSON number.")

    try:
        return json.loads(data, object_pairs_hook=pairs, parse_constant=invalid_constant)
    except (ValueError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, SystemArchiveError):
            raise
        raise SystemArchiveError("System archive contains invalid JSON.") from exc


def _read_manifest(archive: zipfile.ZipFile) -> dict[str, Any]:
    try:
        with archive.open("manifest.json") as source:
            data = source.read(min(archive.getinfo("manifest.json").file_size, get_settings().canjson_max_line_bytes) + 1)
    except KeyError as exc:
        raise SystemArchiveError("System archive is missing its manifest.") from exc
    if len(data) > get_settings().canjson_max_line_bytes:
        raise SystemArchiveError("System archive manifest is too large.")
    manifest = _read_json(data)
    if not isinstance(manifest, dict):
        raise SystemArchiveError("System archive manifest must be an object.")
    return manifest


def _validate_asset_entries(archive: zipfile.ZipFile, records: list[dict], *, heartbeat=None) -> None:
    """Validate all objects before creating any rows or promoting any files."""
    checked: dict[str, tuple[str, int]] = {}
    for payload in records:
        entry = payload.get("archive_path")
        if entry is None:
            continue  # A missing source object remains explicitly missing.
        checksum = payload.get("sha256")
        size = payload.get("byte_size")
        if (
            not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum)
            or not isinstance(size, int) or isinstance(size, bool) or size < 0
            or size > get_settings().bundle_max_object_bytes
            or entry != f"assets/objects/{checksum[:2]}/{checksum}"
        ):
            raise SystemArchiveError("System archive contains invalid attachment metadata.")
        if entry not in checked:
            digest = hashlib.sha256()
            actual_size = 0
            try:
                with archive.open(entry) as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        actual_size += len(chunk)
                        if actual_size > size:
                            raise SystemArchiveError("System archive attachment size mismatch.")
                        digest.update(chunk)
                        if heartbeat:
                            heartbeat()
            except KeyError as exc:
                raise SystemArchiveError("System archive attachment is missing.") from exc
            checked[entry] = digest.hexdigest(), actual_size
        if checked[entry] != (checksum, size):
            raise SystemArchiveError("System archive attachment failed checksum or size validation.")
