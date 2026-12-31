"""Publication of a first turn through the authenticated API and real ledger."""
import uuid

from sqlalchemy import select

from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.heading import Heading
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.models.render_block import RenderBlock
from app.models.search_document import SearchDocument
from app.models.user import User
from app.services.editing import message_edit_service as edits
from test_import_profile_postgres import isolated_schema, pytestmark  # noqa: F401
from test_selective_append_postgres import pg_client  # noqa: F401


def first_turn(**extra):
    return {
        "title": "Two messages",
        "messages": [
            {"role": "user", "content_markdown": "First question  "},
            {"role": "assistant", "content_markdown": "## Details\n\nBronzefalcon result"},
        ],
        **extra,
    }


def test_first_turn_response_matches_committed_inbox_project_blocks_and_search(pg_client):
    client, factory = pg_client
    with factory() as db:
        owner = db.scalar(select(User.id).where(User.role == "ADMIN"))
        # Exercise creation without an existing Inbox, then reuse it explicitly.
        for default in db.scalars(select(Project).filter_by(owner_user_id=owner, is_default=True)):
            db.delete(default)
        db.commit()
    inbox = None
    ranks = []
    for mode in ("implicit", "explicit", "named"):
        if mode == "named":
            target = client.post("/api/projects", json={"name": "First turns"}).json()["id"]
        else:
            target = inbox
        payload = first_turn(project_id=target) if target else first_turn()
        response = client.post("/api/conversations", json=payload)
        assert response.status_code == 201
        body = response.json()
        detail, messages = body["conversation"], body["messages"]
        cid = uuid.UUID(detail["id"])
        assert detail["project_id"] == (target if mode == "named" else None)
        assert detail["project_name"] == ("First turns" if mode == "named" else None)
        assert detail["message_count"] == 2 and detail["turn_count"] == 1
        assert detail["first_user_message"] == payload["messages"][0]["content_markdown"]
        assert [m["ordinal"] for m in messages] == [1, 2]
        with factory() as db:
            saved = db.get(Conversation, cid)
            assert saved.owner_user_id == owner and saved.status == "active"
            assert saved.offline_revision == detail["offline_revision"] == 5
            assert saved.content_hash == detail["content_hash"]
            assert edits._read_conversation_stats(db, cid) == (2, 1, detail["first_user_message"], saved.content_hash)
            relation = db.query(ProjectConversation).filter_by(conversation_id=cid).one()
            assert relation.project.owner_user_id == owner and relation.added_by == "user" and not relation.is_pinned
            if mode == "implicit":
                inbox = str(relation.project_id)
            assert str(relation.project_id) == (target or inbox)
            if mode != "named":
                assert relation.project.is_default
                ranks.append(relation.sort_order)
            event = db.query(ConversationEvent).filter_by(conversation_id=cid, event_type="project_placement_changed").one()
            assert event.payload["target_project_id"] == detail["project_id"]
            rows = db.query(Message).filter_by(conversation_id=cid).order_by(Message.order_key).all()
            for request, item, row in zip(payload["messages"], messages, rows, strict=True):
                assert row.role == item["role"] == request["role"]
                assert str(row.id) == item["id"] and row.turn_index == item["turn_index"] == 1
                version = db.query(MessageVersion).filter_by(message_id=row.id).one()
                assert version.id == row.current_version_id and str(version.id) == item["current_version"]["id"]
                assert version.version_number == 1 and version.based_on_version_id is None
                assert version.display_text == item["current_version"]["display_text"] == request["content_markdown"]
                blocks = db.query(RenderBlock).filter_by(message_version_id=version.id).order_by(RenderBlock.block_index).all()
                assert len(blocks) == item["block_count"] > 0
                assert [str(block.id) for block in blocks] == [block["id"] for block in item["render_blocks"]]
            heading = db.query(Heading).filter_by(conversation_id=cid).one()
            assert heading.text == "Details" and heading.message_version_id == rows[1].current_version_id
            assert str(heading.render_block_id) == messages[1]["render_blocks"][0]["id"]
        found = client.get("/api/search", params={
            "q": "Bronzefalcon", "conversation_id": str(cid), "document_type": "message",
        })
        assert found.status_code == 200
        assert [hit["message_id"] for hit in found.json()["items"]] == [messages[1]["id"]]
    assert len(set(ranks)) == 2


def assert_empty(factory):
    with factory() as db:
        for table in (Conversation, ProjectConversation, ConversationEvent, Message, MessageVersion,
                      RenderBlock, Heading, SearchDocument):
            assert db.query(table).first() is None, table.__tablename__


def test_denied_project_or_invalid_second_message_leaves_no_first_message(pg_client):
    client, factory = pg_client
    with factory() as db:
        owner = db.scalar(select(User.id).where(User.role == "ADMIN"))
        for default in db.scalars(select(Project).filter_by(owner_user_id=owner, is_default=True)):
            db.delete(default)
        peer = User(normalized_email="other@example.test")
        db.add(peer)
        db.flush()
        foreign = Project(name="Private", owner_user_id=peer.id)
        archived = Project(name="Archived", owner_user_id=owner, is_archived=True)
        # Inbox initialization can adopt an old project of this name. An
        # explicitly requested archived target must still be rejected.
        old_inbox = Project(name="Inbox", owner_user_id=owner, is_archived=True)
        db.add_all([foreign, archived, old_inbox])
        db.flush()
        ids = (foreign.id, archived.id, uuid.uuid4(), old_inbox.id)
        db.commit()
    for pid in ids:
        denied = client.post("/api/conversations", json=first_turn(project_id=str(pid)))
        assert denied.status_code == 422 and denied.json()["detail"] == "Project not found."
        assert_empty(factory)
    with factory() as db:
        assert db.get(Project, ids[-1]).is_archived
    invalid = first_turn()
    invalid["messages"][1]["content_markdown"] = "   "
    assert client.post("/api/conversations", json=invalid).status_code == 400
    assert_empty(factory)


def test_index_failure_and_commit_time_storage_rejection_do_not_publish(pg_client, monkeypatch):
    client, factory = pg_client
    publish = edits.rebuild_search_and_toc_for_conversation
    reached = []

    def interrupt(db, cid):
        publish(db, cid)
        assert db.query(SearchDocument).filter_by(conversation_id=cid, document_type="message").count() == 2
        reached.append(True)
        raise edits.MessageEditError("Synthetic conflict", 409)

    with monkeypatch.context() as patch:
        patch.setattr(edits, "rebuild_search_and_toc_for_conversation", interrupt)
        assert client.post("/api/conversations", json=first_turn()).status_code == 409
    assert reached == [True]
    assert_empty(factory)
    size = sum(len(m["content_markdown"].encode()) for m in first_turn()["messages"])
    for limit in (size - 1, size):
        policy = client.put("/api/admin/features", json={"storage_quota_enabled": True, "maximum_storage_bytes": limit})
        assert policy.status_code == 200
        saved = client.post("/api/conversations", json=first_turn())
        if limit < size:
            assert saved.status_code == 409 and saved.json()["detail"]["code"] == "ACCOUNT_STORAGE_EXCEEDED"
            assert saved.json()["detail"]["shortage_bytes"] == 1
            assert_empty(factory)
            assert client.get("/api/me/storage").json()["used_bytes"] == 0
        else:
            assert saved.status_code == 201
            assert client.get("/api/me/storage").json()["used_bytes"] == size
