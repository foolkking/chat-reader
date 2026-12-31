"""Concurrent authentication accounting against a disposable PostgreSQL database."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.auth import AuthLoginThrottle, AuthRateLimit, AuthSession
from app.services import auth
from app.services.auth_rate_limit import RateLimitExceeded, consume_auth_attempt
from test_import_profile_postgres import isolated_schema, pytestmark  # noqa: F401


def test_login_first_attempt_is_atomic_across_connections(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    settings = get_settings()
    start = Barrier(6)

    def attempt(_):
        with Session(engine) as db:
            start.wait(timeout=10)
            try:
                consume_auth_attempt(db, settings, scope="login", identity="one synthetic source",
                                     limit=3, window_seconds=300)
                result = "accepted"
            except RateLimitExceeded:
                result = "limited"
            db.commit()
            return result

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sorted(pool.map(attempt, range(6))) == ["accepted"] * 3 + ["limited"] * 3
    with Session(engine) as db:
        row = db.query(AuthRateLimit).one()
        assert row.attempt_count == 4 and row.blocked_until


def test_login_rechecks_account_throttle_after_concurrent_verification(isolated_schema, monkeypatch):
    engine, migrate = isolated_schema
    migrate("head")
    secret, address = "synthetic login secret", "login@example.test"
    with Session(engine) as db:
        _, principal = auth.register_user(db, address, secret)
        identity = principal.id
        db.commit()
    original = auth.verify_password

    def intervene(*args):
        assert engine.pool.checkedout() == 0
        result = original(*args)
        with Session(engine) as other:
            other.add(AuthLoginThrottle(principal_id=identity, failed_attempts=7,
                                        blocked_until=auth.utc_now() + timedelta(seconds=25)))
            other.commit()
        return result

    monkeypatch.setattr(auth, "verify_password", intervene)
    with Session(engine) as db:
        try:
            auth.verify_login_for_email(db, address, secret)
        except auth.LoginThrottled as exc:
            assert 0 < exc.retry_after_seconds <= 26
        else:
            raise AssertionError("Concurrent backoff must prevent session issuance")
        db.commit()
        assert db.query(AuthLoginThrottle).one().failed_attempts == 7
        assert not db.query(AuthSession).count()


@pytest.mark.parametrize("action", ["logout", "later_activity", "late_expiry", "logout_before_expiry"])
def test_session_activity_rechecks_concurrent_commit(isolated_schema, action):
    """Freeze the first statement snapshot, then commit on another connection."""
    engine, migrate = isolated_schema
    migrate("head")
    settings = get_settings().model_copy(update={
        "auth_inactivity_timeout_seconds": 600,
        "auth_activity_touch_interval_seconds": 60,
    })
    now = auth.utc_now()
    expired = action in {"late_expiry", "logout_before_expiry"}
    original = now - timedelta(seconds=600 if expired else 120)
    newer = now + timedelta(seconds=-1 if expired else 1)
    logout = action in {"logout", "logout_before_expiry"}
    with Session(engine, expire_on_commit=False) as db:
        _, principal = auth.register_user(db, "session@example.test", "synthetic session secret")
        token, session = auth.issue_session(db, principal, settings, now=original)
        before = session.id
        intervened = []

        def other_request(conn, cursor, statement, parameters, context, many):
            if intervened or not statement.lstrip().upper().startswith("SELECT") or "auth_sessions" not in statement:
                return
            intervened.append(True)
            with Session(engine) as other:
                if logout:
                    auth.revoke_session(other, token, settings, now=newer)
                else:
                    accepted = auth.authenticate_session(other, token, settings, now=newer)
                    assert accepted is not None and accepted.touched

        event.listen(db.connection(), "after_cursor_execute", other_request)
        outcome = auth.authenticate_session(db, token, settings, now=now, touch=not expired)
        assert intervened == [True]
        if logout:
            assert outcome is None
        else:
            assert outcome is not None and not outcome.touched
            assert outcome.session.last_activity_at == newer
    with Session(engine) as db:
        current = db.get(AuthSession, before)
        assert current.last_activity_at == (original if logout else newer)
        assert current.revocation_reason == ("revoked" if logout else None)
        assert current.revoked_at == (newer if logout else None)
