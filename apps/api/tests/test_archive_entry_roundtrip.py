"""One synthetic account and one payload across device, web, append and download."""

import hashlib
import io
import json
import os
import uuid
import zipfile
from collections import Counter
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pytest
from sqlalchemy import event, insert, select

from app.core import auth_middleware, memory
from app.core.config import get_settings
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.export_artifact import ExportArtifact
from app.models.import_record import ImportRecord
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.offline_package_artifact import OfflinePackageArtifact
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.services import artifact_lifecycle, uploads
from app.services.assets.asset_store import get_asset_store
from app.services.assets.attachment_service import ArchiveLinks, authorized_export_links
from app.services.editing.attachment_integrity import audit_conversation_attachment_integrity
from app.services.search.projection_check import inspect_projection
from background_job_test_utils import process_queued_jobs
from test_adaptive_import_api import _create
from test_append_existing_conversation import ready
from test_auth import auth_client as sqlite_client  # noqa: F401
from test_context_package_import import _entries, _repack, _run_attempt
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_import_reentry import device_source
from test_reader_extension import EXT, commit, drive_analysis, package, paired, submit  # noqa: F401
from test_selective_append import endpoint, review, run, target
from test_selective_append_postgres import pg_client  # noqa: F401


ROWS = [
    ("user", "问题 Ω · 测试 01"),
    ("assistant", "## 标题\n\n[表格](assets/report.csv)\n\n再读 [第二次](assets/report.csv)"),
    ("user", "问题二"),
    ("assistant", "结论 $x^2$ 🪶"),
]
FILE = "城市,样本\n潮汐,2\n".encode()
BODY_BYTES = sum(len(body.replace("assets/report.csv", "cr-asset://" + "a" * 36).encode()) for _, body in ROWS)


@pytest.fixture
def auth_client(request, monkeypatch, tmp_path):
    monkeypatch.setenv("OFFLINE_STORAGE_DIR", str(tmp_path / "offline"))
    if os.environ.get("SETTINGS_POSTGRES_INTEGRATION") == "1":
        return request.getfixturevalue("pg_client")[0]
    return request.getfixturevalue("sqlite_client")


def _limit(c, n):
    result = c.put("/api/admin/features", json={
        "storage_quota_enabled": True, "maximum_storage_bytes": n, "maximum_canonical_messages": 1,
        "maximum_bundle_entries": 1, "maximum_bundle_objects": 1, "maximum_import_files": 1,
    })
    assert result.status_code == 200
    assert c.get("/api/auth/capabilities").json()["maximum_storage_bytes"] == n


def _used(c):
    return c.get("/api/me/storage?limit=0").json()["used_bytes"]


def _complete(c, job_id, status="committed"):
    process_queued_jobs(until_job_id=job_id)
    task = c.get(f"/api/tasks/{job_id}").json()
    assert task["status"] == status, (task["status"], task.get("error_message"))
    return task["result"]


def _queue_download(c, cid, fmt):
    url = f"/api/conversations/{cid}/exports?background=true"
    body = {"format": fmt, "continuation_policy": "raw_only"}
    if fmt == "offline":
        url, body = "/api/offline/packages", {"scope": "conversation", "conversation_id": cid, "include_assets": "all"}
    elif fmt == "personal":
        url, body = "/api/me/archive/exports", {}
    elif fmt == "system":
        url, body = "/api/system/archive/exports", {"include_archived": True}
    elif fmt == "attachment_zip":
        with auth_middleware.SessionLocal() as db:
            aid = db.query(Attachment).filter_by(conversation_id=uuid.UUID(cid)).one().id
        url, body = f"/api/conversations/{cid}/attachment-downloads", {"attachment_ids": [str(aid)]}
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    queued = c.post(url, json=body, headers=headers)
    assert queued.status_code == 202, (fmt, queued.status_code)
    return queued.json()["job_id"], url, body, headers


def _download(c, cid, fmt):
    job, url, body, headers = _queue_download(c, cid, fmt)
    result = _complete(c, job)
    assert c.post(url, json=body, headers=headers).json()["job_id"] == job
    response = c.get(result["download_url"])
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        assert bundle.testzip() is None
        assert len(bundle.namelist()) == len(set(bundle.namelist()))
    return response.content


def _counts():
    with auth_middleware.SessionLocal() as db:
        return tuple(db.query(table).count() for table in (
            Conversation, Message, MessageVersion, Attachment, AssetObject, MessageVersionAttachment,
        ))


def _verify_disk():
    with auth_middleware.SessionLocal() as db:
        store = get_asset_store()
        expected = {store.resolve_key(row.storage_key) for row in db.query(AssetObject)}
        assert {p for p in store.root.rglob("*") if p.is_file()} == expected
        return len(expected)


class Transfers:
    """Measure small, synthetic HTTP requests at the transport boundary."""

    def __init__(self, client):
        self.calls = Counter()
        self.files = []
        client.event_hooks["request"].append(self.measure)

    def measure(self, request):
        kind = request.headers.get("content-type", "")
        if kind.startswith("multipart/form-data"):
            header = f"Content-Type: {kind}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii")
            parts = BytesParser(policy=policy.default).parsebytes(header + request.read())
            files = [part.get_payload(decode=True) for part in parts.iter_parts() if part.get_filename()]
            assert len(files) == 1
            self.files.append((request.url.path, len(files[0]), hashlib.sha256(files[0]).digest()))
            category = "file"
        elif request.method == "GET":
            category = "get"
        elif request.url.path.endswith(("/commit", "/confirm", "/restores")):
            category = "confirm"
        elif request.url.path.endswith("/retry"):
            category = "retry"
        else:
            category = request.method
        self.calls[category] += 1

    def checkpoint(self, label, payload=None, *, url=None):
        if payload is None:
            assert not self.files
        else:
            assert len(self.files) == 1
            path, length, digest = self.files[0]
            assert url is None or path == url
            assert (length, digest) == (len(payload), hashlib.sha256(payload).digest())
        with auth_middleware.SessionLocal() as db:
            counters = [db.query(model).count() for model in (
                ImportRecord, BackgroundJob, ExportArtifact, OfflinePackageArtifact,
            )]
        print("route-check", label, json.dumps(dict(self.calls), sort_keys=True),
              len(payload) if payload else 0, _verify_disk(), counters, _counts())
        self.calls.clear()
        self.files.clear()


def _check(c, cid, *, offset=0):
    owner = c.get("/api/auth/session").json()["user_id"]
    with auth_middleware.SessionLocal() as db:
        conversation = db.get(Conversation, uuid.UUID(cid))
        assert str(conversation.owner_user_id) == owner and conversation.message_count == offset + len(ROWS)
        assert conversation.turn_count == (offset + len(ROWS)) // 2
        for entry in db.query(ProjectConversation).filter_by(conversation_id=conversation.id):
            assert str(db.get(Project, entry.project_id).owner_user_id) == owner
        rows = db.execute(select(Message.role, MessageVersion.id, MessageVersion.display_text).join(
            MessageVersion, MessageVersion.message_id == Message.id,
        ).where(Message.conversation_id == conversation.id, MessageVersion.id == Message.current_version_id)
            .order_by(Message.order_key)).all()
        if offset:
            assert [(r.role, r.display_text) for r in rows[:offset]] == [
                ("user", "First question"), ("assistant", "Original end"),
            ]
        rows = rows[offset:]
        file = db.query(Attachment).filter_by(conversation_id=conversation.id).one()
        assert [(role, text) for role, _, text in rows] == [
            (role, body.replace("assets/report.csv", f"cr-asset://{file.id}")) for role, body in ROWS
        ]
        links = db.query(MessageVersionAttachment).filter_by(attachment_id=file.id).order_by(
            MessageVersionAttachment.display_order).all()
        assert [link.message_version_id for link in links] == [rows[1].id, rows[1].id]
        assert links[0].display_order < links[1].display_order
        assert not audit_conversation_attachment_integrity(db, conversation.id)
        assert not inspect_projection(db, conversation.id).counts
        asset = db.query(AssetObject).one()
        assert file.asset_object_id == asset.id and asset.sha256 == hashlib.sha256(FILE).hexdigest()
        assert get_asset_store().resolve_key(asset.storage_key).read_bytes() == FILE
        assert c.get(f"/api/attachments/{file.id}/content").content == FILE
        return file.id


def _web(c, data, *, retry):
    before, counts = _used(c), _counts()
    preview = _create(c, [("portable.zip", data, "application/zip")])
    assert preview["can_import"] and preview["conversation_count"] == 1, preview["state"]
    iid = preview["import_id"]
    url = f"/api/imports/{iid}/commit"
    if retry:
        _limit(c, before + BODY_BYTES - 1)
    assert c.post(url, json={}).status_code == 202
    run(iid)
    if retry:
        _check_failure(c, iid, before, counts)
        _limit(c, before + BODY_BYTES)
        assert c.post(f"/api/tasks/{iid}/retry").json()["status"] == "queued"
        run(iid)
    result = c.post(url, json={})
    assert result.status_code == 200
    cid, = result.json()["conversation_ids"]
    assert c.post(url, json={}).json()["conversation_ids"] == [cid]
    assert not (Path(get_settings().import_storage_dir) / iid).exists()
    _check(c, cid)
    assert _used(c) == before + BODY_BYTES
    return cid


def _check_failure(c, iid, before, counts):
    task = c.get(f"/api/tasks/{iid}").json()
    assert task["status"] == "failed" and task["failure"]["code"] == "ACCOUNT_STORAGE_EXCEEDED"
    assert _counts() == counts and _used(c) == before
    assert _verify_disk() == counts[4]


def test_same_account_exact_quota_and_real_downloads(paired, monkeypatch):
    c, headers, _ = paired
    monkeypatch.setattr(uploads, "available_memory_bytes", memory.available_memory_bytes)
    payload = package(ROWS, file=FILE)
    transfers = Transfers(c)
    _limit(c, BODY_BYTES + len(FILE) - 1)
    iid, key = device_source(c, headers, excerpt=False, chunked=True, data=payload)
    path = f"{EXT}/imports/{iid}"
    for attempt in range(2):
        decision = c.get(path, headers=headers).json()["review"]
        assert decision["action"] == "new"
        confirm = {"receipt": decision["receipt"]}
        assert c.post(path + "/commit", headers=headers, json=confirm).status_code == 202
        run(iid)
        if not attempt:
            _check_failure(c, iid, 0, (0, 0, 0, 0, 0, 0))
            _limit(c, BODY_BYTES + len(FILE))
            assert c.post(path + "/retry", headers=headers).status_code == 202
            drive_analysis()
    result = c.get(path, headers=headers).json()
    assert result["status"] == "committed"
    cid = result["conversation_id"]
    assert c.post(path + "/commit", headers=headers, json=confirm).status_code == 200
    assert c.post(f"{EXT}/transfers/{key}/finish", headers=headers).json()["id"] == iid
    original = _check(c, cid)
    assert _used(c) == BODY_BYTES + len(FILE)
    transfers.checkpoint("device", payload, url=f"{EXT}/transfers/{key}/chunks")
    second = _web(c, payload, retry=True)
    assert cid != second and _check(c, second) != original
    transfers.checkpoint("web", payload, url="/api/adaptive-import/sessions")
    _limit(c, 0)
    destination = target(c)
    before, counts = _used(c), _counts()
    native, metadata = ready(c, destination, cid)
    body = {"target": destination, "edition": metadata["edition"], "volume": 0, "indexes": [0, 1, 2, 3]}
    for attempt in range(2):
        choice = review(c, native, body)
        assert choice["add"] == len(ROWS)
        confirm = {**body, "receipt": choice["receipt"]}
        assert c.post(endpoint(native, "confirm"), json=confirm).status_code == 202
        _limit(c, before + BODY_BYTES - 1 + attempt)
        run(native)
        if not attempt:
            _check_failure(c, native, before, counts)
            _limit(c, before + BODY_BYTES)
    assert c.post(endpoint(native, "confirm"), json=confirm).json()["result"]["added"] == len(ROWS)
    _check(c, destination, offset=2)
    assert _used(c) == before + BODY_BYTES
    transfers.checkpoint("native")
    with auth_middleware.SessionLocal() as db:
        assert db.query(ExportArtifact).count() == 0 and db.query(ImportRecord).count() == 3
        assert not db.get(ImportRecord, uuid.UUID(native)).artifacts

    sources = {cid: 0, second: 0, destination: 2}
    for fmt in ("context_package", "markdown_bundle", "canjson_bundle"):
        data = _download(c, cid, fmt)
        entries = _entries(data)
        assert list(entries.values()).count(FILE) == 1
        if fmt == "markdown_bundle":
            assert b"cr-asset://" not in entries["conversation.md"]
            assert entries["conversation.md"].count(b"attachments/report.csv") == 2
        else:
            manifest = json.loads(entries["manifest.json"])
            assert manifest["attachments"]["reference_count"] == 2
            assert manifest["scope"]["kind"] == "full_conversation"
            raw = json.loads(entries["conversation.canjsonl"].splitlines()[0])
            assert raw["package_id"] == manifest["package_id"]
            assert raw["selection"]["first_message_seq"] == 1
            assert raw["selection"]["last_message_seq"] == len(ROWS)
            assert raw["content"]["attachments"] == "metadata_and_objects"
        sources[_web(c, data, retry=True)] = 0
        transfers.checkpoint(fmt, data, url="/api/adaptive-import/sessions")
    assert len(sources) == 6 and _counts() == (6, 26, 26, 6, 1, 12)
    files = _entries(_download(c, cid, "offline"))
    local = json.loads(files["package.json"])
    row, = local["conversations"]
    file, = row["attachments"]
    assert row["id"] == cid and file["id"] == str(original) and local["version"] == 3
    assert files[file["content_path"]] == FILE and len(files) == 2
    assert [item["message_id"] for item in file["occurrences"]] == [row["messages"][1]["id"]] * 2
    assert [m["current_version"]["display_text"] for m in row["messages"]] == [
        text.replace("assets/report.csv", f"cr-asset://{original}") for _, text in ROWS
    ]
    transfers.checkpoint("offline")
    before, counts = _used(c), _counts()
    archive = _download(c, cid, "personal")
    assert list(_entries(archive).values()).count(FILE) == 1
    preview = c.post("/api/me/archive/previews", headers={"Idempotency-Key": str(uuid.uuid4())},
                     files={"file": ("personal.cr", archive, "application/octet-stream")})
    job = preview.json()["job_id"]
    summary = _complete(c, job)
    added = summary["storage_capacity"]["added_bytes"]
    assert added == before - len(FILE)
    _limit(c, before + added - 1)
    choice = {"preview_job_id": job, "content_digest": summary["content_digest"]}
    restore = c.post("/api/me/archive/restores", json=choice).json()["job_id"]
    _complete(c, restore, status="failed")
    assert _counts() == counts and _used(c) == before
    assert _verify_disk() == 1
    _limit(c, before + added)
    assert c.post(f"/api/tasks/{restore}/retry").status_code == 200
    restored = _complete(c, restore)
    assert len(restored["conversation_ids"]) == 6
    assert c.post("/api/me/archive/restores", json=choice).json()["job_id"] == restore
    for old, offset in sources.items():
        _check(c, old, offset=offset)
        new = str(uuid.uuid5(uuid.UUID(restored["restore_id"]), f"conversations:{old}"))
        assert new in restored["conversation_ids"]
        _check(c, new, offset=offset)
    assert _used(c) == before + added and _counts() == (12, 52, 52, 12, 1, 24)
    transfers.checkpoint("personal", archive, url="/api/me/archive/previews")


def _original(paired):
    c, headers, _ = paired
    _limit(c, 0)
    iid, decision = submit(c, headers, ROWS, file=FILE)
    return c, commit(c, headers, iid, decision)


def test_device_excerpt_and_system_archive_reuse_same_bytes_after_retry(paired):
    c, cid = _original(paired)
    _check(c, cid)
    transfers = Transfers(c)
    destination = target(c)
    payload = package(ROWS, partial=True, file=FILE)
    iid, _ = device_source(c, paired[1], excerpt=True, chunked=False, data=payload)
    state = c.get(f"/api/append-imports/{iid}").json()
    assert state["state"] == "READY"
    before, counts = _used(c), _counts()
    selection = {"target": destination, "edition": state["edition"], "volume": 0, "indexes": [0, 1, 2, 3]}
    for attempt in range(2):
        decision = review(c, iid, selection)
        assert decision["add"] == len(ROWS) and decision["partial"]
        body = {**selection, "allow_partial": True, "receipt": decision["receipt"]}
        assert c.post(endpoint(iid, "confirm"), json=body).status_code == 202
        if not attempt:
            _limit(c, before + BODY_BYTES - 1)
        run(iid)
        if not attempt:
            _check_failure(c, iid, before, counts)
            _limit(c, before + BODY_BYTES)
    assert c.post(endpoint(iid, "confirm"), json=body).json()["result"]["added"] == len(ROWS)
    assert _used(c) == before + BODY_BYTES
    _check(c, destination, offset=2)
    transfers.checkpoint("device_excerpt", payload, url=EXT + "/append-imports")

    archive = _download(c, cid, "system")
    assert list(_entries(archive).values()).count(FILE) == 1
    before, counts = _used(c), _counts()
    preview = c.post("/api/system/archive/previews", headers={"Idempotency-Key": str(uuid.uuid4())},
                     files={"file": ("system.cr", archive, "application/octet-stream")})
    job = preview.json()["job_id"]
    summary = _complete(c, job)
    review_url = f"/api/system/archive/previews/{job}/accounts"
    accounts = c.get(review_url).json()
    assert accounts["unresolved"] == 0
    root, = accounts["items"]
    assert root["decision"] == "ROOT"
    choice = {"preview_job_id": job, "content_digest": summary["content_digest"],
              "ownership_revision": accounts["revision"]}
    limit = 2 * before - len(FILE)
    _limit(c, limit - 1)
    url = "/api/system/archive/restores"
    restore = c.post(url, json=choice).json()["job_id"]
    _complete(c, restore, status="failed")
    assert c.get(f"/api/tasks/{restore}").json()["error_message"] == "ACCOUNT_STORAGE_EXCEEDED"
    assert _counts() == counts and _used(c) == before and _verify_disk() == 1
    _limit(c, limit)
    assert c.post(f"/api/tasks/{restore}/retry").status_code == 200
    restored = _complete(c, restore)
    assert c.post(url, json=choice).json()["job_id"] == restore
    assert restored["counts"]["conversations"] == 2
    assert _used(c) == limit and _counts() == (4, 20, 20, 4, 1, 8)
    with auth_middleware.SessionLocal() as db:
        copies = [(str(row.id), row.message_count) for row in db.query(Conversation)]
    assert sorted(count for _, count in copies) == [4, 4, 6, 6]
    for identity, count in copies:
        _check(c, identity, offset=count - len(ROWS))
    transfers.checkpoint("system", archive, url="/api/system/archive/previews")


def test_plain_and_batch_canjson_preserve_metadata_without_shipping_objects(paired):
    c, cid = _original(paired)
    other = _web(c, package(ROWS, file=FILE), retry=False)
    transfers = Transfers(c)
    expected = {k: str(_check(c, k)) for k in (cid, other)}
    base = f"/api/conversations/{cid}/exports"
    plain = c.get(base + "/markdown")
    assert plain.status_code == 200 and all(text in plain.text for _, text in (ROWS[0], *ROWS[2:]))
    assert "## 标题" in plain.text and FILE not in plain.content

    def check_canjson(data, source):
        records = list(map(json.loads, data.splitlines()))
        header = records[0]
        assert header["conversation"]["id"] == source
        assert "package_id" not in header and header["content"]["attachments"] == "metadata_only"
        messages = [r for r in records if r["record_type"] == "message"]
        assert [(row["role"], row["current_version"]["content_markdown"]) for row in messages] == [
            (role, text.replace("assets/report.csv", f"cr-asset://{expected[source]}")) for role, text in ROWS
        ]
        link, = [r for r in records if r["record_type"] == "attachment"]
        assert link["id"] == expected[source] and not link.get("object")
        assert link["asset_object"]["sha256"] == hashlib.sha256(FILE).hexdigest()
        assert [r["attachment_id"] for r in records if r["record_type"] == "attachment_ref"] == [link["id"]] * 2

    direct = c.get(base + "/canjson")
    assert direct.status_code == 200
    check_canjson(direct.content, cid)
    assert list(_entries(_download(c, cid, "attachment_zip")).values()) == [FILE]
    transfers.checkpoint("direct")
    url = "/api/conversations/batch-export"
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    body = {"conversation_ids": list(expected)}
    job = c.post(url, headers=headers, json=body).json()["job_id"]
    result = _complete(c, job)
    assert c.post(url, headers=headers, json=body).json()["job_id"] == job
    response = c.get(result["download_url"])
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        assert bundle.testzip() is None
        for filename, key in zip(bundle.namelist(), expected, strict=True):
            check_canjson(bundle.read(filename), key)
    transfers.checkpoint("batch")


@pytest.mark.parametrize("bounded", [False, True], ids=["materialized", "indexed"])
def test_attachment_bundle_old_writer_shape_requires_exact_raw_selection(paired, monkeypatch, bounded):
    c, cid = _original(paired)
    monkeypatch.setenv("IMPORT_BOUNDED_ZIP_ENABLED", str(bounded).lower())
    get_settings.cache_clear()
    data = _download(c, cid, "canjson_bundle")
    _web(c, data, retry=False)
    entries = _entries(data)
    manifest = json.loads(entries["manifest.json"])
    records = [json.loads(line) for line in entries["conversation.canjsonl"].splitlines()]
    # Previous attachment writer had neither the Context identity nor the
    # offline marker. Its Raw header mislabeled the included objects.
    del manifest["scope"], manifest["package_id"], manifest["attachments"]["policy"]
    header = records[0]
    del header["package_id"], header["conversation_revision"]
    del header["selection"]["first_message_seq"], header["selection"]["last_message_seq"]
    header["content"]["attachments"] = "metadata_only"

    def repack():
        entries["manifest.json"] = json.dumps(manifest).encode()
        entries["conversation.canjsonl"] = b"".join(json.dumps(record).encode() + b"\n" for record in records)
        return _repack(entries)

    _web(c, repack(), retry=False)
    counts = _counts()
    for case in ("subset", "conflicting_offline", "sequence", "digest", "unknown", "explicit_legacy"):
        with monkeypatch.context() as patch:
            if case == "subset":
                patch.setitem(header["selection"], "scope", "selected_messages")
            elif case == "conflicting_offline":
                patch.setitem(header, "extensions", {"chat_reader_offline_snapshot": {"version": 1}})
            elif case == "sequence":
                patch.setitem(next(row for row in records if row.get("seq") == 1), "seq", 9)
            elif case == "unknown":
                patch.delitem(manifest["attachments"], "total_available_bytes")
            elif case == "explicit_legacy":
                patch.setitem(manifest, "scope", {"kind": "legacy_attachment_bundle", "first_message_seq": 1,
                                                  "last_message_seq": len(ROWS)})
            payload = repack()
            if case == "digest":
                damaged = _entries(payload)
                damaged[next(path for path in damaged if path.startswith("assets/objects/"))] = b"x" * len(FILE)
                payload = _repack(damaged, rehash=False)
            session, _ = _run_attempt(c, payload)
            assert session["state"] != "READY" and not session["can_import"], case
            assert _counts() == counts


@pytest.mark.parametrize("issue", ["link_blocked", "object_quarantined", "removed_storage", "pending"])
def test_unavailable_object_is_absent_from_every_download(paired, issue):
    c, cid = _original(paired)
    with auth_middleware.SessionLocal() as db:
        row = db.query(Attachment).one()
        if issue == "link_blocked":
            row.scan_status = "blocked"
        elif issue == "object_quarantined":
            row.asset_object.status = "quarantined"
        elif issue == "pending":
            row.asset_object.scan_status = "pending"
        else:
            row.asset_object.storage_deleted_at = row.created_at
        db.commit()
        assert get_asset_store().resolve_key(row.asset_object.storage_key).read_bytes() == FILE
    leaked = []
    for fmt in ("canjson_bundle", "context_package", "markdown_bundle", "offline", "personal", "system"):
        entries = _entries(_download(c, cid, fmt))
        if FILE in entries.values():
            leaked.append(fmt)
            continue
        if fmt == "offline":
            link, = json.loads(entries["package.json"])["conversations"][0]["attachments"]
            assert not link["downloadable"] and not link["content_path"]
        elif fmt in ("canjson_bundle", "context_package"):
            assert json.loads(entries["manifest.json"])["asset_completeness"] == "partial"
        elif fmt in ("personal", "system"):
            assert not json.loads(entries["manifest.json"])["assets"]["complete"]
    assert not leaked, leaked


def test_deduplicated_object_cannot_reauthorize_blocked_sibling_on_restore(paired):
    c, cid = _original(paired)
    other = _web(c, package(ROWS, file=FILE), retry=False)
    with auth_middleware.SessionLocal() as db:
        denied = db.query(Attachment).filter_by(conversation_id=uuid.UUID(cid)).one()
        allowed = db.query(Attachment).filter_by(conversation_id=uuid.UUID(other)).one()
        assert denied.asset_object_id == allowed.asset_object_id
        denied.scan_status = "blocked"
        db.commit()
        denied_id, allowed_id = str(denied.id), str(allowed.id)
    assert c.get(f"/api/attachments/{denied_id}/content").status_code == 423
    assert c.get(f"/api/attachments/{allowed_id}/content").content == FILE
    for fmt in ("system", "personal"):
        archive = _download(c, cid, fmt)
        entries = _entries(archive)
        assert list(entries.values()).count(FILE) == 1
        assert json.loads(entries["manifest.json"])["assets"]["missing_attachments"] == 1
        links = {item["id"]: item for item in map(json.loads, entries["data/attachments.jsonl"].splitlines())}
        assert links[denied_id]["asset_object_id"] is None and links[allowed_id]["asset_object_id"]
    preview = c.post("/api/me/archive/previews", headers={"Idempotency-Key": str(uuid.uuid4())},
                     files={"file": ("personal.cr", archive, "application/octet-stream")})
    job = preview.json()["job_id"]
    summary = _complete(c, job)
    restore = c.post("/api/me/archive/restores", json={
        "preview_job_id": job, "content_digest": summary["content_digest"],
    }).json()["job_id"]
    restored = _complete(c, restore)
    with auth_middleware.SessionLocal() as db:
        key = uuid.UUID(restored["restore_id"])
        missing = db.get(Attachment, uuid.uuid5(key, f"attachments:{denied_id}"))
        assert missing.asset_object_id is None and missing.status == "missing"
        assert db.get(Attachment, uuid.uuid5(key, f"attachments:{allowed_id}")).asset_object_id is not None
        assert db.query(AssetObject).count() == 1


@pytest.mark.parametrize("scope", ["reference", "object"])
def test_revocation_during_zip_validation_never_publishes(paired, monkeypatch, scope):
    c, cid = _original(paired)
    previous = _download(c, cid, "offline")
    original = artifact_lifecycle._validate_zip
    model = Attachment if scope == "reference" else AssetObject
    with auth_middleware.SessionLocal() as db:
        status = db.query(model).one().scan_status
        old_id = db.query(OfflinePackageArtifact).one().id

    def change(value):
        with auth_middleware.SessionLocal() as db:
            db.query(model).one().scan_status = value
            db.commit()

    revoked = []

    def revoke(*args, **kwargs):
        result = original(*args, **kwargs)
        change("blocked")
        revoked.append(True)
        return result

    monkeypatch.setattr(artifact_lifecycle, "_validate_zip", revoke)
    leaked = []
    for fmt in ("attachment_zip", "markdown_bundle", "canjson_bundle", "context_package", "personal", "system", "offline"):
        change(status)
        job, *_ = _queue_download(c, cid, fmt)
        revoked.clear()
        process_queued_jobs(until_job_id=job)
        assert revoked == [True], fmt
        with auth_middleware.SessionLocal() as db:
            task = db.get(BackgroundJob, uuid.UUID(job))
            if task.status != "failed" or (task.result or {}).get("download_url"):
                leaked.append(fmt)
                continue
            assert not db.query(ExportArtifact).filter_by(job_id=task.id).count()
            assert not db.query(OfflinePackageArtifact).filter_by(job_id=task.id).count()
    assert not leaked, leaked
    with auth_middleware.SessionLocal() as db:
        old = db.query(OfflinePackageArtifact).one()
        assert old.id == old_id and Path(old.storage_uri).read_bytes() == previous
        assert not db.get(BackgroundJob, old.job_id).result.get("offline_superseded")
    assert not any(p.is_file() for p in Path(get_settings().export_storage_dir).rglob("*"))
    assert [p for p in Path(get_settings().offline_storage_dir).rglob("*") if p.is_file()] == [Path(old.storage_uri)]


def test_removed_sibling_without_history_does_not_inherit_archive_access(paired):
    c, cid = _original(paired)
    with auth_middleware.SessionLocal() as db:
        active = db.query(Attachment).one()
        stale = Attachment(conversation_id=active.conversation_id, asset_object_id=active.asset_object_id,
                           original_filename="removed.csv", display_name="removed.csv", scan_status="clean",
                           status="detached", deleted_at=active.created_at)
        db.add(stale)
        db.commit()
        inactive, valid = str(stale.id), str(active.id)
    for fmt in ("system", "personal"):
        entries = _entries(_download(c, cid, fmt))
        assert list(entries.values()).count(FILE) == 1
        links = {item["id"]: item for item in map(json.loads, entries["data/attachments.jsonl"].splitlines())}
        assert links[inactive]["asset_object_id"] is None and links[valid]["asset_object_id"]


def test_reference_publication_spills_and_rechecks_the_final_batch(paired, tmp_path):
    _, cid = _original(paired)
    directory = tmp_path / "proofs"
    directory.mkdir()
    links = ArchiveLinks(directory)
    total = 15_001
    try:
        with auth_middleware.SessionLocal() as db:
            oid = db.query(AssetObject).one().id
            for start in range(0, total, 200):
                db.execute(insert(Attachment.__table__), [
                    {"id": uuid.UUID(int=i + 1), "conversation_id": uuid.UUID(cid), "asset_object_id": oid,
                     "original_filename": f"{i}.csv", "display_name": f"{i}.csv", "scan_status": "clean"}
                    for i in range(start, min(total, start + 200))
                ])
            db.commit()
            for row in db.execute(select(Attachment.id, Attachment.conversation_id, Attachment.asset_object_id)
                                  .where(Attachment.id <= uuid.UUID(int=total)).order_by(Attachment.id)
                                  .execution_options(yield_per=200)):
                links.add(row)
            assert links.stream.tell() == 48 * total and links.stream._rolled
            engine = db.get_bind()
            queries = 0

            def count(_conn, _cursor, statement, *_):
                nonlocal queries
                if statement.lstrip().upper().startswith("SELECT"):
                    queries += 1

            event.listen(engine, "before_cursor_execute", count)
            try:
                assert authorized_export_links(db, links, historical=True)
                assert queries == 76
            finally:
                event.remove(engine, "before_cursor_execute", count)
            db.get(Attachment, uuid.UUID(int=total)).scan_status = "blocked"
            db.commit()
            assert not authorized_export_links(db, links, historical=True)
    finally:
        links.close()
    assert not list(directory.iterdir())
