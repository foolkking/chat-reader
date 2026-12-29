"""Bind existing parser settings to one authenticated request or worker job.

No process-global mutation: concurrent owners and background jobs cannot inherit
one another's overrides. Cryptographic, path and format validation are unchanged.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from app.core.config import get_settings as deployment_settings

SETTING_FIELDS = {
    "bundle_compressed_mb": ("bundle_max_compressed_bytes", 1024**2),
    "bundle_expanded_mb": ("bundle_max_expanded_bytes", 1024**2),
    "bundle_object_mb": ("bundle_max_object_bytes", 1024**2),
    "bundle_entries": ("bundle_max_entries", 1),
    "bundle_objects": ("bundle_max_objects", 1),
    "bundle_ratio": ("bundle_max_compression_ratio", 1),
    "bundle_depth": ("bundle_max_path_depth", 1),
    "canonical_messages": ("canjson_max_messages", 1),
    "canonical_line_mb": ("canjson_max_line_bytes", 1024**2),
    "canonical_depth": ("canjson_max_json_depth", 1),
    "canonical_ratio": ("canjson_max_compression_ratio", 1),
}
_settings = ContextVar("reader_processing_settings", default=None)
_quotas = ContextVar("reader_processing_quotas", default=None)
_MAX_COUNT = 2**31 - 1
_MAX_BYTES = _MAX_COUNT * 1024**2


# Account capacity replaces per-transfer product controls. Parser
# APIs expecting positive units get their representational ceiling, not a new
# per-customer quota. Path, ratio, nesting and scanning checks remain active.
CAPACITY_ZERO = frozenset("""import_files import_size_mb import_total_mb append_size_mb plugin_size_mb
append_legacy_indexes append_ranges append_decision_kib
attachment_size_mb attachment_queue_count attachment_batch_count attachment_batch_mb
offline_compressed_mb offline_entry_mb offline_expanded_mb
export_batch_count export_selected_count bundle_entries bundle_objects bundle_object_mb canonical_messages""".split())
CAPACITY_INTERNAL = frozenset("""archive_catalog_mb archive_catalog_links spool_record_mb draft_line_mb
markdown_message_mb canonical_line_mb bundle_expanded_mb bundle_compressed_mb""".split())


def capacity_limits(values):
    values.update(dict.fromkeys(CAPACITY_ZERO, 0))
    values.update(dict.fromkeys(CAPACITY_INTERNAL, 0))
    values["storage_quota_enabled"] = True


def capacity_mode():
    return bool((_quotas.get() or {}).get("storage_quota_enabled"))


def _parser_settings(settings, overrides):
    """Resolve disabled quotas in native units without changing deployment settings."""
    # SQL LIMIT(n + 1) and the streaming readers require positive integers.
    # Work in bytes here so direct callers keep even sub-MiB limits exactly.
    for name in ("bundle_max_entries", "bundle_max_objects", "canjson_max_messages"):
        if overrides.get(name, getattr(settings, name)) == 0:
            overrides[name] = _MAX_COUNT
    for name in ("bundle_max_compressed_bytes", "bundle_max_expanded_bytes"):
        if overrides.get(name, getattr(settings, name)) == 0:
            overrides[name] = _MAX_BYTES
    if overrides.get("bundle_max_object_bytes", settings.bundle_max_object_bytes) == 0:
        overrides["bundle_max_object_bytes"] = overrides.get("bundle_max_expanded_bytes", settings.bundle_max_expanded_bytes)
    return settings.model_copy(update=overrides) if overrides else settings


def get_settings():
    scoped = _settings.get()
    return scoped if scoped is not None else _parser_settings(deployment_settings(), {})


def processing_quota(name):
    from app.services.quota_fields import EXTRA
    values = _quotas.get()
    value = values[name] if values is not None else EXTRA[name][3]
    # The public Markdown per-message limit is a maximum; zero removes the
    # product quota. The streaming reader still bounds IO and checks memory.
    if value == 0 and name == "markdown_message_mb":
        return _MAX_COUNT
    return value


def quota_length(name):
    """Pydantic boundary for editable text/selection quotas; 0 is unlimited."""
    def validate(value):
        maximum = processing_quota(name)
        if maximum and value is not None and len(value) > maximum:
            raise ValueError(f"Configured {name} quota exceeded ({maximum}).")
        return value
    return validate


@contextmanager
def processing_policy(db, owner):
    from app.services.feature_policies import scoped_policy
    values = scoped_policy(db, owner, initialize=False)
    from app.services.account_storage import watch_account
    watch_account(db, owner)
    with processing_values(values):
        yield


@contextmanager
def processing_values(values):
    from app.services.context_protocol.source import PackageLimits, package_limits
    if values.get("storage_quota_enabled"):
        values = {**values, **dict.fromkeys(CAPACITY_INTERNAL, _MAX_COUNT)}
    settings = _parser_settings(deployment_settings(), {
        setting: values[name] * unit for name, (setting, unit) in SETTING_FIELDS.items()
    })
    # Both modes must use the authenticated owner's budget. Leaving this unset
    # makes the embedded Context reader silently use the standalone Skill limits.
    catalog = values["archive_catalog_mb"] * 1024**2
    shared = PackageLimits(
        entries=settings.bundle_max_entries, member=settings.bundle_max_object_bytes,
        expanded=settings.bundle_max_expanded_bytes, catalog=catalog, buffered=catalog,
        line=settings.canjson_max_line_bytes, ratio=settings.bundle_max_compression_ratio,
    )
    token = package_limits.set(shared)
    first, second = _settings.set(settings), _quotas.set(values)
    try:
        yield
    finally:
        package_limits.reset(token)
        _quotas.reset(second)
        _settings.reset(first)


@contextmanager
def job_processing_policy(db, model, identity):
    # Do not keep a second task's potentially large JSON summaries/payload alive
    # throughout the worker execution merely to obtain its owner.
    row = db.query(model.owner_user_id).filter(model.id == identity).first()
    if row is None:
        yield
    else:
        with processing_policy(db, row.owner_user_id):
            yield
