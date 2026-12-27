"""Real Context exporter -> adaptive worker -> canonical commit. Synthetic data only."""
import hashlib
import io
import json
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import sessionmaker
from app.core.config import get_settings
from app.models.annotation import ConversationAnnotation, ConversationNotebook
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.context_continuation import ContinuationRevision, ContinuationState
from app.models.import_record import ImportRecord
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.source_artifact import SourceArtifact
from app.services import uploads
from app.services.assets.asset_store import get_asset_store
from app.services.adaptive_import import archive_sources, memory_budget
from app.services.background_jobs import claim_next_job, process_background_job
from app.services.continuation_candidates import read_object
from app.models.context_continuation import ContextMemberObject
from app.services.continuation_files import update_files
from app.services.exporting.context_package import create_context_package
from app.services.ownership import LEGACY_OWNER_USER_ID, OwnershipScope
from test_adaptive_import_api import _complete_analysis, _create, _zip_bytes
from test_import_analysis_queue import database
from test_import_preview_api import client  # noqa: F401
from test_zip_markdown_attachments import _commit


def _export(client, tmp_path, *, rich=False, reading=False, missing=False, **options):
    source = _create(client, [("source.md", b"# Synthetic recovery\n\n## Prompt\nQuestion.\n\n## Response\nAnswer **exact**.\n", "text/markdown")])
    _commit(client, source)
    with database() as db:
        conversation = db.query(Conversation).one()
        identity = conversation.id
        messages = db.query(Message).filter_by(conversation_id=identity).order_by(Message.order_key).all()
        if rich:
            conversation.description_markdown = "Synthetic **description**."
            messages[1].author_label = "Synthetic author"
            asset_root = Path(get_settings().asset_storage_dir)
            asset_root.mkdir(parents=True, exist_ok=True)
            body = b"synthetic attachment\n"
            (asset_root / "synthetic.txt").write_bytes(body)
            asset = AssetObject(storage_key="synthetic.txt", sha256=hashlib.sha256(body).hexdigest(),
                byte_size=len(body), detected_mime_type="text/plain", scan_status="clean", status="available")
            db.add(asset)
            db.flush()
            attachment = Attachment(conversation_id=identity, asset_object_id=asset.id,
                original_filename="report.txt", display_name="Synthetic report", scan_status="clean")
            db.add(attachment)
            db.flush()
            version = db.get(MessageVersion, messages[1].current_version_id)
            version.display_text += f"\n[report](cr-asset://{attachment.id})"
            db.add(MessageVersionAttachment(message_version_id=version.id, attachment_id=attachment.id,
                placement="inline", display_order=0, occurrence_key="synthetic-link"))
            annotation = ConversationAnnotation(conversation_id=identity, subject_key=str(LEGACY_OWNER_USER_ID),
                message_id=messages[1].id, message_version_id=version.id, annotation_type="comment",
                quote="Answer", comment_markdown="Synthetic comment", start_block_index=0, start_offset=0,
                end_block_index=0, end_offset=6, metadata_={"reading_anchor": {"block_offset": 0.5}})
            orphan = ConversationAnnotation(conversation_id=identity, subject_key=str(LEGACY_OWNER_USER_ID),
                annotation_type="comment", comment_markdown="Unbound note", anchor_status="orphaned")
            db.add_all([annotation, orphan])
            db.flush()
            db.add(ConversationNotebook(conversation_id=identity, subject_key=str(LEGACY_OWNER_USER_ID),
                title="Synthetic notes", blocks=[
                    {"id": "note", "type": "markdown", "markdown": "Synthetic notebook"},
                    {"id": "reference", "type": "annotation_reference", "annotation_id": str(annotation.id)},
                ]))
            db.flush()
            update_files(db, identity, OwnershipScope(LEGACY_OWNER_USER_ID),
                members={"current": b"# Saved current\n", "index": b'{"note":"unverified external claim"}'}, base_generation=0)
            if missing:
                (asset_root / "synthetic.txt").unlink()
            db.commit()
        artifact = create_context_package(
            db, conversation_id=identity, job_id=uuid.uuid4(),
            scope_kind="reading_scope" if reading else "full_conversation",
            start_message_id=messages[1].id if reading else None,
            subject_key=str(LEGACY_OWNER_USER_ID),
            ownership_scope=OwnershipScope(LEGACY_OWNER_USER_ID),
            output_directory=tmp_path / "export", record_artifact=False, **options,
        )
        return identity, Path(artifact.storage_uri).read_bytes()


def test_context_import_restores_messages_not_annotation_projection(client, tmp_path):
    original_id, package = _export(client, tmp_path)
    session = _create(client, [("recovery.context.zip", package, "application/zip")])
    assert session["state"] == "READY", session
    _commit(client, session)
    with database() as db:
        restored = db.query(Conversation).filter(Conversation.id != original_id).one()
        rows = db.query(Message, MessageVersion).join(
            MessageVersion, MessageVersion.id == Message.current_version_id,
        ).filter(Message.conversation_id == restored.id).order_by(Message.order_key).all()
        assert [(m.role, v.display_text) for m, v in rows] == [
            ("user", "Question."), ("assistant", "Answer **exact**."),
        ]
        assert restored.display_title == "Synthetic recovery"


def test_context_asset_bytes_are_not_charged_as_resident_parser_input(tmp_path, monkeypatch):
    package = tmp_path / "large.context.zip"
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("conversation.canjsonl", b"synthetic raw index\n")
        archive.writestr("assets/objects/ab/" + "a" * 64, b"synthetic attachment body" * 1024)

    artifact = SimpleNamespace(
        id=uuid.uuid4(), source_type="adaptive_archive", filename=package.name,
        safe_filename=package.name, byte_size=336 * 1024**2,
    )
    record = SimpleNamespace(artifacts=[artifact])
    monkeypatch.setattr(archive_sources, "_artifact_path", lambda *_args: package)
    monkeypatch.setenv("IMPORT_BOUNDED_ZIP_ENABLED", "true")
    get_settings.cache_clear()
    try:
        assert memory_budget._source_memory_size(record, artifact) == len(b"synthetic raw index\n")
        assert memory_budget.bounded_context_session(record)
    finally:
        get_settings.cache_clear()


def test_context_with_large_archive_size_is_admitted_by_canjson_working_set(client, tmp_path, monkeypatch):
    """A large retained ZIP is not an equally large in-memory CanJSON parser."""
    _, package = _export(client, tmp_path)
    monkeypatch.setenv("IMPORT_BOUNDED_ZIP_ENABLED", "true")
    get_settings.cache_clear()
    response = client.post(
        "/api/adaptive-import/sessions",
        files=[("files", ("large.context.zip", package, "application/zip"))],
    )
    assert response.status_code == 201, response.text
    queued = response.json()
    with database() as db:
        artifact = db.query(SourceArtifact).filter_by(import_id=uuid.UUID(queued["import_id"])).one()
        artifact.byte_size = 336 * 1024**2
        db.commit()

    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 192 * 1024**2)
    monkeypatch.setattr(memory_budget, "effective_total_memory_bytes", lambda: 640 * 1024**2)
    monkeypatch.setattr(memory_budget, "process_resident_memory_bytes", lambda: 80 * 1024**2)
    ready = _complete_analysis(client, queued)
    assert ready["state"] == "READY", ready
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(queued["import_id"]))
        assert record.draft_summary["format_version"] == 2
        artifact = next(item for item in record.artifacts if item.source_type == "adaptive_archive")
        assert memory_budget._source_memory_size(record, artifact) < 1024**2
    assert _commit(client, ready)["status"] == "committed"
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(queued["import_id"]))
        assert record.draft_summary == {}
        assert record.draft_storage_uri is None
        assert not record.artifacts


@pytest.mark.parametrize("bounded", [False, True])
@pytest.mark.parametrize("mode", ["full", "metadata", "missing", "reading"])
def test_context_restores_private_content_files_and_missing_state(client, tmp_path, monkeypatch, bounded, mode):
    original_id, package = _export(client, tmp_path, rich=True, reading=mode == "reading",
        missing=mode == "missing", include_attachments=mode != "metadata")
    members = _entries(package)
    if mode == "reading":
        for data in members.values():
            assert b"Synthetic notebook" not in data and b"Synthetic notes" not in data
            assert b"Unbound note" not in data
        assert b"Synthetic comment" in members["annotations.md"]
    else:
        assert b"Synthetic notebook" in members["conversation.canjsonl"]
        assert b"Synthetic notes" in members["conversation.canjsonl"]
    monkeypatch.setenv("IMPORT_BOUNDED_ZIP_ENABLED", str(bounded).lower())
    get_settings.cache_clear()
    session = _create(client, [("renamed.zip", package, "application/zip")])
    assert session["state"] == "READY", session
    with database() as db:
        record = db.get(ImportRecord, uuid.UUID(session["import_id"]))
        expected_messages = 1 if mode == "reading" else 2
        if bounded:
            assert record.draft_summary == {
                "format_version": 2, "conversation_count": 1, "message_count": expected_messages,
            }
        else:
            # The opt-out path retains the legacy materialized v1 draft contract.
            assert record.draft_summary == {"conversation_count": 1, "message_count": expected_messages}
            lines = (Path(get_settings().import_storage_dir) / record.draft_storage_uri).read_text(encoding="utf-8").splitlines()
            assert len(lines) == 1 and len(json.loads(lines[0])["messages"]) == expected_messages
    result = _commit(client, session)
    assert _commit(client, session) == result
    with database() as db:
        restored = db.query(Conversation).filter(Conversation.id != original_id).one()
        assert restored.owner_user_id == LEGACY_OWNER_USER_ID
        assert restored.description_markdown == "Synthetic **description**."
        messages = db.query(Message).filter_by(conversation_id=restored.id).order_by(Message.order_key).all()
        assert len(messages) == (1 if mode == "reading" else 2)
        assert messages[-1].author_label == "Synthetic author"
        note = db.query(ConversationNotebook).filter_by(conversation_id=restored.id).one()
        annotations = db.query(ConversationAnnotation).filter_by(conversation_id=restored.id).all()
        assert len(annotations) == (1 if mode == "reading" else 2)
        anchor = next(a for a in annotations if a.message_id is not None)
        assert anchor.message_id == messages[-1].id
        assert anchor.message_version_id == messages[-1].current_version_id
        assert anchor.comment_markdown == "Synthetic comment"
        assert anchor.metadata_["reading_anchor"]["block_offset"] == 0.5
        assert note.blocks[1]["annotation_id"] == str(anchor.id)
        if mode == "reading":
            assert note.blocks[0]["markdown"] == ""
            assert note.title != "Synthetic notes"
        else:
            assert note.blocks[0]["markdown"] == "Synthetic notebook"
            assert note.title == "Synthetic notes"
        if mode != "reading":
            unbound = next(a for a in annotations if a.message_id is None)
            assert unbound.anchor_status == "orphaned" and unbound.comment_markdown == "Unbound note"
        attachment = db.query(Attachment).filter_by(conversation_id=restored.id).one()
        assert attachment.display_name == "Synthetic report"
        assert attachment.id != db.query(Attachment).filter_by(conversation_id=original_id).one().id
        version = db.get(MessageVersion, messages[-1].current_version_id)
        assert f"cr-asset://{attachment.id}" in version.display_text
        link = db.query(MessageVersionAttachment).filter_by(message_version_id=version.id).one()
        assert link.attachment_id == attachment.id
        if mode in {"metadata", "missing"}:
            assert attachment.asset_object_id is None and attachment.status == "missing"
        else:
            asset = db.get(AssetObject, attachment.asset_object_id)
            assert get_asset_store().resolve_key(asset.storage_key).read_bytes() == b"synthetic attachment\n"
        state = db.get(ContinuationState, restored.id)
        if mode != "reading":
            revision = db.get(ContinuationRevision, state.adopted_revision_id)
            assert read_object(db.get(ContextMemberObject, revision.current_sha256)) == b"# Saved current\n"
            assert read_object(db.get(ContextMemberObject, revision.index_sha256)) == b'{"note":"unverified external claim"}'
            assert revision.declared_trust == "unverified"
            assert revision.source_metadata["guidance_index_order"] is None


def _entries(package):
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _repack(entries, *, rehash=True):
    if rehash:
        manifest = json.loads(entries["manifest.json"])
        manifest["files"] = {name: {"sha256": hashlib.sha256(data).hexdigest(), "byte_size": len(data)}
                             for name, data in entries.items() if name != "manifest.json"}
        entries["manifest.json"] = json.dumps(manifest).encode()
    return _zip_bytes(entries)


def _run_attempt(client, package):
    response = client.post("/api/adaptive-import/sessions",
        files=[("files", ("renamed.zip", package, "application/zip"))])
    assert response.status_code == 201, response.text
    queued = response.json()
    task_id = uuid.UUID(queued["analysis_task_id"])
    with database() as db:
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        assert claim_next_job(db, job_type="adaptive_import_analysis") == task_id
        db.commit()
    process_background_job(task_id, session_factory=factory)
    return client.get(f"/api/adaptive-import/sessions/{queued['import_id']}").json(), client.get(f"/api/tasks/{task_id}").json()


@pytest.mark.parametrize("case", [
    "raw_digest", "sidecar_digest", "missing_raw", "missing_listed_file", "end_missing", "end_count",
    "conversation_id", "package_id", "seq_order", "foreign_annotation", "foreign_attachment",
    "duplicate_json_key", "bad_continuation", "unsupported_version", "case_collision", "unsafe_member",
])
def test_context_corruption_never_falls_back_to_importing_annotations(client, tmp_path, case):
    _, package = _export(client, tmp_path, rich=True)
    entries = _entries(package)
    manifest = json.loads(entries["manifest.json"])
    rows = [json.loads(line) for line in entries["conversation.canjsonl"].splitlines()]
    rehash = True
    if case == "raw_digest":
        entries["conversation.canjsonl"] += b" "
        rehash = False
    elif case == "sidecar_digest":
        entries["annotations.md"] += b" "
        rehash = False
    elif case == "missing_raw":
        del entries["conversation.canjsonl"]
        rehash = False
    elif case == "missing_listed_file":
        del entries["annotations.md"]
        rehash = False
    elif case == "unsupported_version":
        manifest["format_version"] = "99"
    elif case == "case_collision":
        entries["ANNOTATIONS.md"] = b"another"
    elif case == "unsafe_member":
        entries["../escape.md"] = b"escape"
    elif case == "bad_continuation":
        entries["continuation/index.json"] = b"invalid JSON"
    elif case == "duplicate_json_key":
        entries["conversation.canjsonl"] = entries["conversation.canjsonl"].replace(
            b'"record_type":"manifest"', b'"record_type":"manifest","record_type":"manifest"', 1)
        if entries["conversation.canjsonl"] == _entries(package)["conversation.canjsonl"]:
            entries["conversation.canjsonl"] = b'{"record_type":"manifest","record_type":"message"}\n'
    else:
        if case == "end_missing":
            rows.pop()
        elif case == "end_count":
            rows[-1]["record_count"] += 1
        elif case == "conversation_id":
            rows[0]["conversation"]["id"] = str(uuid.uuid4())
        elif case == "package_id":
            rows[0]["package_id"] = str(uuid.uuid4())
        elif case == "seq_order":
            next(r for r in rows if r["record_type"] == "message")["seq"] = 7
        elif case == "foreign_annotation":
            next(r for r in rows if r["record_type"] == "annotation")["message_id"] = str(uuid.uuid4())
        elif case == "foreign_attachment":
            next(r for r in rows if r["record_type"] == "attachment_ref")["attachment_id"] = str(uuid.uuid4())
        entries["conversation.canjsonl"] = b"\n".join(json.dumps(r).encode() for r in rows) + b"\n"
    entries["manifest.json"] = json.dumps(manifest).encode()
    session, task = _run_attempt(client, _repack(entries, rehash=rehash))
    assert session["state"] != "READY", (session, task)
    with database() as db:
        assert db.query(Conversation).count() == 1


@pytest.mark.parametrize("legacy", [False, True])
def test_context_wrapper_and_legacy_manifest_restore(client, tmp_path, legacy):
    original_id, package = _export(client, tmp_path)
    entries = _entries(package)
    if legacy:
        manifest = json.loads(entries["manifest.json"])
        manifest["format_version"] = "1.0"
        manifest.pop("entrypoint")
        del entries["annotations.md"]
        entries["manifest.json"] = json.dumps(manifest).encode()
        entries = _entries(_repack(entries))
    package = _zip_bytes({"folder/" + path: data for path, data in entries.items()})
    session = _create(client, [("folder.zip", package, "application/zip")])
    _commit(client, session)
    with database() as db:
        assert db.query(Conversation).filter(Conversation.id != original_id).one().message_count == 2


@pytest.mark.parametrize("mode", ["full", "metadata", "missing"])
def test_actual_offline_export_restores_snapshot_not_false_complete_proof(client, mode):
    # Generated by scripts/ux/context-offline-fixtures.test.mjs from the real TS
    # exporter. Its independent member-byte check detects exporter drift.
    data = (Path(__file__).parent / "fixtures/context-offline" / f"{mode}.context.zip").read_bytes()
    session = _create(client, [("offline.context.zip", data, "application/zip")])
    assert session["state"] == "READY", session
    committed = _commit(client, session)
    assert any("未核实" in warning for warning in committed["warnings"])
    with database() as db:
        conversation = db.query(Conversation).one()
        assert conversation.display_title == "Synthetic offline recovery"
        assert conversation.description_markdown == "Offline description"
        message = db.query(Message).one()
        version = db.get(MessageVersion, message.current_version_id)
        asset = db.query(Attachment).one()
        assert version.display_text == f"Offline **answer**.\n[report](cr-asset://{asset.id})"
        if mode == "full":
            obj = db.get(AssetObject, asset.asset_object_id)
            assert get_asset_store().resolve_key(obj.storage_key).read_bytes() == b"Synthetic offline attachment\n"
        else:
            assert asset.asset_object_id is None and asset.status == "missing"
        record = db.get(ImportRecord, uuid.UUID(session["import_id"]))
        assert record.warnings == []
