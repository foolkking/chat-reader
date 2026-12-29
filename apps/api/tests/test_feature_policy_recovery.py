"""Policy concurrency contract and real persisted API outcomes."""
from datetime import datetime, timezone
from app.core import auth_middleware
from app.models.administration import AdminAuditLog, InstanceFeaturePolicy
from app.services.feature_policies import feature_policy_revision
from test_auth import auth_client, owner_login  # noqa: F401


def same_policy(actual, expected):
    # SQLite loses timezone metadata; PostgreSQL preserves the UTC offset.
    for value in (actual, expected):
        instant = datetime.fromisoformat(value["updated_at"])
        value["updated_at"] = instant.replace(tzinfo=timezone.utc) if instant.tzinfo is None else instant.astimezone(timezone.utc)
    assert actual == expected


def test_stale_policy_rejects_without_reopening_permissions_or_audit(auth_client):
    assert owner_login(auth_client).status_code == 200
    original = auth_client.get("/api/admin/features").json()
    remote = auth_client.put("/api/admin/features", json={"allow_share_links": False, "export_retention_minutes": 8})
    assert remote.status_code == 200
    stale = auth_client.put("/api/admin/features", json={"base_revision": original["revision"], "maximum_merge_message_count": 1200})
    assert stale.status_code == 409
    assert stale.json() == {"detail": "FEATURE_POLICY_CHANGED"}
    same_policy(auth_client.get("/api/admin/features").json(), remote.json())
    with auth_middleware.SessionLocal() as db:
        assert db.query(AdminAuditLog).filter_by(action="GLOBAL_FEATURE_CHANGED").count() == 1
        assert db.get(InstanceFeaturePolicy, 1).allow_share_links is False
    adopted = auth_client.put("/api/admin/features", json={"base_revision": remote.json()["revision"], "maximum_merge_message_count": 1200})
    assert adopted.status_code == 200
    assert adopted.json()["allow_share_links"] is False
    assert adopted.json()["export_retention_minutes"] == 8
    assert adopted.json()["maximum_merge_message_count"] == 1200
    with auth_middleware.SessionLocal() as db:
        rows = db.query(AdminAuditLog).filter_by(action="GLOBAL_FEATURE_CHANGED").all()
        assert len(rows) == 2
        assert any(row.event_metadata["changed_fields"] == ["maximum_merge_message_count"] for row in rows)


def test_default_revision_stable_through_rolled_back_reads_and_noop(auth_client):
    assert owner_login(auth_client).status_code == 200
    first = auth_client.get("/api/admin/features").json()
    second = auth_client.get("/api/admin/features").json()
    assert first["revision"] == second["revision"]
    noop = auth_client.put("/api/admin/features", json={"base_revision": first["revision"]})
    assert noop.status_code == 200 and noop.json()["revision"] == first["revision"]
    with auth_middleware.SessionLocal() as db:
        assert db.query(AdminAuditLog).filter_by(action="GLOBAL_FEATURE_CHANGED").count() == 0
        assert feature_policy_revision(db.get(InstanceFeaturePolicy, 1)) == first["revision"]


def test_legacy_partial_write_and_result_check_do_not_repeat_changes(auth_client):
    assert owner_login(auth_client).status_code == 200
    assert auth_client.put("/api/admin/features", json={"allow_user_import": False, "export_retention_minutes": 9}).status_code == 200
    updated = auth_client.put("/api/admin/features", json={"maximum_merge_message_count": 1400})
    assert updated.status_code == 200
    assert updated.json()["allow_user_import"] is False
    assert updated.json()["export_retention_minutes"] == 9
    for _ in range(2):
        same_policy(auth_client.get("/api/admin/features").json(), updated.json())
    with auth_middleware.SessionLocal() as db:
        assert db.query(AdminAuditLog).filter_by(action="GLOBAL_FEATURE_CHANGED").count() == 2
        assert db.get(InstanceFeaturePolicy, 1).maximum_merge_message_count == 1400


def test_rechecking_then_another_remote_update_conflicts_again(auth_client):
    assert owner_login(auth_client).status_code == 200
    for limit in (1500, 1600):
        base = auth_client.get("/api/admin/features").json()["revision"]
        assert auth_client.put("/api/admin/features", json={"maximum_merge_message_count": limit}).status_code == 200
        result = auth_client.put("/api/admin/features", json={"base_revision": base, "maximum_merge_message_count": 1700})
        assert result.status_code == 409
        assert auth_client.get("/api/admin/features").json()["maximum_merge_message_count"] == limit


def test_invalid_policy_patch_cannot_partially_apply_or_report_success(auth_client):
    assert owner_login(auth_client).status_code == 200
    path = "/api/admin/features"
    original = auth_client.get(path).json()
    change = {"base_revision": original["revision"], "allow_user_import": not original["allow_user_import"]}
    for invalid in (
        {"maximum_import_sizes_mb": 1},  # typo
        {"deployment_bounds": {}},       # read-only response data
        {"allow_share_links": "false"},
        {"export_retention_minutes": True},
    ):
        response = auth_client.put(path, json={**change, **invalid})
        assert response.status_code == 422, invalid
        assert auth_client.get(path).json()["revision"] == original["revision"]
    with auth_middleware.SessionLocal() as db:
        assert db.query(AdminAuditLog).filter_by(action="GLOBAL_FEATURE_CHANGED").count() == 0
    corrected = auth_client.put(path, json={**change, "maximum_import_size_mb": 1})
    assert corrected.status_code == 200
    saved = auth_client.get(path).json()
    assert saved["allow_user_import"] == change["allow_user_import"]
    assert saved["maximum_import_size_mb"] == 1
    assert saved["revision"] != original["revision"]


def test_capabilities_follow_account_storage_and_preserve_inactive_transfer_settings(auth_client):
    from test_support_requests import sign_in, user

    client = auth_client
    owner, token = user(client)
    _, other = user(client)
    features = "/api/admin/features"
    overrides = f"/api/admin/users/{owner}/limit-overrides"

    def change_limits(revision, limits):
        response = client.put(overrides, headers={"Idempotency-Key": f"storage-{revision}"}, json={
            "base_revision": revision, "limits": limits, "reason": "Synthetic storage check",
        })
        assert response.status_code == 200
        return response.json()

    def check(token, limit):
        sign_in(client, token)
        caps = client.get("/api/auth/capabilities").json()
        assert caps["storage_quota_enabled"] is True
        assert caps["maximum_storage_bytes"] == client.get("/api/me/storage").json()["limit_bytes"] == limit
        assert caps["maximum_import_size_mb"] == caps["maximum_plugin_size_mb"] == 0

    assert owner_login(client).status_code == 200
    assert client.put(features, json={"storage_quota_enabled": False, "maximum_import_size_mb": 1,
                                      "maximum_plugin_size_mb": -1}).status_code == 200
    change_limits(0, {"import_size_mb": 7})
    assert client.put(features, json={"storage_quota_enabled": True, "maximum_storage_bytes": 2**34}).status_code == 200
    for revision, limit in enumerate((1, 0, None), start=1):
        changed = change_limits(revision, {"storage_bytes": limit})
        assert changed["approved"]["import_size_mb"] == 7
        check(token, 2**34 if limit is None else limit)
        check(other, 2**34)
        assert owner_login(client).status_code == 200
        assert client.get(features).json()["maximum_storage_bytes"] == 2**34
    assert client.put(features, json={"storage_quota_enabled": False}).status_code == 200
    sign_in(client, token)
    caps = client.get("/api/auth/capabilities").json()
    assert caps["maximum_import_size_mb"] == caps["maximum_plugin_size_mb"] == 7


def test_complete_policy_snapshot_restores_only_writable_fields(auth_client):
    assert owner_login(auth_client).status_code == 200
    path = "/api/admin/features"
    snapshot = auth_client.get(path).json()
    altered = auth_client.put(path, json={"allow_user_import": not snapshot["allow_user_import"]})
    assert altered.status_code == 200
    current = altered.json()
    assert current["revision"] != snapshot["revision"]
    partial = {key: value for key, value in snapshot.items() if key != "allow_share_links"}
    for body in (partial, {**snapshot, "maximum_import_sizes_mb": 2},
                 {**snapshot, "allow_share_links": "false"}):
        assert auth_client.put(path, json=body).status_code == 422
    stale = auth_client.put(path, json={**snapshot, "base_revision": snapshot["revision"]})
    assert stale.status_code == 409
    assert auth_client.get(path).json()["revision"] == current["revision"]

    restored = auth_client.put(path, json=snapshot)
    assert restored.status_code == 200
    assert restored.json()["revision"] == snapshot["revision"]
    assert restored.json()["allow_user_import"] == snapshot["allow_user_import"]
    forged = {**snapshot, "revision": "fake", "deployment_bounds": {},
              "updated_at": None, "transfer_override_accounts": -1}
    noop = auth_client.put(path, json=forged)
    assert noop.status_code == 200
    same_policy(noop.json(), restored.json())
    with auth_middleware.SessionLocal() as db:
        rows = db.query(AdminAuditLog).filter_by(action="GLOBAL_FEATURE_CHANGED").all()
        assert len(rows) == 2
        assert all(row.event_metadata["changed_fields"] == ["allow_user_import"] for row in rows)
