"""Corrupt offline downloads must preserve the last published package."""
import hashlib
import io
import json
import uuid
from datetime import datetime, timezone
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest
from sqlalchemy import event, select

from app.core.config import get_settings
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.annotation import ConversationNotebook
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.offline_package_artifact import OfflinePackageArtifact
from app.models.render_block import RenderBlock
from app.models.source_message_ref import SourceMessageRef
from app.services import offline_packages
from app.services.background_jobs import queue_offline_package
from app.services.ownership import OwnershipScope
from test_attachment_bundle import bundle_state as _bundle_state, state as _state
from test_conversation_batch_export import run

bundle_state = _bundle_state
state = _state


def queue(info):
    with info['factory']() as db:
        job = queue_offline_package(db, scope='conversation', conversation_id=info['sources'][0],
            project_id=None, known_revisions={}, include_assets='all', idempotency_key=str(uuid.uuid4()),
            subject_key=str(info['owners'][0]), ownership_scope=OwnershipScope(info['owners'][0]))
        db.commit()
        return job.id


@pytest.mark.parametrize('damage', ['same_size', 'truncated', 'oversized', 'missing'])
def test_damaged_asset_cannot_replace_working_offline_package(bundle_state, tmp_path, monkeypatch, damage):
    info = bundle_state
    root = tmp_path / 'offline'
    monkeypatch.setenv('OFFLINE_STORAGE_DIR', str(root))
    get_settings.cache_clear()
    with info['factory']() as db:
        notebook = db.get(ConversationNotebook, info['notebook'])
        notebook.blocks = [{**block, 'id': str(uuid.uuid4())} for block in notebook.blocks]
        db.commit()
    first = queue(info)
    run(info['factory'], first)
    with info['factory']() as db:
        assert db.get(BackgroundJob, first).status == 'committed', db.get(BackgroundJob, first).error_message
        old = db.query(OfflinePackageArtifact).filter_by(job_id=first).one()
        old_id, old_path = old.id, Path(old.storage_uri)
        original = old_path.read_bytes()
    path = info['paths'][0]
    if damage == 'missing':
        path.unlink()
    else:
        path.write_bytes(b'X' * {'same_size': 128, 'truncated': 12, 'oversized': 256}[damage])
    second = queue(info)
    run(info['factory'], second)
    with info['factory']() as db:
        assert db.get(BackgroundJob, second).status == 'failed'
        assert db.get(BackgroundJob, second).error_message == (
            'OFFLINE_ASSET_IO' if damage == 'missing' else 'OFFLINE_ASSET_INTEGRITY'
        )
        assert db.get(OfflinePackageArtifact, old_id) is not None
        assert db.query(OfflinePackageArtifact).filter_by(job_id=second).count() == 0
    assert old_path.read_bytes() == original
    assert set(root.iterdir()) == {old_path}
    path.write_bytes(b'A' * 128)
    repaired = queue(info)
    run(info['factory'], repaired)
    with info['factory']() as db:
        assert db.get(BackgroundJob, repaired).status == 'committed'
        latest = db.query(OfflinePackageArtifact).filter_by(job_id=repaired).one()
        with ZipFile(latest.storage_uri) as archive:
            assert archive.read(f"assets/objects/{info['assets'][0]}") == b'A' * 128
        assert db.get(OfflinePackageArtifact, old_id) is None
    assert not old_path.exists()


def test_large_asset_copy_checks_cancellation_between_bounded_chunks(tmp_path, monkeypatch):
    from app.services.background_jobs import BackgroundJobCancelled
    source = tmp_path / 'synthetic-large'
    content = b'A' * (2 * 1024 * 1024)
    source.write_bytes(content)
    asset = SimpleNamespace(id=uuid.uuid4(), storage_key='synthetic-large',
        byte_size=len(content), sha256=hashlib.sha256(content).hexdigest())
    monkeypatch.setattr(offline_packages, 'get_asset_store', lambda: SimpleNamespace(resolve_key=lambda key: source))
    ticks = count()
    monkeypatch.setattr(offline_packages.time, 'monotonic', lambda: next(ticks))
    def cancel(*args):
        raise BackgroundJobCancelled()
    target = tmp_path / 'partial.zip'
    with ZipFile(target, 'w') as archive:
        with pytest.raises(BackgroundJobCancelled):
            offline_packages._write_verified_asset(archive, asset, cancel, 1, 1)
    with ZipFile(target) as archive:
        assert archive.getinfo(f'assets/objects/{asset.id}').file_size == 1024 * 1024
    assert source.read_bytes() == content


def test_compact_offline_writeback_spans_members_and_validation_opens_one_directory(tmp_path, monkeypatch):
    import os
    import zipfile
    from app.services import artifact_lifecycle
    from app.services.adaptive_import import bounded_io

    source, package = tmp_path / "source", tmp_path / "test.crpkg"
    original = os.urandom(286_332)
    source.write_bytes(original)
    asset = SimpleNamespace(storage_key="source", byte_size=len(original), sha256=hashlib.sha256(original).hexdigest())
    store = SimpleNamespace(resolve_key=lambda key: tmp_path / key)
    writes, reads = [], []
    release = bounded_io.release_file_cache

    def observe(handle, *, written=False):
        (writes if written else reads).append(handle.tell())
        release(handle, written=written)

    monkeypatch.setattr(bounded_io, "release_file_cache", observe)
    with ZipFile(package, "w", compression=ZIP_DEFLATED, allowZip64=True) as archive:
        archive.writestr("package.json", b"{}")
        window = offline_packages._CompactWriteback()
        for index in range(1, 35):
            asset.id = uuid.uuid4()
            offline_packages._write_verified_asset(archive, asset, None, index, 34, store=store, writeback=window)
    assert len(writes) == 2
    assert all(4 * 1024**2 <= end - start < 5 * 1024**2 for start, end in zip([0, *writes], writes))
    assert reads == [len(original)] * 34
    with ZipFile(package) as archive:
        assert len(archive.infolist()) == 35 and archive.testzip() is None
        assert archive.read(f"assets/objects/{asset.id}") == original

    opens = []
    def open_once(*args, **kwargs):
        opens.append(1)
        return ZipFile(*args, **kwargs)

    monkeypatch.setattr(zipfile, "ZipFile", open_once)
    expected = hashlib.sha256(package.read_bytes()).hexdigest()
    assert artifact_lifecycle._validate_zip(package, iter(["package.json"])) == (expected, package.stat().st_size)
    assert opens == [1]
    with pytest.raises(artifact_lifecycle.ArtifactLifecycleError, match="missing required"):
        artifact_lifecycle._validate_zip(package, iter(["absent"]))


def test_package_streams_ordered_occurrences_across_windows_and_reuses_objects(state, tmp_path, monkeypatch):
    from test_export_memory_bounds import retained_entities

    factory, _, owners, sources = state
    cid, owner = sources[0], owners[0]
    monkeypatch.setenv("OFFLINE_STORAGE_DIR", str(tmp_path / "offline"))
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("ASSET_STORAGE_BACKEND", "local")
    get_settings.cache_clear()
    store = offline_packages.get_asset_store()
    count_rows = 145
    common = uuid.uuid4()
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    expected, objects = [], {}
    with factory() as db:
        for i in range(count_rows):
            mid, vid, aid, oid, bid = (uuid.uuid4() for _ in range(5))
            payload = i.to_bytes(4, "big")
            if i == 0:
                payload = hashlib.shake_256(b"offline-binary").digest(64 * 1024)
            elif i == 1:
                payload = b"compressible text" * 4096
            objects[oid] = payload
            key = f"objects/{oid.hex}"
            store.resolve_key(key, must_exist=False).write_bytes(payload)
            db.add(AssetObject(id=oid, storage_key=key, detected_mime_type="application/octet-stream",
                byte_size=len(payload), sha256=hashlib.sha256(payload).hexdigest(), status="available", scan_status="clean"))
            db.add(Message(id=mid, conversation_id=cid, current_version_id=vid, order_key=f"{i + 2:06}", role="user"))
            db.flush()
            db.add(Attachment(id=aid, conversation_id=cid, asset_object_id=oid, created_at=stamp,
                              original_filename=f"{i}.bin", display_name=f"{i}.bin"))
            if not i:
                db.add(Attachment(id=common, conversation_id=cid, asset_object_id=oid, created_at=stamp,
                                  original_filename="common", display_name="common"))
            db.add(MessageVersion(id=vid, message_id=mid, version_number=1, display_text=str(i),
                                  plain_text=str(i), edit_type="test", content_hash=str(i)))
            db.flush()
            db.add(RenderBlock(id=bid, message_version_id=vid, block_index=0, block_type="paragraph"))
            for k, child in (("z", common), ("a", aid), ("b", common)):
                db.add(MessageVersionAttachment(message_version_id=vid, attachment_id=child, block_index=0,
                    occurrence_key=k, display_order=0 if k == "a" else 1))
            if i in (0, 63, 64, 144):
                db.add(SourceMessageRef(message_id=mid, source_type="test", source_profile="test",
                    source_message_id=str(i), raw_metadata={"model": "portable", "private": "DO-NOT-EXPORT"}))
            expected.append((mid, vid, aid, oid, bid))
        orphan = uuid.uuid4()
        db.add(Attachment(id=orphan, conversation_id=cid, created_at=stamp,
                          original_filename="unlinked", display_name="unlinked"))
        foreign = db.scalars(select(Message).where(Message.conversation_id == sources[2])).first()
        db.add(MessageVersionAttachment(message_version_id=foreign.current_version_id, attachment_id=common,
                                        occurrence_key="DO-NOT-EXPORT", block_index=0))
        job = BackgroundJob(job_type="offline_package", owner_user_id=owner)
        db.add(job)
        db.commit()
        job_id = job.id

    calls, statements = [], []
    monkeypatch.setattr(offline_packages, "get_asset_store", lambda: calls.append(1) or store)

    def observe(_conn, _cursor, statement, *_):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    with factory() as db:
        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", observe)
        try:
            with retained_entities(AssetObject) as assets, retained_entities(Attachment) as attachments, \
                    retained_entities(MessageVersionAttachment) as links:
                artifact = offline_packages.build_offline_package(db, job_id=job_id, package_id=uuid.uuid4(),
                    scope="conversation", conversation_id=cid, project_id=None, include_assets="all",
                    subject_key=str(owner), ownership_scope=OwnershipScope(owner))
        finally:
            event.remove(engine, "before_cursor_execute", observe)
        assert len(statements) < 40, "Message, attachment and reference counts must not multiply SQL"
        assert len(calls) == 1
        assert max(item["peak"] for item in (assets, attachments, links)) <= 128, (assets, attachments, links)
        assert assets["loaded"] >= count_rows
        with ZipFile(artifact.storage_uri) as archive:
            assert archive.testzip() is None and len(archive.infolist()) == len(objects) + 1
            assert archive.getinfo(f"assets/objects/{expected[0][3]}").compress_type == ZIP_STORED
            assert archive.getinfo(f"assets/objects/{expected[1][3]}").compress_type == ZIP_DEFLATED
            raw = archive.read("package.json")
            assert b"DO-NOT-EXPORT" not in raw
            data = json.loads(raw)
            assert data["version"] == 3
            row = data["conversations"][0]
            assert row["message_count"] == len(row["messages"]) == count_rows + 2
            records = {uuid.UUID(a["id"]): a for a in row["attachments"]}
            assert list(records) == sorted([common, orphan, *(item[2] for item in expected)])
            assert records[orphan]["occurrences"] == [] and records[orphan]["message_id"] is None
            assert records[common]["message_id"] == str(expected[0][0])
            assert [(item["message_id"], item["occurrence_key"]) for item in records[common]["occurrences"]] == [
                (str(mid), key) for mid, *_ in expected for key in ("b", "z")
            ]
            for i, (mid, vid, aid, oid, bid) in enumerate(expected):
                msg = row["messages"][i + 2]
                assert msg["id"] == str(mid) and msg["current_version"]["id"] == str(vid)
                assert [ref["source_message_id"] for ref in msg["source_refs"]] == (
                    [str(i)] if i in (0, 63, 64, 144) else []
                )
                block = msg["render_blocks"][0]["data"]
                assert block["occurrenceKey"] == "a"
                assert [it["occurrenceKey"] for it in block["attachmentOccurrences"]] == ["a", "b", "z"]
                assert records[aid]["occurrences"][0]["render_block_id"] == str(bid)
                assert archive.read(records[aid]["content_path"]) == objects[oid]
        assert hashlib.sha256(Path(artifact.storage_uri).read_bytes()).hexdigest() == artifact.sha256

        calls.clear()
        unchanged = BackgroundJob(job_type="offline_package", owner_user_id=owner)
        db.add(unchanged)
        db.flush()
        delta = offline_packages.build_offline_package(db, job_id=unchanged.id, package_id=uuid.uuid4(),
            scope="conversation", conversation_id=cid, project_id=None, subject_key=str(owner),
            known_revisions={cid: db.get(Conversation, cid).offline_revision}, ownership_scope=OwnershipScope(owner))
        assert delta.conversation_count == 0 and calls == []
        with ZipFile(delta.storage_uri) as archive:
            assert archive.namelist() == ["package.json"]
            assert json.loads(archive.read("package.json"))["conversations"] == []


def test_offline_json_large_escaped_text_matches_wire_without_large_writes():
    class Output(io.BytesIO):
        def write(self, data):
            assert len(data) <= 64 * 1024
            return super().write(data)

    row = {"text": '😀中文\\\n"\x00' * 30_000, "nested": [True, False, None, 3.25, {"text": "mémoire"}]}
    output = Output()
    offline_packages._write_json_value(output, row)
    assert output.getvalue() == json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()


def test_offline_asset_admission_matches_manifest_for_all_modes_and_deduplicates(state):
    factory, _, _, sources = state
    small = 10 * 1024 * 1024
    with factory() as db:
        conversation = db.get(Conversation, sources[0])
        assets = []
        for i, (cid, size, status, scan) in enumerate([
            (sources[0], small, "available", "clean"),
            (sources[0], small + 1, "available", "clean"),
            (sources[0], 12, "quarantined", "clean"),
            (sources[0], 12, "available", "infected"),
            (sources[2], 12, "available", "clean"),
        ]):
            asset = AssetObject(byte_size=size, status=status, scan_status=scan, sha256=f"{i:064x}",
                                detected_mime_type="application/octet-stream", storage_key=f"synthetic/{i}")
            db.add(asset)
            db.flush()
            assets.append(asset.id)
            for _ in range(2):
                db.add(Attachment(conversation_id=cid, asset_object_id=asset.id, display_name="dup", original_filename="dup"))
        db.commit()
        for mode, expected in (("all", assets[:2]), ("small", assets[:1]), ("none", [])):
            query = offline_packages._offline_asset_query([conversation], mode)
            assert [row.id for row in offline_packages._asset_rows(db, query)] == sorted(expected)
            metadata = list(offline_packages._offline_attachment_payloads(db, conversation.id, mode))
            assert len(metadata) == 8
            assert sum(item["downloadable"] for item in metadata) == 4
            assert {item["content_path"] for item in metadata if item["content_path"]} == {
                f"assets/objects/{oid}" for oid in expected
            }
