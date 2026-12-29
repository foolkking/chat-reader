"""Small synthetic regressions for body retention and bounded archive reads."""
import io
import json
import uuid
import weakref
from contextlib import contextmanager
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from sqlalchemy import event, select

from app.core.config import get_settings
from app.models.annotation import ConversationAnnotation
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.search_document import SearchDocument
from app.models.source_message_ref import SourceMessageRef
from app.models.user import User
from app.schemas.export import ExportOptions
from app.services import offline_packages
from app.services.exporting import cr_archive, export_service
from app.services.exporting.prepared_export import prepare_annotation_export, prepare_direct_export
from app.services.search import search_indexer
from test_system_archive_integrity import archive_db  # noqa: F401


def seed_export(db, *, count=33, versions=3, text_repeats=128):
    owner = User(normalized_email=f"bounds-{uuid.uuid4()}@example.test")
    db.add(owner)
    db.flush()
    conversation = Conversation(owner_user_id=owner.id, title="Synthetic bounds", display_title="Synthetic bounds",
        source_type="test", source_profile="test", parser_version="test", message_count=0)
    job = BackgroundJob(owner_user_id=owner.id, job_type="export", status="processing")
    db.add_all([conversation, job])
    db.flush()
    for index in range(count):
        message = Message(conversation_id=conversation.id, role="assistant", order_key=f"{index:06}")
        db.add(message)
        db.flush()
        for number in range(1, versions + 1):
            body = f"Synthetic-{index:03}-v{number}: " + "bounded content " * text_repeats
            version = MessageVersion(message_id=message.id, version_number=number,
                plain_text=body, display_text=body, edit_type="test", content_hash=f"{index}-{number}")
            db.add(version)
            db.flush()
            message.current_version_id = version.id
    db.commit()
    return conversation.id, job.id


@contextmanager
def retained_entities(model):
    live = weakref.WeakSet()
    measurements = {"loaded": 0, "peak": 0}

    def loaded(version, _):
        live.add(version)
        measurements["loaded"] += 1
        measurements["peak"] = max(measurements["peak"], len(live))

    event.listen(model, "load", loaded)
    try:
        yield measurements
    finally:
        event.remove(model, "load", loaded)


def retained_versions():
    return retained_entities(MessageVersion)


def test_large_selection_streams_messages_and_attachments_in_order_without_per_asset_queries(archive_db):
    db = archive_db
    conversation_id, _ = seed_export(db, count=515, versions=1, text_repeats=1)
    messages = db.execute(select(Message.id, Message.current_version_id)
                          .where(Message.conversation_id == conversation_id).order_by(Message.order_key)).all()
    selected = [row.id for row in messages[1:-1]]
    expected_refs = []
    for index, row in enumerate(messages):
        asset_id, attachment_id = uuid.uuid4(), uuid.uuid4()
        db.add(AssetObject(id=asset_id, sha256=f"{index:064x}", byte_size=1,
            detected_mime_type="text/plain", storage_key=f"synthetic/{index}", status="available", scan_status="clean"))
        db.add(Attachment(id=attachment_id, conversation_id=conversation_id, asset_object_id=asset_id,
            original_filename=f"{index}.txt", display_name=f"{index}.txt"))
        db.add(MessageVersionAttachment(message_version_id=row.current_version_id, attachment_id=attachment_id))
        if 0 < index < len(messages) - 1:
            expected_refs.append((str(row.current_version_id), str(row.id), str(attachment_id)))
    db.commit()
    queries = []

    def observe(_conn, _cursor, statement, parameters, *_):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append((statement, len(parameters)))

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", observe)
    try:
        with retained_entities(Attachment) as attachments, retained_entities(AssetObject) as assets, \
                retained_entities(MessageVersionAttachment) as links:
            result = export_service.export_conversation_canjson_v2(db, conversation_id, ExportOptions(
                format="canjson_v2", message_ids=selected[::-1]), record_event=False)
            records = [json.loads(line) for line in b"".join(result.content).splitlines()]
        assert max(count for _, count in queries) <= 64
        assert len(queries) < 20, "A selection must not be rebound for each page or each asset"
        assert sum("source_message_refs" in sql for sql, _ in queries) == 1
        assert max(item["peak"] for item in (attachments, assets, links)) <= 2 * 64
        assert result.message_count == len(selected) == 513
        assert [r["id"] for r in records if r["record_type"] == "message"] == list(map(str, selected))
        assert [r["seq"] for r in records if r["record_type"] == "message"] == list(range(1, 514))
        assert [r["record_type"] for r in records] == (
            ["manifest"] + ["message"] * 513 + ["attachment"] * 515 + ["attachment_ref"] * 513 + ["end"]
        )
        assert [(r["message_version_id"], r["message_id"], r["attachment_id"])
                for r in records if r["record_type"] == "attachment_ref"] == sorted(expected_refs)
        assert records[-1]["record_count"] == len(records)
        assert all(row["resolution_status"] == "not_included" and "object" not in row
                   for row in records if row["record_type"] == "attachment")
        queries.clear()
        result = export_service.export_conversation_canonical_json(db, conversation_id, ExportOptions(
            format="canonical_json", message_ids=selected[::-1]), record_event=False)
        assert [m["id"] for m in json.loads(b"".join(result.content))["messages"]] == list(map(str, selected))
        assert max(count for _, count in queries) <= 64
        assert sum("json_each" in sql for sql, _ in queries) <= 5
    finally:
        event.remove(engine, "before_cursor_execute", observe)


def test_history_and_sparse_source_rows_stay_with_their_message_across_batches(archive_db):
    db = archive_db
    conversation_id, _ = seed_export(db, count=20, versions=3, text_repeats=1)
    ids = list(db.scalars(select(Message.id).order_by(Message.order_key)))
    for index in (0, 7, 8, 9, 17, 19):
        for number in range(2):
            db.add(SourceMessageRef(message_id=ids[index], source_type="test", source_profile="test",
                source_message_id=f"{index}-{number}", source_json_index=number,
                raw_metadata={"model": "synthetic", "private": "must-never-be-exported"}))
    db.commit()
    selected = ids[1:-1]
    options = ExportOptions(format="canjson_v2", message_ids=selected[::-1], include_versions=True)
    result = export_service.export_conversation_canjson_v2(db, conversation_id, options, record_event=False)
    body = b"".join(result.content)
    assert b"must-never-be-exported" not in body
    records = iter(json.loads(line) for line in body.splitlines())
    assert next(records)["record_type"] == "manifest"
    for index, message_id in enumerate(selected, 1):
        assert next(records)["id"] == str(message_id)
        for number in (1, 2):
            history = next(records)
            assert history["record_type"] == "message_version" and history["message_id"] == str(message_id)
            assert history["number"] == number
        if index in (7, 8, 9, 17):
            sources = [next(records), next(records)]
            assert all(r["record_type"] == "source_ref" and r["message_id"] == str(message_id) for r in sources)
            assert {r["source_message_id"] for r in sources} == {f"{index}-0", f"{index}-1"}
            assert all(r["source_metadata"] == {"model": "synthetic"} for r in sources)
    assert next(records)["record_type"] == "end"
    assert next(records, None) is None
    markdown = export_service.export_conversation_markdown_v2(db, conversation_id, options, record_event=False)
    text = b"".join(markdown.content).decode()
    assert text.count("### Version History") == len(selected)
    assert text.index("Synthetic-008-v3") < text.index("Synthetic-008-v1") < text.index("Synthetic-008-v2")
    assert "Synthetic-000-" not in text and "Synthetic-019-" not in text


def test_canjson_attachment_refs_match_exported_history_and_only_live_owner_anchors(archive_db):
    db = archive_db
    conversation_id, _ = seed_export(db, count=2, versions=4, text_repeats=1)
    owner = str(db.get(Conversation, conversation_id).owner_user_id)
    message, other = db.scalars(select(Message).order_by(Message.order_key)).all()
    versions = list(db.scalars(select(MessageVersion.id).where(MessageVersion.message_id == message.id)
                               .order_by(MessageVersion.version_number)))
    attachment = Attachment(conversation_id=conversation_id, original_filename="copy", display_name="copy")
    detached = Attachment(conversation_id=conversation_id, original_filename="removed", display_name="removed",
                          status="detached")
    db.add_all([attachment, detached])
    db.flush()
    for version_id in [*versions, other.current_version_id]:
        for order in (2, 1):
            db.add(MessageVersionAttachment(message_version_id=version_id, attachment_id=attachment.id, display_order=order))
    db.add(MessageVersionAttachment(message_version_id=versions[-1], attachment_id=detached.id))
    for index, subject, deleted in [(0, owner, False), (0, owner, False), (1, "someone-else", False), (2, owner, True)]:
        db.add(ConversationAnnotation(conversation_id=conversation_id, subject_key=subject, message_id=message.id,
                                     message_version_id=versions[index], is_deleted=deleted))
    db.commit()
    for history, annotations, expected in [(False, False, []), (False, True, versions[:1]), (True, True, versions[:-1])]:
        result = export_service.export_conversation_canjson_v2(db, conversation_id, ExportOptions(
            format="canjson_v2", message_ids=[message.id], include_versions=history, include_annotations=annotations),
            record_event=False)
        records = [json.loads(line) for line in b"".join(result.content).splitlines()]
        assert [r["id"] for r in records if r["record_type"] == "message_version"] == list(map(str, expected))
        assert [r["id"] for r in records if r["record_type"] == "attachment"] == [str(attachment.id)]
        assert [(r["message_version_id"], r["display_order"]) for r in records if r["record_type"] == "attachment_ref"] == [
            (str(version), order) for version in sorted([*expected, versions[-1]]) for order in (1, 2)
        ]
        assert records[-1]["record_count"] == len(records)


def test_json_chunks_match_original_wire_bytes_for_large_escaped_unicode():
    value = {"text": ('😀中文"\\\n\x00' * 50_000), "other": [None, False, True, 1, 2.5, {"key": "é"}]}
    expected = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    chunks = list(export_service._jsonl(value))
    assert b"".join(chunks) == expected + b"\n"
    assert max(map(len, chunks)) <= 64 * 1024
    assert b"".join(export_service._json_chunks(value, target_size=4093)) == expected


def test_stale_or_cross_message_version_cannot_leak_body_or_silently_shorten_selection(archive_db):
    db = archive_db
    conversation_id, _ = seed_export(db, count=3, versions=1, text_repeats=1)
    first, deleted, broken = db.scalars(select(Message).order_by(Message.order_key)).all()
    deleted.is_deleted = True
    broken.current_version_id = deleted.current_version_id
    db.commit()
    for message in (deleted, broken):
        with pytest.raises(export_service.ExportError, match="still be available"):
            prepare_direct_export(db, conversation_id, ExportOptions(format="canjson_v2", message_ids=[first.id, message.id]))
    result = prepare_direct_export(db, conversation_id, ExportOptions(format="canjson_v2", message_ids=[]))
    data = b"".join(result.content)
    assert result.message_count == 1
    assert b"Synthetic-000-" in data and b"Synthetic-001-" not in data and b"Synthetic-002-" not in data


def test_large_annotation_selection_uses_one_membership_parameter_and_rejects_stale_rows(archive_db):
    db = archive_db
    conversation_id, _ = seed_export(db, count=1, versions=1, text_repeats=1)
    owner = str(db.get(Conversation, conversation_id).owner_user_id)
    message = db.scalar(select(Message))
    ids = [uuid.uuid4() for _ in range(513)]
    db.add_all(ConversationAnnotation(id=identity, conversation_id=conversation_id, subject_key=owner,
               message_id=message.id, message_version_id=message.current_version_id, start_offset=index,
               comment_markdown=f"Example-{index:03}") for index, identity in enumerate(ids))
    db.commit()
    counts = []

    def observe(_conn, _cursor, _statement, parameters, *_):
        counts.append(len(parameters))

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", observe)
    try:
        result = prepare_annotation_export(db, conversation_id, annotation_ids=ids[::-1], scope="selected")
        data = b"".join(result.content)
        assert result.message_count == len(ids) and max(counts) < 20
        assert data.index(b"Example-000") < data.index(b"Example-512")
        with pytest.raises(export_service.ExportError) as error:
            prepare_annotation_export(db, conversation_id, annotation_ids=[*ids, uuid.uuid4()], scope="selected")
        assert error.value.status_code == 409
    finally:
        event.remove(engine, "before_cursor_execute", observe)


def test_cr_export_does_not_retain_all_historical_bodies(archive_db):
    conversation_id, job_id = seed_export(archive_db)
    with retained_versions() as measured:
        artifact = cr_archive.create_cr_archive(archive_db, conversation_id=conversation_id, job_id=job_id)
    assert measured["loaded"] == 99
    assert measured["peak"] <= 4, measured
    with ZipFile(artifact.storage_uri) as package:
        manifest = json.loads(package.read("manifest.json"))
        versions = [json.loads(line) for line in package.read("versions.jsonl").splitlines()]
    assert manifest["summary"]["messages"] == 33
    assert manifest["summary"]["versions"] == len(versions) == 99
    assert any("Synthetic-032-v3:" in row["display_text"] for row in versions)


def test_legacy_markdown_download_spools_without_retaining_all_bodies(archive_db):
    conversation_id, _ = seed_export(archive_db)
    with retained_versions() as measured:
        result = prepare_direct_export(archive_db, conversation_id, ExportOptions(format="markdown", message_ids=[]))
    assert measured["loaded"] == 33
    assert measured["peak"] <= 4, measured
    body = b"".join(result.content).decode()
    assert body.startswith("# Synthetic bounds\n")
    assert result.message_count == 33
    assert "Synthetic-000-v3:" in body and "Synthetic-032-v3:" in body
    assert "Synthetic-000-v1:" not in body
    assert body.endswith("\n") and not body.endswith("\n\n")
    assert result.content.stream.closed


def test_direct_export_limit_closes_spool_and_does_not_emit_success(archive_db, monkeypatch):
    from tempfile import SpooledTemporaryFile
    from app.services.exporting import prepared_export
    conversation_id, _ = seed_export(archive_db, count=4)
    streams, events = [], []
    def spool(*args, **kwargs):
        stream = SpooledTemporaryFile(*args, **kwargs)
        streams.append(stream)
        return stream
    monkeypatch.setattr(prepared_export, "SpooledTemporaryFile", spool)
    monkeypatch.setattr(prepared_export, "_write_export_event", lambda *args: events.append(args))
    monkeypatch.setattr(get_settings(), "bundle_max_expanded_bytes", 256)
    with pytest.raises(export_service.ExportError, match="download size limit") as failure:
        prepare_direct_export(archive_db, conversation_id, ExportOptions(format="markdown", message_ids=[]))
    assert failure.value.status_code == 413
    assert len(streams) == 1 and streams[0].closed
    assert events == []


def test_direct_spool_preparation_transfer_and_early_close_measurement(archive_db):
    import time
    import tracemalloc
    conversation_id, _ = seed_export(archive_db, count=40, versions=1, text_repeats=4096)
    tracemalloc.start()
    started = time.perf_counter()
    try:
        result = prepare_direct_export(archive_db, conversation_id, ExportOptions(format="markdown", message_ids=[]))
        prepared_seconds = time.perf_counter() - started
        size = result.content.size
        assert size > 1024 * 1024
        assert result.content.stream._rolled
        first = next(result.content)
        assert len(first) == 64 * 1024
        result.content.close()  # same iterator cleanup used on disconnect
        assert result.content.stream.closed
        _, peak = tracemalloc.get_traced_memory()
        assert peak < 16 * 1024 * 1024
        print(json.dumps({"fixture": "synthetic-direct-export", "bytes": size,
            "prepared_seconds": prepared_seconds, "traced_peak_bytes": peak,
            "delivered_before_close": len(first), "closed": True}))
    finally:
        tracemalloc.stop()


def test_offline_body_batches_are_released_before_the_next_batch(archive_db):
    conversation_id, _ = seed_export(archive_db)
    conversation = archive_db.get(Conversation, conversation_id)
    output = io.BytesIO()
    progress = []
    with retained_versions() as measured:
        offline_packages._write_conversation_payload(output, archive_db, conversation,
            subject_key="local:default", progress_callback=lambda *args: progress.append(args))
    assert measured["loaded"] == 33
    assert measured["peak"] <= offline_packages._MESSAGE_BATCH_SIZE, measured
    payload = json.loads(output.getvalue())
    assert payload["message_count"] == len(payload["messages"]) == 33
    assert payload["messages"][-1]["current_version"]["display_text"].startswith("Synthetic-032-v3:")
    messages_progress = [row for row in progress if row[0] == "packaging_messages"]
    assert messages_progress[-1] == ("packaging_messages", 33, 33)


def test_offline_search_bodies_use_the_same_small_read_bound(archive_db):
    conversation_id, _ = seed_export(archive_db)
    search_indexer.rebuild_search_documents_for_conversation(archive_db, conversation_id)
    archive_db.commit()
    conversation = archive_db.get(Conversation, conversation_id)
    output = io.BytesIO()
    with retained_entities(SearchDocument) as measured:
        offline_packages._write_conversation_payload(output, archive_db, conversation,
            subject_key="local:default")
    assert measured["loaded"] == 34
    # DB-API buffering and the current serializer cursor can overlap adjacent
    # fetch windows; both stay bounded by the driver's two-window envelope.
    assert measured["peak"] <= offline_packages._MESSAGE_BATCH_SIZE * 2, measured
    payload = json.loads(output.getvalue())
    assert len(payload["search_documents"]) == 34
    assert any("Synthetic-032-v3:" in row["plain_text"] for row in payload["search_documents"])


@pytest.mark.parametrize("tail", [
    ["", "body", ""], ["", "body  ", "", "\t", "last\n\t", ""],
    ["", "body\n\n  ", "", "## Notes", "", "  quoted content \t", ""],
])
def test_streaming_legacy_whitespace_matches_the_original_join(archive_db, monkeypatch, tail):
    conversation_id, _ = seed_export(archive_db, count=0)
    lines = ["# Synthetic", *tail]
    monkeypatch.setattr(export_service, "_legacy_markdown_lines", lambda *_: iter(lines))
    chunks = export_service._legacy_markdown_chunks(archive_db.get_bind(), conversation_id,
        ExportOptions(format="markdown", message_ids=[]), "synthetic-time", 0)
    assert b"".join(chunks).decode() == "\n".join(lines).strip() + "\n"


@pytest.mark.parametrize("entry,reader", [
    ("manifest.json", cr_archive._read_json_entry),
    ("versions.jsonl", lambda package, name: list(cr_archive._read_jsonl(package, name))),
])
def test_cr_readers_never_request_an_unbounded_json_record(monkeypatch, entry, reader):
    monkeypatch.setenv("CANJSON_MAX_LINE_BYTES", "128")
    get_settings.cache_clear()
    requests = []

    class Source(io.BytesIO):
        def read(self, size=-1):
            requests.append(size)
            assert 0 < size <= 129
            return super().read(size)

        def readline(self, size=-1):
            requests.append(size)
            assert 0 < size <= 129
            return super().readline(size)

    class Package:
        def open(self, *_):
            return Source(b'{"body":"' + b"x" * 256 + b'"}\n')

        def getinfo(self, _):
            from types import SimpleNamespace
            return SimpleNamespace(file_size=265)

    try:
        with pytest.raises(cr_archive.CrArchiveError, match="size limit|oversized"):
            reader(Package(), entry)
        assert requests == [129]
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("limit,entry", [
    ("BUNDLE_MAX_COMPRESSED_BYTES", "versions.jsonl"),
    ("BUNDLE_MAX_EXPANDED_BYTES", "versions.jsonl"),
    ("BUNDLE_MAX_OBJECT_BYTES", "assets/objects/synthetic"),
])
def test_cr_zip_rejects_oversized_input_before_parsing(tmp_path, monkeypatch, limit, entry):
    path = tmp_path / "synthetic.cr"
    with ZipFile(path, "w") as package:
        package.writestr(entry, b"x" * 256)
    monkeypatch.setenv(limit, "128")
    get_settings.cache_clear()
    try:
        with pytest.raises(cr_archive.CrArchiveError, match="size limit"):
            cr_archive._open_validated_zip(path)
    finally:
        get_settings.cache_clear()
    if limit == "BUNDLE_MAX_OBJECT_BYTES":
        # A raised administrator compression-ratio policy must not be shadowed
        # by the retired hard-coded 200:1 ceiling. Lowering the policy still
        # rejects the same archive before any archive member is consumed.
        ratio_path = tmp_path / "high-ratio.cr"
        payload = b"\x00" * (2 * 1024 * 1024)
        with ZipFile(ratio_path, "w", compression=ZIP_DEFLATED, compresslevel=9) as package:
            package.writestr("messages.jsonl", payload)
        with ZipFile(ratio_path) as package:
            ratio = package.getinfo("messages.jsonl").file_size / package.getinfo("messages.jsonl").compress_size
        assert ratio > 200
        monkeypatch.setenv("BUNDLE_MAX_COMPRESSION_RATIO", str(int(ratio) + 1))
        get_settings.cache_clear()
        try:
            with cr_archive._open_validated_zip(ratio_path) as package:
                assert package.getinfo("messages.jsonl").file_size == len(payload)
            monkeypatch.setenv("BUNDLE_MAX_COMPRESSION_RATIO", str(int(ratio) - 1))
            get_settings.cache_clear()
            with pytest.raises(cr_archive.CrArchiveError, match="compression ratio"):
                cr_archive._open_validated_zip(ratio_path)
        finally:
            get_settings.cache_clear()


def test_cr_import_rejects_duplicate_object_ids_without_restaging_them(tmp_path, monkeypatch):
    from types import SimpleNamespace

    source_id, existing_id = uuid.uuid4(), uuid.uuid4()
    row = {"record_type": "asset_object", "id": str(source_id), "byte_size": 1}
    staged_count = []

    def stage(*_, **__):
        staged_count.append(True)
        path = tmp_path / "synthetic-staging"
        path.write_bytes(b"x")
        return SimpleNamespace(path=path, byte_size=1, sha256="synthetic")

    monkeypatch.setattr(cr_archive, "get_asset_store", lambda: SimpleNamespace(stage=stage, resolve_key=lambda _: tmp_path / "existing"))
    monkeypatch.setattr(cr_archive, "scan_attachment",
        lambda _: SimpleNamespace(allowed_by_policy=True, status="clean"))
    locked = []
    query = SimpleNamespace(one_or_none=lambda: SimpleNamespace(
        id=existing_id, status="available", scan_status="clean", storage_key="existing"))
    query.filter = lambda *_: query
    query.with_for_update = lambda: (locked.append(True), query)[1]
    db = SimpleNamespace(query=lambda *_: query, flush=lambda: None)
    data = io.BytesIO()
    with ZipFile(data, "w") as package:
        package.writestr("attachments.jsonl", (json.dumps(row) + "\n") * 2)
        package.writestr(f"assets/objects/{source_id}", b"x")
    with ZipFile(data) as package:
        with pytest.raises(cr_archive.CrArchiveError, match="duplicate asset object IDs"):
            cr_archive._import_attachments(db, package, {"version": cr_archive.ARCHIVE_VERSION},
                SimpleNamespace(id=uuid.uuid4()), uuid.uuid4())
    assert staged_count == [True], "A duplicate must not repeat staging/scanning."
    assert locked == [True], "The reused asset is locked before canonical binding."


@pytest.mark.parametrize("entry,function,row", [
    ("versions.jsonl", "_import_versions", {"id": str(uuid.uuid4()), "message_id": str(uuid.uuid4()),
        "version_number": 1, "content_hash": "test", "plain_text": "x" * 800, "display_text": "x" * 800}),
    ("blocks.jsonl", "_import_blocks", {"id": str(uuid.uuid4()), "message_version_id": str(uuid.uuid4()),
        "block_index": 0, "block_type": "paragraph", "plain_text": "x" * 800}),
    ("headings.jsonl", "_import_headings", {"id": str(uuid.uuid4()), "message_id": str(uuid.uuid4()),
        "message_version_id": str(uuid.uuid4()), "block_index": 0, "heading_index": 0,
        "level": 1, "text": "x" * 800, "slug": "test", "order_key": "a"}),
    ("search_documents.jsonl", "_import_search_documents", {"document_type": "message", "plain_text": "x" * 800}),
    ("source_refs.jsonl", "_import_source_refs", {"message_id": str(uuid.uuid4()), "raw_metadata": {"test": "x" * 800}}),
    ("events.jsonl", "_import_events", {"event_type": "test", "payload": {"test": "x" * 800}}),
])
def test_archive_bulk_import_flushes_by_bytes_not_just_record_count(monkeypatch, entry, function, row):
    monkeypatch.setattr(cr_archive, "_BODY_BATCH_BYTES", 1024)
    batches = []
    monkeypatch.setattr(cr_archive, "insert_rows", lambda db, model, rows: batches.append(len(rows)))
    data = io.BytesIO()
    with ZipFile(data, "w") as package:
        package.writestr(entry, ((json.dumps(row) + "\n") * 9).encode())
    with ZipFile(data) as package:
        arguments = [None, package, uuid.uuid4()]
        if function in {"_import_versions", "_import_blocks"}:
            arguments.extend([0, 9, None])
        getattr(cr_archive, function)(*arguments)
    assert sum(batches) == 9
    assert max(batches) <= 2, batches


def test_failed_cr_export_removes_its_private_staging_file(archive_db, monkeypatch, tmp_path):
    conversation_id, job_id = seed_export(archive_db, count=1)
    monkeypatch.setenv("CANJSON_MAX_LINE_BYTES", "128")
    get_settings.cache_clear()
    try:
        with pytest.raises(cr_archive.CrArchiveError, match="JSON size limit"):
            cr_archive.create_cr_archive(archive_db, conversation_id=conversation_id, job_id=job_id)
        assert not [path for path in (tmp_path / "exports").rglob("*") if path.is_file()]
    finally:
        get_settings.cache_clear()


def test_search_index_flushes_long_bodies_before_500_documents(archive_db, monkeypatch):
    conversation_id, _ = seed_export(archive_db)
    monkeypatch.setattr(search_indexer, "_MAX_DOCUMENT_TEXT_CHARS", 8 * 1024)
    batches = []
    original = search_indexer.insert_rows

    def capture(db, model, rows):
        if model is SearchDocument:
            batches.append(len(rows))
        return original(db, model, rows)

    monkeypatch.setattr(search_indexer, "insert_rows", capture)
    result = search_indexer.rebuild_search_documents_for_conversation(archive_db, conversation_id)
    saved = archive_db.query(SearchDocument).filter_by(conversation_id=conversation_id).all()
    assert result.indexed_count == len(saved) == 34
    assert sum(batches) == 34 and max(batches) <= 4, batches
    assert any("Synthetic-032-v3:" in row.plain_text for row in saved)


def test_compact_download_preparation_yields_before_client_reads(archive_db, monkeypatch):
    from threading import Event, Thread
    from app.core.compact import compact_workspace
    from app.services.exporting import prepared_export

    cid, _ = seed_export(archive_db, count=2, versions=1)
    archive_db.rollback()
    drain = Event()
    with compact_workspace(web_drain=drain) as guard:
        original = prepared_export.archive_read_snapshot
        observations = []

        @contextmanager
        def snapshot(db):
            # A competing supervisor must be excluded before snapshot checkout.
            acquired = []

            def supervisor():
                acquired.append(guard.acquire(0))
                if acquired[-1]:
                    guard.release()

            thread = Thread(target=supervisor)
            thread.start()
            thread.join(2)
            assert acquired == [False]
            observations.append(drain.is_set())
            with original(db) as value:
                yield value

        monkeypatch.setattr(prepared_export, "archive_read_snapshot", snapshot)
        for kind in ("canjson_v2", "markdown_v2", "annotations"):
            drain.clear()
            if kind == "annotations":
                result = prepare_annotation_export(archive_db, cid)
            else:
                result = prepare_direct_export(archive_db, cid, ExportOptions(format=kind, message_ids=[]))
            try:
                assert guard._owner is None and not guard._pending
                assert b"".join(result.content)
            finally:
                result.content.close()
                archive_db.rollback()
        assert observations == [True, True, True]

        with pytest.raises(export_service.ExportError) as missing:
            prepare_annotation_export(archive_db, uuid.uuid4())
        assert missing.value.status_code == 404
        assert guard._owner is None and not guard._pending
        archive_db.rollback()

        monkeypatch.setattr(guard, "acquire", lambda timeout: False)
        with pytest.raises(export_service.ExportError) as error:
            prepare_direct_export(archive_db, cid, ExportOptions(format="canjson_v2", message_ids=[]))
        assert error.value.status_code == 503
        assert len(observations) == 4 and not archive_db.in_transaction()
