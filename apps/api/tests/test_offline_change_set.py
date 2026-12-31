"""Synthetic, owner-scoped offline updates across real edit and worker commits."""
import base64
import hashlib
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.core import auth_middleware
from app.models.background_job import BackgroundJob
from app.models.message import Message, STANDALONE_ANSWER
from app.models.offline_package_artifact import OfflinePackageArtifact
from app.services import background_jobs
from app.services.editing.message_edit_service import edit_message
from app.services.offline_changes import _file
from app.services.search.projection_check import inspect_projection
from app.services.search.search_indexer import rebuild_search_and_toc_for_conversation
from test_archive_entry_roundtrip import (  # noqa: F401
    FILE, ROWS, _complete, _download, _queue_download, auth_client, commit, isolated_schema,
    paired, pg_client, sqlite_client, submit, target,
)
from test_edit_copy_integrity import _drain, _insert, _readers, _turn
from test_selective_append import contents


STORES = ("messages", "headings", "search_documents", "attachments", "annotations")


def _inventory(c, previous, *, files=True):
    hashes = {}
    for kind in STORES:
        for row in previous[kind]:
            content = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            hashes[hashlib.sha256((kind + "\n" + content).encode()).digest()] = kind, row
    assets = sorted({bytes.fromhex(row["sha256"]) for row in previous["attachments"]
                     if files and row["content_path"]})
    base = dict(version=1, account_id=c.get("/api/auth/session").json()["user_id"],
                conversation_id=previous["id"], generation="7" * 64, revision=previous["offline_revision"],
                rows=base64.b64encode(b"".join(sorted(hashes))).decode(),
                assets=base64.b64encode(b"".join(assets)).decode())
    return base, [hashes[key] for key in sorted(hashes)]


def _change(c, previous, *, files=True, mode="all"):
    cid = previous["id"]
    base, rows = _inventory(c, previous, files=files)
    body = dict(scope="conversation", conversation_id=cid, include_assets=mode, change_base=base,
                known_revisions={cid: previous["offline_revision"]})
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    uri = "/api/offline/packages"
    queued = c.post(uri, json=body, headers=headers)
    assert queued.status_code == 202
    jid = queued.json()["job_id"]
    assert c.post(uri, json=body, headers=headers).json()["job_id"] == jid
    different = {**body, "change_base": {**base, "generation": "8" * 64}}
    assert c.post(uri, json=different, headers=headers).status_code == 409
    with auth_middleware.SessionLocal() as db:
        payload = db.get(BackgroundJob, uuid.UUID(jid)).payload
        assert base["rows"] not in str(payload)
        staged = _file(uuid.UUID(jid), uuid.UUID(payload["package_id"]))
        assert staged.stat().st_size == 32 * (len(rows) + payload["change_base"]["assets"])
    task = _complete(c, jid)
    assert not staged.exists()
    assert c.post(uri, json=body, headers=headers).json()["job_id"] == jid
    assert not staged.exists()
    data = c.get(task["download_url"]).content
    assert hashlib.sha256(data).hexdigest() == task["sha256"]
    with ZipFile(io.BytesIO(data)) as archive:
        assert archive.testzip() is None
        decoded = json.loads(archive.read("package.json"))
        assert decoded["version"] == 4 and decoded["update_mode"] == "record-delta"
        saved, = decoded["conversations"]
        manifest = decoded["changes"]
        assert manifest["account_id"] == base["account_id"] and manifest["conversation_id"] == cid
        assert manifest["target_revision"] == saved["offline_revision"]
        assert manifest["base"] == payload["change_base"]
        mask = base64.b64decode(manifest["kept"], validate=True)
        assert len(mask) == (len(rows) + 7) // 8
        actual = {kind: list(saved[kind]) for kind in STORES}
        for index, (kind, row) in enumerate(rows):
            if mask[index // 8] & (1 << (index % 8)):
                actual[kind].append(row)
        files = [archive.read(n) for n in archive.namelist() if n != "package.json"]
    complete = _snapshot(c, cid) if mode == "all" else None
    for kind in STORES:
        assert len(actual[kind]) == manifest["counts"][kind] == len({row["id"] for row in actual[kind]})
        if complete:
            assert sorted(actual[kind], key=lambda r: r["id"]) == sorted(complete[kind], key=lambda r: r["id"])
    return saved, files, complete


def _snapshot(c, cid):
    with ZipFile(io.BytesIO(_download(c, cid, "offline"))) as archive:
        conversation, = json.loads(archive.read("package.json"))["conversations"]
        return conversation


def _claim(kind):
    with auth_middleware.SessionLocal() as db:
        jid = background_jobs.claim_next_job(db, job_type=kind)
        assert jid
        db.commit()
        return jid


def _run(jid):
    background_jobs.process_background_job(jid, session_factory=auth_middleware.SessionLocal)


def test_superseded_download_reclaimed_on_release_and_expiry(paired, monkeypatch):
    from app.services import offline_download as downloads
    from app.services.worker_maintenance import run_worker_maintenance

    c, _, _ = paired
    cid = target(c)
    factory = auth_middleware.SessionLocal
    assert c.post("/api/offline/packages", json={"scope": "all"}).status_code == 422

    def generate():
        job, *_ = _queue_download(c, cid, "offline")
        _complete(c, job)
        with factory() as db:
            row = db.query(OfflinePackageArtifact).filter_by(job_id=uuid.UUID(job)).one()
            assert row.conversation_count == 1 and str(row.scope_id) == cid
            path = Path(row.storage_uri)
            assert path.is_file() and path.stat().st_size == row.byte_size
            return row.id, path, row.byte_size

    first, original, original_size = generate()
    root = original.parent
    with factory() as db:
        lease = downloads.acquire_offline_download(db, str(original))
        db.commit()
    second, current, size = generate()
    assert current != original and original.stat().st_size == original_size
    assert c.get(f"/api/offline/packages/{first}/download").status_code == 404
    assert downloads.reclaim_expired_offline_packages(factory, root, superseded_ids=[first])["deferred"] == 1
    downloads.release_offline_download(factory, str(original), lease)
    run_worker_maintenance(factory, root.parent / "exports", start_lane=4, should_continue=lambda: True)
    assert not original.exists() and current.stat().st_size == size
    with factory() as db:
        assert db.get(OfflinePackageArtifact, first) is None
        created = db.get(OfflinePackageArtifact, second).created_at
        start = downloads._as_utc(created)
        lease = downloads.acquire_offline_download(db, str(current), now=start + timedelta(seconds=100))
        db.commit()
    monkeypatch.setattr(downloads, "_now", lambda: start + timedelta(seconds=179))
    assert downloads.renew_offline_download(factory, str(current), lease)
    # Lose the response process without releasing the renewed lease.
    for elapsed in (180, 268.999):
        assert downloads.reclaim_expired_offline_packages(
            factory, root, now=start + timedelta(seconds=elapsed))["reclaimed"] == 0
        assert current.stat().st_size == size
    assert downloads.reclaim_expired_offline_packages(
        factory, root, now=start + timedelta(seconds=269)) == dict(reclaimed=1, bytes=size, deferred=0, failed=0)
    assert not current.exists()
    third, last, size = generate()
    with factory() as db:
        start = downloads._as_utc(db.get(OfflinePackageArtifact, third).created_at)
    assert downloads.reclaim_expired_offline_packages(
        factory, root, now=start + timedelta(seconds=179.999))["reclaimed"] == 0
    assert last.stat().st_size == size
    assert downloads.reclaim_expired_offline_packages(
        factory, root, now=start + timedelta(seconds=180))["bytes"] == size
    assert not list(root.glob("*.crpkg"))


def _stage_change(c):
    cid = target(c)
    base, _ = _inventory(c, _snapshot(c, cid))
    body = dict(scope="conversation", conversation_id=cid, change_base=base)

    def stage():
        admitted = c.post("/api/offline/packages", json=body)
        assert admitted.status_code == 202
        jid = uuid.UUID(admitted.json()["job_id"])
        path = _file(jid, uuid.UUID(admitted.json()["package_id"]))
        assert path.stat().st_size > 0
        return jid, path

    return stage


def test_regular_maintenance_releases_only_owned_terminal_inventories(paired, monkeypatch):
    from app.services.worker_maintenance import run_worker_maintenance
    from app.services.offline_download import acquire_offline_download, release_offline_download

    c, _, _ = paired
    stage = _stage_change(c)
    active_id, active = stage()
    cancelled_id, cancelled = stage()
    failed_id, failed = stage()
    foreign = _file(cancelled_id, uuid.uuid4())
    foreign.write_bytes(b"not the admitted package")
    factory = auth_middleware.SessionLocal

    def maintenance():
        run_worker_maintenance(factory, active.parent.parent / "exports", start_lane=4, should_continue=lambda: True)

    with factory() as db:
        lease = acquire_offline_download(db, str(cancelled))
        failure = db.get(BackgroundJob, failed_id)
        failure.status = "failed"
        failure.completed_at = datetime.now(timezone.utc) - timedelta(seconds=181)
        db.commit()
    assert c.post(f"/api/tasks/{cancelled_id}/cancel").json()["status"] == "cancelled"
    assert _claim("offline_package") == active_id
    with monkeypatch.context() as patch:
        original = Path.unlink

        def fail_once(path, *args, **kwargs):
            if path == failed:
                raise OSError("simulated busy file")
            return original(path, *args, **kwargs)

        patch.setattr(Path, "unlink", fail_once)
        maintenance()
        assert failed.exists() and cancelled.exists() and active.exists()
    maintenance()
    assert cancelled.exists() and active.exists() and not failed.exists()
    release_offline_download(factory, str(cancelled), lease)
    maintenance()
    assert not cancelled.exists() and active.exists() and foreign.read_bytes() == b"not the admitted package"
    assert c.post(f"/api/tasks/{failed_id}/retry").status_code == 409
    _run(active_id)
    assert c.get(f"/api/tasks/{active_id}").json()["status"] == "committed"
    assert not active.exists()


def test_inventory_rollback_retry_and_locked_cleanup(paired, monkeypatch):
    from app.services.offline_changes import ChangeRequest
    from app.services.offline_download import reclaim_change_inventories
    from app.services.offline_packages import OfflinePackageError

    c, _, _ = paired
    stage = _stage_change(c)
    factory = auth_middleware.SessionLocal
    staged = []
    write = ChangeRequest.stage

    def abort(self, db, job):
        write(self, db, job)
        staged.append(_file(job.id, uuid.UUID(job.payload["package_id"])))
        assert staged[-1].exists()
        raise OfflinePackageError("synthetic failure after writing inventory", 409)

    with monkeypatch.context() as patch:
        patch.setattr(ChangeRequest, "stage", abort)
        # Exercise the real request rollback, including the filesystem hook.
        cid = target(c)
        base, _ = _inventory(c, _snapshot(c, cid))
        response = c.post("/api/offline/packages", json=dict(
            scope="conversation", conversation_id=cid, change_base=base))
        assert response.status_code == 409
    assert len(staged) == 1 and not staged[0].exists()
    jid, path = stage()
    size, root = path.stat().st_size, path.parent
    now = datetime.now(timezone.utc)
    with factory() as db:
        job = db.get(BackgroundJob, jid)
        job.status = "failed"
        job.completed_at = now
        db.commit()
    assert reclaim_change_inventories(factory, root, now=now + timedelta(seconds=179.999))["reclaimed"] == 0
    assert path.stat().st_size == size
    # When a retry wins the lock, even a cleaner that observed the previous
    # failure as expired must leave the requeued input in place.
    with factory() as db:
        job = background_jobs.retry_background_job(db.get(BackgroundJob, jid))
        assert job.status == "queued"
        if db.get_bind().dialect.name == "postgresql":
            assert reclaim_change_inventories(factory, root, now=now + timedelta(seconds=180))["reclaimed"] == 0
        db.commit()
    assert reclaim_change_inventories(factory, root, now=now + timedelta(seconds=181))["reclaimed"] == 0
    assert path.stat().st_size == size
    with factory() as db:
        job = db.get(BackgroundJob, jid)
        job.status = "failed"
        job.completed_at = now
        db.commit()
    assert reclaim_change_inventories(factory, root, now=now + timedelta(seconds=180),
                                      should_continue=lambda: False)["reclaimed"] == 0
    assert path.stat().st_size == size
    assert reclaim_change_inventories(factory, root, now=now + timedelta(seconds=180))["bytes"] == size
    assert not path.exists()
    retry = c.post(f"/api/tasks/{jid}/retry")
    assert retry.status_code == 409 and retry.json()["detail"] == "OFFLINE_BASE_CHANGED"
    assert c.get(f"/api/tasks/{jid}").json()["status"] == "failed"


def test_unfinished_index_cannot_replace_an_offline_copy(paired, monkeypatch):
    c, _, _ = paired
    cid = target(c)
    previous = _snapshot(c, cid)
    with auth_middleware.SessionLocal() as db:
        first = db.query(OfflinePackageArtifact).one().id
    new = _insert(c, cid, previous["messages"][-1]["id"], ("user", "## New heading\n\nNew body"))[0]
    with auth_middleware.SessionLocal() as db:
        assert inspect_projection(db, uuid.UUID(cid)).counts["message.missing"] == 1

    def cannot_publish(reason):
        jid, *_ = _queue_download(c, cid, "offline")
        assert _claim("offline_package") == uuid.UUID(jid)
        _run(uuid.UUID(jid))
        task = c.get("/api/tasks/" + jid).json()
        assert task["status"] == "failed"
        assert task["error_message"] == reason
        with auth_middleware.SessionLocal() as db:
            row = db.query(OfflinePackageArtifact).one()
            assert row.id == first
            assert not db.get(BackgroundJob, row.job_id).result.get("offline_superseded")
            assert db.get(BackgroundJob, uuid.UUID(jid)).result["offline_failure"]["code"] == reason
        return uuid.UUID(jid)

    cannot_publish("OFFLINE_INDEX_PENDING")
    rebuild = _claim("conversation_derived_rebuild")
    cannot_publish("OFFLINE_INDEX_PENDING")

    def fail(*args, **kwargs):
        raise RuntimeError("Synthetic rebuild failure")

    with monkeypatch.context() as patch:
        patch.setattr(background_jobs, "rebuild_conversation_derived_data", fail)
        _run(rebuild)
    retry = cannot_publish("OFFLINE_INDEX_INCOMPLETE")
    # A later successful repair must suffice even with a historical failed job.
    with auth_middleware.SessionLocal() as db:
        assert db.get(BackgroundJob, rebuild).status == "failed"
        rebuild_search_and_toc_for_conversation(db, uuid.UUID(cid))
        background_jobs.retry_background_job(db.get(BackgroundJob, retry))
        db.commit()
    assert _claim("offline_package") == retry
    _run(retry)
    task = c.get(f"/api/tasks/{retry}").json()
    assert task["status"] == "committed"
    with ZipFile(io.BytesIO(c.get(task["result"]["download_url"]).content)) as archive:
        saved, = json.loads(archive.read("package.json"))["conversations"]
        assert saved["offline_revision"] > previous["offline_revision"]
        assert saved["messages"][-1]["id"] == new["id"]
        assert saved["headings"][-1]["message_id"] == new["id"]
        assert {r["document_type"] for r in saved["search_documents"] if r["message_id"] == new["id"]} >= {"heading", "message"}


@pytest.mark.parametrize("source", ["plugin", "six", "manual", "rollover"])
def test_tail_insert_preserves_valid_import_positions_and_turns(paired, source):
    c, h, _ = paired
    if source == "plugin":
        cid = commit(c, h, *submit(c, h, ROWS, file=FILE))
    else:
        cid = target(c)
    if source in {"six", "rollover"}:
        with auth_middleware.SessionLocal() as db:
            for i, row in enumerate(contents(cid), 1):
                db.get(Message, row.id).order_key = f"{i if source == 'six' else 999997 + i:06d}"
            db.flush()
            rebuild_search_and_toc_for_conversation(db, uuid.UUID(cid))
            db.commit()
    first = _snapshot(c, cid)
    prefix = first["messages"]
    last = prefix[-1]
    turn = last["turn_index"]
    more = _insert(c, cid, last["id"], ("assistant", "Extra answer"))[0]
    question = _insert(c, cid, more["id"], ("user", "## Next question"))[0]
    pair = _insert(c, cid, question["id"], ("user", "Third"), ("assistant", "## Third answer"))
    _drain(c)
    saved = _snapshot(c, cid)
    rows = saved["messages"]
    assert [m["id"] for m in rows] == [m["id"] for m in [*prefix, more, question, *pair]]
    if source != "rollover":
        assert rows[:-4] == prefix
    assert [m["turn_index"] for m in rows[-4:]] == [turn, turn + 1, turn + 2, turn + 2]
    assert saved["turn_count"] == first["turn_count"] + 2
    with auth_middleware.SessionLocal() as db:
        assert not inspect_projection(db, uuid.UUID(cid)).counts
    for url in _readers(c, cid):
        assert [m["id"] for m in _turn(c, url, pair[-1]["id"])["items"]] == [m["id"] for m in pair]
        assert _turn(c, url, more["id"])["items"][-1]["id"] == more["id"]
    middle = _insert(c, cid, question["id"], ("assistant", "Middle answer"))[0]
    _drain(c)
    assert [str(m.id) for m in contents(cid)] == [m["id"] for m in [*rows[:-2], middle, *pair]]
    with auth_middleware.SessionLocal() as db:
        assert not inspect_projection(db, uuid.UUID(cid)).counts


def test_verified_update_only_sends_changed_rows_and_missing_assets(paired):
    c, h, _ = paired
    cid = commit(c, h, *submit(c, h, ROWS, file=FILE))
    old = _snapshot(c, cid)
    unchanged, files, _ = _change(c, old)
    assert not files and all(not unchanged[k] for k in STORES)
    new = _insert(c, cid, old["messages"][-1]["id"], ("user", "离线增量核验"))[0]
    _drain(c)
    delta, files, updated = _change(c, old)
    assert not files and not delta["attachments"] and not delta["headings"]
    assert [m["id"] for m in delta["messages"]] == [new["id"]]
    assert {m["message_id"] for m in delta["search_documents"]} == {None, new["id"]}
    repaired, files, _ = _change(c, updated, files=False)
    assert files == [FILE] and len(repaired["attachments"]) == 1
    assert not any(repaired[k] for k in STORES if k != "attachments")
    small, files, _ = _change(c, updated, mode="small")
    assert not files and all(not small[k] for k in STORES)
    small, files, _ = _change(c, updated, files=False, mode="small")
    assert files == [FILE] and len(small["attachments"]) == 1
    without, files, _ = _change(c, updated, files=False, mode="none")
    assert not files and without["attachments"][0]["content_path"] is None
    with auth_middleware.SessionLocal() as db:
        edit_message(db, uuid.UUID(new["id"]), "Editable second version")
        db.commit()
    edited, files, updated = _change(c, updated)
    assert len(edited["messages"]) == 1 and not files
    last = updated["messages"][-1]["current_version"]
    with auth_middleware.SessionLocal() as db:
        edit_message(db, uuid.UUID(new["id"]), "## Replacement\n\n" + "文字" * 14000,
                     save_mode="replace_current", base_version_id=uuid.UUID(last["id"]),
                     base_content_hash=hashlib.sha256(last["display_text"].encode()).hexdigest())
        db.commit()
    replaced, files, current = _change(c, updated)
    assert not files and len(replaced["messages"]) == len(replaced["headings"]) == 1
    assert replaced["messages"][0]["current_version"]["id"] == last["id"]
    assert c.delete("/api/messages/" + new["id"]).status_code == 200
    _drain(c)
    removed, files, after = _change(c, current)
    assert not files and not any(m["id"] == new["id"] for m in after["messages"])
    assert not any(m["message_id"] == new["id"] for m in after["search_documents"])
    assert after["message_count"] == old["message_count"] == removed["message_count"]


def test_change_base_rejects_wrong_owner_receipt_and_damaged_stage(paired):
    from app.services.offline_download import reclaim_change_inventories

    c, _, _ = paired
    cid = target(c)
    old = _snapshot(c, cid)
    base, _ = _inventory(c, old)
    url = "/api/offline/packages"

    def admit(**edits):
        return c.post(url, json=dict(scope="conversation", conversation_id=cid, change_base={**base, **edits}))

    assert admit(account_id=str(uuid.uuid4())).status_code == 409
    assert admit(conversation_id=str(uuid.uuid4())).status_code == 422
    assert admit(revision=base["revision"] + 1).status_code == 409
    for rows in ("???", "AQ==", base64.b64encode(b"a" * 64).decode(), base64.b64encode(b"z" * 32 + b"a" * 32).decode()):
        assert admit(rows=rows).status_code == 409
    with auth_middleware.SessionLocal() as db:
        assert db.query(BackgroundJob).filter_by(job_type="offline_package").count() == 1
    for missing in (False, True):
        queued = admit().json()
        jid = uuid.UUID(queued["job_id"])
        path = _file(jid, uuid.UUID(queued["package_id"]))
        if missing:
            path.unlink()
        else:
            path.write_bytes(b"!" * path.stat().st_size)
        assert _claim("offline_package") == jid
        _run(jid)
        failed = c.get(f"/api/tasks/{jid}").json()
        assert failed["status"] == "failed" and failed["error_message"] == "OFFLINE_BASE_CHANGED"
        retry = c.post(f"/api/tasks/{jid}/retry")
        assert retry.status_code == 409 and retry.json()["detail"] == "OFFLINE_BASE_CHANGED"
        stats = reclaim_change_inventories(auth_middleware.SessionLocal, path.parent)
        assert stats["reclaimed"] == int(not missing) and not path.exists()
        with auth_middleware.SessionLocal() as db:
            assert db.query(OfflinePackageArtifact).count() == 1


def test_annotation_and_order_only_changes_reconcile_with_complete_snapshot(paired):
    c, _, _ = paired
    cid = target(c)
    first = _snapshot(c, cid)
    one = first["messages"][0]
    response = c.post(f"/api/conversations/{cid}/annotations", json={
        "message_id": one["id"], "message_version_id": one["current_version"]["id"],
        "annotation_type": "comment", "color": "blue", "quote": "First",
        "start_block_index": 0, "end_block_index": 0, "start_offset": 0, "end_offset": 5,
        "comment_markdown": "Synthetic note",
    })
    assert response.status_code == 201
    before, files, annotated = _change(c, first)
    assert not files and len(before["annotations"]) == 1
    # The first annotation can introduce an anchor version into its message.
    assert all(m["id"] == one["id"] for m in before["messages"])
    note = response.json()
    assert c.patch(f"/api/annotations/{note['id']}", json={
        "base_revision": note["revision"], "comment_markdown": "Changed note",
    }).status_code == 200
    changed, _, updated = _change(c, annotated)
    assert not changed["messages"] and len(changed["annotations"]) == 1
    assert changed["annotations"][0]["comment_markdown"] == "Changed note"
    _insert(c, cid, one["id"], ("user", "## Earlier title"), position="before")
    _drain(c)
    _, _, reordered = _change(c, updated)
    assert reordered["messages"][1]["id"] == one["id"]
    assert reordered["headings"][0]["message_id"] == reordered["messages"][0]["id"]
    assert reordered["annotations"][0]["message_id"] == one["id"]


def test_standalone_tail_answer_preserves_boundaries_for_reader_and_share(paired):
    c, _, _ = paired
    cid = target(c)
    previous = contents(cid)[-1]
    with auth_middleware.SessionLocal() as db:
        row = db.get(Message, previous.id)
        row.author_label = STANDALONE_ANSWER
        row.turn_index = 2
        db.commit()
    added = _insert(c, cid, previous.id, ("assistant", "Independent answer"))[0]
    _drain(c)
    for url in _readers(c, cid):
        assert [m["id"] for m in _turn(c, url, previous.id)["items"]] == [str(previous.id)]
        assert [m["id"] for m in _turn(c, url, added["id"])["items"]] == [added["id"]]
    snapshot = _snapshot(c, cid)
    assert [m["turn_index"] for m in snapshot["messages"]] == [1, 2, 3]
