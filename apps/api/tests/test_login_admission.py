"""Anonymous pacing must never replace the password, a throttle or a session."""
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from app.api import request_slots
from app.core import auth_middleware
from app.core.database import get_db
from app.models.auth import AuthLoginThrottle, AuthRateLimit, AuthSession
from app.services.auth import PasswordBusy
from test_auth import auth_client, owner_login  # noqa: F401


def test_waiting_is_ordered_bounded_and_does_not_hold_slots(monkeypatch):
    queue = request_slots.LoginAdmission()
    monkeypatch.setattr(queue, "MAX_PENDING", 2)
    monkeypatch.setattr(queue, "WINDOW", 1)
    assert queue.poll(None, 0, 0) == {"ready": True}
    first, second = (queue.poll(None, 0, 0) for _ in range(2))
    assert first["place"] != second["place"] and first["wait_ms"] == 400
    with pytest.raises(PasswordBusy):
        queue.poll(None, 0, 0)
    assert queue.poll(second["place"], 0, 2) == second
    assert queue.poll(first["place"], 1, 2) == first
    assert queue.poll(first["place"], 0, 2) == {"ready": True}
    with pytest.raises(PasswordBusy):
        queue.poll(first["place"], 0, 2)
    assert queue.poll(second["place"], 0, 4) == {"ready": True}
    assert not queue.pending


def test_abandoned_browser_and_restart_do_not_claim_or_revive_a_place():
    queue = request_slots.LoginAdmission()
    place = queue.poll(None, queue.WINDOW, 0)["place"]
    with pytest.raises(PasswordBusy):
        request_slots.LoginAdmission().poll(place, 0, 1)
    assert queue.poll(None, 0, 7) == {"ready": True}
    assert not queue.pending
    with pytest.raises(PasswordBusy):
        queue.poll(place, 0, 8)


def test_anonymous_polling_uses_no_db_no_identity_and_no_login_attempt(auth_client, monkeypatch):
    c = auth_client
    url = "/api/auth/login/admission"
    postgres = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), pool=SimpleNamespace(size=lambda: 5))
    monkeypatch.setattr(request_slots, "engine", postgres)
    monkeypatch.setattr(request_slots, "effective_total_memory_bytes", lambda: 512 << 20)
    monkeypatch.setattr(request_slots.LoginAdmission, "WINDOW", 0)
    assert c.get("/api/auth/setup/status").json()["login_admission"] is True
    factory = auth_middleware.SessionLocal
    checkouts = []
    event.listen(factory.kw["bind"], "checkout", lambda *_: checkouts.append(1))
    assert c.post(url, headers={"Origin": "https://other.example"}).status_code == 403
    assert c.post(url, json={"email": "synthetic@example.test"}).status_code == 400
    # A session generator also consumes synchronous thread-pool work when
    # it never checks out a connection. Polling must do neither.
    sessions = []
    with monkeypatch.context() as patch:
        patch.setitem(c.app.dependency_overrides, get_db, lambda: sessions.append(True))
        response = c.post(url)
    assert not sessions
    assert response.status_code == 200 and "set-cookie" not in response.headers
    assert response.headers["cache-control"] == "no-store"
    waiting = response.json()
    assert set(waiting) == {"ready", "place", "wait_ms"} and waiting["ready"] is False
    headers = {"X-Login-Place": waiting["place"]}
    assert c.post(url, headers=headers).json() == waiting
    monkeypatch.setattr(request_slots.LoginAdmission, "WINDOW", 1)
    assert c.post(url, headers=headers).json() == {"ready": True}
    expired = c.post(url, headers=headers)
    assert expired.status_code == 503 and expired.headers["retry-after"] == "3"
    assert waiting["place"] not in expired.text and not checkouts
    assert c.get("/api/preferences", headers=headers).status_code == 401
    with factory() as db:
        assert db.query(AuthSession).count() == db.query(AuthRateLimit).count() == 0
    assert c.post("/api/auth/login", headers=headers, json={
        "email": "admin@example.test", "password": "deliberately incorrect",
    }).status_code == 401
    with factory() as db:
        assert db.query(AuthLoginThrottle).one().failed_attempts == 1
        assert db.query(AuthRateLimit).one().attempt_count == 1
        assert db.query(AuthSession).count() == 0
    assert owner_login(c).status_code == 200
    monkeypatch.setattr(request_slots, "effective_total_memory_bytes", lambda: 2 << 30)
    assert "login_admission" not in c.get("/api/auth/setup/status").json()
    assert c.post(url).json() == {"ready": True}


def test_poll_backoff_includes_outstanding_posts_without_delaying_expiry(monkeypatch):
    queue = request_slots.LoginAdmission()
    monkeypatch.setattr(queue, "MAX_PENDING", 3)
    for _ in range(queue.WINDOW):
        assert queue.poll(None, 0, 0) == {"ready": True}
    early, middle, late = [queue.poll(None, 8, 0) for _ in range(3)]
    assert [row["wait_ms"] for row in (early, middle, late)] == [1080, 1200, 1320]
    # The earliest entry renews, while a different one becomes eligible for
    # removal. Do not revive an expired token or lose the renewed position.
    assert queue.poll(early["place"], 12, 2)["wait_ms"] == 400
    with pytest.raises(PasswordBusy):
        queue.poll(None, 12, 7.19)
    with pytest.raises(PasswordBusy):
        queue.poll(middle["place"], 12, 7.2)
    assert queue.poll(None, 12, 7.2)["ready"] is False
    assert list(queue.pending)[:2] == [early["place"], late["place"]]
    assert queue.poll(early["place"], 0, 7.21) == {"ready": True}
    with pytest.raises(PasswordBusy):
        queue.poll(late["place"], 0, 7.33)
    assert queue.poll(None, 1000, 9)["wait_ms"] == 20000


def test_sustained_login_queue_paces_only_the_back_and_forgets_idle_periods():
    queue = request_slots.LoginAdmission()
    places = [queue.poll(None, queue.WINDOW, 0)["place"] for _ in range(300)]
    assert queue.poll(places[-1], 0, 0)["wait_ms"] == 20_000
    for index in range(25):
        assert queue.poll(places[index], 0, 0.25 * index) == {"ready": True}
    # Five ready responses still count. The last 24 intervals average 250 ms.
    assert queue.poll(places[25], queue.WINDOW, 6)["wait_ms"] == 6 * 120
    assert queue.poll(places[45], queue.WINDOW, 6)["wait_ms"] == 26 * 225
    assert queue.poll(places[-1], 0, 6)["wait_ms"] == 20_000
    # No recent handoff: an old congestion estimate cannot delay this place.
    assert queue.poll(places[45], queue.WINDOW, 8)["wait_ms"] == 21 * 120
    assert queue.poll(None, 0, 40) == {"ready": True}
    assert not queue.pending and not queue.departures
