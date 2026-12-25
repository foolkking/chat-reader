"""Small, synthetic system archives and real export selection checks."""
import hashlib
import uuid

import pytest
from sqlalchemy import event, select, update

from app.core import auth_middleware
from app.models.administration import InstanceFeaturePolicy
from app.models.archive_restore import ArchiveRestoreReceipt
from app.models.attachment import AssetObject
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.support_request import UserLimitOverride
from app.models.user import User
from app.services import account_storage
from app.services.assets.asset_store import get_asset_store
from app.services.exporting.archive_transaction import archive_read_snapshot
from app.services.exporting.conversation_batch import queue_conversation_batch_export
from app.services.exporting.export_service import ExportError, _validate_message_ids
from app.services.exporting.selection_scope import product_quota
from app.services.exporting.system_archive import restore_system_archive
from app.services.feature_policies import POLICY_FIELDS, feature_policy_revision, get_feature_policy
from app.services.ownership import OwnershipScope
from test_auth import auth_client, owner_login  # noqa: F401
from test_conversation_batch_export import state  # noqa: F401
from test_project_export_scope import lab  # noqa: F401
from test_system_archive_integrity import archive_bytes, archive_db  # noqa: F401
from test_system_archive_tasks import choose_all_unmapped_as_new, confirmation, preview, run_job


SOURCE_ROOT, SOURCE_USER = (str(uuid.UUID(int=n)) for n in (10, 11))


def _archive(tmp_path, *, unowned=False, features=None, overrides=()):
    users = [
        {"id": key, "normalized_email": f"source-{role.lower()}@example.test",
         "role": role, "status": "ACTIVE", "approval_status": "APPROVED"}
        for key, role in ((SOURCE_ROOT, "ADMIN"), (SOURCE_USER, "USER"))
    ]
    owners = [(SOURCE_ROOT, "r"), (SOURCE_USER, "文")]
    if unowned:
        owners.append((None, "xy"))
    conversations = [
        {"id": str(uuid.uuid4()), "owner_user_id": owner, "title": "Synthetic",
         "display_title": "Synthetic", "description_markdown": body,
         "source_type": "test", "source_profile": "test", "parser_version": "1"}
        for owner, body in owners
    ]
    rows = {"users": users, "conversations": conversations, "user_limit_overrides": overrides}
    if features:
        rows["feature_policy"] = [features]
    assets = {}
    if unowned:
        # A later recipient's failure must also undo the root's promoted asset.
        data = b"synthetic"
        digest = hashlib.sha256(data).hexdigest()
        name = f"assets/objects/{digest[:2]}/{digest}"
        assets[name] = data
        asset_id = str(uuid.uuid4())
        rows["asset_objects"] = [{"id": asset_id, "sha256": digest, "byte_size": len(data),
                                  "detected_mime_type": "text/plain", "archive_path": name, "status": "available"}]
        rows["attachments"] = [{"id": str(uuid.uuid4()), "conversation_id": conversations[0]["id"],
                                "asset_object_id": asset_id, "original_filename": "synthetic.txt",
                                "display_name": "Synthetic", "status": "available", "scan_status": "clean"}]
    path = tmp_path / "multi.cr"
    path.write_bytes(archive_bytes(rows, assets=assets))
    return path


def test_existing_recipient_combines_unowned_and_mapped_bytes_before_outer_commit(archive_db, tmp_path, monkeypatch):
    db = archive_db
    root, recipient = uuid.UUID(int=9), uuid.UUID(int=1)
    db.add_all([User(id=root, normalized_email="root@example.test", role="ADMIN"),
                User(id=recipient, normalized_email="recipient@example.test", status="DISABLED"),
                InstanceFeaturePolicy(id=1, storage_quota_enabled=True, maximum_storage_bytes=0)])
    db.flush()
    db.add(UserLimitOverride(user_id=recipient, storage_bytes=6))
    db.add(Conversation(owner_user_id=recipient, title="Old", display_title="Old", description_markdown="ab",
                        source_type="test", source_profile="test", parser_version="1"))
    db.commit()
    path = _archive(tmp_path, unowned=True)
    mapping = {SOURCE_ROOT: str(root), SOURCE_USER: str(recipient), "unowned": str(recipient)}
    locked = []
    monkeypatch.setattr(account_storage, "lock_account_storage", lambda db, owner: locked.append(owner))
    account_storage.watch_account(db, root)
    restore_system_archive(db, path, target_root_id=root, owner_mapping=mapping)
    stored = get_asset_store().resolve_key(db.query(AssetObject).one().storage_key)
    assert stored.exists()
    with pytest.raises(account_storage.StorageExceeded) as error:
        db.commit()
    assert error.value.details == {"used_bytes": 2, "added_bytes": 5, "limit_bytes": 6, "shortage_bytes": 1}
    db.rollback()
    assert locked == [recipient, root]
    assert not stored.exists() and db.query(AssetObject).count() == 0
    assert db.query(Conversation).one().description_markdown == "ab"

    db.get(UserLimitOverride, recipient).storage_bytes = 7
    db.commit()
    locked.clear()
    restore_system_archive(db, path, target_root_id=root, owner_mapping=mapping)
    db.commit()
    assert locked == [recipient, root]
    assert account_storage.summary(db, recipient)["used_bytes"] == 7
    assert account_storage.summary(db, root)["used_bytes"] == 1 + len(b"synthetic")


def test_new_recipient_failure_rolls_back_receipt_and_worker_retry_is_idempotent(auth_client, archive_db, tmp_path):
    client = auth_client
    assert owner_login(client).status_code == 200
    assert client.put("/api/admin/features", json={
        "storage_quota_enabled": True, "maximum_storage_bytes": 1,
    }).status_code == 200
    task = preview(client, _archive(tmp_path))
    choose_all_unmapped_as_new(client, task)
    payload = confirmation(client, task)
    queued = client.post("/api/system/archive/restores", json=payload)
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["job_id"]
    run_job(job_id, "system_archive_restore")
    assert client.get(f"/api/tasks/{job_id}").json()["status"] == "failed"
    with auth_middleware.SessionLocal() as db:
        assert db.query(User).count() == 1
        assert db.query(Conversation).count() == db.query(ArchiveRestoreReceipt).count() == 0

    assert client.put("/api/admin/features", json={"maximum_storage_bytes": 3}).status_code == 200
    assert client.post(f"/api/tasks/{job_id}/retry").status_code == 200
    run_job(job_id, "system_archive_restore")
    assert client.get(f"/api/tasks/{job_id}").json()["status"] == "committed"
    replay = client.post("/api/system/archive/restores", json={
        **payload, "system_configuration_choice": "merge_non_conflicting",
    })
    assert replay.status_code == 202, replay.text
    replay_id = replay.json()["job_id"]
    run_job(replay_id, "system_archive_restore")
    assert client.get(f"/api/tasks/{replay_id}").json()["result"]["already_restored"] is True
    with auth_middleware.SessionLocal() as db:
        recipient = db.query(User).filter_by(role="USER").one()
        assert account_storage.summary(db, recipient.id)["used_bytes"] == 3
        assert db.query(Conversation).count() == 2
        assert db.query(ArchiveRestoreReceipt).count() == 1


@pytest.mark.parametrize("new_limit", [2, 0])
def test_adoption_settles_final_policy_and_only_imports_new_account_overrides(archive_db, tmp_path, new_limit, monkeypatch):
    db = archive_db
    root = User(normalized_email="root@example.test", role="ADMIN")
    db.add(root)
    policy = get_feature_policy(db)
    db.add(UserLimitOverride(user_id=root.id, storage_bytes=0))
    db.commit()
    incoming = {field: getattr(policy, field) for field in POLICY_FIELDS}
    incoming.update(id=1, storage_quota_enabled=True, maximum_storage_bytes=1)
    path = _archive(tmp_path, features=incoming, overrides=[
        {"user_id": SOURCE_ROOT, "storage_bytes": 1, "revision": 1},
        {"user_id": SOURCE_USER, "storage_bytes": new_limit, "revision": 1},
    ])
    locked, at_first_write = [], []
    monkeypatch.setattr(account_storage, "lock_account_storage", lambda db, owner: locked.append(owner))

    @event.listens_for(db, "before_flush")
    def record_locks(session, context, instances):
        if not at_first_write and any(isinstance(row, Conversation) for row in session.new):
            at_first_write.append(list(locked))

    restore_system_archive(db, path, target_root_id=root.id, system_configuration_choice="adopt_features",
                           feature_revision=feature_policy_revision(policy))
    user = db.query(User).filter_by(role="USER").one()
    assert at_first_write == [[root.id, user.id]]
    if new_limit:
        with pytest.raises(account_storage.StorageExceeded) as error:
            db.commit()
        assert error.value.details == {"used_bytes": 0, "added_bytes": 3, "limit_bytes": 2, "shortage_bytes": 1}
        db.rollback()
        assert not policy.storage_quota_enabled
        assert db.query(User).count() == 1 and db.query(Conversation).count() == 0
    else:
        db.commit()
        assert policy.storage_quota_enabled
        assert account_storage.summary(db, user.id)["limit_bytes"] == 0
        assert account_storage.summary(db, user.id)["used_bytes"] == 3
    assert db.get(UserLimitOverride, root.id).storage_bytes == 0


def test_legacy_restore_and_ordinary_mid_write_switch_keep_distinct_baselines(archive_db, tmp_path):
    db = archive_db
    root = User(normalized_email="root@example.test", role="ADMIN")
    policy = InstanceFeaturePolicy(id=1, storage_quota_enabled=False, maximum_storage_bytes=1)
    db.add_all([root, policy])
    db.commit()
    account_storage.watch_account(db, root.id)
    restore_system_archive(db, _archive(tmp_path), target_root_id=root.id)
    db.commit()
    assert db.query(Conversation).count() == 2
    assert account_storage.summary(db, db.query(User).filter_by(role="USER").one().id)["used_bytes"] == 3

    change = update(Conversation).where(Conversation.owner_user_id == root.id).values(description_markdown="ab")
    db.execute(change)
    policy.storage_quota_enabled = True
    with pytest.raises(account_storage.StoragePolicyChanged):
        db.commit()
    db.rollback()
    policy.storage_quota_enabled = True
    db.commit()
    db.execute(change)
    with pytest.raises(account_storage.StorageExceeded) as error:
        db.commit()
    assert error.value.details == {"used_bytes": 1, "added_bytes": 1, "limit_bytes": 1, "shortage_bytes": 1}
    db.rollback()
    assert account_storage.summary(db, root.id)["used_bytes"] == 1


def test_export_counts_follow_capacity_switch_and_restore_inherited_and_personal_limits(lab):
    client, factory, owners, _, project, source_ids = lab
    sources = [uuid.UUID(value) for value in source_ids]
    review_url = f"/api/projects/{project}/export-preview?sort=custom&direction=asc"
    with factory() as db:
        policy = InstanceFeaturePolicy(id=1, maximum_export_batch_count=4, maximum_export_selected_count=1)
        override = UserLimitOverride(user_id=owners[0], export_batch_count=1)
        db.add_all([policy, override])
        db.commit()
        ids = list(db.scalars(select(Message.id).where(Message.conversation_id == sources[0])))
        assert len(ids) == 2

        def batch(values):
            return queue_conversation_batch_export(db, conversation_ids=values, idempotency_key="capacity",
                                                   ownership_scope=OwnershipScope(owners[0]))

        def check_legacy():
            with pytest.raises(ExportError, match="Select at most 1"):
                _validate_message_ids(db, sources[0], ids)
            with pytest.raises(ExportError, match="BATCH_EXPORT_LIMIT"):
                batch(sources[:2])
            assert _validate_message_ids(db, sources[0], []) == 2
            assert product_quota(db, owners[1], "export_batch_count") == 4
            review = client.get(review_url).json()
            assert review["limit"] == 1 and review["count"] == 2 and review["active_ids"] == []

        check_legacy()
        policy.storage_quota_enabled = True
        db.commit()
        assert client.get(review_url).json()["active_ids"] == source_ids[:2]
        assert _validate_message_ids(db, sources[0], ids) == 2
        with pytest.raises(ExportError, match="BATCH_EXPORT_SOURCE_UNAVAILABLE"):
            batch(sources[1:])
        with pytest.raises(ExportError, match="Selected messages"):
            _validate_message_ids(db, sources[2], ids)
        assert batch(sources[:2]).id
        policy.storage_quota_enabled = False
        db.commit()
        check_legacy()


def test_export_snapshot_uses_defaults_without_creating_policy(archive_db):
    with archive_read_snapshot(archive_db) as snapshot:
        assert product_quota(snapshot, None, "export_selected_count") == 100000
        assert product_quota(snapshot, None, "export_batch_count") == 5000
        assert snapshot.get(InstanceFeaturePolicy, 1) is None
