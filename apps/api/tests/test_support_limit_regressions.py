"""Limit approvals are explicit, atomic increases against the current policy."""
import uuid

import pytest
from sqlalchemy import update

from app.core import auth_middleware
from app.models.administration import InstanceFeaturePolicy
from app.models.support_request import SupportMessage, SupportRequest, UserLimitOverride
from app.models.user import User
from app.schemas.support_request import RequestDecision
from app.services import support_requests as service
from app.services.auth import ROOT_ADMIN_USER_ID
from test_auth import auth_client, owner_login  # noqa: F401
from test_support_requests import create, decision, sign_in, user


def _configure(client, **fields):
    assert owner_login(client).status_code == 200
    response = client.put("/api/admin/features", json=fields)
    assert response.status_code == 200, response.text


def _request(client, **limits):
    result = create(client, kind="LIMIT", limits=limits)
    assert result.status_code == 201, result.text
    assert result.json()["requested_limits"] == limits
    return result.json()


def _rejected(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code


def test_zero_outranks_finite_limits_and_finite_partial_approval_remains_possible(auth_client):
    c = auth_client
    _configure(c, maximum_import_size_mb=1, maximum_merge_message_count=1)
    owner, _ = user(c)
    row = _request(c, import_size_mb=3, merge_message_count=0)
    assert owner_login(c).status_code == 200
    _rejected(decision(c, row, limits={"import_size_mb": 0, "merge_message_count": 0}),
              422, "APPROVAL_EXCEEDS_REQUEST")
    approved = {"import_size_mb": 2, "merge_message_count": 3}
    result = decision(c, row, limits=approved)
    assert result.status_code == 200, result.text
    assert result.json()["approved_limits"] == result.json()["limits"]["effective"] == approved
    with auth_middleware.SessionLocal() as db:
        assert db.get(UserLimitOverride, owner).revision == 1
        assert db.query(SupportMessage).count() == 2


@pytest.mark.parametrize("change", ["mode", "override", "policy"])
def test_stale_mixed_approval_changes_no_limits_history_or_revision(auth_client, change):
    c = auth_client
    _configure(c, maximum_import_size_mb=1, maximum_merge_message_count=1)
    owner, _ = user(c)
    row = _request(c, import_size_mb=3, merge_message_count=4)
    assert owner_login(c).status_code == 200
    path = f"/api/admin/users/{owner}/limit-overrides"
    if change == "override":
        result = c.put(path, headers={"Idempotency-Key": "manual"}, json={
            "limits": {"import_size_mb": 2, "merge_message_count": 1},
            "base_revision": 0, "reason": "Manual adjustment",
        })
        assert result.status_code == 200
    else:
        values = {"storage_quota_enabled": True} if change == "mode" else {"maximum_import_size_mb": 2}
        assert c.put("/api/admin/features", json=values).status_code == 200
    before = c.get(path).json()
    _rejected(decision(c, row, limits={"import_size_mb": 2, "merge_message_count": 4}),
              409, "LIMIT_CHANGED")
    assert c.get(path).json() == before
    current = c.get(f"/api/admin/requests/{row['id']}").json()
    assert current["status"] == "OPEN" and current["revision"] == row["revision"]
    assert current["approved_limits"] == {} and current["message_total"] == 1
    if change == "override":
        with auth_middleware.SessionLocal() as db:
            assert db.get(UserLimitOverride, owner).change_reason == "Manual adjustment"
    if change != "mode":
        assert decision(c, row, limits=row["requested_limits"]).status_code == 200


def test_storage_request_is_explicit_scoped_locked_and_idempotent(auth_client, monkeypatch):
    from app.services import account_storage

    c = auth_client
    _configure(c, maximum_storage_bytes=1, maximum_merge_message_count=1)
    owner, token = user(c)
    _rejected(create(c, kind="LIMIT", limits={"storage_bytes": 2}), 422, "REQUEST_MUST_INCREASE_LIMIT")
    _configure(c, storage_quota_enabled=True)
    sign_in(c, token)
    for invalid in (-1, True, 1.5, 2**53):
        assert create(c, kind="LIMIT", limits={"storage_bytes": invalid}).status_code == 422
    _rejected(create(c, kind="LIMIT", limits={"storage_bytes": 1}), 422, "REQUEST_MUST_INCREASE_LIMIT")
    _rejected(create(c, kind="LIMIT", limits={"import_size_mb": 2}), 422, "REQUEST_MUST_INCREASE_LIMIT")
    amount = 2**32 + 17
    row = _request(c, storage_bytes=amount)
    assert _request(c, storage_bytes=amount)["id"] == row["id"]
    assert owner_login(c).status_code == 200
    _rejected(decision(c, row, limits={"storage_bytes": amount, "merge_message_count": 2}),
              422, "APPROVAL_LIMITS_REQUIRED")
    _rejected(decision(c, row, limits={"storage_bytes": 0}), 422, "APPROVAL_EXCEEDS_REQUEST")
    locked = []
    monkeypatch.setattr(account_storage, "lock_account_storage", lambda db, uid: locked.append(uid))
    for _ in range(2):
        response = decision(c, row, limits={"storage_bytes": amount})
        assert response.status_code == 200, response.text
        assert response.json()["approved_limits"] == {"storage_bytes": amount}
        assert response.json()["limits"]["storage"]["limit_bytes"] == amount
    assert locked == [owner]
    with auth_middleware.SessionLocal() as db:
        grant = db.get(UserLimitOverride, owner)
        assert grant.revision == 1 and grant.storage_bytes == amount
        assert grant.merge_message_count is None and grant.import_size_mb is None
        assert db.query(SupportMessage).count() == 2
    sign_in(c, token)
    assert c.get("/api/me/storage?limit=0").json()["limit_bytes"] == amount
    user(c)
    assert c.get("/api/me/storage?limit=0").json()["limit_bytes"] == 1


def test_storage_request_stales_on_mode_change_and_can_be_explicitly_unlimited(auth_client):
    c = auth_client
    _configure(c, storage_quota_enabled=True, maximum_storage_bytes=9, maximum_merge_message_count=1)
    owner, token = user(c)
    row = _request(c, storage_bytes=0, merge_message_count=2)
    _configure(c, storage_quota_enabled=False)
    _rejected(decision(c, row, limits=row["requested_limits"]), 409, "LIMIT_CHANGED")
    with auth_middleware.SessionLocal() as db:
        assert db.get(UserLimitOverride, owner) is None
    assert c.put("/api/admin/features", json={"storage_quota_enabled": True}).status_code == 200
    approved = decision(c, row, limits=row["requested_limits"])
    assert approved.status_code == 200, approved.text
    assert approved.json()["limits"]["storage"]["limit_bytes"] == 0
    sign_in(c, token)
    _rejected(create(c, key="another", kind="LIMIT", limits={"storage_bytes": 100}),
              422, "REQUEST_MUST_INCREASE_LIMIT")


def test_approval_reloads_stale_policy_and_preserves_legacy_receipts(auth_client):
    c = auth_client
    _configure(c, maximum_merge_message_count=1)
    owner, token = user(c)
    row = _request(c, merge_message_count=2)
    with auth_middleware.SessionLocal() as db:
        original = db.get(SupportRequest, uuid.UUID(row["id"]))
        limits = {"merge_message_count": 2, "import_size_mb": None}
        assert original.creation_digest == service._digest({
            "kind": "LIMIT", "title": "Synthetic issue", "body": "Synthetic private support body",
            "limits": limits, "notify_admin": False, "notify_replies": False,
        })
        cached = db.get(InstanceFeaturePolicy, 1)
        db.execute(update(InstanceFeaturePolicy).values(maximum_merge_message_count=2)
                   .execution_options(synchronize_session=False))
        assert cached.maximum_merge_message_count == 1
        payload = RequestDecision(action="APPROVE", body="Synthetic decision", base_revision=1, limits=limits)
        with pytest.raises(service.SupportError, match="LIMIT_CHANGED"):
            service.decide_request(db, db.get(User, ROOT_ADMIN_USER_ID), original.id, payload, "decision", admin=True)
        db.rollback()
    assert owner_login(c).status_code == 200
    assert decision(c, row, limits=row["requested_limits"]).status_code == 200
    with auth_middleware.SessionLocal() as db:
        receipt = db.query(SupportMessage).filter_by(operation="APPROVE").one()
        assert receipt.operation_digest == service._digest({
            "actor": str(ROOT_ADMIN_USER_ID), "operation": "APPROVE",
            "payload": {"action": "APPROVE", "body": "Synthetic decision", "base_revision": 1,
                        "limits": limits, "notify": False},
        })
        assert db.get(UserLimitOverride, owner).storage_bytes is None
    sign_in(c, token)
    assert _request(c, merge_message_count=2)["id"] == row["id"]
    _rejected(create(c, kind="LIMIT", limits={"merge_message_count": 2, "storage_bytes": 0}),
              409, "IDEMPOTENCY_CONFLICT")
