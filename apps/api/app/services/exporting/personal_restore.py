"""Additive personal restore; the caller owns the final commit and task lifecycle."""
from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from contextlib import nullcontext
from itertools import islice
from pathlib import Path

from sqlalchemy import text, tuple_
from sqlalchemy.orm import Session

from app.services.processing_quotas import get_settings
from app.models.archive_restore import ArchiveRestoreReceipt
from app.models.attachment import AssetObject
from app.models.project import Project
from app.models.user import User
from app.schemas.preferences import UserPreferenceUpdate
from app.services.assets.asset_store import get_asset_store
from app.services.assets.scanner import MimeDetector, scan_attachment, scan_status_allows_use
from app.services.derived_rebuild import rebuild_conversation_derived_data
from app.services.editing.attachment_reference_rewriter import rewrite_attachment_markdown
from app.services.exporting.archive_configuration_restore import restore_configurations
from app.services.exporting.archive_preflight import (
    EMBEDDED_COLUMNS, READER_BLOCK_KEYS, embedded_references, open_personal_archive, references_for,
)
from app.services.exporting.archive_reader_anchors import reconnect_reader_anchors
from app.services.exporting.archive_transaction import lock_archive_publication, track_archive_object
from app.services.exporting.system_archive import TABLE_MODELS, SystemArchiveError, _decode_payload
from app.services.preferences import update_preferences


def prior_personal_restore(receipt, *, include_preferences):
    # The receipt belongs to the original transaction. Replaying it cannot
    # import preferences or undo a later edit by the account owner.
    result = dict(receipt.result)
    requested = result.pop("_include_preferences", None)
    return {**result, "already_restored": True, "preferences_imported": False,
            "restore_options_not_applied": requested != include_preferences}


def restore_personal_archive(db: Session, path: Path, *, owner_user_id: uuid.UUID,
                             expected_digest: str, include_preferences: bool = False,
                             progress_callback=None, heartbeat=None, archive_override=None,
                             restore_id_override: uuid.UUID | None = None,
                             record_restore: bool = True, allow_inactive: bool = False,
                             pending_skill_choices: list[dict] | None = None):
    archive_context = (
        open_personal_archive(path, heartbeat=heartbeat)
        if archive_override is None else nullcontext(archive_override)
    )
    with archive_context as archive:
        if archive.content_digest != expected_digest:
            raise SystemArchiveError("Archive changed since preview. Preview it again.", 409)
        if db.get_bind().dialect.name == "postgresql":
            key = int.from_bytes(hashlib.sha256(f"archive-restore:{owner_user_id}:{expected_digest}".encode()).digest()[:8], "big", signed=True)
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
        owner = db.get(User, owner_user_id, populate_existing=True)
        if owner is None or (not allow_inactive and not owner.can_login):
            raise SystemArchiveError("The restore account is unavailable.", 403)
        previous = db.get(ArchiveRestoreReceipt, (owner_user_id, expected_digest), populate_existing=True) if record_restore else None
        if previous:
            return prior_personal_restore(previous, include_preferences=include_preferences)
        if record_restore:
            # System restores check all mapped accounts together before the
            # first user view. Personal restores own their account fence here.
            from app.services.account_storage import watch_restore_accounts
            from app.services.exporting.archive_capacity import require_restore_capacity
            watch_restore_accounts(db, [owner_user_id])
            require_restore_capacity(db, archive, personal=owner_user_id)
        from app.services.exporting.archive_user_features import (
            archive_collection_counts, personal_collection_capacity, require_collection_capacity,
        )
        require_collection_capacity(personal_collection_capacity(
            db, owner_user_id, archive_collection_counts(archive), expected_digest, lock=True,
        ))
        if db.get_bind().dialect.name == "sqlite" and not db.connection().connection.driver_connection.in_transaction:
            # sqlite3 legacy transaction mode otherwise treats the SAVEPOINT
            # as the outer transaction and RELEASE would commit prematurely.
            db.connection().exec_driver_sql("BEGIN")
        # Everything after the successful preview is one nested transaction.
        # The worker can still roll back the outer transaction after this returns.
        with db.begin_nested():
            restore_id = restore_id_override or uuid.uuid5(owner_user_id, f"personal-archive:{expected_digest}")
            def target(name, source):
                return uuid.uuid5(restore_id, f"{name}:{source}") if source is not None else None
            attachment_map = {uuid.UUID(source): target("attachments", source) for source in archive.ids["attachments"]}
            pending_anchors = defaultdict(set)
            def embedded(value, reader_row):
                if isinstance(value, list): return [embedded(item, reader_row) for item in value]
                if isinstance(value, dict):
                    if reader_row and not READER_BLOCK_KEYS.isdisjoint(value):
                        model, column, row_id = reader_row
                        pending_anchors[model, column].add(row_id)
                    output = {key: embedded(item, reader_row) for key, item in value.items()}
                    for key, name in embedded_references(value, reader=reader_row is not None).items():
                        if value.get(key) is not None: output[key] = str(target(name, value[key]))
                    return output
                return value
            asset_metadata = {}
            assets, missing = _restore_assets(db, archive, progress_callback, asset_metadata)
            names = {name for name, in db.query(Project.name).filter_by(owner_user_id=owner_user_id)}
            pending_conflicts = []
            first_projects, first_conversations, restored_project_ids = [], [], []
            order = ("projects", "conversations", "messages", "message_versions", "attachments",
                     "project_conversations", "attachment_occurrences", "source_refs", "annotations", "notebooks", "reading_positions")
            for step, name in enumerate(order):
                model = TABLE_MODELS[name]
                for index, row in enumerate(archive.rows(name), start=1):
                    decoded = _decode_payload(model, row)
                    decoded["id"] = target(name, row["id"])
                    for field, table in references_for(name, model).items():
                        source = row.get(field)
                        if field == "asset_object_id": decoded[field] = assets.get(source)
                        elif source is not None and table is not None: decoded[field] = target(table, source)
                    if "owner_user_id" in decoded: decoded["owner_user_id"] = owner_user_id
                    if "subject_key" in decoded: decoded["subject_key"] = str(owner_user_id)
                    for field in EMBEDDED_COLUMNS.get(name, ()):
                        if field in decoded:
                            reader_row = (model, field, decoded["id"]) if name != "attachments" else None
                            decoded[field] = embedded(decoded[field], reader_row)
                    for field in ("display_text", "comment_markdown", "description_markdown", "summary"):
                        if isinstance(decoded.get(field), str):
                            decoded[field] = rewrite_attachment_markdown(decoded[field], attachment_map)
                    # Derived plain_text/blocks are rebuilt below from canonical
                    # Markdown. Metadata and literal code are not URI bindings.
                    if name == "notebooks":
                        for block in decoded.get("blocks") or []:
                            if isinstance(block, dict) and isinstance(block.get("markdown"), str):
                                block["markdown"] = rewrite_attachment_markdown(block["markdown"], attachment_map)
                    if name == "projects":
                        restored_project_ids.append(decoded["id"])
                        original, suffix = decoded["name"], 1
                        while decoded["name"] in names:
                            suffix += 1; decoded["name"] = f"{original} (restored {suffix})"
                        names.add(decoded["name"]); decoded["is_default"] = False
                        if len(first_projects) < 20: first_projects.append(str(decoded["id"]))
                    if name == "conversations":
                        decoded["offline_revision"] = 1
                        if len(first_conversations) < 20: first_conversations.append(str(decoded["id"]))
                    # Preflight checked that current_version_id belongs to this
                    # message. It is a remapped UUID without an immediate FK, so
                    # insert it in this same transaction instead of a second pass.
                    if name == "message_versions": decoded["blocks"] = []
                    if name == "attachments":
                        decoded["import_id"] = None
                        if not row.get("asset_object_id") or row["asset_object_id"] in missing:
                            decoded["asset_object_id"] = None
                            decoded["status"] = "missing"
                            decoded["resolution_status"] = "missing"
                        elif decoded.get("asset_object_id"):
                            decoded["scan_status"], decoded["detected_mime_type"] = asset_metadata[decoded["asset_object_id"]]
                    if name in {"annotations", "notebooks"} and decoded.get("conflict_of_id"):
                        pending_conflicts.append((model, decoded["id"], decoded["conflict_of_id"]))
                        decoded["conflict_of_id"] = None
                    if name in {"annotations", "notebooks", "reading_positions"}: decoded["revision"] = 1
                    if name == "notebooks":
                        for block in decoded["blocks"]:
                            if isinstance(block, dict) and block.get("id"):
                                block["id"] = str(uuid.uuid5(restore_id, f"notebook-block:{row['id']}:{block['id']}"))
                    db.add(model(**decoded))
                    if index % 250 == 0:
                        db.flush()
                        _report(progress_callback, "restoring", 15 + round(step * 55 / len(order)), index, archive.counts[name])
                db.flush()
            for model, row_id, conflict_id in pending_conflicts:
                db.get(model, row_id).conflict_of_id = conflict_id
            db.flush()
            _report(progress_callback, "restoring_configuration", 72, 0, 1)
            configuration = restore_configurations(
                db, archive, owner_user_id, apply_skill_selections=pending_skill_choices is None,
            )
            if pending_skill_choices is not None:
                from app.services.exporting.archive_configuration_restore import mapped_skill_choices
                pending_skill_choices.extend(mapped_skill_choices(db, archive, owner_user_id, configuration["skills"]))
            from app.services.exporting.archive_context import restore_context
            restore_context(db, archive, target)
            from app.services.exporting.archive_user_features import restore_personal_features
            # The administrator can restore an inactive account without
            # enabling it. Keep the same account fence for every nested write.
            restore_personal_features(db, archive, owner_user_id, target, allow_inactive=allow_inactive)
            if include_preferences:
                for row in archive.rows("preferences"):
                    update_preferences(
                        db, UserPreferenceUpdate.model_validate({
                            key: row[key] for key in UserPreferenceUpdate.model_fields if key in row
                        }), str(owner_user_id), allow_inactive=allow_inactive,
                    )
            from app.services.preferences import preserve_restored_manual_positions
            preserve_restored_manual_positions(
                db, str(owner_user_id), restored_project_ids, allow_inactive=allow_inactive,
            )
            for index, source in enumerate(sorted(archive.ids["conversations"]), start=1):
                rebuild_conversation_derived_data(db, target("conversations", source))
                _report(progress_callback, "rebuilding", 75 + round(20 * index / max(1, archive.counts["conversations"])), index, archive.counts["conversations"])
            reconnect_reader_anchors(db, pending_anchors, heartbeat=archive.heartbeat)
            result = {"restore_id": str(restore_id), "counts": archive.counts,
                "project_ids": first_projects, "conversation_ids": first_conversations,
                "missing_assets": archive.preview()["missing_assets"], "preferences_imported": bool(include_preferences and archive.counts["preferences"]),
                "already_restored": False}
            if record_restore:
                db.add(ArchiveRestoreReceipt(owner_user_id=owner_user_id, content_digest=expected_digest,
                                            restore_id=restore_id,
                                            result={**result, "_include_preferences": include_preferences}))
            db.flush()
            _report(progress_callback, "publishing", 99, 1, 1)
        return result


def _report(callback, phase, progress, done, total):
    if callback: callback(phase, progress, done, total)


def _locked_asset_rows(db, rows):
    # Serialize archive publication only. A transaction lock per digest exhausts
    # the PostgreSQL shared lock table before large archives can be committed.
    lock_needed = db.get_bind().dialect.name == "postgresql"
    source = iter(rows)
    while batch := list(islice(source, 200)):
        keys = {(r["sha256"], r["byte_size"]) for r in batch if r.get("archive_path")}
        existing = {}
        if keys:
            if lock_needed:
                lock_archive_publication(db)
                lock_needed = False
            objects = (db.query(AssetObject)
                       .filter(tuple_(AssetObject.sha256, AssetObject.byte_size).in_(keys))
                       .order_by(AssetObject.id).populate_existing().with_for_update())
            existing = {(obj.sha256, obj.byte_size): obj for obj in objects}
        for row in batch:
            yield row, existing
        db.flush()


def _restore_assets(db, archive, callback, metadata=None):
    store, mapped, missing = get_asset_store(), {}, set()
    detector = MimeDetector()
    rows = _locked_asset_rows(db, archive.rows("asset_objects"))
    for index, (row, objects) in enumerate(rows, start=1):
        entry = row.get("archive_path")
        if not entry:
            # A digest without bytes is not proof of possession of another
            # account's deduplicated object. Keep this reference missing.
            mapped[row["id"]] = None; missing.add(row["id"]); continue
        identity = row["sha256"], row["byte_size"]
        existing = objects.get(identity)
        if existing is not None:
            from app.services.assets.lifecycle import can_rehydrate_deleted_asset
            if existing.status == "deleted":
                if not can_rehydrate_deleted_asset(db, existing):
                    raise SystemArchiveError("A matching archive object is protected or awaiting deletion.")
            elif (existing.status != "available" or existing.deleted_at is not None
                  or existing.scan_status in {"infected", "quarantined"}):
                raise SystemArchiveError("A matching archive object is unavailable.")
        reusable = False
        if (existing and existing.status == "available" and scan_status_allows_use(existing.scan_status)
                and (existing.storage_deleted_at is None or existing.storage_backend == store.backend == "local")):
            try:
                with store.resolve_key(existing.storage_key).open("rb") as source:
                    reusable = hashlib.file_digest(source, "sha256").hexdigest() == row["sha256"]
            except (ValueError, FileNotFoundError): pass
        if reusable:
            existing.storage_deleted_at = None
            mapped[row["id"]] = existing.id
            if metadata is not None:
                metadata[existing.id] = existing.scan_status, existing.detected_mime_type
            continue
        with archive.archive.open(entry) as source:
            staged = store.stage(source, max_bytes=get_settings().bundle_max_object_bytes, quarantine=True)
        try:
            if staged.sha256 != row["sha256"] or staged.byte_size != row["byte_size"]:
                raise SystemArchiveError("Archive attachment changed after preview.")
            scan = scan_attachment(staged.path)
            if not scan.allowed_by_policy:
                raise SystemArchiveError("Archive attachment was rejected by the configured scanner.")
            mime, extension = detector.detect(staged.path)
            key = store.object_key()
            track_archive_object(db, store, key)
            store.promote(staged.path, key)
            if existing is None:
                existing = AssetObject(id=uuid.uuid4(), sha256=row["sha256"], byte_size=row["byte_size"], detected_mime_type=mime,
                    detected_extension=extension, storage_backend=store.backend, storage_key=key,
                    scan_status=scan.status, status="available")
                db.add(existing)
                objects[identity] = existing
            else:
                existing.storage_backend, existing.storage_key = store.backend, key
                existing.detected_mime_type, existing.detected_extension = mime, extension
                existing.scan_status, existing.status = scan.status, "available"
                existing.deleted_at = existing.storage_deleted_at = None
            mapped[row["id"]] = existing.id
            if metadata is not None:
                metadata[existing.id] = existing.scan_status, existing.detected_mime_type
        finally:
            staged.path.unlink(missing_ok=True)
        _report(callback, "restoring_assets", min(14, round(14 * index / max(1, archive.counts["asset_objects"]))), index, archive.counts["asset_objects"])
    return mapped, missing
