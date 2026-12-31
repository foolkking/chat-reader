from __future__ import annotations

import logging
import re
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.request_slots import cancel_login_admission, login_admission_enabled, poll_login_admission
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.observability import login_metrics, login_timer, structured_event
from app.models.user import User
from app.models.auth import AuthPrincipal, AuthSession
from app.services.access import access_settings, consume_invitation, consume_password_reset, invitation_for_token, registration_mode
from app.services.access import create_password_reset_grant
from app.services.auth_rate_limit import RateLimitExceeded, consume_auth_attempt, login_limit_reached
from app.services.password_mail import send_email_change, send_email_verification, send_password_reset
from app.services.email_verification import confirm_registration_email, create_email_verification
from app.services.email_change import (
    confirm_email_change, lock_email_account, pending_email_change,
    request_email_change as create_email_change, validate_email_change,
)
from app.models.access import EmailVerificationGrant
from app.services.feature_policies import POLICY_FIELDS, get_feature_policy
from app.services.auth import (
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    SESSION_COOKIE_NAME,
    SESSION_PRESENCE_COOKIE_NAME,
    LoginThrottled,
    check_login_memory,
    stage_session,
    authenticate_session,
    session_rejection_reason,
    change_password,
    describe_user_agent,
    issue_session,
    revoke_session,
    register_user,
    legacy_account_setup_required,
    upgrade_legacy_owner,
    verify_login_for_email,
    utc_now,
    validate_new_password,
    normalize_email,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])
auth_logger = logging.getLogger("chat_reader.auth")


class LoginInput(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class RegisterInput(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    confirm_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    display_name: str | None = Field(default=None, max_length=200)
    invitation_token: str | None = Field(default=None, max_length=512)


class PasswordChangeInput(BaseModel):
    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    confirm_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)


class LegacyUpgradeInput(BaseModel):
    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    email: str = Field(min_length=3, max_length=320)
    display_name: str | None = Field(default=None, max_length=200)


class SetupStatusRead(BaseModel):
    setup_required: bool
    registration_mode: str
    login_admission: bool | None = None


class PasswordResetRequestInput(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class PasswordResetInput(BaseModel):
    token: str = Field(min_length=32, max_length=512)
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    confirm_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)


class AuthSessionRead(BaseModel):
    authenticated: bool
    principal_id: str | None = None
    user_id: str | None = None
    inactivity_expires_at: str | None = None
    failure_reason: str | None = None
    auth_mode: str = "single_password"
    email: str | None = None
    display_name: str | None = None
    role: str | None = None
    registration_mode: str | None = None
    password_reset_available: bool = False
    email_verification_required: bool = False
    approval_required: bool = False
    verification_delivery: str | None = None


class EmailVerificationRequestInput(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class EmailVerificationConfirmInput(BaseModel):
    token: str = Field(min_length=32, max_length=512)


class EmailChangeRequestInput(BaseModel):
    new_email: str = Field(min_length=3, max_length=320)
    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class DeviceSessionRead(BaseModel):
    id: str
    device_label: str
    created_at: str
    last_activity_at: str
    current: bool


class ProfileUpdateInput(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)


@router.get("/session", response_model=AuthSessionRead)
def read_session(request: Request, response: Response, db: Session = Depends(get_db)) -> AuthSessionRead:
    try:
        return _read_session(request, response, db)
    except SQLAlchemyError as exc:
        # Include account/policy lookups, not just the token query, in the
        # fail-closed availability contract.
        raise HTTPException(status_code=503, detail="Authentication service unavailable.") from exc


def _read_session(request: Request, response: Response, db: Session) -> AuthSessionRead:
    settings = get_settings()
    if not settings.auth_enabled:
        return AuthSessionRead(authenticated=True, principal_id="owner", auth_mode="single_password")
    token = request.cookies.get(SESSION_COOKIE_NAME)
    try:
        # Session polling proves whether the device is still trusted, but it is
        # not user activity. Only authenticated business requests may extend
        # the sliding inactivity window.
        authentication = authenticate_session(db, token, settings, touch=False)
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Authentication service unavailable.") from exc
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    if authentication is None:
        # A passive anonymous lookup can arrive after a successful login in
        # the same browser. Never expire a cookie this request did not carry.
        _clear_cookie(response, session=SESSION_COOKIE_NAME in request.cookies,
                      presence=SESSION_PRESENCE_COOKIE_NAME in request.cookies)
        return AuthSessionRead(
            authenticated=False,
            failure_reason=session_rejection_reason(db, token, settings),
            registration_mode=registration_mode(db, settings),
            password_reset_available=_password_reset_available(db, settings),
        )
    if authentication.touched and token is not None:
        _set_cookie(response, token)
    expires_at = authentication.session.last_activity_at + timedelta(
        seconds=settings.auth_inactivity_timeout_seconds
    )
    return AuthSessionRead(
        authenticated=True,
        principal_id=authentication.context.principal_id,
        user_id=str(authentication.context.user_id) if authentication.context.user_id else None,
        inactivity_expires_at=expires_at.isoformat(),
        auth_mode="multi_account" if authentication.context.user_id is not None else "single_password",
        email=authentication.session.principal.user.normalized_email if authentication.session.principal.user else None,
        display_name=authentication.session.principal.user.display_name if authentication.session.principal.user else None,
        role=authentication.context.role,
        registration_mode=registration_mode(db, settings),
        password_reset_available=_password_reset_available(db, settings),
    )


@router.get("/setup/status", response_model=SetupStatusRead, response_model_exclude_none=True)
def setup_status(db: Session = Depends(get_db)) -> SetupStatusRead:
    settings = get_settings()
    setup_required = legacy_account_setup_required(db)
    return SetupStatusRead(
        setup_required=setup_required,
        registration_mode="CLOSED" if setup_required else registration_mode(db, settings),
        login_admission=True if not setup_required and settings.auth_enabled and login_admission_enabled() else None,
    )


@router.post("/setup/upgrade", status_code=204)
def setup_upgrade(input: LegacyUpgradeInput, request: Request, response: Response, db: Session = Depends(get_db)) -> None:
    _consume_or_429(db, request, "legacy-setup", input.email, limit=8, window_seconds=900)
    try:
        upgrade_legacy_owner(
            db,
            current_password=input.current_password,
            email=input.email,
            display_name=input.display_name,
        )
        db.commit()
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=401, detail="Current password is incorrect.") from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _clear_cookie(response)
    structured_event(auth_logger, logging.INFO, "legacy_account_upgraded", sessions_invalidated=True)


def _admission_place(request: Request) -> str | None:
    if not get_settings().auth_enabled:
        raise HTTPException(status_code=404, detail="Not found.")
    if request.headers.get("content-length", "0") != "0" or "transfer-encoding" in request.headers:
        raise HTTPException(status_code=400, detail="No request body expected.")
    places = request.headers.getlist("X-Login-Place")
    if len(places) > 1:
        raise HTTPException(status_code=400, detail="Expected a single login place.")
    return places[0] if places else None


@router.post("/login/admission")
async def login_admission(request: Request):
    return poll_login_admission(_admission_place(request))


@router.delete("/login/admission", status_code=204)
async def leave_login_admission(request: Request) -> None:
    place = _admission_place(request)
    if place is None or not re.fullmatch(r"[A-Za-z0-9_-]{32}", place):
        raise HTTPException(status_code=400, detail="Invalid login place.")
    cancel_login_admission(place)


@router.post("/login", response_model=AuthSessionRead)
def login(input: LoginInput, request: Request, response: Response, db: Session = Depends(get_db)) -> AuthSessionRead:
    settings = get_settings()
    if not settings.auth_enabled:
        raise HTTPException(status_code=404, detail="Not found.")
    check_login_memory()
    with login_timer("lookup_ms"):
        if legacy_account_setup_required(db):
            raise HTTPException(status_code=409, detail="Administrator account setup is required.")
        if not input.email:
            raise HTTPException(status_code=401, detail="Email or password is incorrect.")
        limit, window = 10, 300
        identity = _attempt_identity(request, input.email)
        limited = login_limit_reached(db, settings, identity, limit, window)

    def record_attempt():
        _consume_or_429(db, request, "login", input.email, limit=limit, window_seconds=window, defer_commit=True)

    if limited:
        # Re-read under the write lock before rejecting. If the window has
        # just expired, discard this provisional charge before verification.
        with login_timer("finalize_ms"):
            record_attempt()
            db.rollback()
    try:
        principal = verify_login_for_email(db, input.email, input.password, record_attempt=record_attempt)
    except LoginThrottled as exc:
        with login_timer("finalize_ms"):
            db.commit()
        structured_event(auth_logger, logging.WARNING, "login_throttled")
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Try again shortly.",
            headers={"Retry-After": str(exc.retry_after_seconds), "Cache-Control": "no-store"},
        ) from exc
    if principal is None:
        with login_timer("finalize_ms"):
            db.commit()
        structured_event(auth_logger, logging.WARNING, "login_failed")
        raise HTTPException(
            status_code=401,
            detail="Email or password is incorrect.",
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )
    with login_timer("finalize_ms"):
        token, session = stage_session(db, principal, settings, device_label=describe_user_agent(request.headers.get("user-agent")))
        user = principal.user
        expires_at = session.last_activity_at + timedelta(seconds=settings.auth_inactivity_timeout_seconds)
        policy = access_settings(db, settings)
        result = AuthSessionRead(
            authenticated=True,
            principal_id=principal.id,
            user_id=str(user.id),
            inactivity_expires_at=expires_at.isoformat(),
            auth_mode="multi_account",
            email=user.normalized_email,
            display_name=user.display_name,
            role=user.role,
            registration_mode=policy["registration_mode"],
            password_reset_available=bool(settings.smtp_host and settings.smtp_from_address and policy["password_reset_enabled"]),
        )
        db.commit()
        if (metrics := login_metrics.get()) is not None:
            metrics.committed = True
    _set_cookie(response, token)
    structured_event(auth_logger, logging.INFO, "login_succeeded")
    return result


@router.post("/register", response_model=AuthSessionRead, status_code=201)
def register(input: RegisterInput, request: Request, response: Response, db: Session = Depends(get_db)) -> AuthSessionRead:
    settings = get_settings()
    _consume_or_429(db, request, "register", input.email, limit=5, window_seconds=3600)
    if input.invitation_token:
        _consume_or_429(db, request, "invitation", input.invitation_token, limit=10, window_seconds=900)
    mode = registration_mode(db, settings)
    invitation = None
    if mode in {"INVITE_ONLY", "OPEN"} and input.invitation_token:
        invitation = invitation_for_token(db, input.invitation_token, settings)
        if invitation is None:
            raise HTTPException(status_code=403, detail="Invitation is invalid or expired.")
    if legacy_account_setup_required(db) or not settings.auth_enabled or (mode != "OPEN" and invitation is None):
        raise HTTPException(status_code=403, detail="Registration is not open on this instance.")
    if input.password != input.confirm_password:
        raise HTTPException(status_code=422, detail="Passwords do not match.")
    try:
        user, principal = register_user(db, input.email, input.password, display_name=input.display_name)
        if invitation is not None:
            consume_invitation(invitation, user.id)
        policy = access_settings(db, settings)
        approval_required = policy["require_admin_approval"]
        verification_required = policy["email_verification_enabled"]
        if verification_required and not (settings.smtp_host and settings.smtp_from_address):
            db.rollback()
            raise HTTPException(status_code=503, detail="Email verification is unavailable. Try again later.")
        user.approval_status = "PENDING" if approval_required else "APPROVED"
        user.email_verification_required = verification_required
        if approval_required or verification_required:
            user.status = "PENDING"
            db.flush()
            verification_token = create_email_verification(db, settings, user) if verification_required else None
            db.commit()
            delivery = _deliver_verification(settings, user, verification_token) if verification_token else None
            _clear_cookie(response)
            return AuthSessionRead(
                authenticated=False,
                user_id=str(user.id),
                auth_mode="pending_verification" if verification_required else "pending_approval",
                email=user.normalized_email,
                display_name=user.display_name,
                role=user.role,
                registration_mode=mode,
                password_reset_available=False,
                email_verification_required=verification_required,
                approval_required=approval_required,
                verification_delivery=delivery,
            )
        token, session = issue_session(db, principal, settings, device_label=describe_user_agent(request.headers.get("user-agent")))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail="An account with this email already exists.") from exc
    _set_cookie(response, token)
    return AuthSessionRead(
        authenticated=True,
        principal_id=principal.id,
        user_id=str(user.id),
        inactivity_expires_at=(session.last_activity_at + timedelta(seconds=settings.auth_inactivity_timeout_seconds)).isoformat(),
        auth_mode="multi_account",
        email=user.normalized_email,
        display_name=user.display_name,
        role=user.role,
        registration_mode=mode,
        password_reset_available=_password_reset_available(db, settings),
    )


@router.post("/email-verification/request", status_code=204)
def request_email_verification(input: EmailVerificationRequestInput, request: Request, db: Session = Depends(get_db)) -> None:
    settings = get_settings()
    _consume_or_429(db, request, "email-verification-request-ip", "all", limit=20, window_seconds=3600)
    _consume_or_429(db, request, "email-verification-request", input.email, limit=5, window_seconds=3600)
    try:
        normalized = normalize_email(input.email)
    except ValueError:
        normalized = ""
    user = db.query(User).filter(User.normalized_email == normalized).one_or_none()
    principal = db.query(AuthPrincipal).filter(AuthPrincipal.user_id == user.id).one_or_none() if user else None
    if principal is None or not verify_password(principal.password_hash, input.password):
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")
    if not (settings.smtp_host and settings.smtp_from_address):
        raise HTTPException(status_code=503, detail="Email delivery is unavailable. Try again later.")
    try:
        token = create_email_verification(db, settings, user)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if _deliver_verification(settings, user, token) == "failed":
        raise HTTPException(status_code=503, detail="Email delivery failed. Request another link shortly.")


@router.post("/email-verification/confirm")
def confirm_email_verification(input: EmailVerificationConfirmInput, request: Request, db: Session = Depends(get_db)) -> dict:
    _consume_or_429(db, request, "email-verification-confirm-ip", "all", limit=60, window_seconds=900)
    _consume_or_429(db, request, "email-verification-confirm", input.token, limit=10, window_seconds=900)
    try:
        user = confirm_registration_email(db, get_settings(), input.token)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"verified": True, "approval_required": user.approval_status == "PENDING"}


def _deliver_verification(settings: Settings, user: User, token: str) -> str:
    # Fragment keeps the grant out of page requests, access logs and referrers.
    url = f"{settings.public_web_base_url.rstrip('/')}/verify-email#token={token}"
    try:
        send_email_verification(settings, user.normalized_email, url)
    except Exception:
        structured_event(auth_logger, logging.ERROR, "email_verification_delivery_failed")
        return "failed"
    return "sent"


@router.get("/capabilities")
def read_capabilities(request: Request, db: Session = Depends(get_db)) -> dict:
    from app.services.feature_policies import scoped_policy, limit_bounds
    from app.services.quota_fields import EXTRA
    from app.services.support_requests import mail_available
    policy = get_feature_policy(db)
    context = getattr(request.state, "auth", None)
    result = {field: getattr(policy, field) for field in POLICY_FIELDS}
    limits = scoped_policy(db, getattr(context, "user_id", None))
    result["maximum_import_size_mb"] = limits["import_size_mb"]
    result["maximum_merge_message_count"] = limits["merge_message_count"]
    if policy.storage_quota_enabled:
        result["maximum_storage_bytes"] = limits["storage_bytes"]
    result["limit_hard_bounds"] = limit_bounds()
    result.update({spec[0]: limits[key] for key, spec in EXTRA.items()})
    result["support_mail_available"] = mail_available(db)
    result["role"] = getattr(context, "role", "ADMIN")
    result["email_delivery_available"] = bool(get_settings().smtp_host and get_settings().smtp_from_address)
    db.commit()
    return result


def _email_change_auth(request: Request, db: Session):
    authentication = authenticate_session(db, request.cookies.get(SESSION_COOKIE_NAME), get_settings(), touch=False)
    if authentication is None or authentication.context.user_id is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    if authentication.context.role != "USER":
        raise HTTPException(status_code=403, detail="Administrator email is managed by deployment configuration.")
    return authentication


def _email_change_read(grant: EmailVerificationGrant) -> dict:
    return {"target_email": grant.target_email, "expires_at": grant.expires_at.isoformat()}


@router.get("/email-change")
def read_email_change(request: Request, db: Session = Depends(get_db)) -> dict:
    authentication = _email_change_auth(request, db)
    pending = pending_email_change(db, authentication.session.principal.user)
    settings = get_settings()
    return {"pending": _email_change_read(pending) if pending else None,
            "email_delivery_available": bool(settings.smtp_host and settings.smtp_from_address)}


@router.post("/email-change/request")
def start_email_change(input: EmailChangeRequestInput, request: Request, db: Session = Depends(get_db)) -> dict:
    authentication = _email_change_auth(request, db)
    settings = get_settings()
    if not settings.smtp_host or not settings.smtp_from_address:
        raise HTTPException(status_code=503, detail="Email delivery is unavailable.")
    _consume_or_429(db, request, "email-change-ip", "all", limit=20, window_seconds=3600)
    _consume_or_429(db, request, "email-change-user", str(authentication.context.user_id), limit=5, window_seconds=3600)
    try:
        token, grant = create_email_change(db, settings, authentication, input.new_email, input.current_password)
        result = _email_change_read(grant)
        db.commit()
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileExistsError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    url = f"{settings.public_web_base_url.rstrip('/')}/verify-email#purpose=email-change&token={token}"
    try:
        send_email_change(settings, result["target_email"], url)
    except Exception as exc:
        structured_event(auth_logger, logging.ERROR, "email_change_delivery_failed")
        raise HTTPException(status_code=503, detail="Email delivery failed. Your old email still works; retry sending.") from exc
    return result


@router.post("/email-change/cancel", status_code=204)
def cancel_email_change(request: Request, db: Session = Depends(get_db)) -> None:
    authentication = _email_change_auth(request, db)
    try:
        user, _, _ = lock_email_account(db, authentication)
        db.query(EmailVerificationGrant).filter(
            EmailVerificationGrant.user_id == user.id, EmailVerificationGrant.purpose == "EMAIL_CHANGE",
            EmailVerificationGrant.used_at.is_(None), EmailVerificationGrant.revoked_at.is_(None),
        ).update({"revoked_at": utc_now()}, synchronize_session="fetch")
        db.commit()
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/email-change/preview")
def preview_email_change(input: EmailVerificationConfirmInput, request: Request, db: Session = Depends(get_db)) -> dict:
    authentication = _email_change_auth(request, db)
    _consume_or_429(db, request, "email-change-preview", str(authentication.context.user_id), limit=60, window_seconds=900)
    try:
        return _email_change_read(validate_email_change(db, get_settings(), authentication.session.principal.user, input.token))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/email-change/confirm", response_model=AuthSessionRead)
def finish_email_change(input: EmailVerificationConfirmInput, request: Request, response: Response, db: Session = Depends(get_db)) -> AuthSessionRead:
    authentication = _email_change_auth(request, db)
    _consume_or_429(db, request, "email-change-confirm", str(authentication.context.user_id), limit=10, window_seconds=900)
    try:
        confirm_email_change(db, get_settings(), authentication, input.token)
        db.commit()
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (FileExistsError, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="This email address is unavailable. Request a different address.") from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _set_cookie(response, request.cookies[SESSION_COOKIE_NAME])
    structured_event(auth_logger, logging.INFO, "email_changed", other_sessions_invalidated=True)
    return me(request, response, db)


@router.get("/me", response_model=AuthSessionRead)
def me(request: Request, response: Response, db: Session = Depends(get_db)) -> AuthSessionRead:
    settings = get_settings()
    # Only a read-only route may reuse middleware's already verified snapshot.
    # Internal calls after credential mutations must re-read the transaction.
    authentication = getattr(request.state, "session_authentication", None) if request.method == "GET" else None
    if authentication is None:
        authentication = authenticate_session(db, request.cookies.get(SESSION_COOKIE_NAME), settings, touch=False)
    if authentication is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    user = authentication.session.principal.user
    return AuthSessionRead(
        authenticated=True,
        principal_id=authentication.context.principal_id,
        user_id=str(user.id) if user else None,
        inactivity_expires_at=(authentication.session.last_activity_at + timedelta(seconds=settings.auth_inactivity_timeout_seconds)).isoformat(),
        auth_mode="multi_account" if user else "single_password",
        email=user.normalized_email if user else None,
        display_name=user.display_name if user else None,
        role=authentication.context.role,
        registration_mode=registration_mode(db, settings),
        password_reset_available=_password_reset_available(db, settings),
    )


@router.patch("/me", response_model=AuthSessionRead)
def update_me(input: ProfileUpdateInput, request: Request, db: Session = Depends(get_db)) -> AuthSessionRead:
    settings = get_settings()
    authentication = authenticate_session(db, request.cookies.get(SESSION_COOKIE_NAME), settings, touch=False)
    if authentication is None or authentication.context.user_id is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    user = db.get(User, authentication.context.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    user.display_name = input.display_name.strip()[:200] if input.display_name and input.display_name.strip() else None
    user.updated_at = utc_now()
    db.commit()
    return AuthSessionRead(
        authenticated=True,
        principal_id=authentication.context.principal_id,
        user_id=str(user.id),
        inactivity_expires_at=(authentication.session.last_activity_at + timedelta(seconds=settings.auth_inactivity_timeout_seconds)).isoformat(),
        auth_mode="multi_account",
        email=user.normalized_email,
        display_name=user.display_name,
        role=user.role,
        registration_mode=registration_mode(db, settings),
        password_reset_available=_password_reset_available(db, settings),
    )


@router.post("/password-reset/request", status_code=204)
def request_password_reset(input: PasswordResetRequestInput, request: Request, db: Session = Depends(get_db)) -> None:
    settings = get_settings()
    if not access_settings(db, settings)["password_reset_enabled"] or not settings.smtp_host or not settings.smtp_from_address:
        raise HTTPException(status_code=404, detail="Not found.")
    _consume_or_429(db, request, "password-reset-request", input.email, limit=5, window_seconds=3600)
    normalized = input.email.strip().casefold()
    user = db.query(User).filter(User.normalized_email == normalized, User.status == "ACTIVE").one_or_none()
    if user is not None:
        token, _ = create_password_reset_grant(db, settings, user.id, actor_user_id=None)
        db.commit()
        reset_url = f"{settings.public_web_base_url.rstrip('/')}/reset-password?token={token}"
        try:
            send_password_reset(settings, user.normalized_email or normalized, reset_url)
        except Exception:
            structured_event(auth_logger, logging.ERROR, "password_reset_delivery_failed")
    # The same response is returned whether the account exists or delivery worked.


@router.post("/password-reset", status_code=204)
def reset_password(input: PasswordResetInput, response: Response, db: Session = Depends(get_db)) -> None:
    if input.new_password != input.confirm_password:
        raise HTTPException(status_code=422, detail="Passwords do not match.")
    try:
        consume_password_reset(db, get_settings(), input.token, input.new_password)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _clear_cookie(response)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> None:
    settings = get_settings()
    if settings.auth_enabled:
        revoke_session(db, request.cookies.get(SESSION_COOKIE_NAME), settings)
    _clear_cookie(response)
    structured_event(auth_logger, logging.INFO, "logout")


@router.get("/sessions", response_model=list[DeviceSessionRead])
def list_sessions(request: Request, db: Session = Depends(get_db)) -> list[DeviceSessionRead]:
    settings = get_settings()
    authentication = getattr(request.state, "session_authentication", None)
    if authentication is None:
        authentication = authenticate_session(db, request.cookies.get(SESSION_COOKIE_NAME), settings, touch=False)
    if authentication is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    rows = (
        db.query(AuthSession)
        .filter(
            AuthSession.principal_id == authentication.context.principal_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.credential_version == authentication.session.credential_version,
            AuthSession.last_activity_at > utc_now() - timedelta(seconds=settings.auth_inactivity_timeout_seconds),
        )
        .order_by(AuthSession.last_activity_at.desc())
        .all()
    )
    return [
        DeviceSessionRead(
            id=str(row.id),
            device_label=row.device_label,
            created_at=row.created_at.isoformat(),
            last_activity_at=row.last_activity_at.isoformat(),
            current=row.id == authentication.context.session_id,
        )
        for row in rows
    ]


@router.post("/sessions/logout-others", status_code=204)
def logout_other_sessions(request: Request, db: Session = Depends(get_db)) -> None:
    authentication = authenticate_session(db, request.cookies.get(SESSION_COOKIE_NAME), get_settings(), touch=False)
    if authentication is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    db.query(AuthSession).filter(
        AuthSession.principal_id == authentication.context.principal_id,
        AuthSession.id != authentication.context.session_id,
        AuthSession.revoked_at.is_(None),
    ).update({AuthSession.revoked_at: utc_now()}, synchronize_session=False)
    db.commit()


@router.post("/password", status_code=204)
def update_password(
    input: PasswordChangeInput,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> None:
    if input.new_password != input.confirm_password:
        raise HTTPException(status_code=422, detail="New passwords do not match.")
    try:
        validate_new_password(input.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    authentication = authenticate_session(db, request.cookies.get(SESSION_COOKIE_NAME), get_settings(), touch=False)
    if authentication is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    principal_id = authentication.context.principal_id
    if not change_password(db, input.current_password, input.new_password, principal_id=principal_id, now=utc_now()):
        raise HTTPException(status_code=401, detail="Incorrect password.")
    _clear_cookie(response)
    structured_event(auth_logger, logging.INFO, "credential_changed", sessions_invalidated=True)


def _set_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        max_age=settings.auth_inactivity_timeout_seconds,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        SESSION_PRESENCE_COOKIE_NAME,
        "1",
        max_age=settings.auth_inactivity_timeout_seconds,
        httponly=False,
        secure=settings.auth_cookie_secure,
        samesite="lax",
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


def _clear_cookie(response: Response, *, session: bool = True, presence: bool = True) -> None:
    settings = get_settings()
    if session:
        response.delete_cookie(SESSION_COOKIE_NAME, path="/", secure=settings.auth_cookie_secure,
                               httponly=True, samesite="lax")
    if presence:
        response.delete_cookie(SESSION_PRESENCE_COOKIE_NAME, path="/", secure=settings.auth_cookie_secure,
                               samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


def _attempt_identity(request: Request, value: str) -> str:
    client = request.client.host if request.client else "unknown"
    return f"{client}:{value.strip().casefold()}"


def _consume_or_429(
    db: Session,
    request: Request,
    scope: str,
    value: str,
    *,
    limit: int,
    window_seconds: int,
    defer_commit: bool = False,
) -> None:
    try:
        consume_auth_attempt(
            db,
            get_settings(),
            scope=scope,
            identity=_attempt_identity(request, value),
            limit=limit,
            window_seconds=window_seconds,
        )
        if not defer_commit:
            db.commit()
    except RateLimitExceeded as exc:
        db.commit()
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Try again later.",
            headers={"Retry-After": str(exc.retry_after_seconds), "Cache-Control": "no-store"},
        ) from exc


def _password_reset_available(db: Session, settings: Settings) -> bool:
    return bool(settings.smtp_host and settings.smtp_from_address and access_settings(db, settings)["password_reset_enabled"])
