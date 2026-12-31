"""Synthetic attachment audits and repair plans must not trust version pointers."""
import io
import json
import os
import stat
import sys
from types import SimpleNamespace
import uuid
import zipfile

import pytest
from sqlalchemy import event, insert, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.models.annotation import ConversationAnnotation
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.user import User
from app.services.assets.attachment_service import (
    AttachmentAccessError, attachment_content, attachment_read, get_share_attachment,
)
from app.services.assets.public_images import copy_plan
from app.services.editing.attachment_integrity import (
    audit_conversation_attachment_integrity,
    iter_conversation_attachment_issues,
)
from app.services.editing.attachment_reference_repair import (
    AttachmentReferenceRepairError,
    apply_unique_attachment_reference_repair,
    plan_unique_attachment_reference_repair,
)
from app.services.editing.message_edit_service import MessageEditError, edit_message
from app.services.ownership import OwnershipScope
from test_import_analysis_queue import database
from test_import_preview_api import client  # noqa: F401
from test_import_profile_postgres import isolated_schema  # noqa: F401


def _asset():
    return AssetObject(id=uuid.uuid4(), sha256=uuid.uuid4().hex * 2, byte_size=7,
                       detected_mime_type="text/plain", storage_backend="local", storage_key=uuid.uuid4().hex,
                       status="available", scan_status="clean")


def _seed(db, count=1, history=0):
    owner = User(normalized_email=f"synthetic-{uuid.uuid4()}@example.test")
    db.add(owner)
    db.flush()
    conversation = Conversation(id=uuid.uuid4(), owner_user_id=owner.id, title="test", display_title="test", source_type="merged",
                                source_profile="merged", parser_version="test")
    source = uuid.uuid4()
    replacement = Attachment(id=uuid.uuid4(), conversation_id=conversation.id, asset_object=_asset(),
                             original_filename="synthetic.txt", display_name="synthetic.txt",
                             source_type="conversation_merge", source_attachment_id=str(source),
                             status="available", scan_status="clean", resolution_status="resolved")
    db.add(conversation)
    db.flush()
    db.add(replacement)
    db.flush()
    last = None
    for start in range(0, count, 250):
        messages, versions = [], []
        for i in range(start, min(start + 250, count)):
            mid, vid = uuid.uuid4(), uuid.uuid4()
            text = "Synthetic body"
            if i == count - 1:
                last = mid
                text = f"[first](cr-asset://{source})\n\n[repeat](cr-asset://{source})"
            messages.append(dict(id=mid, conversation_id=conversation.id, order_key=f"{i:010}", role="assistant",
                                 current_version_id=vid))
            versions.append(dict(id=vid, message_id=mid, version_number=history + 1 if i == count - 1 else 1,
                                 display_text=text, plain_text=text, edit_type="merged", content_hash="old"))
        db.execute(insert(Message.__table__), messages)
        db.execute(insert(MessageVersion.__table__), versions)
    for start in range(0, history, 250):
        db.execute(insert(MessageVersion.__table__), [
            dict(id=uuid.uuid4(), message_id=last, version_number=i + 1, display_text="History",
                 plain_text="History", edit_type="merged", content_hash="history")
            for i in range(start, min(history, start + 250))
        ])
    db.commit()
    return conversation.id, last, replacement, source


def test_long_history_and_many_messages_bound_queries_and_locate_last_reference(client):
    with database() as db:
        cid, mid, replacement, source = _seed(db, count=650, history=701)
        reads = []
        def measure(conn, cursor, query, params, *args):
            if query.lstrip().startswith("SELECT"):
                reads.append((len(params), query))
        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", measure)
        try:
            issues = audit_conversation_attachment_integrity(db, cid)
            assert {i.code for i in issues} == {"TEXT_REFERENCE_WITHOUT_ATTACHMENT", "ATTACHMENT_WITHOUT_CURRENT_OCCURRENCE"}
            assert all(i.message_id == mid and i.attachment_id == source for i in issues)
            plan = plan_unique_attachment_reference_repair(db, cid)
            assert plan.applicable and plan.scanned_message_count == 650 and plan.repairable_message_count == 1
            assert max(n for n, _ in reads) <= 2
            assert len(reads) <= 10
            reads.clear()
            assert apply_unique_attachment_reference_repair(db, cid, confirmation_token=plan.confirmation_token) == 1
            assert sum("FROM message_versions" in q and "WHERE message_versions.id =" in q for _, q in reads) < 10
        finally:
            event.remove(engine, "before_cursor_execute", measure)
        db.commit()
        message = db.get(Message, mid)
        version = db.get(MessageVersion, message.current_version_id)
        assert version.display_text.count(str(replacement.id)) == 2
        assert db.get(MessageVersion, version.based_on_version_id).display_text.count(str(source)) == 2
        assert db.query(MessageVersionAttachment).filter_by(message_version_id=version.id).count() == 2
        assert db.query(MessageVersion).filter_by(message_id=mid).count() == 703
        assert not [i for i in audit_conversation_attachment_integrity(db, cid) if i.message_version_id == version.id]


def test_foreign_current_pointer_does_not_read_or_report_another_conversations_references(client):
    with database() as db:
        cid, mid, _, _ = _seed(db)
        _, other, _, foreign = _seed(db)
        message = db.get(Message, mid)
        message.current_version_id = db.get(Message, other).current_version_id
        db.commit()
        with pytest.raises(AttachmentReferenceRepairError, match="current version") as error:
            plan_unique_attachment_reference_repair(db, cid)
        assert str(foreign) not in str(error.value)
        issues = audit_conversation_attachment_integrity(db, cid)
        assert any(i.code == "INVALID_CURRENT_VERSION" and i.message_id == mid for i in issues)
        assert all(i.attachment_id != foreign and i.message_version_id != message.current_version_id for i in issues)


def test_copy_and_selected_share_require_the_occurrences_own_current_message(client):
    with database() as db:
        cid, mid, attachment, _ = _seed(db, count=2)
        other = db.scalar(select(Message).where(Message.conversation_id == cid, Message.id != mid))
        db.add(MessageVersionAttachment(message_version_id=other.current_version_id, attachment_id=attachment.id))
        db.get(Message, mid).current_version_id = other.current_version_id
        db.commit()
        share = SimpleNamespace(content_mode="live", scope="selected_messages",
                                selected_message_ids=[str(mid)], conversation_id=cid)
        with pytest.raises(AttachmentAccessError):
            get_share_attachment(db, share, attachment.id)
        share.selected_message_ids = [str(other.id)]
        assert get_share_attachment(db, share, attachment.id).id == attachment.id
        scope = OwnershipScope(db.get(Conversation, cid).owner_user_id)
        with pytest.raises(AttachmentAccessError):
            copy_plan(db, mid, scope)
        assert copy_plan(db, other.id, scope)["attachments"][0]["available"]
        attachment.scan_status = "blocked"
        db.commit()
        assert not copy_plan(db, other.id, scope)["attachments"][0]["available"]


@pytest.mark.parametrize("issue", ["asset_scan", "link_scan", "quarantine", "deleted_object", "missing",
                                   "replacement", "invalid_digest", "same_version_edit"])
def test_repair_rechecks_eligibility_and_exact_object_after_preview(client, issue):
    with database() as db:
        cid, mid, attachment, source = _seed(db)
        preview = plan_unique_attachment_reference_repair(db, cid)
        assert preview.applicable
        if issue == "asset_scan":
            attachment.asset_object.scan_status = "pending"
        elif issue == "link_scan":
            attachment.scan_status = "blocked"
        elif issue == "quarantine":
            attachment.asset_object.status = "quarantined"
        elif issue == "deleted_object":
            attachment.asset_object.storage_deleted_at = attachment.created_at
        elif issue == "missing":
            attachment.resolution_status = "missing"
        elif issue == "invalid_digest":
            attachment.asset_object.sha256 = "not a digest"
        elif issue == "same_version_edit":
            db.get(MessageVersion, db.get(Message, mid).current_version_id).display_text += "\nChanged in place"
        else:
            attachment.asset_object = _asset()
        db.commit()
        next_plan = plan_unique_attachment_reference_repair(db, cid)
        if issue not in {"replacement", "same_version_edit"}:
            assert not next_plan.applicable and next_plan.unresolved_reference_ids == (source,)
        else:
            assert next_plan.applicable
        assert preview.confirmation_token != next_plan.confirmation_token
        with pytest.raises(AttachmentReferenceRepairError, match="token"):
            apply_unique_attachment_reference_repair(db, cid, confirmation_token=preview.confirmation_token)
        db.rollback()
        assert db.query(MessageVersion).filter_by(message_id=mid).count() == 1


def test_repair_rollback_and_replay_cannot_rewrite_twice(client):
    with database() as db:
        cid, mid, replacement, _ = _seed(db)
        previous = db.get(Message, mid).current_version_id
        version = db.get(MessageVersion, previous)
        body = f"Keep this note.\n\n{version.display_text}\n\n[existing](cr-asset://{replacement.id})"
        version.display_text = body
        db.add(MessageVersionAttachment(message_version_id=previous, attachment_id=replacement.id))
        note = ConversationAnnotation(
            conversation_id=cid, message_id=mid, message_version_id=previous,
            subject_key=str(db.get(Conversation, cid).owner_user_id), quote="Keep this note.",
            start_block_index=0, end_block_index=0, start_offset=0, end_offset=15,
            comment_markdown="Synthetic annotation",
        )
        db.add(note)
        db.commit()
        token = plan_unique_attachment_reference_repair(db, cid).confirmation_token
        assert apply_unique_attachment_reference_repair(db, cid, confirmation_token=token) == 1
        db.rollback()
        assert db.get(Message, mid).current_version_id == previous
        assert db.query(MessageVersionAttachment).count() == 1
        assert note.message_version_id == previous and note.revision == 1
        assert apply_unique_attachment_reference_repair(db, cid, confirmation_token=token) == 1
        db.commit()
        with pytest.raises(AttachmentReferenceRepairError, match="token"):
            apply_unique_attachment_reference_repair(db, cid, confirmation_token=token)
        db.rollback()
        assert db.query(MessageVersion).filter_by(message_id=mid).count() == 2
        current = db.get(Message, mid).current_version_id
        assert db.get(MessageVersion, previous).display_text == body
        assert db.query(MessageVersionAttachment).filter_by(message_version_id=current, attachment_id=replacement.id).count() == 3
        assert note.message_version_id == current and note.revision == 2 and note.anchor_status == "remapped"
        assert note.comment_markdown == "Synthetic annotation" and note.quote == "Keep this note."
        assert (note.start_block_index, note.start_offset, note.end_offset) == (0, 0, 15)


def test_audit_does_not_certify_results_if_revision_changes_mid_scan(client):
    with database() as db:
        cid, *_ = _seed(db)
        issues = iter_conversation_attachment_issues(db, cid)
        assert next(issues).conversation_id == cid
        db.get(Conversation, cid).offline_revision += 1
        db.flush()
        with pytest.raises(RuntimeError, match="changed"):
            list(issues)
        db.rollback()


def test_summary_counts_all_conversations_and_only_explicit_detail_exposes_local_ids(client, monkeypatch, capsys):
    from scripts import attachment_integrity_report as report
    with database() as db:
        cid, mid, _, source = _seed(db)
        _, _, _, other = _seed(db)
        monkeypatch.setattr(report, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(sys, "argv", ["attachment_integrity_report"])
    report.main()
    raw = capsys.readouterr().out
    summary = json.loads(raw)
    assert summary["complete"] and summary["read_only"]
    assert summary["affected_conversation_count"] == 2 and summary["issue_count"] == 4
    assert summary["issue_counts"]["TEXT_REFERENCE_WITHOUT_ATTACHMENT"] == 2
    assert "issues" not in summary and str(source) not in raw and str(other) not in raw
    monkeypatch.setattr(sys, "argv", ["attachment_integrity_report", "--conversation-id", str(cid)])
    report.main()
    raw = capsys.readouterr().out
    details = json.loads(raw)
    assert details["issue_count"] == len(details["issues"]) == 2
    assert all(i["message_id"] == str(mid) and i["attachment_id"] == str(source) for i in details["issues"])
    assert str(other) not in raw and "synthetic.txt" not in raw and "cr-asset://" not in raw


def test_null_current_pointer_blocks_repair_and_deleted_messages_are_excluded(client):
    with database() as db:
        cid, mid, *_ = _seed(db)
        message = db.get(Message, mid)
        message.current_version_id = None
        db.commit()
        with pytest.raises(AttachmentReferenceRepairError, match="current version"):
            plan_unique_attachment_reference_repair(db, cid)
        assert any(i.code == "INVALID_CURRENT_VERSION" for i in audit_conversation_attachment_integrity(db, cid))
        message.current_version_id = db.scalar(select(MessageVersion.id).filter_by(message_id=mid))
        message.is_deleted = True
        db.commit()
        assert not audit_conversation_attachment_integrity(db, cid)
        assert plan_unique_attachment_reference_repair(db, cid).scanned_message_count == 0


@pytest.mark.parametrize("issue", ["link_blocked", "storage_deleted", "object_deleted"])
def test_unavailable_attachment_cannot_be_read_or_promoted_during_edit(client, issue):
    with database() as db:
        _, mid, attachment, _ = _seed(db)
        if issue == "link_blocked":
            attachment.scan_status = "blocked"
        elif issue == "storage_deleted":
            attachment.asset_object.storage_deleted_at = attachment.created_at
        else:
            attachment.asset_object.deleted_at = attachment.created_at
        db.commit()
        for prefix in ("/api/attachments", "/api/shared/example/attachments"):
            result = attachment_read(attachment, content_prefix=prefix)
            assert result.download_url is None and result.content_url is None
        with pytest.raises(AttachmentAccessError) as denied:
            attachment_content(attachment)
        assert denied.value.status_code == 423
        with pytest.raises(MessageEditError, match="unavailable"):
            edit_message(db, mid, f"[new](cr-asset://{attachment.id})")
        db.rollback()
        assert db.query(MessageVersion).filter_by(message_id=mid).count() == 1


def test_repair_rechecks_concurrent_object_substitution_and_holds_asset_until_commit(request):
    if os.environ.get("SETTINGS_POSTGRES_INTEGRATION") == "1":
        engine, migrate = request.getfixturevalue("isolated_schema")
        migrate("head")
    else:
        request.getfixturevalue("client")
        with database() as fixture:
            engine = fixture.get_bind()
    with Session(engine) as db, Session(engine) as other:
        cid, mid, link, source = _seed(db, count=650, history=700)
        lid, previous = link.id, db.get(Message, mid).current_version_id
        token = plan_unique_attachment_reference_repair(db, cid).confirmation_token
        other.get(Attachment, lid).asset_object = _asset()
        other.commit()
        with pytest.raises(AttachmentReferenceRepairError, match="token"):
            apply_unique_attachment_reference_repair(db, cid, confirmation_token=token)
        db.rollback()
        token = plan_unique_attachment_reference_repair(db, cid).confirmation_token
        assert apply_unique_attachment_reference_repair(db, cid, confirmation_token=token) == 1
        if engine.dialect.name == "postgresql":
            with pytest.raises(OperationalError) as locked:
                other.scalar(select(AssetObject.id).where(AssetObject.id == link.asset_object_id)
                             .with_for_update(nowait=True))
            assert locked.value.orig.sqlstate == "55P03"
            other.rollback()
        db.rollback()
        assert db.get(Message, mid).current_version_id == previous
        assert apply_unique_attachment_reference_repair(db, cid, confirmation_token=token) == 1
        db.commit()
        current = db.get(Message, mid).current_version_id
        assert current != previous
        assert db.get(MessageVersion, current).display_text.count(str(lid)) == 2
        assert db.get(MessageVersion, previous).display_text.count(str(source)) == 2
        assert db.query(MessageVersionAttachment).filter_by(message_version_id=current).count() == 2
        assert not [i for i in audit_conversation_attachment_integrity(db, cid) if i.message_version_id == current]
        with pytest.raises(AttachmentReferenceRepairError, match="token"):
            apply_unique_attachment_reference_repair(db, cid, confirmation_token=token)
        db.rollback()


@pytest.mark.parametrize("case,code", [
    ("nested", None), ("deep", "ZIP_PATH_DEPTH_LIMIT"), ("duplicate", "ZIP_PATH_DUPLICATE"),
    ("symlink", "ZIP_MEMBER_UNSUPPORTED"), ("ratio", "ZIP_COMPRESSION_UNSAFE"),
])
def test_archive_member_validation_precedes_recovery_and_only_reports_safe_details(case, code, monkeypatch):
    from app.core.config import get_settings
    from app.services.adaptive_import.archive_sources import _validated_members
    from app.services.adaptive_import.contracts import AdaptiveImportError
    from app.services.task_errors import import_failure_from_exception

    monkeypatch.setattr(get_settings(), "bundle_max_path_depth", 4)
    monkeypatch.setattr(get_settings(), "bundle_max_compression_ratio", 100)
    output = io.BytesIO()
    path = "wrapper/private-name/sub/note.txt"
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("wrapper/conversation.md", b"synthetic")
        if case == "symlink":
            entry = zipfile.ZipInfo(path)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(entry, b"../outside")
        else:
            if case == "deep":
                path = "wrapper/private-name/a/b/c/d/note.txt"
            archive.writestr(path, b"x" * (128 * 1024 if case == "ratio" else 4))
            if case == "duplicate":
                with pytest.warns(UserWarning, match="Duplicate"):
                    archive.writestr(path, b"other")
    with zipfile.ZipFile(output) as archive:
        if not code:
            files, wrapper = _validated_members(archive)
            assert wrapper == "wrapper" and files[-1].filename == path
            return
        with pytest.raises(AdaptiveImportError) as rejected:
            _validated_members(archive)
        assert rejected.value.code == code
        public = import_failure_from_exception(rejected.value, stage="analysis")
        assert "private-name" not in json.dumps(public)
