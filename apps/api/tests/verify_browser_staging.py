"""Explicit hosted integration of the ZIP produced by reader-staging-check.cjs."""
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import time
import uuid

from sqlalchemy import select
from sqlalchemy.engine import make_url

from app.core import memory
from app.core.config import get_settings
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.reader_extension import ExtensionDevice
from app.services import uploads
from app.services.adaptive_import.bounded_io import file_hash
from app.services.assets.asset_store import get_asset_store
from app.services.extension_transfer import CHUNK_BYTES
from app.services.search.projection_check import inspect_projection
from test_reader_extension import CLIENT, EXT, commit, drive_analysis
from verify_search_projection import auth_client, isolated_schema, paired, pg_client, projection_client  # noqa: F401


def setup_module():
    # Check before any database fixture can create the isolated database.
    assert os.environ["GITHUB_ACTIONS"] == "true" and os.environ["STAGING_HOST"] == "github-hosted"
    assert os.environ["APP_ENV"] == "test" and os.environ["SETTINGS_POSTGRES_INTEGRATION"] == "1"
    url = make_url(os.environ["DATABASE_URL"])
    assert (url.host, url.port, url.database) == ("127.0.0.1", 5432, "chat_reader")


def large_digest():
    digest = hashlib.sha256()
    zeros = bytes(262144 - 4)
    for index in range(16384):
        digest.update(index.to_bytes(4, "little"))
        digest.update(zeros)
    digest.update(bytes([91]) * 37)
    return digest.hexdigest()


class StagingDevice:
    """Use the real rotating grant throughout long transfers and worker runs."""

    def __init__(self, paired):
        self.http, self.headers, self.grant = paired
        self.renew_at = time.monotonic() + self.grant["expires_in"] - 15
        self.rotations = 0

    def renew(self):
        previous = self.grant
        start = time.monotonic()
        reply = self.http.post(f"{EXT}/token", headers={"Origin": self.headers["Origin"]},
                               json={"client": CLIENT, "refresh": previous["refresh_token"]})
        assert reply.status_code == 200
        grant = reply.json()
        assert (grant["device_id"], grant["user_id"]) == (previous["device_id"], previous["user_id"])
        assert grant["expires_in"] == previous["expires_in"] == 600
        if any(grant[name] == previous[name] for name in ("access_token", "refresh_token")):
            raise AssertionError("The device grant was not rotated")
        self.grant = grant
        self.headers["Authorization"] = "Bearer " + grant["access_token"]
        self.renew_at = start + grant["expires_in"] - 15
        self.rotations += 1

    def post(self, path, *, headers, **kwargs):
        assert path.startswith(EXT + "/") and headers is self.headers
        if time.monotonic() >= self.renew_at:
            self.renew()
        # Never replay a write, even on a lost response or a 401.
        return self.http.post(path, headers=headers, **kwargs)

    def get(self, path, *, headers):
        assert path.startswith(EXT + "/") and headers is self.headers
        if time.monotonic() >= self.renew_at:
            self.renew()
        reply = self.http.get(path, headers=headers)
        if reply.status_code == 401:
            self.renew()
            reply = self.http.get(path, headers=headers)
        assert reply.status_code == 200
        return reply


def test_long_transfer_device_recovers_an_expired_read_and_rejects_old_access(projection_client, paired):
    device = StagingDevice(paired)
    previous = device.headers.copy()
    _, factory = projection_client
    with factory() as db:
        row = db.get(ExtensionDevice, uuid.UUID(device.grant["device_id"]))
        row.access_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    path = f"{EXT}/capabilities"
    assert device.http.get(path, headers=previous).status_code == 401
    assert device.get(path, headers=device.headers).status_code == 200
    assert device.rotations == 1
    assert device.http.get(path, headers=previous).status_code == 401
    device.renew_at = 0
    assert device.get(path, headers=device.headers).status_code == 200
    assert device.rotations == 2


def test_browser_package_round_trip(projection_client, paired, monkeypatch):
    client = StagingDevice(paired)
    headers = client.headers
    _, factory = projection_client
    # The general pairing fixture supplies a simulated memory value.
    monkeypatch.setattr(uploads, "available_memory_bytes", memory.available_memory_bytes)
    root = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    path = Path(os.environ["READER_STAGING_FILE"]).resolve(strict=True)
    assert path.relative_to(root).parts[0].startswith("reader-staging-")
    assert path.is_file() and path.stat().st_size > 2**32
    started = time.perf_counter()

    def mark(phase, **counts):
        event = dict(phase=phase, seconds=round(time.perf_counter() - started, 3), **counts)
        with (root / "reader-staging-api.jsonl").open("a", encoding="utf8") as stream:
            print(json.dumps(event), file=stream)

    binding = {"size": path.stat().st_size, "sha256": file_hash(path)}
    assert binding["sha256"] == os.environ["READER_STAGING_DIGEST"]
    mark("verified_source", **binding)
    # The account has capacity. Legacy per-operation settings must not block it.
    response = client.http.put("/api/admin/features", json=dict(
        storage_quota_enabled=True, maximum_storage_bytes=5 * 1024**3,
        maximum_import_files=1, maximum_import_size_mb=1, maximum_plugin_size_mb=1,
        maximum_attachment_size_mb=1, maximum_bundle_entries=1,
        maximum_canonical_messages=1, maximum_markdown_message_mb=1,
    ))
    assert response.status_code == 200
    route = f"{EXT}/transfers/{uuid.uuid4()}"
    begin = client.post(route, headers=headers, json=binding)
    assert begin.status_code == 200 and begin.json()["offset"] == 0
    assert begin.json()["chunk_bytes"] == CHUNK_BYTES
    offset = chunks = 0
    with path.open("rb") as stream:
        while block := stream.read(CHUNK_BYTES):
            reply = client.post(
                route + "/chunks", headers=headers,
                data={"offset": str(offset), "sha256": hashlib.sha256(block).hexdigest()},
                files={"chunk": ("chunk", block, "application/octet-stream")},
            )
            assert reply.status_code == 200
            offset += len(block)
            chunks += 1
            assert reply.json()["offset"] == offset
            if chunks == 1 or chunks % 256 == 0 or offset == binding["size"]:
                receipt = client.post(route, headers=headers, json=binding)
                assert receipt.status_code == 200 and receipt.json()["offset"] == offset
                mark("upload", chunks=chunks, offset=offset)
    assert offset == binding["size"]
    finished = client.post(route + "/finish", headers=headers)
    assert finished.status_code == 200
    import_id = finished.json()["id"]
    repeated = client.post(route + "/finish", headers=headers)
    assert repeated.status_code == 200 and repeated.json()["id"] == import_id
    mark("sealed")
    drive_analysis()
    status = client.get(f"{EXT}/imports/{import_id}", headers=headers).json()
    mark("analysis", state=status["status"], failure=(status.get("failure") or {}).get("code"))
    assert status["failure"] is None and status["review"]
    cid = uuid.UUID(commit(client, headers, import_id, status["review"]))
    mark("committed", grant_rotations=client.rotations)
    with factory() as db:
        assert db.query(Conversation).count() == 1
        conversation = db.get(Conversation, cid)
        assert (conversation.message_count, conversation.turn_count) == (30000, 15000)
        for model in (Attachment, AssetObject, MessageVersionAttachment):
            assert db.query(model).count() == 15000
        store = get_asset_store()
        statement = (
            select(Message.role, Message.turn_index, MessageVersion.display_text, Attachment.id,
                   Attachment.status, AssetObject.sha256, AssetObject.byte_size, AssetObject.storage_key)
            .join_from(Message, MessageVersion, MessageVersion.id == Message.current_version_id)
            .outerjoin(MessageVersionAttachment, MessageVersionAttachment.message_version_id == MessageVersion.id)
            .outerjoin(Attachment, Attachment.id == MessageVersionAttachment.attachment_id)
            .outerjoin(AssetObject, AssetObject.id == Attachment.asset_object_id)
            .where(Message.conversation_id == cid).order_by(Message.order_key).execution_options(yield_per=100)
        )
        count = 0
        for role, turn, body, aid, state, digest, size, key in db.execute(statement):
            i = count // 2
            assert turn == i and role == ("assistant" if count % 2 else "user")
            if count % 2:
                assert body == f"message-assistant-{i}" and aid is None
            else:
                assert state == "available" and body == f"message-user-{i} [asset](cr-asset://{aid})"
                expected = f"asset-{i}".encode()
                assert size == (len(expected) if i else 2**32 + 37)
                assert file_hash(store.resolve_key(key)) == digest
                assert digest == (hashlib.sha256(expected).hexdigest() if i else large_digest())
            count += 1
        assert count == 30000
        mark("canonical", messages=count, turns=15000, attachments=15000)
        assert not inspect_projection(db, cid, deep=True).counts
    assert not (Path(get_settings().import_storage_dir) / import_id).exists()
    mark("verified")
