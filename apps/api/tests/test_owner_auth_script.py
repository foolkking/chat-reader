from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.database import Base
from app.models.administration import InstanceFeaturePolicy
from app.models.auth import AuthPrincipal
from app.models.user import User
from app.services.auth import provision_owner, verify_password
from app.services.feature_policies import scoped_policy
from scripts import owner_auth


@pytest.fixture()
def deployment_admin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    database_url = f"sqlite:///{tmp_path / 'deployment-admin.db'}"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("AUTH_SESSION_SECRET", "test-only-session-secret-012345678901234567890")
    monkeypatch.setenv("ADMIN_EMAIL", "fool@1.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "123456")
    get_settings.cache_clear()
    settings = get_settings()
    engine = create_engine(database_url)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(owner_auth, "SessionLocal", factory)
    yield settings, factory
    get_settings.cache_clear()


def test_deployment_admin_changes_only_when_environment_changes(deployment_admin, monkeypatch, capsys) -> None:
    settings, factory = deployment_admin

    owner_auth.ensure_configured_admin(settings)
    first_output = capsys.readouterr().out
    assert "123456" not in first_output
    with factory() as db:
        principal = db.get(AuthPrincipal, "owner")
        assert principal is not None
        user = db.get(User, principal.user_id)
        assert user is not None
        assert user.normalized_email == "fool@1.com"
        assert user.role == "ADMIN"
        assert verify_password(principal.password_hash, "123456")
        applied_digest = principal.deployment_config_digest
        assert applied_digest and len(applied_digest) == 64
        policy = db.get(InstanceFeaturePolicy, 1)
        assert policy is not None and policy.storage_quota_enabled
        assert policy.maximum_storage_bytes == 0
        assert policy.maximum_background_tasks == 1
        effective = scoped_policy(db, user.id)
        assert all(effective[name] == 0 for name in (
            "merge_message_count", "message_edit_chars", "batch_action_count",
            "import_size_mb", "bundle_entries", "offline_entry_mb", "offline_expanded_mb",
        ))
        assert effective["canonical_depth"] > 0 and effective["bundle_ratio"] > 0
        policy.storage_quota_enabled = False
        policy.maximum_import_size_mb = 5
        policy.maximum_background_tasks = 2
        db.commit()

        provision_owner(db, "web-updated-password", settings)
        assert db.query(User).count() == 1

    owner_auth.ensure_configured_admin(settings)
    assert "unchanged" in capsys.readouterr().out
    with factory() as db:
        principal = db.get(AuthPrincipal, "owner")
        assert principal is not None
        assert verify_password(principal.password_hash, "web-updated-password")
        assert principal.deployment_config_digest == applied_digest

    monkeypatch.setenv("ADMIN_EMAIL", "changed@example.test")
    monkeypatch.setenv("ADMIN_PASSWORD", "new-deployment-password")
    owner_auth.ensure_configured_admin(settings)
    with factory() as db:
        principal = db.get(AuthPrincipal, "owner")
        assert principal is not None
        user = db.get(User, principal.user_id)
        assert user is not None
        assert user.normalized_email == "changed@example.test"
        assert verify_password(principal.password_hash, "new-deployment-password")
        assert principal.deployment_config_digest != applied_digest
        assert db.query(User).count() == 1
        policy = db.get(InstanceFeaturePolicy, 1)
        assert not policy.storage_quota_enabled and policy.maximum_background_tasks == 2
        assert scoped_policy(db, user.id)["import_size_mb"] == 5


def test_deployment_admin_requires_email_and_password_together(deployment_admin, monkeypatch) -> None:
    settings, factory = deployment_admin
    monkeypatch.delenv("ADMIN_PASSWORD")

    with pytest.raises(SystemExit, match="must be provided together"):
        owner_auth.ensure_configured_admin(settings)

    with factory() as db:
        assert db.get(AuthPrincipal, "owner") is None
        assert db.get(InstanceFeaturePolicy, 1) is None
        db.add(InstanceFeaturePolicy(id=1, storage_quota_enabled=False, maximum_merge_message_count=7))
        db.commit()
    monkeypatch.setenv("ADMIN_PASSWORD", "new-deployment-password")
    owner_auth.ensure_configured_admin(settings)
    with factory() as db:
        policy = db.get(InstanceFeaturePolicy, 1)
        assert not policy.storage_quota_enabled and policy.maximum_merge_message_count == 7
