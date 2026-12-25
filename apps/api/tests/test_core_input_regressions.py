"""Synthetic regressions for indexed imports and append index publication."""
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.dialects.postgresql import psycopg
from sqlalchemy.sql import Select

from app.core import auth_middleware
from app.models.heading import Heading
from app.models.search_document import SearchDocument
from app.schemas.import_schema import SourceProfile
from app.services.adaptive_import.analysis import analyze_documents, default_mapping
from app.services.adaptive_import.contracts import AdaptiveImportError, SourceDocument
from app.services.adaptive_import.json_disk_index import JsonDiskIndex
from app.services.adaptive_import.normalization import normalize_group
from app.services.adaptive_import.normalization_cache import cached_normalization
from app.services.adaptive_import.profiles import match_builtin, normalize_builtin
from app.services.import_pipeline.exporter_json_parser import ExporterJsonParseError, parse_exporter_json
from app.services.import_pipeline.exporter_json_stream import normalize_exporter_json_path
from app.services.import_pipeline.source_detector import detect_source_profile
from app.services.processing_quotas import processing_values
from app.services.quota_fields import EXTRA
from app.services.search import search_indexer
from app.services.selective_append import _appended_message_ids
from test_import_preview_api import client as client
from test_reader_extension import auth_client as auth_client, paired as paired
from test_selective_append import contents, endpoint, review, run, stage


def _staged(path: Path, raw: bytes) -> SourceDocument:
    path.write_bytes(raw)
    return SourceDocument("synthetic", path.name, path.suffix, b"", path=path)


def _exporter(**extra):
    return json.dumps({
        "metadata": {"powered_by": "ChatGPT Exporter"},
        "messages": [{"role": "Prompt", "say": "Synthetic question"}],
        **extra,
    }).encode()


@pytest.mark.parametrize("field", ["annotations", "notebooks", "notebook", "source_refs", "attachments"])
def test_exporter_rejects_private_data_before_projection_without_reading_it(tmp_path, monkeypatch, field):
    raw = _exporter(**{field: [{"private": "synthetic confidential content"}]})
    document = _staged(tmp_path / "mixed.json", raw)
    companion = _staged(tmp_path / "mixed.md", b"## Prompt\nSynthetic question")
    original = JsonDiskIndex.read

    def scalar_only(index, node):
        assert index.node_kind(node) not in {"object", "array"}
        return original(index, node)

    monkeypatch.setattr(JsonDiskIndex, "read", scalar_only)
    for source in (document, SourceDocument("memory", "mixed.json", ".json", raw)):
        for docs in ([source], [source, companion]):
            with pytest.raises(AdaptiveImportError, match="CanJSON") as error:
                analyze_documents(docs)
            assert error.value.code == "EXPORTER_PRIVATE_FIELDS"
            assert "synthetic confidential" not in str(error.value.diagnostic())
    assert detect_source_profile("mixed.json", raw).source_profile == SourceProfile.unknown
    with pytest.raises(ExporterJsonParseError, match="CanJSON"):
        parse_exporter_json(raw)
    with pytest.raises(ExporterJsonParseError, match="CanJSON"):
        normalize_exporter_json_path(document.path, "synthetic", markdown_path=companion.path)
    assert not list(tmp_path.glob(".json-index-*"))


def test_preview_refuses_lossy_exporter_but_keeps_empty_lists_and_canonical_priority(client):
    def preview(raw):
        return client.post("/api/imports/preview", files={"files": ("mixed.json", raw, "application/json")})

    for invalid in ({"secret": "synthetic confidential content"}, None, False, [{"id": "private"}]):
        rejected = preview(_exporter(attachments=invalid))
        assert rejected.status_code == 422
        assert rejected.json()["detail"]["code"] == "unsupported_source_profile"
        assert "CanJSON" in rejected.text and "synthetic confidential" not in rejected.text
    empty = preview(_exporter(annotations=[], notebooks=[], source_refs=[], attachments=[]))
    assert empty.status_code == 200
    assert empty.json()["files"][0]["source_profile"] == "chatgpt_exporter_json"
    canonical = preview(_exporter(
        annotations=[{"id": "a", "message_id": "m", "quote": "Answer"}],
        messages=[{"id": "m", "role": "Response", "say": "Projection", "order_key": "000001",
                   "current_version": {"id": "v", "content_markdown": "Answer"}}],
        conversation={"id": "c", "title": "Synthetic"}, format="chat-reader-canonical-export", version=1,
    ))
    assert canonical.status_code == 200, canonical.text
    assert canonical.json()["files"][0]["source_profile"] == "chat_reader_canjson_v1"


def test_old_lossy_exporter_checkpoint_cannot_bypass_validation(tmp_path):
    safe = _staged(tmp_path / "safe.json", _exporter())
    unsafe = _staged(tmp_path / "mixed.json", _exporter(annotations=[{"id": "a"}]))
    profile = match_builtin(analyze_documents([safe]), [safe])
    # Simulate an old, integrity-valid checkpoint containing just the projection.
    cached_normalization(unsafe, {"markdown": None}, profile.name, profile.key,
                         lambda: [normalize_exporter_json_path(safe.path, profile.name)],
                         parser_key="exporter-indexed-v2")
    with pytest.raises(ExporterJsonParseError, match="CanJSON"):
        normalize_builtin(profile.key, [unsafe])


@pytest.mark.parametrize("shape", ["messages", "root", "batches"])
def test_role_after_sample_window_can_be_mapped_and_normalized(tmp_path, shape):
    rows = [{"speaker": "assistant" if i % 2 else "user", "body": f"body-{i}"} for i in range(1202)]
    rows[1000]["speaker"] = "reviewer"
    rows[-1]["speaker"] = "developer"
    payload = {
        "messages": {"messages": rows},
        "root": rows,
        "batches": {"batches": [{"messages": rows[:1000]}, {"messages": rows[1000:]}]},
    }[shape]
    raw = json.dumps(payload).encode()
    document = _staged(tmp_path / "roles.json", raw)
    indexed = analyze_documents([document])
    memory = analyze_documents([SourceDocument("memory", "roles.json", ".json", raw)])
    assert indexed.mapping_candidates == memory.mapping_candidates
    assert indexed.semantic["role_values"] == ["assistant", "developer", "reviewer", "user"]
    assert indexed.diagnostics[0]["code"] == "ROLE_MAPPING_REQUIRED"
    assert indexed.diagnostics[0]["values"] == ["reviewer"]
    mapping = default_mapping(indexed)
    with pytest.raises(AdaptiveImportError) as unmapped:
        normalize_group([document], mapping, "Synthetic")
    assert unmapped.value.code == "ROLE_UNMAPPED"
    mapping["role_mapping"]["reviewer"] = "system"
    draft, = normalize_group([document], mapping, "Synthetic")
    assert draft.stream_records is not None and draft.message_count == 1202
    assert draft.messages[1000].role == "system" and draft.messages[-1].role == "developer"
    assert all(message.display_text == f"body-{i}" for i, message in enumerate(draft.messages))


def _quotas(markdown_mb, *, capacity=False):
    values = {name: spec[3] for name, spec in EXTRA.items()}
    return processing_values({**values, "markdown_message_mb": markdown_mb, "storage_quota_enabled": capacity})


@pytest.mark.parametrize("limit,capacity", [(2, False), (0, False), (1, True)])
def test_large_single_markdown_round_trip_and_lowered_quota(tmp_path, monkeypatch, limit, capacity):
    raw = ("# Synthetic\r\n\r\n```md\r\n## User\r\n## Assistant\r\n```\r\n" +
           ("示例 line\r\n" * 90000) + "Final  ").encode()
    assert 1024**2 < len(raw) < 2 * 1024**2
    document = _staged(tmp_path / "plain.md", raw)
    original = Path.read_bytes

    def guard(path):
        assert path != document.path
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", guard)
    with _quotas(limit, capacity=capacity):
        analysis = analyze_documents([document])
        key = match_builtin(analysis, [document]).key
        assert key == "builtin:single-assistant-markdown-v1"
        draft, = normalize_builtin(key, [document])
        assert draft.message_count == 1 and draft.stream_records is not None
        assert draft.messages[0].role == "assistant"
        assert draft.messages[0].display_text.encode() == raw
    with _quotas(1):
        for operation in (lambda: analyze_documents([document]), lambda: normalize_builtin(key, [document])):
            with pytest.raises(AdaptiveImportError) as rejected:
                operation()
            assert rejected.value.code == "IMPORT_MESSAGE_TOO_LARGE"


def test_single_line_markdown_limit_is_inclusive_and_counts_utf8_bytes(tmp_path):
    limit = 2 * 1024**2
    raw = "正文".encode() + b"x" * (limit - len("正文".encode()))
    key = "builtin:single-assistant-markdown-v1"
    with _quotas(2):
        document = _staged(tmp_path / "line.md", raw)
        assert match_builtin(analyze_documents([document]), [document]).key == key
        assert normalize_builtin(key, [document])[0].messages[0].display_text.encode() == raw
        for too_large in (_staged(tmp_path / "over.md", raw + b"x"),
                          SourceDocument("memory", "over.md", ".md", raw + b"x")):
            with pytest.raises(AdaptiveImportError) as rejected:
                normalize_builtin(key, [too_large])
            assert rejected.value.code == "IMPORT_MESSAGE_TOO_LARGE"


@pytest.mark.parametrize("prefix,paired_source,code", [
    (b"```\n", False, "MARKDOWN_FENCE_UNCLOSED"),
    (b"name: chat-reader-conversation-rescue\n", False, "DOCUMENT_NOT_TRANSCRIPT"),
    (b"", True, "NO_MESSAGE_STRUCTURE"),
])
def test_single_markdown_fallback_keeps_structural_rejections(tmp_path, prefix, paired_source, code):
    md = _staged(tmp_path / "source.md", prefix + b"synthetic\n" * 105000)
    docs = [_staged(tmp_path / "source.json", _exporter()), md] if paired_source else [md]
    with _quotas(0), pytest.raises(AdaptiveImportError) as failure:
        analyze_documents(docs)
    assert failure.value.code == code


def test_append_scope_handles_65536_rows_with_constant_postgres_bind_count():
    cid = uuid.UUID(int=1)
    scope = _appended_message_ids(cid, "00000001", "00065537")
    # A virtual source keeps the 65,536-row check independent of disk space.
    with create_engine("sqlite:///:memory:").connect() as conn:
        conn.exec_driver_sql("""
            CREATE VIEW messages AS
            WITH RECURSIVE seq(i) AS (VALUES (1) UNION ALL SELECT i + 1 FROM seq WHERE i < 65538)
            SELECT printf('%032x', i) AS id, printf('%032x', 1) AS conversation_id,
                   printf('%08d', i) AS order_key, 0 AS is_deleted FROM seq
            UNION ALL SELECT printf('%032x', 65539), printf('%032x', 1), '00000003.1', 1
            UNION ALL SELECT printf('%032x', 65540), printf('%032x', 2), '00000003.2', 0
        """)
        assert conn.scalar(select(func.count()).select_from(scope.subquery())) == 65536
    for model in (Heading, SearchDocument):
        stmt = delete(model).where(model.conversation_id == cid, model.message_id.in_(scope))
        compiled = stmt.compile(dialect=psycopg.dialect(), compile_kwargs={"render_postcompile": True})
        assert len(compiled.params) == 4


def test_excerpt_worker_indexes_only_new_messages_and_preserves_old_entries(paired, monkeypatch):
    c, grant, _ = paired
    created = c.post("/api/conversations", json={"title": "Synthetic target", "messages": [
        {"role": "user", "content_markdown": "Original question"},
        {"role": "assistant", "content_markdown": "# Repeated\n\nOriginal answer"},
    ]})
    assert created.status_code == 201
    cid = created.json()["conversation"]["id"]
    existing = {row.id for row in contents(cid)}

    def identities(db, model):
        return set(db.scalars(select(model.id).where(model.message_id.in_(existing))))

    with auth_middleware.SessionLocal() as db:
        old_headings, old_search = identities(db, Heading), identities(db, SearchDocument)
        assert old_headings and old_search
    rows = [("user", "Added"), ("assistant", "# Repeated\n\n[report](assets/report.csv)"), ("user", "Omitted")]
    iid, fields = stage(c, cid, rows, device=grant)
    choice = {**fields, "ranges": [[0, 2]], "selected_count": 2}
    receipt = review(c, iid, choice)["receipt"]
    assert c.post(endpoint(iid, "confirm"), json={**choice, "receipt": receipt}).status_code == 202
    original = search_indexer.rebuild_search_and_toc_for_conversation
    calls = []

    def observed(db, conversation_id, *, message_ids=None):
        assert isinstance(message_ids, Select)
        calls.append(set(db.scalars(message_ids)))
        return original(db, conversation_id, message_ids=message_ids)

    monkeypatch.setattr(search_indexer, "rebuild_search_and_toc_for_conversation", observed)
    run(iid)
    added = {row.id for row in contents(cid)} - existing
    assert len(added) == 2 and calls == [added]
    with auth_middleware.SessionLocal() as db:
        assert identities(db, Heading) == old_headings
        assert identities(db, SearchDocument) == old_search
        assert set(db.scalars(select(SearchDocument.message_id).where(
            SearchDocument.document_type == "message", SearchDocument.message_id.in_(added)))) == added
        assert db.scalar(select(SearchDocument.message_id).where(
            SearchDocument.document_type == "attachment", SearchDocument.message_id.in_(added))) in added
        headings = db.scalars(select(Heading).where(Heading.conversation_id == uuid.UUID(cid))
                              .order_by(Heading.heading_index)).all()
        assert [h.text for h in headings] == ["Repeated", "Repeated"]
        assert headings[0].slug != headings[1].slug
