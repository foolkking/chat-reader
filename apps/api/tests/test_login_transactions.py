"""Connection lifetime, credential races and safe pressure diagnostics."""
import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from app.api import request_slots
from app.core import auth_middleware, observability
from app.models.auth import AuthLoginThrottle, AuthPrincipal, AuthRateLimit, AuthSession
from app.models.user import User
from app.services import auth
from test_auth import auth_client, owner_login  # noqa: F401


def test_login_one_commit_no_connection_during_real_verification(auth_client, monkeypatch):
    factory = auth_middleware.SessionLocal
    engine = factory.kw["bind"]
    assert owner_login(auth_client, "wrong password").status_code == 401
    work = []
    commits = []
    original = auth.verify_password

    def verify(*args):
        work.append(engine.pool.checkedout())
        return original(*args)

    monkeypatch.setattr(auth, "verify_password", verify)
    event.listen(engine, "commit", lambda connection: commits.append(True))
    assert owner_login(auth_client).status_code == 200
    assert work == [0] and commits == [True]
    assert engine.pool.checkedout() == 0
    assert auth_client.get("/api/auth/session").json()["authenticated"] is True
    with factory() as db:
        assert db.query(User).one().last_login_at
        assert db.query(AuthLoginThrottle).count() == 0
        assert db.query(AuthRateLimit).one().attempt_count == 2
        assert db.query(AuthSession).count() == 1


@pytest.mark.parametrize("change", ["password", "version", "email", "disabled", "unapproved", "principal"])
def test_login_discards_verification_on_intervening_change(auth_client, monkeypatch, change):
    factory = auth_middleware.SessionLocal
    original = auth.verify_password

    def verify(*args):
        result = original(*args)
        assert result
        with factory() as db:
            user = db.query(User).one()
            principal = db.query(AuthPrincipal).one()
            if change == "password":
                principal.password_hash = auth.hash_password("new synthetic credential")
            elif change == "version":
                user.credential_version += 1
                principal.credential_version += 1
            elif change == "email":
                user.normalized_email = "different@example.test"
            elif change == "disabled":
                user.status = "DISABLED"
            elif change == "unapproved":
                user.approval_status = "PENDING"
            else:
                principal.user_id = None
            db.commit()
        return result

    monkeypatch.setattr(auth, "verify_password", verify)
    response = owner_login(auth_client)
    assert response.status_code == 401 and "set-cookie" not in response.headers
    with factory() as db:
        assert db.query(AuthLoginThrottle).count() == db.query(AuthSession).count() == 0
        assert db.query(User).one().last_login_at is None


def test_login_failure_before_commit_never_publishes_session(auth_client, monkeypatch):
    factory = auth_middleware.SessionLocal
    assert owner_login(auth_client, "wrong password").status_code == 401

    def fail_write(session, _):
        raise RuntimeError("simulated flush failure")

    event.listen(factory, "after_flush_postexec", fail_write)
    try:
        response = owner_login(auth_client)
        assert response.status_code == 500 and "set-cookie" not in response.headers
    finally:
        event.remove(factory, "after_flush_postexec", fail_write)
    with factory() as db:
        assert db.query(AuthSession).count() == 0
        assert db.query(User).one().last_login_at is None
        assert db.query(AuthLoginThrottle).one().failed_attempts == 1
        assert db.query(AuthRateLimit).one().attempt_count == 1


def test_login_busy_reasons_only_in_internal_metrics(auth_client, monkeypatch):
    seen = []
    monkeypatch.setattr(observability, "structured_event", lambda *args, **fields: seen.append(fields))
    monkeypatch.setattr(auth, "effective_total_memory_bytes", lambda: 256 << 20)
    for available, reason in ((None, "memory_unknown"), (40 << 20, "memory_shortfall")):
        monkeypatch.setattr(auth, "available_memory_bytes", lambda: available)
        response = owner_login(auth_client)
        assert response.status_code == 503 and reason not in response.text
        assert seen[-1]["busy_reason"] == reason and seen[-1]["required_bytes"] == 68 << 20
        assert seen[-1]["available_bytes"] == available
        assert not seen[-1]["committed"] and seen[-1]["verify_ms"] == 0
    assert "admin@example" not in str(seen) and "correct horse" not in str(seen)
    assert auth_client.get("/api/health").status_code == 200
    assert "busy_reason" not in seen[-1]


def test_queue_and_lock_share_one_deadline(monkeypatch):
    fake = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), pool=SimpleNamespace(size=lambda: 5))
    monkeypatch.setattr(request_slots, "engine", fake)
    for module in (auth, request_slots):
        monkeypatch.setattr(module, "effective_total_memory_bytes", lambda: 512 << 20)
    monkeypatch.setattr(request_slots, "PASSWORD_WAIT_SECONDS", .03)

    async def exercise():
        request = SimpleNamespace(url=SimpleNamespace(path="/api/auth/login"), method="POST")
        trace = observability.LoginMetrics()
        token = observability.login_metrics.set(trace)
        try:
            async for _ in request_slots.request_slot(request):
                assert auth.login_deadline.get() is not None
                await asyncio.sleep(.05)
                with pytest.raises(auth.PasswordBusy):
                    await asyncio.to_thread(auth.verify_password, auth._dummy_password_hash, "example")
                assert trace.busy_reason == "lock_timeout" and trace.verify_ms == 0
            assert auth.login_deadline.get() is None
            assert request_slots._limits()["password"].borrowed_tokens == 0
        finally:
            observability.login_metrics.reset(token)

    asyncio.run(exercise())


def test_pressure_reclaims_once_and_remeasures_before_verifying(auth_client, monkeypatch):
    available = [65 << 20]
    trims = []
    verified = []
    verify = auth.verify_password

    def reclaim():
        trims.append(available[0])
        available[0] = 68 << 20

    def real_check(*args):
        verified.append(available[0])
        return verify(*args)

    monkeypatch.setattr(auth, "effective_total_memory_bytes", lambda: 256 << 20)
    monkeypatch.setattr(auth, "available_memory_bytes", lambda: available[0])
    monkeypatch.setattr(auth, "release_idle_heap", reclaim)
    monkeypatch.setattr(auth, "_next_password_reclaim", 0.0)
    monkeypatch.setattr(auth, "verify_password", real_check)
    assert owner_login(auth_client, "deliberately incorrect").status_code == 401
    assert trims == [65 << 20] and verified == [68 << 20]
    assert not auth_client.get("/api/auth/session").json()["authenticated"]
    assert owner_login(auth_client).status_code == 200
    assert verified == [68 << 20, 68 << 20]
    assert len(trims) == 1
    assert auth_client.get("/api/auth/session").json()["authenticated"]


def test_reclaim_never_counts_unreleased_memory_or_starts_a_second_wait(monkeypatch):
    clock = [100.0]
    trims = []
    available = [None]

    def reclaim():
        trims.append(clock[0])
        clock[0] += .2

    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(auth, "available_memory_bytes", lambda: available[0])
    monkeypatch.setattr(auth, "release_idle_heap", reclaim)
    monkeypatch.setattr(auth, "_next_password_reclaim", 0.0)
    with pytest.raises(auth.PasswordBusy):
        auth.check_password_memory(capacity=256 << 20)
    assert not trims
    available[0] = (68 << 20) - 1
    for _ in range(3):
        with pytest.raises(auth.PasswordBusy):
            auth.check_password_memory(capacity=256 << 20)
    assert trims == [100.0]
    clock[0] += 10
    token = auth.login_deadline.set(clock[0] + .1)
    try:
        def slow_reclaim():
            reclaim()
            available[0] = 128 << 20

        monkeypatch.setattr(auth, "release_idle_heap", slow_reclaim)
        with pytest.raises(auth.PasswordBusy):
            auth.check_password_memory(capacity=256 << 20)
        assert trims == [100.0, 110.2]
    finally:
        auth.login_deadline.reset(token)
