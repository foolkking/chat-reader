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


# Product controls are bypassed only after an explicit system switch. Parser
# APIs expecting positive units get their representational ceiling, not a new
# per-customer quota. Path, ratio, nesting and scanning checks remain active.
CAPACITY_ZERO = frozenset("""import_files import_size_mb import_total_mb append_size_mb plugin_size_mb
attachment_size_mb attachment_queue_count attachment_batch_count attachment_batch_mb
export_batch_count export_selected_count bundle_entries bundle_objects bundle_object_mb canonical_messages""".split())
CAPACITY_INTERNAL = frozenset("""archive_catalog_mb archive_catalog_links spool_record_mb draft_line_mb
markdown_message_mb canonical_line_mb bundle_expanded_mb bundle_compressed_mb
append_legacy_indexes append_ranges append_decision_kib""".split())


def capacity_limits(values):
    values.update(dict.fromkeys(CAPACITY_ZERO, 0))
    values.update(dict.fromkeys(CAPACITY_INTERNAL, 0))
    values["storage_quota_enabled"] = True


def capacity_mode():
    return bool((_quotas.get() or {}).get("storage_quota_enabled"))


def get_settings():
    return _settings.get() or deployment_settings()


def processing_quota(name):
    from app.services.quota_fields import EXTRA
    values = _quotas.get()
    value = values[name] if values is not None else EXTRA[name][3]
    # The public Markdown per-message limit is a maximum; zero removes the
    # product quota. The streaming reader still bounds IO and checks memory.
    if value == 0 and name == "markdown_message_mb":
        return 2**31 - 1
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
    # A disabled per-object quota is still bounded by the validated archive
    # expansion budget. Count consumers include SQL LIMIT(n + 1) and Integer
    # counters; keep that representation internal, never report it as a quota.
    from app.services.context_protocol.source import PackageLimits, package_limits
    if values.get("storage_quota_enabled"):
        values = {**values, **dict.fromkeys(CAPACITY_INTERNAL, 2**31 - 1)}
    effective = dict(values)
    # Zero is the documented "no product quota" value. Parser implementations
    # use positive byte budgets, so translate only at this request/job-local
    # boundary. This does not bypass CRC/hash/path/depth/ratio or resource gates.
    for name in ("bundle_compressed_mb", "bundle_expanded_mb"):
        if effective.get(name) == 0:
            effective[name] = 2**31 - 1
    if effective.get("markdown_message_mb") == 0:
        effective["markdown_message_mb"] = 2**31 - 1
    if not values["bundle_object_mb"]:
        effective["bundle_object_mb"] = effective["bundle_expanded_mb"]
    for name in ("bundle_entries", "bundle_objects", "canonical_messages"):
        if not values[name]:
            effective[name] = 2**31 - 1
    settings = deployment_settings().model_copy(update={
        setting: effective[name] * unit for name, (setting, unit) in SETTING_FIELDS.items()
    })
    shared = None
    if values.get("storage_quota_enabled"):
        shared = PackageLimits(entries=settings.bundle_max_entries, member=settings.bundle_max_object_bytes,
                               expanded=settings.bundle_max_expanded_bytes, catalog=values["archive_catalog_mb"] * 1024**2,
                               buffered=values["archive_catalog_mb"] * 1024**2, line=settings.canjson_max_line_bytes,
                               ratio=settings.bundle_max_compression_ratio)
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
