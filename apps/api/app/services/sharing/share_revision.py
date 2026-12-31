"""Settings bound to a live share and to an append review receipt."""
import hashlib
import json
from datetime import datetime, timezone

from app.models.share import Share


def as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def share_settings_revision(share: Share) -> str:
    # Visitor counters/timestamps are deliberately excluded. Passwords and
    # password hashes never leave the server; its version fences password edits.
    values = {name: getattr(share, name) for name in (
        "title", "description", "scope", "selected_message_ids", "include_toc",
        "include_metadata", "include_description", "include_annotations", "include_notebook",
        "allow_export", "theme", "locale", "password_version", "content_mode",
    )}
    values.update(id=str(share.id), password_required=share.password_hash is not None,
                  expires_at=as_utc(share.expires_at).isoformat() if share.expires_at else None,
                  revoked_at=as_utc(share.revoked_at).isoformat() if share.revoked_at else None)
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
