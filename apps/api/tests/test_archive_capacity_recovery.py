"""Synthetic .cr round trips and commit-time account capacity failures."""
import hashlib
import json
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.core import auth_middleware
from app.models.administration import AdminAuditLog, InstanceFeaturePolicy, SystemBackupRecord
from app.models.archive_restore import ArchiveRestoreReceipt
from app.models.attachment import AssetObject
from app.models.auth import AuthPrincipal
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.export_artifact import ExportArtifact
from app.models.skill_bundle import SkillBundleMember, SkillBundleRevision, SkillFileObject
from app.models.user import User
from app.models.user_skill import UserSkill
from app.services.account_storage import StorageExceeded, StoragePolicyChanged
from app.services.auth import ROOT_ADMIN_USER_ID
from app.services.exporting.archive_jobs import archive_job_error
from app.services.exporting.archive_preflight import inspect_personal_archive
from app.services.exporting.personal_archive import create_personal_archive
from app.services.exporting.personal_restore import restore_personal_archive
from app.services.exporting.system_archive import SystemArchiveError, _validate_members, create_system_archive
from app.services.exporting.system_archive_preflight import inspect_system_archive
from app.services.processing_quotas import processing_policy
from app.services.skill_bundles import Bundle, encode_bundle, parse_bundle, save_revision
from app.services.skills import create_skill
from app.services.task_errors import ARCHIVE_FAILURE_MESSAGE, public_task_error
from test_auth import auth_client, owner_login  # noqa: F401
from test_personal_archive_jobs import archive_client, ready_preview, run_job as run_personal, upload  # noqa: F401
from test_personal_restore import repack
from test_skill_bundle_archives import add_skill
from test_system_archive_integrity import archive_bytes, archive_db, seed_archive_source  # noqa: F401
from test_system_archive_tasks import choose_all_unmapped_as_new, confirmation, preview, run_job


@pytest.mark.parametrize("scope", ["personal", "system"])
def test_skill_round_trip_above_all_three_old_defaults(archive_db, scope, monkeypatch):  # noqa: F811
    db = archive_db
    users, _, job, _ = seed_archive_source(db)
    owner = users[0].id
    users[0].role = "ADMIN"
    policy = InstanceFeaturePolicy(id=1, maximum_skill_member_mb=9, maximum_skill_expanded_mb=33,
                                   maximum_skill_members=257, maximum_skill_upload_mb=1)
    db.add(policy)
    db.commit()
    # One physical object, four logical members. Expansion counts every path.
    body = b"x" * (8 * 1024**2 + 1)
    members = {"SKILL.md": b"---\nname: demo\ndescription: Example\n---\nInstructions"}
    members.update({f"assets/{i}": body if i < 4 else b"." for i in range(256)})
    with processing_policy(db, owner):
        parsed = parse_bundle(encode_bundle(Bundle("demo", members)), "demo.zip")
        digest = parsed.digest
        skill = create_skill(db, category="EXPORT_CONTEXT", locale="en", name="Large",
                             content=parsed.content, subject_key=str(owner), bundle_digest=digest)
        save_revision(db, skill, parsed, base_revision=0, preserve_baseline=False)
        del parsed
        db.commit()
        if scope == "personal":
            artifact = create_personal_archive(db, job_id=job.id, owner_user_id=owner)
            inspect = inspect_personal_archive
        else:
            artifact = create_system_archive(db, job_id=job.id, include_archived=True)
            inspect = inspect_system_archive
        db.commit()
        path = Path(artifact.storage_uri)
        original_read = zipfile.ZipExtFile.read
        reads = []

        def bounded_read(stream, n=-1):
            if stream.name.startswith("skills/objects/"):
                assert 0 < n <= 1024**2
                reads.append(n)
            return original_read(stream, n)

        monkeypatch.setattr(zipfile.ZipExtFile, "read", bounded_read)
        result = inspect(path)
        assert result["counts"]["skill_bundle_members"] == 257
        assert result["counts"]["skill_file_objects"] == 3
        assert reads
        if scope == "personal":
            restore_personal_archive(db, path, owner_user_id=users[1].id, expected_digest=result["content_digest"])
            db.commit()
            restored = db.query(UserSkill).filter_by(subject_key=str(users[1].id)).one()
            revision = db.query(SkillBundleRevision).filter_by(user_skill_id=restored.id).one()
            assert restored.bundle_digest == revision.digest == digest
            assert revision.byte_size == sum(map(len, members.values()))
            assert db.query(SkillBundleMember).filter_by(
                revision_id=revision.id, object_sha256=hashlib.sha256(body).hexdigest(),
            ).count() == 4
            assert db.query(SkillFileObject).count() == 3

    for field, limit in (("maximum_skill_member_mb", 8), ("maximum_skill_expanded_mb", 32),
                         ("maximum_skill_members", 256)):
        previous = getattr(policy, field)
        setattr(policy, field, limit)
        with processing_policy(db, owner), pytest.raises(SystemArchiveError):
            inspect(path)
        setattr(policy, field, previous)


@pytest.mark.parametrize("path", ["../escape", "scripts/../escape", "SKILL.MD", "references", "dir\\file", "a\0b"])
def test_skill_paths_checked_even_with_consistent_digest(archive_db, tmp_path, path):  # noqa: F811
    db = archive_db
    users, _, job, _ = seed_archive_source(db)
    skill = add_skill(db, users[0].id, b"opaque")
    db.commit()
    artifact = create_personal_archive(db, job_id=job.id, owner_user_id=users[0].id)
    db.commit()

    def change(files, _manifest):
        def rows(name):
            return [json.loads(line) for line in files[f"data/{name}.jsonl"].splitlines()]

        def replace(name, values):
            files[f"data/{name}.jsonl"] = b"".join(json.dumps(row).encode() + b"\n" for row in values)

        members = rows("skill_bundle_members")
        next(m for m in members if m["path"] == "scripts/action.py")["path"] = path
        revision, = rows("skill_bundle_revisions")
        entry, = rows("skills")
        digest = Bundle("demo", {"SKILL.md": skill.content.encode(), "references/help.md": b"Synthetic reference",
                                 path: b"opaque"}).digest
        revision["digest"] = entry["bundle_digest"] = digest
        replace("skill_bundle_members", members)
        replace("skill_bundle_revisions", [revision])
        replace("skills", [entry])

    tampered = repack(artifact.storage_uri, tmp_path / "unsafe.cr", change)
    with pytest.raises(SystemArchiveError):
        inspect_personal_archive(tampered)


def _source(tmp_path):
    root, user, conversation, asset = [str(uuid.uuid4()) for _ in range(4)]
    data = b"file"
    sha = hashlib.sha256(data).hexdigest()
    entry = f"assets/objects/{sha[:2]}/{sha}"
    path = tmp_path / "source.cr"
    path.write_bytes(archive_bytes({
        "users": [{"id": key, "normalized_email": f"synthetic-{role.lower()}@example.test",
                   "role": role, "status": "ACTIVE", "approval_status": "APPROVED"}
                  for key, role in ((root, "ADMIN"), (user, "USER"))],
        "conversations": [{"id": conversation, "owner_user_id": user, "title": "Synthetic",
                           "display_title": "Synthetic", "description_markdown": "文",
                           "source_type": "test", "source_profile": "test", "parser_version": "1"}],
        "asset_objects": [{"id": asset, "sha256": sha, "byte_size": len(data), "archive_path": entry,
                           "detected_mime_type": "text/plain", "status": "available"}],
        "attachments": [{"id": str(uuid.uuid4()), "conversation_id": conversation, "asset_object_id": asset,
                         "original_filename": "text.txt", "display_name": "text.txt",
                         "status": "available", "scan_status": "clean"}],
    }, assets={entry: data}))
    return path


def _legacy_backup(path):
    with auth_middleware.SessionLocal() as db:
        job = BackgroundJob(owner_user_id=ROOT_ADMIN_USER_ID, job_type="system_archive_export",
                            status="committed", phase="completed")
        db.add(job)
        db.flush()
        record = SystemBackupRecord(operation="BACKUP", status="COMPLETED", requested_by_user_id=ROOT_ADMIN_USER_ID,
                                    background_job_id=job.id)
        db.add_all([record, ExportArtifact(job_id=job.id, format="system-archive", filename=path.name,
                    storage_uri=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    byte_size=path.stat().st_size, expires_at=datetime.now(timezone.utc) + timedelta(hours=1))])
        db.commit()
        return f"/api/admin/backups/{record.id}/restore"


def test_direct_admin_restore_uses_destination_policy_in_both_modes(
    auth_client, archive_db, tmp_path, monkeypatch,
):  # noqa: F811
    from app.core.config import get_settings

    assert owner_login(auth_client).status_code == 200
    path = _legacy_backup(_source(tmp_path))
    # A stricter administrator choice must win even on a permissive host.
    assert auth_client.put("/api/admin/features", json={
        "storage_quota_enabled": False, "maximum_bundle_entries": 1,
    }).status_code == 200
    rejected = auth_client.post(path)
    assert rejected.status_code == 400 and rejected.json()["detail"] == "System archive contains too many files."
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == db.query(AssetObject).count() == 0
        assert db.query(SystemBackupRecord).filter_by(operation="RESTORE", status="FAILED").count() == 1
    # Conversely, an old environment seed must not override account mode.
    monkeypatch.setattr(get_settings(), "bundle_max_entries", 1)
    assert auth_client.put("/api/admin/features", json={
        "storage_quota_enabled": True, "maximum_storage_bytes": 7,
    }).status_code == 200
    restored = auth_client.post(path)
    assert restored.status_code == 200 and restored.json()["status"] == "COMPLETED"
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).one().description_markdown == "文"
        assert db.query(AssetObject).one().byte_size == 4


@pytest.mark.parametrize("mode", ["worker", "legacy"])
def test_new_account_capacity_failure_is_terminal_rollback_and_retry(auth_client, archive_db, tmp_path, mode):  # noqa: F811
    client = auth_client
    assert owner_login(client).status_code == 200
    assert client.put("/api/admin/features", json={
        "storage_quota_enabled": True, "maximum_storage_bytes": 6,
    }).status_code == 200
    path = _source(tmp_path)
    if mode == "worker":
        task = preview(client, path)
        choose_all_unmapped_as_new(client, task)
        queued = client.post("/api/system/archive/restores", json=confirmation(client, task))
        assert queued.status_code == 202, queued.text
        job_id = queued.json()["job_id"]
        run_job(job_id, "system_archive_restore")
        failed = client.get(f"/api/tasks/{job_id}").json()
        assert failed["phase"] == failed["status"] == "failed"
        assert failed["completed_at"] and failed["error_message"] == StorageExceeded.code
        listed = client.get("/api/system/archive/tasks").json()
        assert next(row for row in listed if row["job_id"] == job_id)["error_message"] == StorageExceeded.code
        assert client.get(f"/api/tasks/{task['job_id']}").json()["result"]["artifact_available"]
    else:
        url = _legacy_backup(path)
        response = client.post(url)
        assert response.status_code == 409, response.text
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["detail"] == {"code": StorageExceeded.code, "used_bytes": 0,
            "added_bytes": 7, "limit_bytes": 6, "shortage_bytes": 1}

    records = client.get("/api/admin/backups").json()
    rejected, = [row for row in records if row["operation"] == "RESTORE"]
    assert rejected["status"] == "FAILED" and rejected["completed_at"]
    assert rejected["summary"]["error_code"] == StorageExceeded.code
    with auth_middleware.SessionLocal() as db:
        assert db.query(User).count() == db.query(AuthPrincipal).count() == 1
        assert db.query(Conversation).count() == db.query(ArchiveRestoreReceipt).count() == 0
        assert db.query(AssetObject).count() == 0
        assert not any(p.is_file() for p in (tmp_path / "assets").rglob("*"))
        action = "SYSTEM_RESTORE_FAILED" if mode == "worker" else "SYSTEM_RESTORE"
        assert db.query(AdminAuditLog).filter_by(action=action).one().result == "FAILURE"
    assert client.put("/api/admin/features", json={"maximum_storage_bytes": 7}).status_code == 200
    if mode == "worker":
        assert client.post(f"/api/tasks/{job_id}/retry").status_code == 200
        run_job(job_id, "system_archive_restore")
        done = client.get(f"/api/tasks/{job_id}").json()
        assert done["status"] == "committed" and done["error_message"] is None
    else:
        assert client.post(url).json()["status"] == "COMPLETED"
    with auth_middleware.SessionLocal() as db:
        assert db.query(User).count() == db.query(AuthPrincipal).count() == 2
        assert db.query(Conversation).one().description_markdown == "文"
        assert db.query(AssetObject).one().byte_size == 4
        assert db.query(ArchiveRestoreReceipt).count() == int(mode == "worker")
        assert "error_code" not in db.query(SystemBackupRecord).filter_by(
            operation="RESTORE", status="COMPLETED",
        ).one().summary


def test_personal_worker_preserves_capacity_code_and_source(archive_client):  # noqa: F811
    client, path, owner, _, engine = archive_client
    with Session(engine) as db:
        db.add(InstanceFeaturePolicy(id=1, storage_quota_enabled=True, maximum_storage_bytes=1))
        db.commit()
    task = ready_preview(client, path, engine)
    queued = client.post("/api/me/archive/restores", json={
        "preview_job_id": task["job_id"], "content_digest": task["result"]["content_digest"],
    })
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["job_id"]
    run_personal(engine, job_id, "personal_archive_restore")
    failed = client.get(f"/api/tasks/{job_id}").json()
    assert failed["status"] == "failed" and failed["error_message"] == StorageExceeded.code
    assert client.get(f"/api/tasks/{task['job_id']}").json()["result"]["artifact_available"]
    with Session(engine) as db:
        assert not db.query(Conversation).filter_by(owner_user_id=owner).count()
        assert not db.query(ArchiveRestoreReceipt).count()


def test_archive_failure_only_exposes_exact_capacity_codes():
    for exc in (StorageExceeded(0, 2, 1), StoragePolicyChanged()):
        assert public_task_error(archive_job_error(exc)) == exc.code
        assert public_task_error(exc.code + " private") == "TASK_FAILED"
        assert archive_job_error(RuntimeError(exc.code + " private")) == ARCHIVE_FAILURE_MESSAGE
    for reason in (
        "contains too many files.", "exceeds the object count limit.", "exceeds the expanded size limit.",
        "contains an oversized JSONL record.", "manifest is too large.", "exceeds the object size limit.",
        "exceeds the upload size limit.",
    ):
        message = f"System archive {reason}"
        assert public_task_error(archive_job_error(SystemArchiveError(message))) == f"Archive {reason}"
        assert public_task_error(message + " private", fallback=ARCHIVE_FAILURE_MESSAGE) == ARCHIVE_FAILURE_MESSAGE


def test_archive_member_limits_count_the_same_objects_as_export(tmp_path, monkeypatch):
    from app.core.config import get_settings

    path = tmp_path / "mixed.cr"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", b"longer than the individual object limit")
        archive.writestr("skills/objects/", b"")
        for namespace in ("assets", "skills", "context"):
            archive.writestr(f"{namespace}/objects/aa/" + "a" * 64, namespace.encode())
    settings = get_settings()
    monkeypatch.setattr(settings, "bundle_max_objects", 3)
    monkeypatch.setattr(settings, "bundle_max_object_bytes", 7)
    with zipfile.ZipFile(path) as archive:
        _validate_members(archive)
        monkeypatch.setattr(settings, "bundle_max_objects", 2)
        with pytest.raises(SystemArchiveError, match="object count limit"):
            _validate_members(archive)
        monkeypatch.setattr(settings, "bundle_max_objects", 0)
        monkeypatch.setattr(settings, "bundle_max_object_bytes", 6)
        with pytest.raises(SystemArchiveError, match="object size limit"):
            _validate_members(archive)
        monkeypatch.setattr(settings, "bundle_max_object_bytes", 0)
        _validate_members(archive)


def test_personal_archive_limit_keeps_upload_for_retry_after_policy_change(archive_client):
    client, path, _, _, engine = archive_client
    with zipfile.ZipFile(path) as archive:
        entries = len(archive.infolist())
    with Session(engine) as db:
        db.merge(InstanceFeaturePolicy(id=1, storage_quota_enabled=False, maximum_bundle_entries=entries - 1))
        db.commit()
    queued = upload(client, path)
    assert queued.status_code == 202
    job_id = queued.json()["job_id"]
    run_personal(engine, job_id, "personal_archive_preflight")
    failed = client.get(f"/api/tasks/{job_id}").json()
    assert failed["status"] == "failed" and failed["result"]["artifact_available"]
    assert failed["error_message"] == "Archive contains too many files."
    tasks = client.get("/api/me/archive/tasks").json()
    assert next(t for t in tasks if t["job_id"] == job_id)["error_message"] == failed["error_message"]
    with Session(engine) as db:
        assert not db.query(ArchiveRestoreReceipt).count()
        db.get(InstanceFeaturePolicy, 1).maximum_bundle_entries = entries
        db.commit()
    assert client.post(f"/api/tasks/{job_id}/retry").json()["status"] == "queued"
    run_personal(engine, job_id, "personal_archive_preflight")
    done = client.get(f"/api/tasks/{job_id}").json()
    assert done["status"] == "committed" and done["error_message"] is None
    assert done["result"]["restore_mode"] == "additive"


def test_system_checks_all_recipients_before_any_asset_is_published(auth_client, archive_db, tmp_path, monkeypatch):
    from app.services.exporting import personal_restore

    assert owner_login(auth_client).status_code == 200
    assert auth_client.put("/api/admin/features", json={
        "storage_quota_enabled": True, "maximum_storage_bytes": 6,
    }).status_code == 200
    task = preview(auth_client, _source(tmp_path))
    choose_all_unmapped_as_new(auth_client, task)
    job_id = auth_client.post("/api/system/archive/restores", json=confirmation(auth_client, task)).json()["job_id"]
    published = []
    original = personal_restore._restore_assets

    def trace(*args, **kwargs):
        published.append(args[1].counts["asset_objects"])
        return original(*args, **kwargs)

    monkeypatch.setattr(personal_restore, "_restore_assets", trace)
    run_job(job_id, "system_archive_restore")
    failed = auth_client.get(f"/api/tasks/{job_id}").json()
    assert failed["status"] == "failed" and failed["error_message"] == StorageExceeded.code
    assert published == []
    assert auth_client.put("/api/admin/features", json={"maximum_storage_bytes": 7}).status_code == 200
    assert auth_client.post(f"/api/tasks/{job_id}/retry").status_code == 200
    run_job(job_id, "system_archive_restore")
    assert auth_client.get(f"/api/tasks/{job_id}").json()["status"] == "committed"
    assert sorted(published) == [0, 1]


def test_personal_capacity_preview_matches_history_notes_and_account_local_dedup(archive_client, monkeypatch):
    from app.services.account_storage import summary
    from app.services.exporting import personal_restore

    client, path, owner, _, engine = archive_client
    with Session(engine) as db:
        db.add(InstanceFeaturePolicy(id=1, storage_quota_enabled=True, maximum_storage_bytes=1))
        db.commit()
    task = ready_preview(client, path, engine)
    projected = task["result"]["storage_capacity"]
    assert projected["used_bytes"] == 0 and projected["limit_bytes"] == 1
    assert projected["shortage_bytes"] == projected["added_bytes"] - 1 > 0
    job_id = client.post("/api/me/archive/restores", json={
        "preview_job_id": task["job_id"], "content_digest": task["result"]["content_digest"],
    }).json()["job_id"]
    with monkeypatch.context() as patch:
        patch.setattr(personal_restore, "_restore_assets", lambda *_: pytest.fail("capacity checked too late"))
        run_personal(engine, job_id, "personal_archive_restore")
    assert client.get(f"/api/tasks/{job_id}").json()["error_message"] == StorageExceeded.code
    with Session(engine) as db:
        db.get(InstanceFeaturePolicy, 1).maximum_storage_bytes = projected["added_bytes"]
        db.commit()
    assert client.post(f"/api/tasks/{job_id}/retry").status_code == 200
    run_personal(engine, job_id, "personal_archive_restore")
    assert client.get(f"/api/tasks/{job_id}").json()["status"] == "committed"
    with Session(engine) as db:
        actual = summary(db, owner)
        assert actual["used_bytes"] == projected["added_bytes"]
        assert all(actual["breakdown"][k] > 0 for k in ("messages", "notes", "attachments"))
    replay = ready_preview(client, path, engine)["result"]["storage_capacity"]
    assert replay["added_bytes"] == replay["shortage_bytes"] == 0


@pytest.mark.parametrize("quota_mode,configured,expected", [(False, 0, 0), (True, 1, 0), (False, 2, 2 * 1024**2)])
def test_archive_upload_capabilities_report_user_limit_not_parser_sentinel(auth_client, quota_mode, configured, expected):
    assert owner_login(auth_client).status_code == 200
    assert auth_client.put("/api/admin/features", json={
        "storage_quota_enabled": quota_mode, "maximum_bundle_compressed_mb": configured,
    }).status_code == 200
    for scope in ("me", "system"):
        response = auth_client.get(f"/api/{scope}/archive/capabilities")
        assert response.status_code == 200 and response.json()["maximum_upload_bytes"] == expected


@pytest.mark.parametrize("target_limit,imported_limit,override,success", [
    (0, 1, 2, False), (0, 1, 3, True), (1, 3, None, True), (1, 1, 0, True),
])
def test_system_worker_prechecks_adopted_limits_and_new_account_overrides(
        auth_client, archive_db, tmp_path, monkeypatch, target_limit, imported_limit, override, success):
    from app.services import account_storage
    from app.services.exporting import personal_restore
    from app.services.feature_policies import POLICY_FIELDS, get_feature_policy
    from test_storage_merge_regressions import SOURCE_USER, _archive

    assert owner_login(auth_client).status_code == 200
    assert auth_client.put("/api/admin/features", json={
        "storage_quota_enabled": bool(target_limit), "maximum_storage_bytes": target_limit,
    }).status_code == 200
    with auth_middleware.SessionLocal() as db:
        policy = get_feature_policy(db)
        incoming = {field: getattr(policy, field) for field in POLICY_FIELDS}
    incoming.update(id=1, storage_quota_enabled=True, maximum_storage_bytes=imported_limit)
    grants = [] if override is None else [{"user_id": SOURCE_USER, "storage_bytes": override, "revision": 1}]
    task = preview(auth_client, _archive(tmp_path, features=incoming, overrides=grants))
    choose_all_unmapped_as_new(auth_client, task)
    payload = {**confirmation(auth_client, task), "system_configuration_choice": "adopt_features"}
    job_id = auth_client.post("/api/system/archive/restores", json=payload).json()["job_id"]
    if not success:
        monkeypatch.setattr(personal_restore, "_restore_assets", lambda *_: pytest.fail("started restoring content"))
    run_job(job_id, "system_archive_restore")
    result = auth_client.get(f"/api/tasks/{job_id}").json()
    with auth_middleware.SessionLocal() as db:
        if not success:
            assert result["status"] == "failed" and result["error_message"] == StorageExceeded.code
            assert not get_feature_policy(db).storage_quota_enabled
            assert db.query(User).count() == 1 and db.query(Conversation).count() == 0
            return
        assert result["status"] == "committed"
        owner = db.query(User).filter_by(role="USER").one().id
        actual = account_storage.summary(db, owner)
        assert actual["used_bytes"] == 3
        assert actual["limit_bytes"] == (imported_limit if override is None else override)
