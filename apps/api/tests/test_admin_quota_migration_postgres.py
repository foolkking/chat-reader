"""Real 0067 -> 0068 upgrade, account overrides and fail-closed rollback."""
import os

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from test_import_profile_postgres import isolated_schema  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
                               reason="requires disposable PostgreSQL")


def test_quota_upgrade_preserves_explicit_values_and_refuses_lossy_downgrade(isolated_schema):
    engine, migrate = isolated_schema
    migrate("20261130_0067")
    with engine.begin() as db:
        db.execute(sa.text("INSERT INTO instance_feature_policies (id, allow_share_links, allow_public_share, allow_share_password, allow_user_skills, allow_skill_import, allow_user_import, maximum_import_size_mb, maximum_merge_message_count, updated_at) VALUES (1,true,true,true,true,true,true,500,1000,now())"))
    migrate("head")
    from app.models.administration import InstanceFeaturePolicy
    from app.services.quota_fields import EXTRA
    with Session(engine) as db:
        policy = db.get(InstanceFeaturePolicy, 1)
        assert policy.maximum_import_size_mb == 500
        assert policy.maximum_append_size_mb == 0
        for _, (field, _, _, default) in EXTRA.items():
            assert getattr(policy, field) == default
        policy.maximum_bundle_object_mb = 512
        db.commit()
    with pytest.raises(AssertionError, match="Restore legacy product quotas"):
        migrate("20261130_0067", "downgrade")
    with engine.begin() as db:
        assert db.scalar(sa.text("SELECT version_num FROM alembic_version")) == "20261207_0070"
        assert db.scalar(sa.text("SELECT maximum_bundle_object_mb FROM instance_feature_policies")) == 512
        db.execute(sa.text("UPDATE instance_feature_policies SET maximum_bundle_object_mb=256"))
    migrate("20261130_0067", "downgrade")
    migrate("head")
    with engine.connect() as db:
        assert db.scalar(sa.text("SELECT maximum_import_size_mb FROM instance_feature_policies")) == 500
        assert db.scalar(sa.text("SELECT maximum_append_size_mb FROM instance_feature_policies")) == 0


def test_upgrade_materializes_custom_parser_environment_once(isolated_schema, monkeypatch):
    engine, migrate = isolated_schema
    migrate("20261130_0067")
    with engine.begin() as db:
        db.execute(sa.text("INSERT INTO instance_feature_policies (id, allow_share_links, allow_public_share, allow_share_password, allow_user_skills, allow_skill_import, allow_user_import, maximum_import_size_mb, maximum_merge_message_count, updated_at) VALUES (1,true,true,true,true,true,true,500,1000,now())"))
    monkeypatch.setenv("BUNDLE_MAX_OBJECT_BYTES", str(3 * 1024**2))
    migrate("head")
    with engine.connect() as db:
        assert db.scalar(sa.text("SELECT maximum_bundle_object_mb FROM instance_feature_policies")) == 3
    monkeypatch.setenv("BUNDLE_MAX_OBJECT_BYTES", str(1024**2))
    with pytest.raises(AssertionError, match="Restore legacy product quotas"):
        migrate("20261130_0067", "downgrade")
    monkeypatch.setenv("BUNDLE_MAX_OBJECT_BYTES", str(3 * 1024**2))
    migrate("20261130_0067", "downgrade")
