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


def get_settings():
    return _settings.get() or deployment_settings()


def processing_quota(name):
    from app.services.quota_fields import EXTRA
    values = _quotas.get()
    return values[name] if values is not None else EXTRA[name][3]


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
    with processing_values(values):
        yield


@contextmanager
def processing_values(values):
    settings = deployment_settings().model_copy(update={
        setting: values[name] * unit for name, (setting, unit) in SETTING_FIELDS.items()
    })
    first, second = _settings.set(settings), _quotas.set(values)
    try:
        yield
    finally:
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
