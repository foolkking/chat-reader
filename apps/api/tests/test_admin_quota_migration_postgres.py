"""Real quota upgrade, account overrides and fail-closed rollback."""
import os
import uuid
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
        assert db.scalar(sa.text("SELECT version_num FROM alembic_version")) == "20261219_0074"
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


def test_storage_settlement_serializes_last_byte_and_releases_after_rollback(isolated_schema, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app.models.administration import InstanceFeaturePolicy
    from app.models.conversation import Conversation
    from app.models.user import User
    from app.services.account_storage import StorageExceeded, summary, watch_account

    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        user = User(normalized_email="storage-concurrent@example.test")
        db.add(user)
        policy = db.get(InstanceFeaturePolicy, 1) or InstanceFeaturePolicy(id=1)
        policy.storage_quota_enabled = True
        policy.maximum_storage_bytes = 1
        db.add(policy)
        db.commit()
        owner = user.id

    first, second, release = Event(), Event(), Event()

    def write(hold):
        with Session(engine) as db:
            db.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
            watch_account(db, owner)
            db.add(Conversation(owner_user_id=owner, title="test", display_title="test", source_type="synthetic",
                                source_profile="synthetic", parser_version="1", description_markdown="a"))
            if not hold:
                second.set()
            db.flush()
            if hold:
                first.set()
                assert release.wait(10)
            try:
                db.commit()
                return "ok"
            except StorageExceeded as exc:
                db.rollback()
                assert exc.details["shortage_bytes"] == 1
                return "full"

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(write, True)
        try:
            assert first.wait(10) or one.result()
            two = pool.submit(write, False)
            assert second.wait(10)
            assert not two.done()
        finally:
            release.set()
        assert (one.result(), two.result()) == ("ok", "full")
    with Session(engine) as db:
        watch_account(db, owner)
        assert summary(db, owner)["used_bytes"] == 1
        db.query(Conversation).filter_by(owner_user_id=owner).one().description_markdown = ""
        db.commit()
        assert summary(db, owner)["used_bytes"] == 0

    # Appending to a clean, existing conversation can start with a COPY.
    # No pending ORM changes may be needed to start quota settlement.
    from app.models.message import Message
    from app.services.canonical.persistence import PersistableMessage, _persist_messages

    with Session(engine) as db:
        conversation = db.query(Conversation).filter_by(owner_user_id=owner).one()
        watch_account(db, owner)
        messages = [
            PersistableMessage(role="user", plain_text="x", display_text="x", order_key=str(i),
                               turn_index=i, created_at=None, content_hash="a" * 64, edit_type="import",
                               warnings=[], source_message_id=str(i))
            for i in range(2)
        ]
        _persist_messages(conversation, messages, db)
        with pytest.raises(StorageExceeded) as rejected:
            db.commit()
        assert rejected.value.details == {"used_bytes": 0, "added_bytes": 2, "limit_bytes": 1, "shortage_bytes": 1}
        db.rollback()
        assert db.query(Message).count() == 0
        assert summary(db, owner)["used_bytes"] == 0
    assert write(False) == "ok"

    # Unlimited accounts still take their own settlement lock, but must not
    # rescan every message version and object just to save a small edit.
    from app.models.support_request import UserLimitOverride
    from app.services import account_storage

    with Session(engine) as db:
        other = User(normalized_email="storage-independent@example.test")
        db.add(other)
        db.flush()
        peer = other.id
        db.add(UserLimitOverride(user_id=peer, storage_bytes=0))
        db.commit()
    measured = []
    original = account_storage.usage

    def observe(db, uid):
        measured.append(uid)
        return original(db, uid)

    monkeypatch.setattr(account_storage, "usage", observe)
    with Session(engine) as db:
        watch_account(db, peer)
        db.add(Conversation(owner_user_id=peer, title="peer", display_title="peer", source_type="synthetic",
                            source_profile="synthetic", parser_version="1", description_markdown="abc"))
        db.commit()
        assert measured == []
        assert write(False) == "full"
        assert measured == [owner, owner]
        measured.clear()
        db.get(InstanceFeaturePolicy, 1).maximum_storage_bytes = 0
        db.commit()
    with Session(engine) as db:
        watch_account(db, owner)
        db.execute(sa.update(Conversation).where(Conversation.owner_user_id == owner).values(description_markdown="abc"))
        assert measured == []
        with Session(engine) as admin:
            admin.get(InstanceFeaturePolicy, 1).maximum_storage_bytes = 1
            admin.commit()
        with pytest.raises(account_storage.StoragePolicyChanged):
            db.commit()
        db.rollback()
        assert summary(db, owner)["used_bytes"] == 1
        assert summary(db, peer)["used_bytes"] == 3


def test_merge_message_quota_one_is_supported_and_blocks_lossy_downgrade(isolated_schema):
    engine, migrate = isolated_schema
    migrate("20261218_0073")
    with engine.begin() as db:
        db.execute(sa.text("INSERT INTO instance_feature_policies (id, allow_share_links, allow_public_share, allow_share_password, allow_user_skills, allow_skill_import, allow_user_import, maximum_import_size_mb, maximum_merge_message_count, updated_at) VALUES (1,true,true,true,true,true,true,500,2,now())"))
    migrate("head")
    from app.models.administration import InstanceFeaturePolicy
    from app.models.support_request import UserLimitOverride
    from app.models.user import User
    with Session(engine) as db:
        user = User(normalized_email=f"merge-limit-{uuid.uuid4()}@example.test")
        db.add(user)
        db.flush()
        db.add(UserLimitOverride(user_id=user.id, merge_message_count=1))
        db.get(InstanceFeaturePolicy, 1).maximum_merge_message_count = 1
        db.commit()
        assert db.get(InstanceFeaturePolicy, 1).maximum_merge_message_count == 1
        assert db.get(UserLimitOverride, user.id).merge_message_count == 1
    with pytest.raises(AssertionError, match="Cannot downgrade"):
        migrate("20261218_0073", "downgrade")
    with engine.connect() as db:
        assert db.scalar(sa.text("SELECT version_num FROM alembic_version")) == "20261219_0074"
