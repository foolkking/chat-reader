"""Real authenticated API/worker system restore, ownership review and retry paths."""
import uuid
import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.core import auth_middleware
from app.core.config import get_settings
from app.models.administration import SystemBackupRecord
from app.models.archive_restore import ArchivePreferenceAdoption, ArchiveRestoreAccount, ArchiveRestoreReceipt
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.export_artifact import ExportArtifact
from app.models.project import Project
from app.models.user_preference import UserPreference
from app.models.user import User
from app.services.auth import ROOT_ADMIN_USER_ID
from app.services.background_jobs import claim_next_job, process_background_job
from test_auth import auth_client, owner_login  # noqa: F401
from test_admin_system import _normal_user_session
from test_system_archive_configuration import configuration_source
from test_system_archive_integrity import archive_db, archive_bytes  # noqa: F401
from test_personal_restore import repack


def run_job(job_id, kind):
    with auth_middleware.SessionLocal() as db:
        assert claim_next_job(db, job_type=kind) == uuid.UUID(job_id)
        db.commit()
    process_background_job(uuid.UUID(job_id), session_factory=auth_middleware.SessionLocal)


def upload(client, path, key=None):
    response = client.post("/api/system/archive/previews", headers={"Idempotency-Key": key or str(uuid.uuid4())},
        files={"file": ("synthetic-system.cr", path.read_bytes(), "application/octet-stream")})
    assert response.status_code == 202, response.text
    return response.json()


def preview(client, path):
    task = upload(client, path)
    assert client.get(f"/api/system/archive/previews/{task['job_id']}/accounts").status_code == 409
    run_job(task["job_id"], "system_archive_preflight")
    task = client.get(f"/api/tasks/{task['job_id']}").json()
    assert task["status"] == "committed", task
    assert task["result"]["artifact_available"] is True
    return task


def confirmation(client, task):
    review = client.get(f"/api/system/archive/previews/{task['job_id']}/accounts").json()
    return {"preview_job_id": task["job_id"], "content_digest": task["result"]["content_digest"], "ownership_revision": review["revision"]}


def choose_all_unmapped_as_new(client, task):
    preview_id = task["job_id"]
    page = client.get(f"/api/system/archive/previews/{preview_id}/accounts", params={"limit": 100}).json()
    revision = page["revision"]
    for row in page["items"]:
        if row["decision"] != "UNSET":
            continue
        response = client.patch(
            f"/api/system/archive/previews/{preview_id}/accounts/{row['source_key']}",
            json={"decision": "NEW", "target_user_id": None, "base_revision": revision},
        )
        assert response.status_code == 200, response.text
        revision = response.json()["revision"]


def system_archive_with_extra_accounts(path, destination, count):
    """Add valid, isolated account/project rows to a real v6 export fixture."""
    with zipfile.ZipFile(path) as source:
        users = [json.loads(line) for line in source.read("data/users.jsonl").splitlines()]
        projects = [json.loads(line) for line in source.read("data/projects.jsonl").splitlines()]
        user_template = next(row for row in users if row["role"] == "USER")
        project_template = next(row for row in projects if row.get("owner_user_id") == user_template["id"])

    def add_accounts(files, _manifest):
        current_users = [json.loads(line) for line in files["data/users.jsonl"].splitlines()]
        current_projects = [json.loads(line) for line in files["data/projects.jsonl"].splitlines()]
        for index in range(count - len(current_users)):
            user_id = str(uuid.uuid4())
            current_users.append({**user_template, "id": user_id,
                "normalized_email": f"archive-page-{index}-{uuid.uuid4().hex[:8]}@example.test"})
            current_projects.append({**project_template, "id": str(uuid.uuid4()),
                "owner_user_id": user_id, "name": f"Archive page project {index}", "is_default": True})
        files["data/users.jsonl"] = b"".join((json.dumps(row, separators=(",", ":")) + "\n").encode() for row in current_users)
        files["data/projects.jsonl"] = b"".join((json.dumps(row, separators=(",", ":")) + "\n").encode() for row in current_projects)
    return repack(path, destination, add_accounts)


def test_system_archive_preview_restore_and_duplicate_receipt(auth_client, archive_db):
    path, users = configuration_source(archive_db)
    assert owner_login(auth_client).status_code == 200
    task = preview(auth_client, path)
    review = auth_client.get(f"/api/system/archive/previews/{task['job_id']}/accounts").json()
    assert review["total"] == 2 and review["unresolved"] == 1
    assert {row["decision"] for row in review["items"]} == {"ROOT", "UNSET"}
    source_user = next(row for row in review["items"] if row["role"] == "USER")
    chosen = auth_client.patch(
        f"/api/system/archive/previews/{task['job_id']}/accounts/{source_user['source_key']}",
        json={"decision": "NEW", "target_user_id": None, "base_revision": review["revision"]},
    )
    assert chosen.status_code == 200, chosen.text
    review = auth_client.get(f"/api/system/archive/previews/{task['job_id']}/accounts").json()
    assert review["unresolved"] == 0
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 0
        assert db.query(ArchiveRestoreAccount).count() == 2
        upload_artifact = db.query(ExportArtifact).filter_by(job_id=uuid.UUID(task["job_id"])).one()
        upload_artifact_id = upload_artifact.id
        upload_path = Path(upload_artifact.storage_uri)
        assert auth_client.get(f"/api/exports/{upload_artifact.id}/download").status_code == 404
    payload = confirmation(auth_client, task)
    queued = auth_client.post("/api/system/archive/restores", json=payload)
    assert queued.status_code == 202, queued.text
    listed = auth_client.get("/api/system/archive/tasks").json()
    assert next(row for row in listed if row["job_id"] == queued.json()["job_id"])["result"]["parent_task_id"] == task["job_id"]
    assert auth_client.post("/api/system/archive/restores", json=payload).json()["job_id"] == queued.json()["job_id"]
    assert auth_client.delete(f"/api/system/archive/previews/{task['job_id']}").status_code == 409
    run_job(queued.json()["job_id"], "system_archive_restore")
    restored = auth_client.get(f"/api/tasks/{queued.json()['job_id']}").json()
    assert restored["status"] == "committed", restored
    assert restored["result"]["counts"]["conversations"] == 2
    with auth_middleware.SessionLocal() as db:
        assert db.query(ArchiveRestoreReceipt).count() == 1
        assert db.query(SystemBackupRecord).one().status == "COMPLETED"
        restored_owner = db.query(User).filter_by(normalized_email=users[0].normalized_email).one()
        assert db.query(Conversation).filter_by(owner_user_id=restored_owner.id).count() == 1
        assert db.get(ExportArtifact, upload_artifact_id) is None
    assert not upload_path.exists()
    # Replaying the same archive after the source was reclaimed is resolved by
    # its durable receipt; the source does not need to be uploaded again.
    repeated = auth_client.post("/api/system/archive/restores", json={
        **payload, "system_configuration_choice": "merge_non_conflicting",
    })
    assert repeated.status_code == 202, repeated.text
    run_job(repeated.json()["job_id"], "system_archive_restore")
    result = auth_client.get(f"/api/tasks/{repeated.json()['job_id']}").json()
    assert result["status"] == "committed" and result["result"]["already_restored"]
    assert result["result"]["restore_options_not_applied"] is True
    assert result["result"]["preferences_imported"] is False
    assert result["result"]["preferences_pending_choice"] == 0
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 2
        assert db.query(ArchiveRestoreReceipt).count() == 1
    assert auth_client.delete(f"/api/system/archive/previews/{task['job_id']}").status_code == 204
    assert auth_client.get(f"/api/tasks/{task['job_id']}").json()["result"]["artifact_available"] is False
    # A new preview now offers only "retrieve previous restore result".
    # Its fresh, unset account rows are not a second set of choices.
    lookup = preview(auth_client, path)
    assert lookup["result"]["already_restored"] is True
    replay = auth_client.post("/api/system/archive/restores", json=confirmation(auth_client, lookup))
    assert replay.status_code == 202, replay.text
    run_job(replay.json()["job_id"], "system_archive_restore")
    previous = auth_client.get(f"/api/tasks/{replay.json()['job_id']}").json()
    assert previous["status"] == "committed"
    assert previous["result"]["restore_id"] == restored["result"]["restore_id"]
    assert previous["result"]["already_restored"] is True
    assert previous["result"]["restore_options_not_applied"] is False
    assert "_ownership_revision" not in previous["result"]
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 2
        assert db.query(ArchiveRestoreReceipt).count() == 1
        assert db.query(ExportArtifact).filter_by(job_id=uuid.UUID(lookup["job_id"])).count() == 0


@pytest.mark.parametrize("status", ["DISABLED", "PENDING"])
def test_system_restore_preserves_inactive_owner_preferences_and_reading_list(auth_client, archive_db, status):
    from fastapi import HTTPException
    from app.models.user_feature_entry import UserFeatureEntry
    from app.services.exporting.system_archive import create_system_archive
    from app.services.ownership import OwnershipScope
    from app.services.user_feature_entries import write_entry
    from test_system_archive_integrity import seed_archive_source

    users, conversations, job, _ = seed_archive_source(archive_db)
    users[1].role = "ADMIN"
    users[0].status = status
    source = str(users[0].id)
    archive_db.add(UserPreference(subject_key=source, theme_mode="dark"))
    archive_db.flush()
    archive_db.add(UserFeatureEntry(
        subject_key=source, collection="reading-list", revision=1,
        value={"conversation_id": str(conversations[0].id), "state": "read"},
    ))
    archive_db.commit()
    artifact = create_system_archive(archive_db, job_id=job.id, include_archived=True)
    archive_db.commit()
    assert owner_login(auth_client).status_code == 200
    task = preview(auth_client, Path(artifact.storage_uri))
    choose_all_unmapped_as_new(auth_client, task)
    queued = auth_client.post("/api/system/archive/restores", json=confirmation(auth_client, task))
    assert queued.status_code == 202
    run_job(queued.json()["job_id"], "system_archive_restore")
    result = auth_client.get(f"/api/tasks/{queued.json()['job_id']}").json()
    assert result["status"] == "committed", result
    with auth_middleware.SessionLocal() as db:
        owner = db.query(User).filter_by(normalized_email=users[0].normalized_email).one()
        assert owner.id != users[0].id and owner.status == status and not owner.can_login
        subject = str(owner.id)
        assert db.get(UserPreference, subject).theme_mode == "dark"
        restored = db.query(Conversation).filter_by(owner_user_id=owner.id).one()
        entry = db.query(UserFeatureEntry).filter_by(subject_key=subject, collection="reading-list").one()
        assert entry.value == {"conversation_id": str(restored.id), "state": "read"}
        with pytest.raises(HTTPException) as denied:
            write_entry(db, subject, "reading-list", entry.id, entry.revision,
                        {**entry.value, "state": "unread"}, OwnershipScope(owner.id))
        assert denied.value.status_code == 401


def test_existing_account_archive_preferences_require_owner_choice(auth_client, archive_db):
    from app.core import auth_middleware

    source_path, source_users = configuration_source(archive_db)
    target_user_id, target_token = _normal_user_session(auth_client)
    assert owner_login(auth_client).status_code == 200
    with auth_middleware.SessionLocal() as db:
        root = db.query(User).filter_by(role="ADMIN").one()
        root_preference = db.get(UserPreference, str(root.id)) or UserPreference(subject_key=str(root.id))
        root_preference.theme_mode = "dark"
        db.add(root_preference)
        db.add(UserPreference(subject_key=str(target_user_id), theme_mode="light"))
        db.commit()

    task = preview(auth_client, source_path)
    review = auth_client.get(f"/api/system/archive/previews/{task['job_id']}/accounts").json()
    source_user = next(row for row in review["items"] if row["role"] == "USER")
    mapped = auth_client.patch(
        f"/api/system/archive/previews/{task['job_id']}/accounts/{source_user['source_key']}",
        json={
            "decision": "EXISTING",
            "target_user_id": str(target_user_id),
            "base_revision": review["revision"],
        },
    )
    assert mapped.status_code == 200, mapped.text
    confirmed = auth_client.get(f"/api/system/archive/previews/{task['job_id']}/accounts").json()
    queued = auth_client.post(
        "/api/system/archive/restores",
        json={
            "preview_job_id": task["job_id"],
            "content_digest": task["result"]["content_digest"],
            "ownership_revision": confirmed["revision"],
        },
    )
    assert queued.status_code == 202, queued.text
    run_job(queued.json()["job_id"], "system_archive_restore")
    result = auth_client.get(f"/api/tasks/{queued.json()['job_id']}").json()
    assert result["status"] == "committed", result
    assert result["result"]["preferences_imported"] is False
    assert result["result"]["preferences_pending_choice"] == 2

    root_preferences = auth_client.get("/api/preferences").json()
    assert root_preferences["theme_mode"] == "dark"
    assert len(root_preferences["archive_preference_adoptions"]) == 1
    root_choice = root_preferences["archive_preference_adoptions"][0]["id"]
    kept = auth_client.post(
        f"/api/preferences/archive-adoptions/{root_choice}",
        json={"decision": "keep"},
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["theme_mode"] == "dark"
    assert kept.json()["archive_preference_adoptions"] == []
    assert auth_client.post(
        f"/api/preferences/archive-adoptions/{root_choice}",
        json={"decision": "keep"},
    ).status_code == 200
    assert auth_client.post(
        f"/api/preferences/archive-adoptions/{root_choice}",
        json={"decision": "adopt"},
    ).status_code == 409

    auth_client.cookies.clear()
    auth_client.cookies.set("chat_reader_session", target_token)
    auth_client.cookies.set("chat_reader_session_present", "1")
    target_preferences = auth_client.get("/api/preferences").json()
    assert target_preferences["theme_mode"] == "light"
    assert len(target_preferences["archive_preference_adoptions"]) == 1
    target_choice = target_preferences["archive_preference_adoptions"][0]["id"]
    adopted = auth_client.post(
        f"/api/preferences/archive-adoptions/{target_choice}",
        json={"decision": "adopt"},
    )
    assert adopted.status_code == 200, adopted.text
    assert adopted.json()["theme_mode"] == "dark"
    assert adopted.json()["archive_preference_adoptions"] == []
    assert auth_client.post(
        f"/api/preferences/archive-adoptions/{target_choice}",
        json={"decision": "adopt"},
    ).json()["theme_mode"] == "dark"
    assert auth_client.post(
        f"/api/preferences/archive-adoptions/{target_choice}",
        json={"decision": "keep"},
    ).status_code == 409

    with auth_middleware.SessionLocal() as db:
        assert db.query(ArchivePreferenceAdoption).filter_by(owner_user_id=target_user_id).one().status == "ADOPTED"
        assert db.query(UserPreference).filter_by(subject_key=str(target_user_id)).one().theme_mode == "dark"
        assert db.query(ArchiveRestoreReceipt).count() == 1
    assert source_users[0].role == "USER"


def test_v6_account_ownership_requires_explicit_choices_and_is_paginated(auth_client, archive_db, tmp_path):
    assert owner_login(auth_client).status_code == 200
    original, _ = configuration_source(archive_db)

    def duplicate_root(files, _manifest):
        rows = [json.loads(line) for line in files["data/users.jsonl"].splitlines()]
        next(row for row in rows if row["role"] == "USER")["role"] = "ADMIN"
        files["data/users.jsonl"] = b"".join(json.dumps(row).encode() + b"\n" for row in rows)

    from app.services.exporting.system_archive_preflight import inspect_system_archive, SystemArchiveError
    duplicate = repack(original, tmp_path / "two-roots.cr", duplicate_root)
    with pytest.raises(SystemArchiveError, match="exactly one Root Admin"):
        inspect_system_archive(duplicate)
    ambiguous = upload(auth_client, duplicate)
    run_job(ambiguous["job_id"], "system_archive_preflight")
    rejected = auth_client.get(f"/api/tasks/{ambiguous['job_id']}").json()
    assert rejected["status"] == "failed"
    assert auth_client.get(f"/api/system/archive/previews/{ambiguous['job_id']}/accounts").status_code == 409
    with auth_middleware.SessionLocal() as db:
        assert db.query(ArchiveRestoreReceipt).count() == 0
        artifact = db.query(ExportArtifact).filter_by(job_id=uuid.UUID(ambiguous["job_id"])).one()
        ambiguous_path = Path(artifact.storage_uri)
    assert ambiguous_path.is_file()
    assert auth_client.delete(f"/api/system/archive/previews/{ambiguous['job_id']}").status_code == 204
    assert not ambiguous_path.exists()

    path = system_archive_with_extra_accounts(original, tmp_path / "paged-system.cr", 21)
    task = preview(auth_client, path)
    url = f"/api/system/archive/previews/{task['job_id']}/accounts"
    first = auth_client.get(url, params={"limit": 20}).json()
    second = auth_client.get(url, params={"offset": 20, "limit": 20}).json()
    assert first["total"] > 20
    assert first["unresolved"] == first["total"] - 1
    assert len(first["items"]) == 20 and len(second["items"]) == first["total"] - 20
    root = next(row for row in first["items"] + second["items"] if row["role"] == "ADMIN")
    assert root["decision"] == "ROOT"
    assert auth_client.post("/api/system/archive/restores", json=confirmation(auth_client, task)).status_code == 409
    revision = first["revision"]
    source = next(row["source_key"] for row in first["items"] if row["role"] == "USER")
    response = auth_client.patch(f"{url}/{source}", json={"decision": "NEW", "target_user_id": None, "base_revision": revision})
    assert response.status_code == 200, response.text
    assert auth_client.patch(f"{url}/{source}", json={"decision": "NEW", "target_user_id": None, "base_revision": revision}).status_code == 409
    refreshed = auth_client.get(url, params={"unresolved_only": True}).json()
    assert refreshed["unresolved"] == first["unresolved"] - 1


def test_v4_system_archive_is_rejected_before_ownership_review(auth_client, tmp_path):
    assert owner_login(auth_client).status_code == 200
    path = tmp_path / "legacy-v4.cr"
    path.write_bytes(archive_bytes({"projects": [{"id": str(uuid.uuid4()), "owner_user_id": None,
        "name": "Synthetic legacy project", "is_default": False}]}, archive_version=4))
    task = upload(auth_client, path)
    run_job(task["job_id"], "system_archive_preflight")
    result = auth_client.get(f"/api/tasks/{task['job_id']}").json()
    assert result["status"] == "failed"
    assert auth_client.get(f"/api/system/archive/previews/{task['job_id']}/accounts").status_code == 409
    with auth_middleware.SessionLocal() as db:
        assert db.query(ArchiveRestoreAccount).filter_by(preview_job_id=uuid.UUID(task["job_id"])).count() == 0


def test_system_archive_all_entry_points_hide_from_normal_user(auth_client, archive_db):
    path, _ = configuration_source(archive_db)
    assert owner_login(auth_client).status_code == 200
    task = preview(auth_client, path)
    payload = confirmation(auth_client, task)
    _, token = _normal_user_session(auth_client)
    auth_client.cookies.set("chat_reader_session", token)
    auth_client.cookies.set("chat_reader_session_present", "1")
    for endpoint in ("capabilities", "tasks", "account-targets", f"previews/{task['job_id']}/accounts"):
        assert auth_client.get(f"/api/system/archive/{endpoint}").status_code == 404
    assert auth_client.post("/api/system/archive/previews", files={"file": ("synthetic.cr", path.read_bytes())}, headers={"Idempotency-Key": "denied"}).status_code == 404
    assert auth_client.post("/api/system/archive/restores", json=payload).status_code == 404
    assert auth_client.delete(f"/api/system/archive/previews/{task['job_id']}").status_code == 404
    assert auth_client.get(f"/api/tasks/{task['job_id']}").status_code == 404


def test_system_archive_upload_expiry_and_queue_admission(auth_client, archive_db):
    path, _ = configuration_source(archive_db)
    assert owner_login(auth_client).status_code == 200
    expired = preview(auth_client, path)
    with auth_middleware.SessionLocal() as db:
        artifact = db.query(ExportArtifact).filter_by(job_id=uuid.UUID(expired["job_id"])).one()
        artifact.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert auth_client.post("/api/system/archive/restores", json=confirmation(auth_client, expired)).status_code == 410
    admitted = preview(auth_client, path)
    choose_all_unmapped_as_new(auth_client, admitted)
    queued = auth_client.post("/api/system/archive/restores", json=confirmation(auth_client, admitted))
    assert queued.status_code == 202
    with auth_middleware.SessionLocal() as db:
        artifact = db.query(ExportArtifact).filter_by(job_id=uuid.UUID(admitted["job_id"])).one()
        artifact.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    run_job(queued.json()["job_id"], "system_archive_restore")
    assert auth_client.get(f"/api/tasks/{queued.json()['job_id']}").json()["status"] == "committed"


def test_system_archive_corruption_and_cancel_retain_no_restored_data(auth_client, tmp_path):
    assert owner_login(auth_client).status_code == 200
    path = tmp_path / "corrupt.cr"
    path.write_bytes(b"not an archive")
    queued = upload(auth_client, path, "same-upload")
    assert upload(auth_client, path, "same-upload")["job_id"] == queued["job_id"]
    changed = auth_client.post("/api/system/archive/previews", headers={"Idempotency-Key": "same-upload"},
                               files={"file": ("corrupt.cr", b"not an archivE", "application/octet-stream")})
    assert changed.status_code == 409
    run_job(queued["job_id"], "system_archive_preflight")
    assert auth_client.get(f"/api/tasks/{queued['job_id']}").json()["status"] == "failed"
    assert auth_client.post(f"/api/tasks/{queued['job_id']}/retry").status_code == 200
    cancelled = auth_client.post(f"/api/tasks/{queued['job_id']}/cancel")
    assert cancelled.status_code == 200
    assert auth_client.delete(f"/api/system/archive/previews/{queued['job_id']}").status_code == 204
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == db.query(ArchiveRestoreAccount).count() == 0
        assert db.query(ExportArtifact).count() == 0


def test_system_backup_duplicate_options_and_queued_cancel_update_records(auth_client):
    from app.models.administration import AdminAuditLog
    assert owner_login(auth_client).status_code == 200
    headers = {"Idempotency-Key": "cancel-system-export"}
    first = auth_client.post("/api/system/archive/exports", json={"include_archived": True}, headers=headers)
    assert first.status_code == 202
    repeated = auth_client.post("/api/system/archive/exports", json={"include_archived": True}, headers=headers)
    assert repeated.json()["job_id"] == first.json()["job_id"]
    assert auth_client.post("/api/system/archive/exports", json={"include_archived": False}, headers=headers).status_code == 409
    identity = first.json()["job_id"]
    assert auth_client.post(f"/api/tasks/{identity}/cancel").json()["status"] == "cancelled"
    assert auth_client.post(f"/api/tasks/{identity}/cancel").json()["status"] == "cancelled"
    with auth_middleware.SessionLocal() as db:
        assert db.query(SystemBackupRecord).one().status == "CANCELLED"
        assert db.query(AdminAuditLog).filter_by(action="SYSTEM_BACKUP_CANCELLED").count() == 1
        assert db.query(ExportArtifact).count() == 0
