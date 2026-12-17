"""Native conversation -> existing selective append. All content synthetic."""
import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core import auth_middleware
from app.core.config import get_settings
from app.services.adaptive_import import append_choices
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.export_artifact import ExportArtifact
from app.models.import_record import ImportRecord
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.annotation import ConversationNotebook
from app.models.search_document import SearchDocument
from app.services.background_jobs import claim_next_job, process_background_job
from test_reader_extension import auth_client, drive_analysis, paired  # noqa: F401
from test_selective_append import target, contents, endpoint, review, run


def stage(c, target_id, source, key=None, **extra):
    return c.post(
        f"/api/conversations/{target_id}/append-imports/from-conversation",
        headers={"Idempotency-Key": key or str(uuid.uuid4())},
        json={"source": source, **extra},
    )


def export(c, source, **options):
    response = c.post(
        f"/api/conversations/{source}/exports?background=true",
        headers={"Idempotency-Key": "append-source:" + str(uuid.uuid4())},
        json={
            "format": "context_package",
            "context_scope": "full_conversation",
            "context_attachment_policy": "include",
            "continuation_policy": "raw_only",
            **options,
        },
    )
    assert response.status_code == 202, response.json()
    job_id = uuid.UUID(response.json()["job_id"])
    with auth_middleware.SessionLocal() as db:
        assert claim_next_job(db) == job_id
        db.commit()
    process_background_job(job_id, session_factory=auth_middleware.SessionLocal)
    task = c.get(f"/api/tasks/{job_id}").json()
    assert task["status"] == "committed", task
    return task["result"]["artifact_id"]


def ready(c, target_id, source, key=None, **extra):
    response = stage(c, target_id, source, key, **extra)
    assert response.status_code == 201, response.json()
    import_id = response.json()["id"]
    status = c.get(f"/api/append-imports/{import_id}")
    assert status.status_code == 200
    return import_id, status.json()


def touch_source(source_id):
    with auth_middleware.SessionLocal() as db:
        source = db.get(Conversation, uuid.UUID(source_id))
        source.offline_revision += 1
        source.updated_at = datetime.now(timezone.utc)
        db.commit()


def test_current_conversation_is_fixed_subject_source_is_kept_and_reexport_dedupes(paired, monkeypatch):
    c, _, _ = paired
    destination, source = target(c), target(c)
    monkeypatch.setattr(append_choices, "PAGE", 1)
    before, source_before = contents(destination), contents(source)
    original = c.get(f"/api/conversations/{destination}").json()
    with auth_middleware.SessionLocal() as db:
        before_conversation = db.get(Conversation, uuid.UUID(destination))
        before_counts = before_conversation.message_count, before_conversation.turn_count
        before_revision = before_conversation.offline_revision
        before_hash = before_conversation.content_hash

    first, metadata = ready(c, destination, source)
    body = {"target": destination, "edition": metadata["edition"], "volume": 0, "indexes": [0, 1]}
    choices = c.get(f"/api/append-imports/{first}/choices", params={
        "edition": metadata["edition"], "volume": 0, "page": 0,
    })
    next_page = c.get(f"/api/append-imports/{first}/choices", params={
        "edition": metadata["edition"], "volume": 0, "page": 1,
    })
    assert choices.status_code == 200 and len(choices.json()["items"]) == 1
    assert next_page.status_code == 200 and len(next_page.json()["items"]) == 1
    approved = review(c, first, body)
    assert (approved["add"], approved["skip"], approved["partial"]) == (2, 0, False)
    assert c.post(endpoint(first, "confirm"), json={**body, "receipt": approved["receipt"]}).status_code == 202
    run(first)
    completed = c.get(f"/api/append-imports/{first}").json()
    assert completed["result"]["added"] == 2
    from app.services.adaptive_import.source_cleanup import public_receipt
    with auth_middleware.SessionLocal() as db:
        committed_record = db.get(ImportRecord, uuid.UUID(first))
        assert public_receipt(committed_record)["state"] == "completed"
        assert committed_record.draft_sha256 is None
        assert "append_decision" not in committed_record.analysis_summary
        assert committed_record.analysis_summary.get("_append_decision_digest")
    repeated = c.post(endpoint(first, "confirm"), json={**body, "receipt": approved["receipt"]})
    assert repeated.status_code == 200
    assert repeated.json()["result"] == completed["result"]
    assert c.get(f"/api/append-imports/{first}/choices", params={
        "edition": metadata["edition"], "volume": 0, "page": 0,
    }).status_code == 404

    again, again_meta = ready(c, destination, source)
    second_body = {**body, "edition": again_meta["edition"]}
    duplicate_review = review(c, again, second_body)
    assert (duplicate_review["add"], duplicate_review["skip"]) == (0, 2)

    after = contents(destination)
    assert after[:2] == before and [r[3] for r in after[2:]] == [r[3] for r in source_before]
    assert contents(source) == source_before
    appended_ids = [row[0] for row in after[2:]]
    with auth_middleware.SessionLocal() as db:
        current_conversation = db.get(Conversation, uuid.UUID(destination))
        assert current_conversation.message_count == before_counts[0] + 2
        assert current_conversation.turn_count == before_counts[1] + 1
        assert current_conversation.offline_revision > before_revision
        assert current_conversation.content_hash and current_conversation.content_hash != before_hash
        indexed = db.scalars(select(SearchDocument).where(
            SearchDocument.conversation_id == uuid.UUID(destination),
            SearchDocument.message_id.in_(appended_ids),
            SearchDocument.document_type == "message",
        )).all()
        assert {row.message_id for row in indexed} == set(appended_ids)
        assert {row.plain_text for row in indexed} == {row[3] for row in source_before}

    current = c.get(f"/api/conversations/{destination}").json()
    assert current["display_title"] == original["display_title"]
    assert current["project_id"] == original["project_id"]
    with auth_middleware.SessionLocal() as db:
        events = db.scalars(select(ConversationEvent).where(
            ConversationEvent.conversation_id == uuid.UUID(destination),
            ConversationEvent.event_type == "messages_appended",
        )).all()
        assert len(events) == 1


@pytest.mark.parametrize("case", [
    "self",
    "foreign_source",
    "foreign_export",
    "deleted_source",
    "readonly_target",
    "expired",
    "changed_bytes",
    "wrong_scope",
    "omitted_attachments",
])
def test_existing_source_is_not_an_arbitrary_file_or_permission_bypass(paired, case):
    c, _, _ = paired
    destination, source = target(c), target(c)
    before = contents(destination)
    artifact_id = None
    export_options = {}
    if case == "wrong_scope":
        export_options = {"context_scope": "reading_scope", "start_message_id": str(contents(source)[0][0])}
    elif case == "omitted_attachments":
        export_options = {"context_attachment_policy": "metadata_only"}
    if case in {"foreign_export", "expired", "changed_bytes", "wrong_scope", "omitted_attachments"}:
        artifact_id = export(c, source, **export_options)

    if case == "self":
        response = stage(c, source, source, artifact=artifact_id or str(uuid.uuid4()))
        assert response.status_code == 409, response.json()
    elif case in {"foreign_source", "deleted_source", "readonly_target"}:
        with auth_middleware.SessionLocal() as db:
            if case == "foreign_source":
                db.get(Conversation, uuid.UUID(source)).owner_user_id = None
            elif case == "deleted_source":
                db.get(Conversation, uuid.UUID(source)).deleted_at = datetime.now(timezone.utc)
            else:
                db.get(Conversation, uuid.UUID(destination)).status = "archived"
            db.commit()
        response = stage(c, destination, source, artifact=artifact_id or str(uuid.uuid4()))
        assert response.status_code == 404, response.json()
    elif case in {"wrong_scope", "omitted_attachments"}:
        response = stage(c, destination, source, artifact=artifact_id, **export_options)
        assert response.status_code == 422, response.json()
    else:
        # Legacy export IDs remain accepted during rollout, but are never read
        # or copied; current source ownership and state are authoritative.
        with auth_middleware.SessionLocal() as db:
            if case == "foreign_export":
                artifact = db.get(ExportArtifact, uuid.UUID(artifact_id))
                db.get(BackgroundJob, artifact.job_id).owner_user_id = None
            elif case == "expired":
                db.get(ExportArtifact, uuid.UUID(artifact_id)).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            else:
                artifact_path = Path(db.get(ExportArtifact, uuid.UUID(artifact_id)).storage_uri)
                payload = bytearray(artifact_path.read_bytes())
                payload[-10] ^= 1
                artifact_path.write_bytes(payload)
            db.commit()
        response = stage(c, destination, source, artifact=artifact_id)
        assert response.status_code == 201, response.json()
        record_id = uuid.UUID(response.json()["id"])
        with auth_middleware.SessionLocal() as db:
            record = db.get(ImportRecord, record_id)
            assert record.source_profile == "native_conversation_append_v1"
            assert record.total_bytes == 0 and record.file_count == 0
            assert record.draft_storage_uri is None and record.artifacts == []
    assert contents(destination) == before


def test_lost_stage_receipt_is_available_after_export_expiry(paired):
    c, _, _ = paired
    destination, source = target(c), target(c)
    key = str(uuid.uuid4())
    artifact_id = export(c, source)
    with auth_middleware.SessionLocal() as db:
        db.get(ExportArtifact, uuid.UUID(artifact_id)).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        before_jobs = db.query(BackgroundJob).count()
        before_exports = db.query(ExportArtifact).count()
        db.commit()

    first_response = stage(c, destination, source, key, artifact=artifact_id)
    assert first_response.status_code == 201, first_response.json()
    first = first_response.json()["id"]
    repeated = stage(c, destination, source, key, artifact=artifact_id)
    assert repeated.status_code == 201 and repeated.json()["id"] == first
    assert stage(c, source, destination, key, artifact=artifact_id).status_code == 409
    metadata_response = c.get(f"/api/append-imports/{first}")
    assert metadata_response.status_code == 200
    metadata = metadata_response.json()
    assert metadata["state"] == "READY" and metadata["status"] == "previewed"
    assert metadata["target"] == destination and metadata["sources"][0]["count"] == 2

    with auth_middleware.SessionLocal() as db:
        record = db.get(ImportRecord, uuid.UUID(first))
        assert record.source_profile == "native_conversation_append_v1"
        assert record.total_bytes == 0 and record.file_count == 0
        assert record.draft_storage_uri is None and record.artifacts == []
        assert record.draft_summary["append_choices"][0]["pages"] == []
        assert db.query(BackgroundJob).count() == before_jobs
        assert db.query(ExportArtifact).count() == before_exports


def test_source_attachments_are_copied_changed_bytes_reviewed_and_private_notes_not_merged(paired):
    c, _, _ = paired
    destination, source = target(c), target(c)
    original = contents(destination)
    with auth_middleware.SessionLocal() as db:
        owner = db.get(Conversation, uuid.UUID(destination)).owner_user_id
        db.add_all([
            ConversationNotebook(
                conversation_id=uuid.UUID(conversation_id),
                subject_key=str(owner),
                title=title,
                blocks=[{"id": "synthetic", "type": "markdown", "markdown": title}],
            )
            for conversation_id, title in [(destination, "Destination notebook"), (source, "Source notebook")]
        ])
        source_message = db.get(Message, contents(source)[-1][0])
        version = db.get(MessageVersion, source_message.current_version_id)
        root = Path(get_settings().asset_storage_dir)
        root.mkdir(parents=True, exist_ok=True)
        payload = b"synthetic first"
        (root / "native-append-a.txt").write_bytes(payload)
        asset = AssetObject(
            storage_key="native-append-a.txt",
            sha256=hashlib.sha256(payload).hexdigest(),
            byte_size=len(payload),
            detected_mime_type="text/plain",
            scan_status="clean",
            status="available",
        )
        db.add(asset)
        db.flush()
        attachment = Attachment(
            conversation_id=uuid.UUID(source),
            asset_object_id=asset.id,
            original_filename="copy.txt",
            display_name="Source report",
            scan_status="clean",
        )
        db.add(attachment)
        db.flush()
        source_attachment_id, asset_id = attachment.id, asset.id
        version.display_text += f"\n[report](cr-asset://{source_attachment_id})"
        source_message.content_hash = hashlib.sha256(version.display_text.encode()).hexdigest()
        db.add(MessageVersionAttachment(
            message_version_id=version.id,
            attachment_id=source_attachment_id,
            placement="inline",
            display_order=0,
            occurrence_key="synthetic-native",
        ))
        db.commit()

    import_id, metadata = ready(c, destination, source)
    selection = {
        "target": destination,
        "edition": metadata["edition"],
        "volume": 0,
        "indexes": [0, 1],
    }
    checked = review(c, import_id, selection)
    assert (checked["add"], checked["partial"], checked["missing"]) == (2, False, 0)
    assert c.post(endpoint(import_id, "confirm"), json={**selection, "receipt": checked["receipt"]}).status_code == 202
    run(import_id)

    with auth_middleware.SessionLocal() as db:
        copied = db.query(Attachment).filter_by(conversation_id=uuid.UUID(destination)).one()
        assert copied.id != source_attachment_id
        assert copied.asset_object_id == asset_id
        assert db.query(AssetObject).filter_by(id=asset_id).count() == 1
        assert db.query(MessageVersionAttachment).filter_by(attachment_id=copied.id).count() == 1
        assert f"cr-asset://{copied.id}" in contents(destination)[-1][3]
        assert db.query(ConversationNotebook).filter_by(conversation_id=uuid.UUID(destination)).one().title == "Destination notebook"
        assert db.query(ConversationNotebook).count() == 2

        replacement = b"synthetic replacement"
        (root / "native-append-b.txt").write_bytes(replacement)
        new_asset = AssetObject(
            storage_key="native-append-b.txt",
            sha256=hashlib.sha256(replacement).hexdigest(),
            byte_size=len(replacement),
            detected_mime_type="text/plain",
            scan_status="clean",
            status="available",
        )
        db.add(new_asset)
        db.flush()
        db.get(Attachment, source_attachment_id).asset_object_id = new_asset.id
        db.commit()

    next_id, next_meta = ready(c, destination, source)
    changed_selection = {**selection, "edition": next_meta["edition"]}
    changed = review(c, next_id, changed_selection)
    assert (changed["add"], changed["skip"], changed["changed"]) == (1, 1, 1)
    assert contents(destination)[:2] == original


def test_source_revision_change_invalidates_review_and_confirmation(paired):
    c, _, _ = paired
    destination, source = target(c), target(c)
    original = contents(destination)
    import_id, metadata = ready(c, destination, source)
    body = {"target": destination, "edition": metadata["edition"], "volume": 0, "indexes": [0]}
    approved = review(c, import_id, body)
    touch_source(source)

    response = c.post(endpoint(import_id, "confirm"), json={**body, "receipt": approved["receipt"]})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "APPEND_SOURCE_CHANGED"
    assert contents(destination) == original


def test_source_revision_change_after_queue_prevents_worker_commit(paired):
    c, _, _ = paired
    destination, source = target(c), target(c)
    original = contents(destination)
    import_id, metadata = ready(c, destination, source)
    body = {"target": destination, "edition": metadata["edition"], "volume": 0, "indexes": [0]}
    approved = review(c, import_id, body)
    assert c.post(endpoint(import_id, "confirm"), json={**body, "receipt": approved["receipt"]}).status_code == 202
    touch_source(source)
    run(import_id)

    status = c.get(f"/api/append-imports/{import_id}").json()
    assert status["status"] == "failed" and status["submitted_selection"] is not None
    assert contents(destination) == original


def test_attachment_change_after_queue_invalidates_native_append(paired):
    c, _, _ = paired
    destination, source = target(c), target(c)
    original = contents(destination)
    with auth_middleware.SessionLocal() as db:
        source_message = db.get(Message, contents(source)[-1][0])
        version = db.get(MessageVersion, source_message.current_version_id)
        asset = AssetObject(
            storage_key="native-append-stale.txt",
            sha256=hashlib.sha256(b"synthetic stale").hexdigest(),
            byte_size=len(b"synthetic stale"),
            detected_mime_type="text/plain",
            scan_status="clean",
            status="available",
        )
        db.add(asset)
        db.flush()
        attachment = Attachment(
            conversation_id=uuid.UUID(source),
            asset_object_id=asset.id,
            original_filename="stale.txt",
            display_name="Stale attachment",
            status="available",
            scan_status="clean",
            resolution_status="resolved",
        )
        db.add(attachment)
        db.flush()
        db.add(MessageVersionAttachment(
            message_version_id=version.id,
            attachment_id=attachment.id,
            occurrence_key="native-append-stale",
        ))
        asset_id = asset.id
        db.commit()

    import_id, metadata = ready(c, destination, source)
    selection = {
        "target": destination,
        "edition": metadata["edition"],
        "volume": 0,
        "indexes": [0, 1],
    }
    checked = review(c, import_id, selection)
    assert checked["add"] == 2
    assert c.post(endpoint(import_id, "confirm"), json={**selection, "receipt": checked["receipt"]}).status_code == 202
    with auth_middleware.SessionLocal() as db:
        db.get(AssetObject, asset_id).status = "deleted"
        db.commit()

    run(import_id)
    status = c.get(f"/api/append-imports/{import_id}").json()
    assert status["status"] == "failed" and status["submitted_selection"] is not None
    assert contents(destination) == original
