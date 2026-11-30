"""Instance feature gates layered over deployment safety limits."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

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


def get_feature_policy(db: Session) -> InstanceFeaturePolicy:
    row = db.get(InstanceFeaturePolicy, 1)
    if row is None:
        # Serialize initial creation too, including readers of a new instance.
        _lock_policy(db)
        row = db.get(InstanceFeaturePolicy, 1, populate_existing=True)
    if row is None:
        row = InstanceFeaturePolicy(
            id=1,
            maximum_import_size_mb=get_settings().max_import_file_size_mb,
        )
        db.add(row)
        db.flush()
    return row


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
    settings = get_settings()
    return {"import_size_mb": min(settings.max_import_file_size_mb, effective_import_total_mb()),
            "merge_message_count": 2147483647}


def effective_import_total_mb() -> int:
    settings = get_settings()
    return min(settings.max_adaptive_import_total_mb, settings.import_gateway_file_limit_mb)


def deployment_bounds() -> dict[str, int]:
    from app.services.adaptive_import.append_choices import MAX_RANGES, MAX_SELECTION, MAX_SELECTION_BYTES
    from app.services.extension_transfer import CHUNK_BYTES
    settings = get_settings()
    return {"legacy_append_indexes": MAX_SELECTION, "append_ranges": MAX_RANGES, "append_decision_kib": MAX_SELECTION_BYTES // 1024,
            "canonical_messages": settings.canjson_max_messages, "canonical_line_mib": settings.canjson_max_line_bytes // (1024 * 1024),
            "canonical_depth": settings.canjson_max_json_depth, "canonical_ratio": settings.canjson_max_compression_ratio,
            "extension_chunk_mib": CHUNK_BYTES // (1024 * 1024), "gateway_mb": settings.import_gateway_file_limit_mb, "ordinary_file_mb": settings.max_import_file_size_mb,
            "ordinary_session_mb": settings.max_adaptive_import_total_mb, "attachment_mb": settings.max_attachment_file_size_mb,
            "bundle_compressed_mib": settings.bundle_max_compressed_bytes // (1024 * 1024),
            "bundle_expanded_mib": settings.bundle_max_expanded_bytes // (1024 * 1024),
            "bundle_object_mib": settings.bundle_max_object_bytes // (1024 * 1024),
            "bundle_entries": settings.bundle_max_entries, "bundle_objects": settings.bundle_max_objects,
            "compression_ratio": settings.bundle_max_compression_ratio, "path_depth": settings.bundle_max_path_depth,
            "worker_queue": settings.upload_queue_max_size, "memory_reserve_mib": settings.upload_memory_reserve_mb}


def scoped_policy(db, user_id=None):
    from app.models.support_request import UserLimitOverride
    row = get_feature_policy(db)
    override = db.get(UserLimitOverride, user_id) if user_id else None
    def value(field, global_field):
        v = getattr(override, field, None)
        return getattr(row, global_field) if v is None else v
    v = {k: value(k, spec[0]) for k, spec in EXTRA.items()}
    raw_file = value("import_size_mb", "maximum_import_size_mb")
    settings = get_settings()
    # Zero removes the product quota; ordinary multipart requests still have transport bounds.
    v["import_files"] = v["import_files"] or 1000
    total = effective_import_total_mb()
    v["import_total_mb"] = min(total, v["import_total_mb"] or total)
    v["import_size_mb"] = min(settings.max_import_file_size_mb, v["import_total_mb"], raw_file or settings.max_import_file_size_mb)
    v["merge_message_count"] = value("merge_message_count", "maximum_merge_message_count")
    if v["append_size_mb"] == -1:
        # The pre-0067 stream had no default size quota; preserve deliberately lower
        # administrative limits and explicit per-user file overrides on upgrade.
        v["append_size_mb"] = raw_file if (getattr(override, "import_size_mb", None) is not None or raw_file < settings.max_import_file_size_mb) else 0
    if v["plugin_size_mb"] == -1:
        v["plugin_size_mb"] = v["import_size_mb"]
    maximum=settings.max_attachment_file_size_mb
    v["attachment_size_mb"] = min(v["attachment_size_mb"] or maximum, maximum)
    return v


def effective_limits(db: Session, user_id: uuid.UUID | None = None) -> dict[str,int]:
    policy = scoped_policy(db, user_id)
    return {name: policy[name] for name in ("import_size_mb", "merge_message_count")}


def effective_import_size_mb(db: Session, user_id: uuid.UUID | None = None) -> int:
    return effective_limits(db, user_id)["import_size_mb"]
