"""Audited instance/account quotas. Zero is unlimited, never an environment fallback."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from functools import cache

from sqlalchemy import bindparam, literal, select, text
from sqlalchemy.orm import Bundle, Session

from app.core.config import get_settings
from app.models.administration import InstanceFeaturePolicy


from app.services.quota_fields import EXTRA

POLICY_FIELDS = (
    *(spec[0] for spec in EXTRA.values()),
    "allow_share_links",
    "allow_public_share",
    "allow_share_password",
    "allow_user_skills",
    "allow_skill_import",
    "allow_user_import",
    "storage_quota_enabled", "maximum_storage_bytes",
    "maximum_import_size_mb",
    "maximum_merge_message_count",
    "export_retention_minutes",
    "export_release_on_close",
)


class FeaturePolicyConflict(ValueError):
    """The caller's displayed configuration is no longer current."""


def feature_policy_revision(row: InstanceFeaturePolicy) -> str:
    # Read-only default rows can be rolled back. Timestamps must not make an
    # unchanged default policy look like a concurrent edit.
    content = json.dumps({field: getattr(row, field) for field in POLICY_FIELDS}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode()).hexdigest()


def _lock_policy(db: Session) -> None:
    if db.get_bind().dialect.name == "postgresql":
        key = int.from_bytes(hashlib.sha256(b"instance-feature-policy:1").digest()[:8], "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def _initial_limits() -> dict[str, int]:
    """Seed read-only previews and persisted policies identically, including 0."""
    from app.services.processing_quotas import SETTING_FIELDS
    settings = get_settings()
    limits = {"maximum_import_size_mb": settings.max_import_file_size_mb}
    for key, (name, unit) in SETTING_FIELDS.items():
        field, minimum, _, _ = EXTRA[key]
        configured = int(getattr(settings, name))
        limits[field] = max(minimum, (configured + unit - 1) // unit)
    return limits


def get_feature_policy(db: Session) -> InstanceFeaturePolicy:
    row = db.get(InstanceFeaturePolicy, 1)
    if row is None:
        # Serialize initial creation too, including readers of a new instance.
        _lock_policy(db)
        row = db.get(InstanceFeaturePolicy, 1, populate_existing=True)
    if row is None:
        row = InstanceFeaturePolicy(id=1, **_initial_limits())
        db.add(row)
        db.flush()
    return row


def seed_new_installation_policy(db: Session) -> None:
    """Run only alongside the first administrator provision on an empty installation."""
    from app.models.conversation import Conversation
    from app.models.user import User
    from app.services.auth import ROOT_ADMIN_USER_ID

    _lock_policy(db)
    if db.get(InstanceFeaturePolicy, 1, populate_existing=True) is not None:
        return
    # Migration 0030 inserts the unconfigured root user even on an empty database.
    if db.scalar(select(User.id).where(
        (User.id != ROOT_ADMIN_USER_ID) | User.normalized_email.is_not(None)
    ).limit(1)) or db.scalar(select(Conversation.id).limit(1)):
        return
    row = get_feature_policy(db)
    row.storage_quota_enabled = True
    row.maximum_background_tasks = 1
    row.maximum_merge_message_count = 0
    row.maximum_message_edit_chars = 0
    row.maximum_content_request_mb = 0
    row.maximum_batch_action_count = 0
    row.maximum_share_selected_count = 0
    row.maximum_annotation_chars = 0
    row.maximum_notebook_blocks = 0
    row.maximum_notebook_block_chars = 0


def update_feature_policy(
    db: Session,
    *,
    actor_user_id: uuid.UUID,
    values: dict,
    base_revision: str | None = None,
) -> tuple[InstanceFeaturePolicy, dict[str, dict[str, object]]]:
    _lock_policy(db)
    row = db.scalar(select(InstanceFeaturePolicy).where(InstanceFeaturePolicy.id == 1)
                    .with_for_update().execution_options(populate_existing=True))
    if row is None:
        row = get_feature_policy(db)
    if base_revision is not None and feature_policy_revision(row) != base_revision:
        raise FeaturePolicyConflict("FEATURE_POLICY_CHANGED")
    changes: dict[str, dict[str, object]] = {}
    for field in POLICY_FIELDS:
        if field not in values or values[field] is None:
            continue
        previous = getattr(row, field)
        current = values[field]
        if previous != current:
            setattr(row, field, current)
            changes[field] = {"from": previous, "to": current}
    row.updated_by_user_id = actor_user_id
    if changes:
        row.updated_at = datetime.now(timezone.utc)
    db.flush()
    return row, changes


def limit_bounds() -> dict[str, int]:
    # Representable database values, not hidden deployment quotas. Existing
    # environments only seed a new policy; subsequent writes are authoritative.
    return {"import_size_mb": 2147483647,
            "merge_message_count": 2147483647}


def deployment_bounds(db=None) -> dict[str, int]:
    from app.services.adaptive_import.append_choices import MAX_RANGES, MAX_SELECTION, MAX_SELECTION_BYTES
    from app.services.extension_transfer import CHUNK_BYTES
    settings = get_settings()
    policy = scoped_policy(db) if db is not None else None
    if policy is not None:
        from app.services.processing_quotas import SETTING_FIELDS
        settings = settings.model_copy(update={name: policy[key] * unit for key, (name, unit) in SETTING_FIELDS.items()})
    return {"legacy_append_indexes": policy["append_legacy_indexes"] if policy else MAX_SELECTION,
            "append_ranges": policy["append_ranges"] if policy else MAX_RANGES,
            "append_decision_kib": policy["append_decision_kib"] if policy else MAX_SELECTION_BYTES // 1024,
            "canonical_messages": settings.canjson_max_messages, "canonical_line_mib": settings.canjson_max_line_bytes // (1024 * 1024),
            "canonical_depth": settings.canjson_max_json_depth, "canonical_ratio": settings.canjson_max_compression_ratio,
            "extension_chunk_mib": CHUNK_BYTES // (1024 * 1024), "gateway_mb": 0, "ordinary_file_mb": policy["import_size_mb"] if policy else 0,
            "ordinary_session_mb": policy["import_total_mb"] if policy else 0, "attachment_mb": policy["attachment_size_mb"] if policy else 0,
            "bundle_compressed_mib": settings.bundle_max_compressed_bytes // (1024 * 1024),
            "bundle_expanded_mib": settings.bundle_max_expanded_bytes // (1024 * 1024),
            "bundle_object_mib": settings.bundle_max_object_bytes // (1024 * 1024),
            "bundle_entries": settings.bundle_max_entries, "bundle_objects": settings.bundle_max_objects,
            "compression_ratio": settings.bundle_max_compression_ratio, "path_depth": settings.bundle_max_path_depth,
            "worker_queue": settings.upload_queue_max_size, "memory_reserve_mib": settings.upload_memory_reserve_mb}


@cache
def _policy_query():
    """Reuse the column layout only. Bind the owner and execute for every read."""
    from app.models.support_request import UserLimitOverride

    # Even before the instance singleton exists, return any account override.
    singleton = select(literal(1).label("id")).subquery()
    return (
        select(Bundle("defaults", *InstanceFeaturePolicy.__table__.c),
               Bundle("account", *UserLimitOverride.__table__.c))
        .select_from(singleton)
        .outerjoin(InstanceFeaturePolicy, InstanceFeaturePolicy.id == singleton.c.id)
        .outerjoin(UserLimitOverride, UserLimitOverride.user_id == bindparam("owner"))
        .execution_options(autoflush=False)
    )


def scoped_policy(db, user_id=None, *, initialize=True):
    from app.models.support_request import UserLimitOverride

    if user_id and not initialize:
        # A long-lived session can still hold last request's policy. Read
        # columns without populating or flushing either managed object.
        row, override = db.execute(_policy_query(), {"owner": user_id}).one()

        def current(model, key, snapshot):
            local = db.identity_map.get(db.identity_key(model, key))
            return local if local is not None and db.is_modified(local) else snapshot

        return resolve_policy(
            current(InstanceFeaturePolicy, 1, row if row.id is not None else None),
            current(UserLimitOverride, user_id, override if override.user_id is not None else None),
        )
    row = get_feature_policy(db) if initialize else db.get(InstanceFeaturePolicy, 1)
    override = db.get(UserLimitOverride, user_id) if user_id else None
    return resolve_policy(row, override)


def resolve_policy(row, override):
    """Resolve already-read instance and account records without starting another transaction."""
    if row is None:
        from types import SimpleNamespace
        row = SimpleNamespace(**{field: getattr(InstanceFeaturePolicy, field).property.columns[0].default.arg
                                  for field in POLICY_FIELDS})
        vars(row).update(_initial_limits())
    def value(field, global_field):
        v = getattr(override, field, None)
        return getattr(row, global_field) if v is None else v
    v = {k: value(k, spec[0]) for k, spec in EXTRA.items()}
    # The supervisor applies the host cap even across different owners.
    # Keep the stored preference intact when the operator temporarily serializes work.
    if row.maximum_background_tasks == 1:
        v["background_tasks"] = 1
    raw_file = value("import_size_mb", "maximum_import_size_mb")
    v["import_size_mb"] = raw_file
    v["merge_message_count"] = value("merge_message_count", "maximum_merge_message_count")
    if v["append_size_mb"] == -1:
        v["append_size_mb"] = raw_file
    if v["plugin_size_mb"] == -1:
        v["plugin_size_mb"] = v["import_size_mb"]
    if row.storage_quota_enabled:
        from app.services.processing_quotas import capacity_limits
        capacity_limits(v)
        v["storage_bytes"] = value("storage_bytes", "maximum_storage_bytes")
    return v


def quota_bytes(mebibytes: int) -> int | None:
    """Do not confuse an explicit unlimited quota with an omitted argument."""
    return mebibytes * 1024 * 1024 if mebibytes > 0 else None


def effective_limits(db: Session, user_id: uuid.UUID | None = None) -> dict[str,int]:
    policy = scoped_policy(db, user_id)
    return {name: policy[name] for name in ("import_size_mb", "merge_message_count")}


def check_merge_count(db: Session, user_id: uuid.UUID | None, count: int) -> int:
    from app.services.editing.errors import MessageEditError

    maximum = effective_limits(db, user_id)["merge_message_count"]
    if maximum and count > maximum:
        raise MessageEditError(
            f"Merge contains {count} messages; the administrator limit is {maximum}.",
            422, code="MERGE_MESSAGE_LIMIT",
        )
    return maximum


def effective_import_size_mb(db: Session, user_id: uuid.UUID | None = None) -> int:
    return effective_limits(db, user_id)["import_size_mb"]
