"""Offline revisions must distinguish accepted edits from stale sessions."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy.orm import Session
import pytest

from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.search_document import SearchDocument
from app.services.editing.message_edit_service import edit_message
from app.services.conversation_revision import bump_offline_revision
from app.services.offline_packages import changed_conversations
from test_cleanup_postgres import isolated_schema as _isolated_schema, pytestmark as _pytestmark, seed

isolated_schema = _isolated_schema
pytestmark = _pytestmark


def test_different_message_edits_from_stale_sessions_advance_revision(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    _, assistant_id = seed(engine)
    with Session(engine) as db:
        conversation_id = db.get(Message, assistant_id).conversation_id
        user_id = db.query(Message.id).filter(
            Message.conversation_id == conversation_id, Message.id != assistant_id
        ).scalar()

    with Session(engine) as first, Session(engine) as second:
        first_conversation = first.get(Conversation, conversation_id)
        second_conversation = second.get(Conversation, conversation_id)
        original_revision = second_conversation.offline_revision
        assert first_conversation.offline_revision == original_revision
        edit_message(first, user_id, "Synthetic first accepted change.")
        first.commit()
        intermediate_revision = first_conversation.offline_revision
        assert intermediate_revision > original_revision
        # An offline copy can be downloaded here, before the second save.
        assert second_conversation.offline_revision == original_revision
        edit_message(second, assistant_id, "Synthetic second accepted change.")
        second.commit()

    with Session(engine) as db:
        for message_id, expected in [
            (user_id, "Synthetic first accepted change."),
            (assistant_id, "Synthetic second accepted change."),
        ]:
            message = db.get(Message, message_id)
            assert db.get(MessageVersion, message.current_version_id).display_text == expected
        final = db.get(Conversation, conversation_id)
        assert final.offline_revision > intermediate_revision
        assert changed_conversations([final], {conversation_id: intermediate_revision}) == [final]


@pytest.mark.parametrize("rollback", [False, True])
def test_pending_increments_flush_as_integers_and_rollback_together(isolated_schema, rollback):
    engine, migrate = isolated_schema
    migrate("head")
    _, message_id = seed(engine)
    with Session(engine) as db:
        conversation_id = db.get(Message, message_id).conversation_id
        conversation = db.get(Conversation, conversation_id)
        before = conversation.offline_revision
        with db.no_autoflush:
            bump_offline_revision(conversation)
            bump_offline_revision(conversation)
        db.flush()
        assert conversation.offline_revision == before + 2
        bump_offline_revision(conversation)
        db.flush()
        assert conversation.offline_revision == before + 3
        if rollback:
            db.rollback()
        else:
            db.commit()
    with Session(engine) as db:
        assert db.get(Conversation, conversation_id).offline_revision == before + (0 if rollback else 3)


def test_annotation_touch_cannot_overwrite_another_sessions_edit(isolated_schema):
    from app.services.annotations import _touch_conversation
    engine, migrate = isolated_schema
    migrate("head")
    _, message_id = seed(engine)
    with Session(engine) as stale:
        conversation_id = stale.get(Message, message_id).conversation_id
        conversation = stale.get(Conversation, conversation_id)
        before = conversation.offline_revision
        with Session(engine) as writer:
            edit_message(writer, message_id, "Synthetic concurrent source update.")
            writer.commit()
            intermediate = writer.get(Conversation, conversation_id).offline_revision
        assert intermediate > before
        _touch_conversation(conversation)
        stale.flush()
        assert conversation.offline_revision == intermediate + 1
        stale.commit()
    with Session(engine) as db:
        assert db.get(Conversation, conversation_id).offline_revision == intermediate + 1


def test_simultaneous_independent_edits_have_distinct_offline_revisions(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    _, message_id = seed(engine)
    with Session(engine) as db:
        conversation_id = db.get(Message, message_id).conversation_id
        ids = [
            row[0] for row in db.query(Message.id).filter_by(conversation_id=conversation_id).all()
        ]
    ready = Barrier(2)

    def save(index):
        with Session(engine) as db:
            conversation = db.get(Conversation, conversation_id)
            before = conversation.offline_revision
            ready.wait(timeout=10)
            edit_message(db, ids[index], f"Synthetic parallel save {index}.")
            db.flush()
            revision = conversation.offline_revision
            assert isinstance(revision, int) and revision > before
            db.commit()
            return revision

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(save, index) for index in range(2)]
        revisions = [future.result(timeout=30) for future in futures]
    assert len(set(revisions)) == 2
    with Session(engine) as db:
        assert db.get(Conversation, conversation_id).offline_revision == max(revisions)
        for index, identity in enumerate(ids):
            message = db.get(Message, identity)
            assert db.get(MessageVersion, message.current_version_id).display_text == f"Synthetic parallel save {index}."
            indexed = db.query(SearchDocument).filter_by(message_id=identity, document_type="message").one()
            assert indexed.message_version_id == message.current_version_id
            assert indexed.plain_text == f"Synthetic parallel save {index}."


def test_attachment_detach_rollback_and_concurrent_replay_keep_shared_object(isolated_schema):
    from app.models.attachment import AssetObject, Attachment
    from app.models.attachment_public_link import AttachmentPublicLink
    from app.models.user import User
    from app.services.account_storage import attachment_usage
    from app.services.assets.upload_service import remove_unreferenced_attachment

    engine, migrate = isolated_schema
    migrate("head")
    _, message_id = seed(engine)
    with Session(engine) as db:
        cid = db.get(Message, message_id).conversation_id
        conversation = db.get(Conversation, cid)
        owner, before = conversation.owner_user_id, conversation.offline_revision
        other = User(normalized_email="attachment-owner@example.test")
        asset = AssetObject(sha256="a" * 64, byte_size=16384, storage_key="synthetic/shared",
                            status="available", scan_status="clean", detected_mime_type="text/plain")
        db.add_all([asset, other])
        db.flush()
        foreign = Conversation(owner_user_id=other.id, title="Other", display_title="Other",
                               source_type="manual", source_profile="manual", parser_version="test")
        db.add(foreign)
        db.flush()
        owners = [owner, other.id]
        links = [Attachment(conversation_id=key, asset_object_id=asset.id, original_filename="a", display_name="a")
                 for key in (cid, foreign.id)]
        db.add_all(links)
        db.flush()
        aid, oid = links[0].id, asset.id
        db.add(AttachmentPublicLink(attachment_id=aid, source_asset_object_id=oid))
        db.commit()

    with Session(engine) as db:
        remove_unreferenced_attachment(db, db.get(Attachment, aid))
        assert db.get(Conversation, cid).offline_revision == before + 1
        assert attachment_usage(db, owners) == {owners[1]: 16384}
        db.rollback()

    ready = Barrier(2)

    def detach():
        with Session(engine) as db:
            row = db.get(Attachment, aid)
            assert row.status == "available" and db.get(Conversation, cid).offline_revision == before
            assert db.query(AttachmentPublicLink).filter_by(attachment_id=aid).count() == 1
            assert attachment_usage(db, owners) == dict.fromkeys(owners, 16384)
            ready.wait(timeout=10)
            remove_unreferenced_attachment(db, row)
            db.commit()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(detach) for _ in range(2)]
        for future in futures:
            future.result(timeout=30)
    with Session(engine) as db:
        assert db.get(Conversation, cid).offline_revision == before + 1
        assert db.query(AttachmentPublicLink).filter_by(attachment_id=aid).count() == 0
        assert attachment_usage(db, owners) == {owners[1]: 16384}
        assert db.get(AssetObject, oid).status == "available"


def test_concurrent_upload_confirmation_reuses_receipt_and_revision(isolated_schema, tmp_path, monkeypatch):
    from io import BytesIO
    from types import SimpleNamespace

    from fastapi import Request

    from app.api.routes import attachments
    from app.core.config import get_settings
    from app.models.attachment import Attachment
    from app.schemas.attachment import AttachmentFinalizeRequest
    from app.services.assets.upload_service import add_upload_item, create_upload_session

    engine, migrate = isolated_schema
    migrate("head")
    _, message_id = seed(engine)
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    monkeypatch.setenv("ATTACHMENT_SCANNER", "disabled")
    monkeypatch.setenv("ALLOW_UNSCANNED_ATTACHMENTS", "true")
    get_settings.cache_clear()
    ready = Barrier(2)
    finalize = attachments.finalize_upload_items

    def simultaneous_finalize(*args, **kwargs):
        # Both requests have checked ownership before either takes the item lock.
        ready.wait(timeout=10)
        return finalize(*args, **kwargs)

    monkeypatch.setattr(attachments, "finalize_upload_items", simultaneous_finalize)
    try:
        with Session(engine) as db:
            cid = db.get(Message, message_id).conversation_id
            conversation = db.get(Conversation, cid)
            owner, before = conversation.owner_user_id, conversation.offline_revision
            upload = create_upload_session(db, conversation_id=cid, target_message_id=None, base_message_version_id=None)
            item = add_upload_item(db, session_id=upload.id, filename="file.txt", declared_mime_type="text/plain",
                                   source=BytesIO(b"synthetic file"))
            payload = AttachmentFinalizeRequest(upload_item_ids=[item.id])
            db.commit()

        def confirm():
            auth = SimpleNamespace(user_id=owner, principal_id="synthetic")
            request = Request({"type": "http", "state": {"auth": auth}})
            with Session(engine, autoflush=False) as db:
                return attachments.create_conversation_attachments(cid, payload, request, db).items[0].id

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(confirm) for _ in range(2)]
            ids = [future.result(timeout=30) for future in futures]
        with Session(engine) as db:
            assert ids[0] == ids[1] == db.query(Attachment).filter_by(conversation_id=cid).one().id
            assert db.get(Conversation, cid).offline_revision == before + 1
    finally:
        get_settings.cache_clear()
