from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cache
from typing import Protocol

from argon2 import PasswordHasher, extract_parameters
from argon2.exceptions import HashingError, InvalidHash, VerificationError
from argon2.low_level import error_to_str, lib
from sqlalchemy import bindparam, func, select, update
from sqlalchemy.orm import Session, joinedload, load_only
from sqlalchemy.orm.attributes import set_committed_value

from app.core.compact import compact_workspace, current_workspace  # noqa: F401
from app.core.config import Settings
from app.core.memory import available_memory_bytes, effective_total_memory_bytes, release_idle_heap
from app.core.observability import login_metrics, login_timer
from app.models.auth import AuthLoginThrottle, AuthPrincipal, AuthSession
from app.models.user import User

OWNER_PRINCIPAL_ID = "owner"
# The migration that introduced account identities uses this UUID for the
# administrator that owns all pre-account data.  Keep the identity stable and
# independent from mutable email/display-name fields; every root-admin
# authorization check is anchored to this user and the ``owner`` principal.
ROOT_ADMIN_USER_ID = uuid.UUID("2dfb6c9e-4b25-4f67-9f5e-4b87f1d8ad01")
SESSION_COOKIE_NAME = "chat_reader_session"
# This is deliberately not a credential. It lets the offline UI notice that a
# user cleared browser cookies while preserving the HttpOnly session token as
# the sole server-side authorization authority.
SESSION_PRESENCE_COOKIE_NAME = "chat_reader_session_present"
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 1024
# Not an encoded credential. Only a completed password reset may replace this
# marker for a new account created by system archive restore.
RESET_REQUIRED = "!reset-required"
LOGIN_BACKOFF_AFTER = 3
LOGIN_BACKOFF_MAX_SECONDS = 30

_password_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
_password_lock = threading.RLock()
_password_reclaim_lock = threading.Lock()
_next_password_reclaim = 0.0
_allocation_error = error_to_str(lib.ARGON2_MEMORY_ALLOCATION_ERROR)
PASSWORD_WAIT_SECONDS = 1.5
login_deadline: ContextVar[float | None] = ContextVar("login_deadline", default=None)
# A public, precomputed Argon2 example, never a principal's credential. The
# missing-account paths always reject after one full verification. Generating
# this at import time costs every API and worker process a 64 MiB peak.
# Refresh it alongside the hasher parameters (checked in the startup tests).
_dummy_password_hash = (
    "$argon2id$v=19$m=65536,t=3,p=4$R+LnPybTmJ4iJY703vDJyQ$40P4BZDVxRCt8EXprHeUmVAZtsnD2SAMYTMB0Kk3V2o"
)


@dataclass(frozen=True)
class AuthContext:
    principal_id: str
    session_id: uuid.UUID
    user_id: uuid.UUID | None = None
    role: str = "ADMIN"


@dataclass(frozen=True)
class SessionAuthentication:
    context: AuthContext
    session: AuthSession
    touched: bool


class AuthConfigurationError(RuntimeError):
    pass


def root_admin_user(db: Session, context: AuthContext | None) -> User | None:
    """Return the configured root administrator for an authenticated context.

    ``owner`` is the only administrator principal.  We intentionally verify
    both the principal id and its immutable UUID binding instead of trusting a
    mutable role, email, username, or client-provided value.  Returning
    ``None`` lets route layers use a deliberately generic 404/401 response so
    admin-resource existence is not disclosed to regular users.
    """

    if context is None or context.principal_id != OWNER_PRINCIPAL_ID:
        return None
    principal = db.get(AuthPrincipal, OWNER_PRINCIPAL_ID)
    if principal is None or principal.user_id != ROOT_ADMIN_USER_ID:
        return None
    if context.user_id != ROOT_ADMIN_USER_ID:
        return None
    user = db.get(User, ROOT_ADMIN_USER_ID)
    if user is None or user.status != "ACTIVE" or user.role != "ADMIN":
        return None
    return user


class LoginThrottled(RuntimeError):
    def __init__(self, retry_after_seconds: int):
        super().__init__("Login temporarily throttled.")
        self.retry_after_seconds = max(1, retry_after_seconds)


class AuthProvider(Protocol):
    """Future-compatible credential boundary; Release N ships one provider only."""

    auth_mode: str

    def authenticate(self, db: Session, password: str, *, now: datetime | None = None) -> AuthPrincipal | None: ...


class SingleOwnerPasswordProvider:
    auth_mode = "single_password"

    def authenticate(self, db: Session, password: str, *, now: datetime | None = None) -> AuthPrincipal | None:
        return verify_login(db, password, now=now)


single_owner_password_provider: AuthProvider = SingleOwnerPasswordProvider()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def validate_new_password(password: str) -> None:
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters.")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"Password must not exceed {PASSWORD_MAX_LENGTH} characters.")


class PasswordBusy(RuntimeError):
    """No credential decision was made. Do not count this as a mismatch."""

    def __init__(self, reason: str = "unclassified"):
        super().__init__("Password verification temporarily unavailable.")
        if (metrics := login_metrics.get()) is not None:
            metrics.busy_reason = reason


def _reclaim_password_memory() -> bool:
    """Return idle allocator pages once per burst, without queueing a second lock."""
    global _next_password_reclaim
    if not _password_reclaim_lock.acquire(blocking=False):
        return False
    try:
        now = time.monotonic()
        if now < _next_password_reclaim:
            return False
        deadline = login_deadline.get()
        if deadline is not None and now >= deadline:
            raise PasswordBusy("lock_timeout")
        _next_password_reclaim = now + 5.0
        with login_timer("reclaim_ms"):
            release_idle_heap()
        if deadline is not None and time.monotonic() >= deadline:
            raise PasswordBusy("lock_timeout")
        return True
    finally:
        _password_reclaim_lock.release()


def check_password_memory(memory_kib: int = _password_hasher.memory_cost, *, capacity=None) -> None:
    if capacity is None:
        capacity = effective_total_memory_bytes()
    compact = current_workspace.get() is not None and capacity is not None and capacity <= 256 << 20
    available = available_memory_bytes(compact_password=True) if compact else available_memory_bytes()
    required = max(memory_kib, _password_hasher.memory_cost) * 1024 + 4 * 1024**2
    # A preceding import or archive can leave large free arenas resident.
    # Count only space actually returned, never a predicted saving.
    if (available is not None and available < required and capacity is not None
            and required <= capacity <= 1024**3 and _reclaim_password_memory()):
        available = available_memory_bytes(compact_password=True) if compact else available_memory_bytes()
    if (metrics := login_metrics.get()) is not None:
        metrics.available_bytes = available
        metrics.required_bytes = required
    if available is None:
        if capacity is not None and capacity <= 1024**3:
            raise PasswordBusy("memory_unknown")
    elif available < required:
        raise PasswordBusy("memory_shortfall")


def check_login_memory() -> None:
    if current_workspace.get() is None:
        check_password_memory()
        return
    # The login page itself can still be draining. Check after acquiring
    # the exclusive workspace, before touching a database connection.
    with password_workspace():
        pass


@contextmanager
def password_workspace(memory_kib: int = _password_hasher.memory_cost):
    # Recheck the actual stored cost under the shared lock, including when
    # a registration or reset raced the earlier login admission.
    capacity = effective_total_memory_bytes()
    constrained = capacity is not None and capacity <= 1024**3
    if constrained:
        workspace = current_workspace.get()
        lock = workspace or _password_lock
        deadline = login_deadline.get()
        remaining = PASSWORD_WAIT_SECONDS if deadline is None else deadline - time.monotonic()
        with login_timer("lock_ms"):
            if workspace is not None and workspace.web_drain is not None:
                workspace.web_drain.set()
            # A supervised task may still be exiting. Spend only the unused
            # portion of the request's original deadline, never a second wait.
            timeout = remaining if workspace else min(remaining, PASSWORD_WAIT_SECONDS)
            if timeout <= 0 or not lock.acquire(timeout=timeout):
                raise PasswordBusy("lock_timeout")
    try:
        check_password_memory(memory_kib, capacity=capacity)
        yield
    finally:
        if constrained:
            lock.release()


def _hash_password(password: str) -> str:
    with password_workspace():
        try:
            return _password_hasher.hash(password)
        except HashingError as exc:
            if str(exc) == _allocation_error:
                raise PasswordBusy("allocation_failed") from exc
            raise


def hash_password(password: str) -> str:
    validate_new_password(password)
    return _hash_password(password)


def verify_password(password_hash: str, candidate: str) -> bool:
    if len(candidate) > PASSWORD_MAX_LENGTH:
        return False
    # Keep the cost and admission checks of a missing account. Even a match
    # against the public dummy example must never authenticate a reset-only user.
    reset_only = password_hash == RESET_REQUIRED
    encoded = _dummy_password_hash if reset_only else password_hash
    try:
        with password_workspace(extract_parameters(encoded).memory_cost):
            with login_timer("verify_ms"):
                matched = _password_hasher.verify(encoded, candidate)
                return matched and not reset_only
    except VerificationError as exc:
        if str(exc) == _allocation_error:
            raise PasswordBusy("allocation_failed") from exc
        return False
    except (InvalidHash, ValueError):
        return False


def token_digest(token: str, settings: Settings) -> str:
    secret = settings.auth_secret_value().encode("utf-8")
    if len(secret) < 32:
        raise AuthConfigurationError("Authentication session secret is unavailable.")
    return hmac.new(secret, token.encode("ascii"), hashlib.sha256).hexdigest()


def provision_owner(
    db: Session,
    password: str,
    settings: Settings,
    *,
    now: datetime | None = None,
    allow_weak_initial: bool = False,
) -> AuthPrincipal:
    now = now or utc_now()
    # Validate the deployment secret before mutating canonical credential state.
    token_digest(secrets.token_urlsafe(32), settings)
    principal = db.get(AuthPrincipal, OWNER_PRINCIPAL_ID)
    initial_account = principal is None
    owner_user = None
    if principal is not None and principal.user_id:
        # Once provisioned, the owner principal must never be rebound to a
        # different account.  This prevents a deleted/mutated user row from
        # silently transferring root-admin authority to another identity.
        if principal.user_id != ROOT_ADMIN_USER_ID:
            raise AuthConfigurationError("The owner principal is bound to an invalid administrator identity.")
        owner_user = db.get(User, principal.user_id)
        if owner_user is None:
            raise AuthConfigurationError("The owner principal's administrator identity is missing.")
        initial_account = owner_user.normalized_email is None
    unchanged_initial_password = principal is not None and verify_password(principal.password_hash, password)
    if allow_weak_initial and (initial_account or unchanged_initial_password) and 6 <= len(password) <= PASSWORD_MAX_LENGTH:
        password_hash = _hash_password(password)
    else:
        password_hash = hash_password(password)
    if owner_user is None:
        # Fresh databases and pre-account principals both converge on the
        # migration's stable UUID.  Never select an arbitrary ADMIN row by
        # email/role: those fields are mutable and cannot establish identity.
        owner_user = db.get(User, ROOT_ADMIN_USER_ID)
        if owner_user is None:
            owner_user = User(
                id=ROOT_ADMIN_USER_ID,
                display_name="Administrator",
                role="ADMIN",
                status="ACTIVE",
                credential_version=1,
                created_at=now,
                updated_at=now,
            )
            db.add(owner_user)
            db.flush()
    if principal is None:
        principal = AuthPrincipal(
            id=OWNER_PRINCIPAL_ID,
            user_id=owner_user.id,
            password_hash=password_hash,
            credential_version=1,
            created_at=now,
            updated_at=now,
        )
        db.add(principal)
    else:
        # The branch above guarantees this is the stable root identity.  Keep
        # the assignment only for legacy rows that predate user binding.
        principal.user_id = principal.user_id or ROOT_ADMIN_USER_ID
        principal.password_hash = password_hash
        principal.credential_version += 1
        principal.updated_at = now
        owner_user.credential_version = principal.credential_version
        owner_user.updated_at = now
        db.execute(
            update(AuthSession)
            .where(AuthSession.principal_id == OWNER_PRINCIPAL_ID, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
    throttle = db.get(AuthLoginThrottle, OWNER_PRINCIPAL_ID)
    if throttle is not None:
        db.delete(throttle)
    db.commit()
    db.refresh(principal)
    return principal


def issue_session(
    db: Session,
    principal: AuthPrincipal,
    settings: Settings,
    *,
    now: datetime | None = None,
    device_label: str = "Unknown device",
) -> tuple[str, AuthSession]:
    result = stage_session(db, principal, settings, now=now, device_label=device_label)
    db.commit()
    return result


def stage_session(
    db: Session,
    principal: AuthPrincipal,
    settings: Settings,
    *,
    now: datetime | None = None,
    device_label: str = "Unknown device",
) -> tuple[str, AuthSession]:
    """Stage both writes. The caller must commit before releasing the cookie."""
    now = now or utc_now()
    token = secrets.token_urlsafe(48)
    session = AuthSession(
        principal_id=principal.id,
        token_digest=token_digest(token, settings),
        credential_version=principal.credential_version,
        device_label=device_label[:120] or "Unknown device",
        created_at=now,
        last_activity_at=now,
    )
    db.add(session)
    if principal.user is not None:
        principal.user.last_login_at = now
        principal.user.updated_at = now
    return token, session


def describe_user_agent(user_agent: str | None) -> str:
    value = (user_agent or "").casefold()
    browser = (
        "Edge" if "edg/" in value else "Firefox" if "firefox/" in value else
        "Chrome" if "chrome/" in value or "chromium/" in value else
        "Safari" if "safari/" in value else "Browser"
    )
    os_name = (
        "Windows" if "windows" in value else "macOS" if "mac os" in value else
        "Android" if "android" in value else "iOS" if "iphone" in value or "ipad" in value else
        "Linux" if "linux" in value else "device"
    )
    return f"{browser} on {os_name}"


@cache
def _session_lookup():
    """Reuse only the statement. Every request supplies its own digest and session."""
    return (
        select(AuthSession)
        .options(
            load_only(AuthSession.id, AuthSession.principal_id, AuthSession.credential_version,
                      AuthSession.last_activity_at, AuthSession.revoked_at),
            joinedload(AuthSession.principal)
            .load_only(AuthPrincipal.id, AuthPrincipal.user_id, AuthPrincipal.credential_version)
            .joinedload(AuthPrincipal.user)
            .load_only(User.id, User.role, User.normalized_email, User.display_name,
                       User.credential_version, User.status, User.approval_status,
                       User.email_verification_required, User.email_verified_at),
        )
        .where(AuthSession.token_digest == bindparam("session_digest"))
        .execution_options(populate_existing=True)
    )


def authenticate_session(
    db: Session,
    token: str | None,
    settings: Settings,
    *,
    now: datetime | None = None,
    touch: bool = True,
) -> SessionAuthentication | None:
    if token is None or len(token) < 32 or len(token) > 256:
        return None
    now = now or utc_now()
    try:
        digest = token_digest(token, settings)
    except (UnicodeEncodeError, AuthConfigurationError):
        return None
    # A credential change advances all three rows atomically. Separate SELECTs
    # under READ COMMITTED can straddle that commit and falsely revoke the
    # retained session. Load one statement snapshot, refreshing any cached rows.
    query = _session_lookup()
    touched = False
    for _ in range(2):
        session = db.execute(query, {"session_digest": digest}).scalar_one_or_none()
        if session is None or session.revoked_at is not None:
            return None
        principal = session.principal
        if principal is None or session.credential_version != principal.credential_version:
            return None
        user = principal.user
        elapsed = now - _utc(session.last_activity_at)
        reason = None
        if (user is None and (principal.user_id is not None or principal.id != OWNER_PRINCIPAL_ID)) or (
            user is not None and (not user.can_login or session.credential_version != user.credential_version)
        ):
            reason = "account_restricted" if user is not None and not user.can_login else "credentials_changed"
        elif elapsed >= timedelta(seconds=settings.auth_inactivity_timeout_seconds):
            reason = "expired"
        elif not touch or elapsed < timedelta(seconds=settings.auth_activity_touch_interval_seconds):
            break

        # Another request may have renewed, revoked or rotated this exact
        # session since SELECT. Only change the version we actually assessed.
        fields = dict(revoked_at=now, revocation_reason=reason) if reason else dict(last_activity_at=now)
        changed = db.execute(
            update(AuthSession).where(
                AuthSession.id == session.id,
                AuthSession.revoked_at.is_(None),
                AuthSession.credential_version == session.credential_version,
                AuthSession.last_activity_at == session.last_activity_at,
            ).values(**fields).execution_options(synchronize_session=False)
        )
        if changed.rowcount != 1:
            continue
        for key, value in fields.items():
            set_committed_value(session, key, value)
        db.commit()
        if reason:
            return None
        touched = True
        break
    else:
        return None
    return SessionAuthentication(
        context=AuthContext(
            principal_id=principal.id,
            session_id=session.id,
            user_id=user.id if user is not None else None,
            role=user.role if user is not None else "ADMIN",
        ),
        session=session,
        touched=touched,
    )


def session_rejection_reason(db: Session, token: str | None, settings: Settings) -> str:
    """Classify a rejected opaque cookie without disclosing account identity."""
    if not token:
        return "missing_session"
    if not 32 <= len(token) <= 256:
        return "invalid_session"
    try:
        digest = token_digest(token, settings)
    except (UnicodeEncodeError, AuthConfigurationError):
        return "invalid_session"
    session = db.query(AuthSession).filter(AuthSession.token_digest == digest).one_or_none()
    if session is None:
        return "invalid_session"
    # Expiry recorded before a later account revocation must not mask that event.
    principal = session.principal
    if principal is None:
        return "revoked"
    user = principal.user
    if user is not None and not user.can_login:
        return "account_restricted"
    if session.credential_version != principal.credential_version or (
        user is not None and session.credential_version != user.credential_version
    ):
        return "credentials_changed"
    if session.revoked_at is not None:
        return session.revocation_reason or "revoked"
    return "invalid_session"


def revoke_session(db: Session, token: str | None, settings: Settings, *, now: datetime | None = None) -> None:
    if token is None:
        return
    try:
        digest = token_digest(token, settings)
    except (UnicodeEncodeError, AuthConfigurationError):
        return
    session = db.query(AuthSession).filter(AuthSession.token_digest == digest).one_or_none()
    if session is not None and session.revoked_at is None:
        session.revoked_at = now or utc_now()
        session.revocation_reason = "revoked"
        db.commit()


def verify_login(db: Session, password: str, *, now: datetime | None = None) -> AuthPrincipal | None:
    now = now or utc_now()
    principal = db.get(AuthPrincipal, OWNER_PRINCIPAL_ID)
    if principal is None:
        return None
    throttle = db.get(AuthLoginThrottle, OWNER_PRINCIPAL_ID)
    if throttle is not None and throttle.blocked_until is not None and _utc(throttle.blocked_until) > now:
        retry = int((_utc(throttle.blocked_until) - now).total_seconds()) + 1
        raise LoginThrottled(retry)

    if verify_password(principal.password_hash, password):
        if throttle is not None:
            db.delete(throttle)
            db.commit()
        return principal

    if throttle is None:
        throttle = AuthLoginThrottle(principal_id=OWNER_PRINCIPAL_ID, failed_attempts=0, updated_at=now)
        db.add(throttle)
    throttle.failed_attempts += 1
    throttle.updated_at = now
    if throttle.failed_attempts >= LOGIN_BACKOFF_AFTER:
        delay = min(LOGIN_BACKOFF_MAX_SECONDS, 2 ** (throttle.failed_attempts - LOGIN_BACKOFF_AFTER))
        throttle.blocked_until = now + timedelta(seconds=delay)
    db.commit()
    return None


def normalize_email(email: str) -> str:
    value = email.strip().casefold()
    if not value or "@" not in value or len(value) > 320 or any(ch.isspace() for ch in value):
        raise ValueError("Enter a valid email address.")
    local, _, domain = value.rpartition("@")
    if not local or not domain or "." not in domain:
        raise ValueError("Enter a valid email address.")
    return value


def verify_login_for_email(
    db: Session,
    email: str,
    password: str,
    *,
    now: datetime | None = None,
    record_attempt: Callable[[], None] | None = None,
) -> AuthPrincipal | None:
    """Use a fresh read-only transaction, then fence the result before use.

    The login route owns the session. Its read transaction ends before Argon2.
    All attempt, throttle and session writes commit together in the caller.
    """
    try:
        normalized = normalize_email(email)
    except ValueError:
        normalized = None
    blocked_until = select(AuthLoginThrottle.blocked_until).where(
        AuthLoginThrottle.principal_id == AuthPrincipal.id
    ).scalar_subquery()
    with login_timer("lookup_ms"):
        row = db.query(User, AuthPrincipal, blocked_until).filter(
            User.id == AuthPrincipal.user_id, func.lower(User.normalized_email) == normalized,
        ).one_or_none() if normalized else None
        if row is not None:
            user, principal, blocked = row
            user_id, principal_id, address = user.id, principal.id, user.normalized_email
            stored, version = principal.password_hash, principal.credential_version
            eligible = user.can_login and user.credential_version == version
        else:
            stored, eligible, blocked = _dummy_password_hash, False, None
        db.rollback()

    before = now or utc_now()
    throttled = eligible and blocked is not None and _utc(blocked) > before
    matched = not throttled and verify_password(stored, password)
    with login_timer("finalize_ms"):
        if record_attempt is not None:
            record_attempt()
        if not eligible:
            return None
        if throttled:
            raise LoginThrottled(int((_utc(blocked) - before).total_seconds()) + 1)
        return _recheck_login(db, user_id, principal_id, address, version, stored, matched, now)


def _recheck_login(db, user_id, principal_id, address, version, stored, matched, now):
    # Same lock order as email and password changes. A stale result must
    # neither authorize a session nor penalize a replacement credential.
    user = db.get(User, user_id, with_for_update=True, populate_existing=True)
    if user is None or not user.can_login or user.credential_version != version or user.normalized_email != address:
        return None
    principal = db.get(AuthPrincipal, principal_id, with_for_update=True, populate_existing=True)
    if (principal is None or principal.user_id != user_id or principal.credential_version != version
            or principal.password_hash != stored):
        return None
    now = now or utc_now()
    throttle = db.get(AuthLoginThrottle, principal.id, populate_existing=True)
    if throttle is not None and throttle.blocked_until is not None and _utc(throttle.blocked_until) > now:
        raise LoginThrottled(int((_utc(throttle.blocked_until) - now).total_seconds()) + 1)
    if matched:
        if throttle is not None:
            db.delete(throttle)
        set_committed_value(principal, "user", user)
        return principal
    if throttle is None:
        throttle = AuthLoginThrottle(principal_id=principal.id, failed_attempts=0, updated_at=now)
        db.add(throttle)
    throttle.failed_attempts += 1
    throttle.updated_at = now
    if throttle.failed_attempts >= LOGIN_BACKOFF_AFTER:
        delay = min(LOGIN_BACKOFF_MAX_SECONDS, 2 ** (throttle.failed_attempts - LOGIN_BACKOFF_AFTER))
        throttle.blocked_until = now + timedelta(seconds=delay)
    return None


def register_user(
    db: Session,
    email: str,
    password: str,
    *,
    display_name: str | None = None,
    now: datetime | None = None,
) -> tuple[User, AuthPrincipal]:
    normalized = normalize_email(email)
    validate_new_password(password)
    if db.query(User).filter(func.lower(User.normalized_email) == normalized).first() is not None:
        raise ValueError("An account with this email already exists.")
    now = now or utc_now()
    user = User(
        id=uuid.uuid4(),
        normalized_email=normalized,
        display_name=display_name.strip()[:200] if display_name and display_name.strip() else None,
        role="USER",
        status="ACTIVE",
        credential_version=1,
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    db.flush()
    principal = AuthPrincipal(
        id=f"user:{user.id}",
        user_id=user.id,
        password_hash=hash_password(password),
        credential_version=1,
        created_at=now,
        updated_at=now,
    )
    db.add(principal)
    db.flush()
    return user, principal


def legacy_account_setup_required(db: Session) -> bool:
    return db.scalar(select(User.id).join(AuthPrincipal, User.id == AuthPrincipal.user_id).where(
        AuthPrincipal.id == OWNER_PRINCIPAL_ID, User.normalized_email.is_(None),
    )) is not None


def upgrade_legacy_owner(
    db: Session,
    *,
    current_password: str,
    email: str,
    display_name: str | None = None,
    now: datetime | None = None,
) -> User:
    now = now or utc_now()
    principal = db.get(AuthPrincipal, OWNER_PRINCIPAL_ID)
    if principal is None or principal.user_id is None:
        raise ValueError("Legacy account setup is not available.")
    user = db.get(User, principal.user_id)
    if user is None or user.normalized_email is not None:
        raise ValueError("Legacy account setup is already complete.")
    if not verify_password(principal.password_hash, current_password):
        raise PermissionError("Current password is incorrect.")
    normalized = normalize_email(email)
    if db.query(User).filter(func.lower(User.normalized_email) == normalized, User.id != user.id).first():
        raise ValueError("An account with this email already exists.")
    user.normalized_email = normalized
    user.display_name = display_name.strip()[:200] if display_name and display_name.strip() else user.display_name
    user.role = "ADMIN"
    user.status = "ACTIVE"
    user.updated_at = now
    principal.credential_version += 1
    principal.updated_at = now
    user.credential_version = principal.credential_version
    db.execute(
        update(AuthSession)
        .where(AuthSession.principal_id == principal.id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.flush()
    return user


def change_password(
    db: Session,
    current_password: str,
    new_password: str,
    *,
    principal_id: str = OWNER_PRINCIPAL_ID,
    now: datetime | None = None,
) -> bool:
    now = now or utc_now()
    principal = db.get(AuthPrincipal, principal_id)
    # Credential mutations serialize with email changes and password-reset
    # consumption. Always acquire the user before the principal/session rows.
    if principal is not None and principal.user_id is not None:
        db.query(User).filter(User.id == principal.user_id).with_for_update().populate_existing().one_or_none()
    principal = db.query(AuthPrincipal).filter(AuthPrincipal.id == principal_id).with_for_update().populate_existing().one_or_none()
    if principal is None or not verify_password(principal.password_hash, current_password):
        return False
    validate_new_password(new_password)
    principal.password_hash = hash_password(new_password)
    principal.credential_version += 1
    principal.updated_at = now
    if principal.user_id is not None:
        user = db.get(User, principal.user_id)
        if user is not None:
            user.credential_version += 1
            user.updated_at = now
    db.execute(
        update(AuthSession)
        .where(AuthSession.principal_id == principal_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    throttle = db.get(AuthLoginThrottle, principal_id)
    if throttle is not None:
        db.delete(throttle)
    db.commit()
    return True


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
