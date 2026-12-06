"""Browser routes with real multipart parsing, ownership checks and canonical rows."""
import uuid

from sqlalchemy import select

from app.core import auth_middleware
from app.core.config import get_settings
from app.models.annotation import ConversationAnnotation
from app.models.background_job import BackgroundJob
from app.models.import_record import ImportRecord
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.reading_position import ReadingPosition
from app.services.uploads import UploadLimitError
from test_reader_extension import auth_client, paired  # noqa: F401
from test_selective_append import target
from test_split_merge_api import _commit_messages


def test_fixed_append_ignores_generic_size_ceiling_and_binds_retry_bytes(paired, monkeypatch):
    c, _, _ = paired
    cid = target(c)
    settings = get_settings()
    for key in ("max_import_file_size_mb", "import_gateway_file_limit_mb", "max_adaptive_import_total_mb"):
        monkeypatch.setattr(settings, key, 1)
    assert c.put("/api/admin/features", json={"maximum_import_size_mb": 1, "maximum_append_size_mb": 0}).status_code == 200
    payload = b"# Synthetic\n\n" + b"x" * (12 * 1024**2 + 17)
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    files = {"files": ("notes.md", payload, "text/markdown")}
    url = f"/api/conversations/{cid}/append-imports"
    first = c.post(url, files=files, headers=headers)
    assert first.status_code == 201, first.text
    assert c.post(url, files=files, headers=headers).json() == first.json()
    assert c.post(url, files={"files": ("notes.md", payload[:-1] + b"y")}, headers=headers).status_code == 409
    assert c.post("/api/adaptive-import/sessions", files=files).status_code == 413
    with auth_middleware.SessionLocal() as db:
        record = db.get(ImportRecord, uuid.UUID(first.json()["id"]))
        assert record.total_bytes == len(payload) and db.query(ImportRecord).count() == 1


def test_fixed_append_disk_pressure_creates_no_receipt_and_can_retry(paired, monkeypatch):
    c, _, _ = paired
    url = f"/api/conversations/{target(c)}/append-imports"
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    files = {"files": ("a.md", b"# synthetic")}
    def full(*args):
        raise UploadLimitError("APPEND_STORAGE_FULL", "No space", status_code=507)
    with monkeypatch.context() as patch:
        patch.setattr("app.services.fixed_append_upload.require_upload_space", full)
        response = c.post(url, files=files, headers=headers)
        assert response.status_code == 507 and response.json()["detail"]["code"] == "APPEND_STORAGE_FULL"
        with auth_middleware.SessionLocal() as db:
            assert db.query(ImportRecord).count() == 0
    assert c.post(url, files=files, headers=headers).status_code == 201


def test_fixed_append_checks_owner_before_reading_and_honors_lower_admin_limit(paired, monkeypatch):
    from app.services.feature_policies import get_feature_policy
    c, _, _ = paired
    cid = target(c)
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    assert c.post(f"/api/conversations/{uuid.uuid4()}/append-imports", content=b"invalid", headers=headers).status_code == 404
    with auth_middleware.SessionLocal() as db:
        get_feature_policy(db).maximum_append_size_mb = 1
        db.commit()
    assert c.post(f"/api/conversations/{cid}/append-imports", files={"files": ("x.md", b"x" * (1024**2 + 1))},
                  headers=headers).status_code == 413


def conversation(c, roles, monkeypatch):
    with monkeypatch.context() as seed:
        seed.setattr(get_settings(), "import_commit_inline", True)
        cid = _commit_messages(c, "Synthetic notes", [
            {"role": {"user": "Prompt", "assistant": "Response"}[role], "say": f"Paragraph {i}\n\nRepeated text."}
            for i, role in enumerate(roles)])
    with auth_middleware.SessionLocal() as db:
        messages = list(db.scalars(select(Message.id).where(Message.conversation_id == uuid.UUID(cid)).order_by(Message.order_key)))
    return cid, messages


def test_fixed_append_truncated_second_file_does_not_stage_the_first(paired):
    c, _, _ = paired
    cid = target(c)
    headers = {"Content-Type": "multipart/form-data; boundary=test", "Idempotency-Key": str(uuid.uuid4())}
    prefix = b'--test\r\nContent-Disposition: form-data; name="files"; filename="a.md"\r\n\r\n'
    result = c.post(f"/api/conversations/{cid}/append-imports", content=prefix + b"first\r\n" + prefix + b"partial", headers=headers)
    assert result.status_code == 422 and result.json()["detail"]["code"] == "APPEND_INCOMPLETE_MULTIPART"
    with auth_middleware.SessionLocal() as db:
        assert db.query(ImportRecord).count() == 0


def test_organize_multiple_runs_preserves_exact_bookmark_position_and_version_history(paired, monkeypatch):
    c, _, _ = paired
    cid, ids = conversation(c, ["user", "user", "assistant", "assistant", "assistant", "user"], monkeypatch)
    with auth_middleware.SessionLocal() as db:
        last = db.get(Message, ids[4])
        original_version = last.current_version_id
        note = ConversationAnnotation(conversation_id=last.conversation_id, message_id=last.id, message_version_id=original_version,
            annotation_type="highlight", start_block_index=1, end_block_index=1, start_offset=0, end_offset=8, quote="Repeated")
        position = ReadingPosition(conversation_id=last.conversation_id, message_id=last.id, block_index=1, scroll_offset=6,
            anchor_data={"version_id": str(original_version), "position_mode": "block-relative-v2", "block_offset": 6})
        db.add_all([note, position])
        db.commit()
        note_id, position_id = note.id, position.id
    url = f"/api/conversations/{cid}/organize"
    plan = c.get(url).json()
    assert (plan["groups"], plan["absorbed"]) == (2, 3)
    initial_revision = c.get(f"/api/conversations/{cid}").json()["offline_revision"]
    first = c.post(url, json={"edition": plan["edition"]})
    assert first.status_code == 200, first.text
    assert first.json()["conversation_revision"] == c.get(f"/api/conversations/{cid}").json()["offline_revision"] > initial_revision
    assert first.json()["survivor_message_id"] is None
    assert first.json()["replacements"] == {str(ids[1]): str(ids[0]), str(ids[3]): str(ids[2]), str(ids[4]): str(ids[2])}
    assert c.post(url, json={"edition": plan["edition"]}).json() == first.json()
    assert c.get(url).json()["groups"] == 0
    with auth_middleware.SessionLocal() as db:
        assert list(db.scalars(select(Message.id).where(Message.conversation_id == uuid.UUID(cid),
            Message.is_deleted.is_(False)).order_by(Message.order_key))) == [ids[0], ids[2], ids[5]]
        survivor = db.get(Message, ids[2])
        version = db.get(MessageVersion, survivor.current_version_id)
        assert version.display_text == "\n\n".join(f"Paragraph {i}\n\nRepeated text." for i in [2, 3, 4])
        assert db.get(MessageVersion, original_version).display_text == "Paragraph 4\n\nRepeated text."
        note = db.get(ConversationAnnotation, note_id)
        position = db.get(ReadingPosition, position_id)
        assert (note.message_id, note.start_block_index, note.anchor_status) == (ids[2], 5, "remapped")
        assert (position.message_id, position.block_index, position.scroll_offset) == (ids[2], 5, 6)
        assert position.anchor_data == {"version_id": str(version.id), "locator_version": 2, "position_mode": "block-relative-v2", "block_offset": 6}
        assert db.query(BackgroundJob).filter_by(job_type="conversation_derived_rebuild").count() == 1


def test_organize_rejects_changed_plan_and_preserves_partial_live_share(paired, monkeypatch):
    from app.models.share import Share
    c, _, _ = paired
    cid, ids = conversation(c, ["user", "user", "user", "assistant"], monkeypatch)
    url = f"/api/conversations/{cid}/organize"
    old = c.get(url).json()
    with auth_middleware.SessionLocal() as db:
        db.add(Share(conversation_id=uuid.UUID(cid), token_hash=uuid.uuid4().hex, token_prefix="sample", scope="selected_messages",
                     selected_message_ids=[str(ids[0])]))
        together = Share(conversation_id=uuid.UUID(cid), token_hash=uuid.uuid4().hex, token_prefix="sample", scope="selected_messages",
                         selected_message_ids=[str(ids[2]), str(ids[1]), str(ids[3])])
        db.add(together)
        db.commit()
        together_id = together.id
    assert c.post(url, json={"edition": old["edition"]}).status_code == 409
    plan = c.get(url).json()
    assert (plan["groups"], plan["absorbed"], plan["protected_boundaries"]) == (1, 1, 1)
    receipt = c.post(url, json={"edition": plan["edition"]}).json()
    assert receipt["replacements"] == {str(ids[2]): str(ids[1])} and receipt["survivor_message_id"] == str(ids[1])
    assert receipt["conversation_revision"] == c.get(f"/api/conversations/{cid}").json()["offline_revision"]
    with auth_middleware.SessionLocal() as db:
        assert db.get(Share, together_id).selected_message_ids == [str(ids[1]), str(ids[3])]
        assert db.get(MessageVersion, db.get(Message, ids[0]).current_version_id).display_text == "Paragraph 0\n\nRepeated text."
    assert c.get(f"/api/conversations/{uuid.uuid4()}/organize").status_code == 404
