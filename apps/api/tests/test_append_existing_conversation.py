"""Owned Reader snapshot -> existing selective append. All synthetic."""
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app.core import auth_middleware
from app.models.conversation import Conversation
from app.models.export_artifact import ExportArtifact
from app.models.import_record import ImportRecord
from app.services.background_jobs import claim_next_job, process_background_job
from test_reader_extension import auth_client, drive_analysis, paired  # noqa: F401
from test_selective_append import target, contents, endpoint, review, run


def export(c, source, **options):
    response = c.post(f"/api/conversations/{source}/exports?background=true",
        headers={"Idempotency-Key": "append-source:" + str(uuid.uuid4())},
        json={"format": "context_package", "context_scope": "full_conversation",
              "context_attachment_policy": "include", "continuation_policy": "raw_only", **options})
    assert response.status_code == 202, response.json()
    jid = uuid.UUID(response.json()["job_id"])
    with auth_middleware.SessionLocal() as db:
        assert claim_next_job(db) == jid
        db.commit()
    process_background_job(jid, session_factory=auth_middleware.SessionLocal)
    task = c.get(f"/api/tasks/{jid}").json()
    assert task["status"] == "committed", task
    return task["result"]["artifact_id"]


def stage(c, target_id, source, artifact, key=None):
    return c.post(f"/api/conversations/{target_id}/append-imports/from-conversation",
        headers={"Idempotency-Key": key or str(uuid.uuid4())},
        json={"source": source, "artifact": artifact})


def test_current_conversation_is_fixed_subject_source_is_kept_and_reexport_dedupes(paired):
    c, _, _ = paired
    cid, src = target(c), target(c)
    before, source_before = contents(cid), contents(src)
    original = c.get(f"/api/conversations/{cid}").json()
    for expected in [2, 0]:
        aid, key = export(c, src), str(uuid.uuid4())
        response = stage(c, cid, src, aid, key)
        assert response.status_code == 201, response.json()
        iid = response.json()["id"]
        assert stage(c, cid, src, aid, key).json()["id"] == iid
        assert stage(c, src, cid, aid, key).status_code == 409
        drive_analysis()
        status = c.get("/api/append-imports/" + iid).json()
        assert status["state"] == "READY", status
        assert status["target"] == cid and status["sources"][0]["count"] == 2
        body = {"target": cid, "edition": status["edition"], "volume": 0, "indexes": [0, 1]}
        assert c.post(endpoint(iid, "review"), json={**body, "target": src}).status_code == 404
        result = review(c, iid, body)
        assert (result["add"], result["skip"], result["partial"]) == (expected, 2 - expected, False)
        if expected:
            assert c.post(endpoint(iid, "confirm"), json={**body, "receipt": result["receipt"]}).status_code == 202
            run(iid)
            assert c.get("/api/append-imports/" + iid).json()["result"]["added"] == 2
        assert contents(src) == source_before
    after = contents(cid)
    assert after[:2] == before and [r[3] for r in after[2:]] == [r[3] for r in source_before]
    now = c.get(f"/api/conversations/{cid}").json()
    assert now["display_title"] == original["display_title"]
    assert now["project_id"] == original["project_id"]


@pytest.mark.parametrize("case", ["self", "foreign_source", "foreign_export", "deleted_source",
    "readonly_target", "expired", "changed_bytes", "wrong_scope", "omitted_attachments"])
def test_existing_source_is_not_an_arbitrary_file_or_permission_bypass(paired, case):
    c, _, _ = paired
    cid, src = target(c), target(c)
    options = {"context_attachment_policy": "metadata_only"} if case == "omitted_attachments" else {}
    if case == "wrong_scope":
        options = {"context_scope": "reading_scope", "start_message_id": str(contents(src)[0][0])}
    aid = export(c, src, **options)
    before = contents(cid)
    with auth_middleware.SessionLocal() as db:
        if case == "foreign_source":
            db.get(Conversation, uuid.UUID(src)).owner_user_id = None
        elif case == "foreign_export":
            from app.models.background_job import BackgroundJob
            db.get(BackgroundJob, db.get(ExportArtifact, uuid.UUID(aid)).job_id).owner_user_id = None
        elif case == "deleted_source":
            db.get(Conversation, uuid.UUID(src)).deleted_at = datetime.now(timezone.utc)
        elif case == "readonly_target":
            db.get(Conversation, uuid.UUID(cid)).status = "archived"
        elif case == "expired":
            db.get(ExportArtifact, uuid.UUID(aid)).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        elif case == "changed_bytes":
            path = Path(db.get(ExportArtifact, uuid.UUID(aid)).storage_uri)
            body = bytearray(path.read_bytes()); body[-10] ^= 1; path.write_bytes(body)
        db.commit()
    response = stage(c, src if case == "self" else cid, src, aid)
    assert response.status_code in (404, 409, 410), response.json()
    assert contents(cid) == before
    with auth_middleware.SessionLocal() as db:
        assert db.query(ImportRecord).count() == 0


def test_lost_stage_receipt_is_available_after_export_expiry(paired):
    c, _, _ = paired
    cid, src, key = target(c), target(c), str(uuid.uuid4())
    aid = export(c, src)
    first = stage(c, cid, src, aid, key)
    assert first.status_code == 201, first.json()
    with auth_middleware.SessionLocal() as db:
        db.get(ExportArtifact, uuid.UUID(aid)).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert stage(c, cid, src, aid, key).json() == first.json()
    assert len(contents(cid)) == 2


def test_source_attachments_are_copied_changed_bytes_reviewed_and_private_notes_not_merged(paired):
    import hashlib
    from app.core.config import get_settings
    from app.models.annotation import ConversationNotebook
    from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
    from app.models.message_version import MessageVersion
    c, _, _ = paired
    cid, src = target(c), target(c)
    original = contents(cid)
    with auth_middleware.SessionLocal() as db:
        owner = db.get(Conversation, uuid.UUID(cid)).owner_user_id
        db.add_all([ConversationNotebook(conversation_id=uuid.UUID(x), subject_key=str(owner),
            title=title, blocks=[{"id": "synthetic", "type": "markdown", "markdown": title}])
            for x, title in [(cid, "Subject notebook"), (src, "Source notebook")]])
        version = db.get(MessageVersion, contents(src)[-1][2])
        root = Path(get_settings().asset_storage_dir)
        root.mkdir(parents=True, exist_ok=True)
        (root / "append-a.txt").write_bytes(b"synthetic first")
        obj = AssetObject(storage_key="append-a.txt", sha256=hashlib.sha256(b"synthetic first").hexdigest(),
            byte_size=15, detected_mime_type="text/plain", scan_status="clean", status="available")
        db.add(obj); db.flush()
        attachment = Attachment(conversation_id=uuid.UUID(src), asset_object_id=obj.id,
            original_filename="copy.txt", display_name="Source report", scan_status="clean")
        db.add(attachment); db.flush()
        aid = attachment.id
        version.display_text += f"\n[report](cr-asset://{aid})"
        db.add(MessageVersionAttachment(message_version_id=version.id, attachment_id=aid,
            placement="inline", display_order=0, occurrence_key="synthetic"))
        db.commit()
    iid = stage(c, cid, src, export(c, src)).json()["id"]; drive_analysis()
    status = c.get("/api/append-imports/" + iid).json()
    body = {"target": cid, "edition": status["edition"], "volume": 0, "indexes": [0, 1]}
    checked = review(c, iid, body)
    assert (checked["add"], checked["partial"]) == (2, False)
    assert c.post(endpoint(iid, "confirm"), json={**body, "receipt": checked["receipt"]}).status_code == 202
    run(iid)
    with auth_middleware.SessionLocal() as db:
        copied = db.query(Attachment).filter_by(conversation_id=uuid.UUID(cid)).one()
        assert copied.id != aid and copied.asset_object_id is not None
        assert f"cr-asset://{copied.id}" in contents(cid)[-1][3]
        assert db.query(ConversationNotebook).filter_by(conversation_id=uuid.UUID(cid)).one().title == "Subject notebook"
        assert db.query(ConversationNotebook).count() == 2
        (root / "append-b.txt").write_bytes(b"synthetic second")
        new = AssetObject(storage_key="append-b.txt", sha256=hashlib.sha256(b"synthetic second").hexdigest(),
            byte_size=16, detected_mime_type="text/plain", scan_status="clean", status="available")
        db.add(new); db.flush()
        db.get(Attachment, aid).asset_object_id = new.id
        db.commit()
    iid2 = stage(c, cid, src, export(c, src)).json()["id"]; drive_analysis()
    status2 = c.get("/api/append-imports/" + iid2).json()
    checked2 = review(c, iid2, {**body, "edition": status2["edition"]})
    assert (checked2["add"], checked2["skip"], checked2["changed"]) == (1, 1, 1)
    assert contents(cid)[:2] == original
