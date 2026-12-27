"""Root-owned system restore tasks with persistent, paginated ownership review."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from sqlalchemy import text

from app.models.administration import SystemBackupRecord
from app.models.archive_restore import ArchiveRestoreAccount, ArchiveRestoreReceipt
from app.models.background_job import BackgroundJob
from app.models.export_artifact import ExportArtifact
from app.models.user import User
from app.services.exporting.archive_jobs import (
    ACTIVE, UPLOAD_SCOPE, _existing, _lock_key, _new_job, _upload, _utc,
    owned_preview, receive_archive, request_archive_upload_release,
    require_account,
)
from app.services.exporting.system_archive import CONFIGURATION_CHOICES, SystemArchiveError, restore_system_archive
from app.services.exporting.system_archive_preflight import open_system_archive


from app.services.exporting.archive_task_status import SYSTEM_JOB_TYPES, sync_system_archive_record  # noqa: F401


def require_archive_admin(db, owner):
    user = require_account(db, owner)
    if user.role != "ADMIN":
        raise SystemArchiveError("System archive not found.", 404)
    return user


def receive_system_archive(db, source, *, owner, key):
    require_archive_admin(db, owner)
    return receive_archive(db, source, owner=owner, key=key, scope="system")


def system_preview(db, owner, preview_id, *, ready=True):
    require_archive_admin(db, owner)
    preview = owned_preview(db, owner, preview_id, scope="system")
    if ready and preview.status != "committed":
        raise SystemArchiveError("Wait for a successful archive preview before confirming restore.", 409)
    return preview


def account_rows(db, preview_id):
    return db.query(ArchiveRestoreAccount).filter_by(preview_job_id=preview_id).order_by(ArchiveRestoreAccount.source_key)


def ownership_revision(db, preview_id):
    digest = hashlib.sha256()
    for row in account_rows(db, preview_id).yield_per(250):
        digest.update(json.dumps([row.source_key, row.decision, str(row.target_user_id) if row.target_user_id else None], separators=(",", ":")).encode())
    return digest.hexdigest()


def _active_restore(db, owner, preview_id):
    return db.query(BackgroundJob.id).filter(BackgroundJob.owner_user_id == owner,
        BackgroundJob.job_type == "system_archive_restore", BackgroundJob.status.in_(ACTIVE),
        BackgroundJob.idempotency_key.startswith(f"system-restore:{preview_id}:")).first() is not None


def _review_lock(db, owner, preview_id):
    _lock_key(db, owner, "system_archive_review", str(preview_id))


def update_account_choice(db, *, owner, preview_id, source_key, decision, target_user_id, base_revision):
    preview = system_preview(db, owner, preview_id)
    _review_lock(db, owner, preview_id)
    if _active_restore(db, owner, preview_id) or db.get(ArchiveRestoreReceipt, (owner, preview.result["content_digest"])):
        raise SystemArchiveError("This archive already has a confirmed restore. View its task before changing ownership.", 409)
    if ownership_revision(db, preview_id) != base_revision:
        raise SystemArchiveError("Ownership choices changed in another view. Refresh before saving.", 409)
    _upload(db, preview, lock=True)
    row = db.get(ArchiveRestoreAccount, (preview_id, source_key))
    if row is None:
        raise SystemArchiveError("Archive source account not found.", 404)
    if row.source_role == "ADMIN":
        raise SystemArchiveError("An archived Root Admin must map to the current Root Admin.", 409)
    if decision == "NEW":
        if row.source_role != "USER" or target_user_id is not None:
            raise SystemArchiveError("Only archived ordinary identities can create a new account.", 422)
        if db.query(User.id).filter(User.normalized_email == row.normalized_email).first():
            raise SystemArchiveError("This email already exists. Select an existing target account.", 409)
        row.decision, row.target_user_id = "NEW", None
    elif decision == "EXISTING":
        target = db.get(User, target_user_id) if target_user_id else None
        if target is None:
            raise SystemArchiveError("An ownership mapping target is unavailable.", 409)
        row.decision, row.target_user_id = "EXISTING", target.id
    else:
        raise SystemArchiveError("Unsupported ownership decision.", 422)
    db.flush()
    return ownership_revision(db, preview_id)


def _confirmed_mapping(db, preview, owner):
    mapping, destinations = {}, set()
    for row in account_rows(db, preview.id).yield_per(250):
        if row.decision == "NEW":
            if row.source_role != "USER" or db.query(User.id).filter(User.normalized_email == row.normalized_email).first():
                raise SystemArchiveError("An archived email already exists. Review ownership before restoring.", 409)
            continue
        if row.decision == "UNSET" or row.target_user_id is None or db.get(User, row.target_user_id) is None:
            raise SystemArchiveError("Choose a target account for every unresolved source before restoring.", 409)
        if row.source_role == "ADMIN" and row.target_user_id != owner:
            raise SystemArchiveError("An archived Root Admin must map to the current Root Admin.", 409)
        if preview.result.get("configuration_included") and row.source_key != "unowned":
            if row.target_user_id in destinations:
                raise SystemArchiveError("Configuration restore requires a distinct target for each archived account.", 409)
            destinations.add(row.target_user_id)
        mapping[row.source_key] = str(row.target_user_id)
    return mapping


def queue_system_restore(
    db, *, owner, preview_id, expected_digest, base_revision,
    system_configuration_choice="keep_target",
):
    preview = system_preview(db, owner, preview_id)
    if system_configuration_choice not in CONFIGURATION_CHOICES:
        raise SystemArchiveError("Unsupported system-configuration choice.", 422)
    _review_lock(db, owner, preview_id)
    if preview.result.get("content_digest") != expected_digest:
        raise SystemArchiveError("Archive changed since preview. Preview it again.", 409)
    revision = ownership_revision(db, preview_id)
    if revision != base_revision:
        raise SystemArchiveError("Ownership choices changed. Review them before confirming.", 409)
    key = f"system-restore:{preview.id}:{revision}:{system_configuration_choice}"
    existing = _existing(db, owner, "system_archive_restore", key)
    if existing and existing.status != "cancelled":
        return existing
    previous = db.get(ArchiveRestoreReceipt, (owner, expected_digest))
    if previous is None:
        _upload(db, preview, lock=True)
        _confirmed_mapping(db, preview, owner)
    job = _new_job(db, owner, "system_archive_restore", key, {
        "parent_task_id": str(preview.id), "content_digest": expected_digest, "ownership_revision": revision,
        "system_configuration_choice": system_configuration_choice,
    })
    db.add(SystemBackupRecord(operation="RESTORE", status="QUEUED", requested_by_user_id=owner,
        background_job_id=job.id, content_digest=expected_digest, summary={}))
    db.flush()
    return job


def discard_system_upload(db, *, owner, preview_id):
    preview = system_preview(db, owner, preview_id, ready=False)
    _review_lock(db, owner, preview_id)
    artifact = db.query(ExportArtifact).filter_by(job_id=preview.id, scope_type=UPLOAD_SCOPE).with_for_update().one_or_none()
    if artifact is None:
        return None
    if preview.status in ACTIVE or _active_restore(db, owner, preview.id):
        raise SystemArchiveError("Cancel or finish the archive task before removing its upload.", 409)
    return request_archive_upload_release(db, preview, artifact=artifact)


def _save_source_accounts(db, job, archive):
    db.query(ArchiveRestoreAccount).filter_by(preview_job_id=job.id).delete(synchronize_session=False)
    source_root = False
    for index, row in enumerate(archive.rows("users"), start=1):
        root = row["role"] == "ADMIN"
        source_root |= root
        db.add(ArchiveRestoreAccount(preview_job_id=job.id, source_key=row["id"], source_role=row["role"],
            normalized_email=row["normalized_email"], display_name=row.get("display_name"),
            # Every non-root source requires an explicit administrator decision,
            # even when its email appears unused. The collision flag is only a
            # suggestion; no account is auto-created or auto-merged at preview.
            decision="ROOT" if root else "UNSET", target_user_id=job.owner_user_id if root else None))
        if index % 250 == 0:
            db.flush()
    for source in sorted(archive.referenced_owners):
        if source != "unowned":
            continue
        db.add(ArchiveRestoreAccount(preview_job_id=job.id, source_key=source,
            source_role="UNOWNED", decision="EXISTING" if source_root else "UNSET",
            target_user_id=job.owner_user_id if source_root else None))
    db.flush()


def _system_configuration_conflicts(db, archive):
    from app.models.access import InstanceAccessSetting
    from app.models.administration import InstanceFeaturePolicy, SystemSkill
    source_skills = list(archive.rows("system_skills"))
    target_skills = db.query(SystemSkill).all()
    target_keys = {row.skill_key for row in target_skills}
    target_bundled = {row.bundled_key for row in target_skills if row.bundled_key}
    collisions = sum(
        row["skill_key"] in target_keys
        or bool(row.get("bundled_key") and row["bundled_key"] in target_bundled)
        for row in source_skills
    )
    from app.services.feature_policies import POLICY_FIELDS, feature_policy_revision, get_feature_policy
    has_policy = db.get(InstanceFeaturePolicy, 1) is not None
    target = get_feature_policy(db)
    source = next(iter(archive.rows("feature_policy")), {})
    return {
        "feature_revision": feature_policy_revision(target),
        "feature_changes": [
            {"field": key, "current": getattr(target, key), "incoming": source[key]}
            for key in POLICY_FIELDS if key in source and getattr(target, key) != source[key]
        ],
        "account_overrides": archive.counts.get("user_limit_overrides", 0),
        "system_skill_keys": collisions,
        "target_has_feature_policy": has_policy,
        "target_has_access_policy": db.get(InstanceAccessSetting, 1) is not None,
        "access_policy_retained": True,
    }


def process_system_archive_job(db, job, report):
    require_archive_admin(db, job.owner_user_id)
    payload, last_report = job.payload or {}, 0.0
    phase_state = ["validating", 5, 0, 1]
    def progress(phase, percent, done, total):
        nonlocal last_report
        phase_state[:] = [phase, percent, done, total]
        last_report = time.monotonic()
        report(*phase_state)
    def heartbeat():
        nonlocal last_report
        if time.monotonic() - last_report >= 1:
            last_report = time.monotonic()
            report(*phase_state)
    preview = job if job.job_type == "system_archive_preflight" else system_preview(db, job.owner_user_id, uuid.UUID(payload["parent_task_id"]))
    if job.job_type == "system_archive_restore":
        _review_lock(db, job.owner_user_id, preview.id)
        if preview.result.get("content_digest") != payload.get("content_digest"):
            raise SystemArchiveError("Archive changed since preview. Preview it again.", 409)
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int.from_bytes(hashlib.sha256(b"system-archive-restore").digest()[:8], "big", signed=True)})
        previous = db.get(
            ArchiveRestoreReceipt, (job.owner_user_id, payload["content_digest"]),
            populate_existing=True,
        )
        if previous:
            if ownership_revision(db, preview.id) != payload["ownership_revision"]:
                raise SystemArchiveError("Ownership choices changed. Confirm a new restore from the preview.", 409)
            result = dict(previous.result)
            prior_ownership = result.pop("_ownership_revision", None)
            # Preflight found a receipt before offering any choices. Ownership
            # is read-only, and the UI submits the default only to look it up.
            # Still distinguish a different choice on the original preview.
            choice = payload.get("system_configuration_choice", "keep_target")
            lookup_only = preview.result.get("already_restored") is True and choice == "keep_target"
            changed = not lookup_only and (
                prior_ownership != payload["ownership_revision"]
                or result.get("system_configuration_choice") != choice
            )
            request_archive_upload_release(db, preview)
            return {**result, "already_restored": True, "parent_task_id": str(preview.id),
                    "restore_options_not_applied": changed, "preferences_imported": False,
                    "preferences_pending_choice": 0}
    artifact, path = _upload(db, preview, check_expiry=job.job_type == "system_archive_preflight", lock=True)
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
            heartbeat()
    if digest.hexdigest() != artifact.sha256:
        raise SystemArchiveError("The uploaded archive changed. Upload it again.", 409)
    if job.job_type == "system_archive_preflight":
        with open_system_archive(path, heartbeat=heartbeat) as archive:
            _save_source_accounts(db, job, archive)
            result = archive.preview()
            result.pop("source_accounts", None)
            return {**result, "account_count": account_rows(db, job.id).count(),
                    "system_configuration_conflicts": _system_configuration_conflicts(db, archive),
                    "already_restored": db.get(ArchiveRestoreReceipt, (job.owner_user_id, archive.content_digest)) is not None,
                    "expires_at": _utc(artifact.expires_at).isoformat()}
    if ownership_revision(db, preview.id) != payload["ownership_revision"]:
        raise SystemArchiveError("Ownership choices changed. Confirm a new restore from the preview.", 409)
    mapping = _confirmed_mapping(db, preview, job.owner_user_id)
    counts = restore_system_archive(db, path, target_root_id=job.owner_user_id, owner_mapping=mapping,
        expected_digest=payload["content_digest"],
        system_configuration_choice=payload.get("system_configuration_choice", "keep_target"),
        feature_revision=preview.result.get("system_configuration_conflicts", {}).get("feature_revision"),
        progress_callback=progress, heartbeat=heartbeat, preflight_storage=True)
    result = {"restore_id": str(uuid.uuid5(job.owner_user_id, f"system-archive:{payload['content_digest']}")),
        "counts": counts, "parent_task_id": str(preview.id), "already_restored": False,
        "missing_assets": preview.result.get("missing_assets", 0),
        "preferences_imported": bool(counts.get("preferences_imported")),
        "preferences_pending_choice": counts.get("preferences_pending_choice", 0),
        "system_configuration_choice": payload.get("system_configuration_choice", "keep_target")}
    db.add(ArchiveRestoreReceipt(owner_user_id=job.owner_user_id, content_digest=payload["content_digest"],
        restore_id=uuid.UUID(result["restore_id"]),
        result={**result, "_ownership_revision": payload["ownership_revision"]}))
    db.flush()
    request_archive_upload_release(db, preview, artifact=artifact)
    return result
