"""Private beta public-client pairing. No cookie authentication on the device surface."""
import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from functools import cache

from sqlalchemy import bindparam, select
from sqlalchemy.orm import load_only

from app.core.config import get_settings
from app.models.auth import AuthPrincipal, AuthSession
from app.models.reader_extension import ExtensionDevice
from app.models.user import User
from app.services.auth import AuthContext
from app.services.feature_policies import scoped_policy

PREFIX = "/api/extension/v1/"
SCOPES = ["catalog:read", "catalog:organize", "conversation:import", "context:export"]


def extension_error(status_code, detail=None):
    # Worker-side success paths share this authorization logic. Preserve the
    # FastAPI exception caught by the HTTP middleware on actual rejections.
    from fastapi import HTTPException
    return HTTPException(status_code, detail)


def digest(value):
    # Rotating the instance's session secret invalidates restored device grants too.
    return hmac.new(get_settings().auth_secret_value().encode(), b"reader-device-v1\0" + value.encode("ascii"),
                    hashlib.sha256).hexdigest()


def pkce(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()


def check_client(client):
    settings = get_settings()
    if not settings.auth_enabled or not settings.auth_secret_value() or client not in settings.reader_extension_ids:
        raise extension_error(403, "Extension is not registered on this instance.")


def alive(value, now):
    return value.replace(tzinfo=value.tzinfo or timezone.utc) > now


def principal_for(db, grant):
    if grant is None:
        raise extension_error(401, "Reconnect the extension.")
    check_client(grant.client)
    user = db.get(User, grant.user_id)
    principal = db.scalar(select(AuthPrincipal).where(AuthPrincipal.user_id == grant.user_id))
    return _verified_owner(grant, user, principal.credential_version if principal else None)


def _verified_owner(grant, user, version):
    if (user is None or not user.can_login or version is None or version != grant.credential_version
            or user.credential_version != version):
        raise extension_error(401, "Reconnect the extension.")
    return user


def grant_inventory(db, user_id, *, include_inactive=False):
    user = db.get(User, user_id)
    if user is None:
        raise extension_error(404)
    principal = db.scalar(select(AuthPrincipal).where(AuthPrincipal.user_id == user_id))
    settings = get_settings()
    enabled = settings.reader_extension_ids if settings.auth_enabled and settings.auth_secret_value() else ()
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(ExtensionDevice).where(ExtensionDevice.user_id == user_id,
        ExtensionDevice.code_hash.is_(None), ExtensionDevice.refresh_hash.is_not(None)).order_by(ExtensionDevice.created_at.desc()))
    items = []
    for g in rows:
        valid = bool(user.can_login and principal
                     and user.credential_version == principal.credential_version == g.credential_version
                     and g.client in enabled)
        state = "expired" if not alive(g.expires_at, now) else "valid" if valid else "invalid"
        if state == "valid" or include_inactive:
            utc = lambda t: t.replace(tzinfo=t.tzinfo or timezone.utc) if t else None
            items.append({"id":g.id, "name":g.device_name or "Chat Reader", "created_at":utc(g.created_at),
                "expires_at":utc(g.expires_at), "last_refreshed_at":utc(g.last_refreshed_at), "status":state,
                "project_management": bool(g.project_management)})
    return {"enabled":bool(enabled), "items":items}


def lock_authorizing_session(db, context):
    """Recheck the Web authority at grant creation, not just at middleware entry.

    Match credential mutations' user -> principal -> session order. In particular,
    never stamp an old, revoked request with the principal's newer credential version.
    Keep these locks through grant publication (both pairing and legacy PKCE).
    """
    user = db.scalar(select(User).where(User.id == context.user_id)
                     .with_for_update().execution_options(populate_existing=True))
    principal = db.scalar(select(AuthPrincipal).where(AuthPrincipal.id == context.principal_id)
                          .with_for_update().execution_options(populate_existing=True))
    session = db.scalar(select(AuthSession).where(AuthSession.id == context.session_id)
                        .with_for_update().execution_options(populate_existing=True))
    now = datetime.now(timezone.utc)
    if (not user or not user.can_login or not principal or principal.user_id != user.id
            or not session or session.principal_id != principal.id or session.revoked_at is not None
            or session.credential_version != principal.credential_version
            or session.credential_version != user.credential_version
            or not alive(session.last_activity_at + timedelta(
                seconds=get_settings().auth_inactivity_timeout_seconds), now)):
        raise extension_error(401, "Sign in to Reader again before connecting a browser.")
    return principal


def reserve_device(db, context, client, *, until, challenge=None, code_hash=None, device_name=None):
    check_client(client)
    principal = lock_authorizing_session(db, context)
    now = datetime.now(timezone.utc)
    db.query(ExtensionDevice).filter(ExtensionDevice.user_id == principal.user_id,
                                      ExtensionDevice.expires_at <= now).delete(synchronize_session=False)
    maximum = scoped_policy(db, principal.user_id)["extension_devices"]
    # Rows issued with superseded credentials are not renewable. Keep them inspectable
    # until expiry/revocation, but do not make them consume a current device slot.
    if maximum and db.query(ExtensionDevice).filter_by(user_id=principal.user_id,
            credential_version=principal.credential_version).filter(ExtensionDevice.client.in_(get_settings().reader_extension_ids)).count() >= maximum:
        raise extension_error(409, "Disconnect an older browser first.")
    grant = ExtensionDevice(user_id=principal.user_id, client=client, credential_version=principal.credential_version,
                            challenge=challenge, code_hash=code_hash, created_at=now, device_name=device_name,
                            access_until=until, expires_at=until)
    db.add(grant)
    db.flush()
    return grant


def issue_code(db, context, client, challenge):
    code = secrets.token_urlsafe(32)
    reserve_device(db, context, client, until=datetime.now(timezone.utc) + timedelta(minutes=2),
                   code_hash=digest(code), challenge=challenge)
    db.commit()
    return code


def exchange(db, client, *, code=None, verifier=None, refresh=None):
    check_client(client)
    now = datetime.now(timezone.utc)
    query = select(ExtensionDevice).where(ExtensionDevice.client == client)
    query = query.where(ExtensionDevice.code_hash == digest(code)) if code else query.where(ExtensionDevice.refresh_hash == digest(refresh))
    grant = db.scalar(query.with_for_update())
    user = principal_for(db, grant)
    if not alive(grant.expires_at, now) or (code and not hmac.compare_digest(grant.challenge or "", pkce(verifier))):
        raise extension_error(401, "Expired or invalid authorization.")
    if code:
        grant.expires_at = now + timedelta(days=scoped_policy(db, user.id)["extension_grant_days"])
    result = rotate_grant(grant, user, now)
    db.commit()
    return result


def rotate_grant(grant, user, now):
    grant.last_refreshed_at = now
    grant.code_hash = grant.challenge = None
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    grant.access_hash, grant.refresh_hash = digest(access), digest(refresh)
    grant.access_until = now + timedelta(minutes=10)
    result = dict(access_token=access, refresh_token=refresh, expires_in=600, device_id=grant.id,
                  user_id=user.id, account=user.display_name or user.normalized_email or "Reader",
                  email=user.normalized_email or None,
                  scopes=SCOPES + (["project:manage"] if getattr(grant, "project_management", False) else []))
    return result


@cache
def _device_lookup():
    """A parameterized statement with no grant, account or connection retained."""
    return (
        select(ExtensionDevice, User, AuthPrincipal.credential_version)
        .options(
            load_only(ExtensionDevice.id, ExtensionDevice.user_id, ExtensionDevice.client,
                      ExtensionDevice.credential_version, ExtensionDevice.access_until, ExtensionDevice.expires_at),
            load_only(User.id, User.credential_version, User.status, User.approval_status,
                      User.email_verification_required, User.email_verified_at),
        )
        .select_from(ExtensionDevice)
        .outerjoin(User, User.id == ExtensionDevice.user_id)
        .outerjoin(AuthPrincipal, AuthPrincipal.user_id == ExtensionDevice.user_id)
        .where(ExtensionDevice.access_hash == bindparam("grant_digest"))
        .execution_options(populate_existing=True)
    )


def authenticate_device(db, authorization, origin):
    import re
    match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", authorization or "")
    if not match:
        raise extension_error(401, "Extension authorization required.")
    # Check the device, account and live credential version in one statement
    # snapshot on every request. Never cache a prior successful authorization.
    row = db.execute(_device_lookup(), {"grant_digest": digest(match[1])}).one_or_none()
    if row is None:
        raise extension_error(401, "Reconnect the extension.")
    grant, owner, version = row
    check_client(grant.client)
    user = _verified_owner(grant, owner, version)
    now = datetime.now(timezone.utc)
    if not alive(grant.access_until, now) or not alive(grant.expires_at, now):
        raise extension_error(401, "Extension authorization expired.")
    if origin is not None and origin != "chrome-extension://" + grant.client:
        raise extension_error(403, "Origin not registered.")
    return AuthContext(principal_id="extension", session_id=grant.id, user_id=user.id, role="USER")
