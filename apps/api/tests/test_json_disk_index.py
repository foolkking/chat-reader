import json
import gzip
from types import SimpleNamespace

import pytest

from app.services.adaptive_import.analysis import analyze_documents
from app.services.adaptive_import.contracts import AdaptiveImportError, SourceDocument
from app.services.adaptive_import.json_disk_index import JsonDiskIndex
from app.services.adaptive_import.normalization import normalize_group
from app.services.adaptive_import.profiles import normalize_builtin
from app.services.import_pipeline.canjson_parser import parse_canjson_v2
from app.services.import_pipeline.context_canjson_stream import parse_canjson_v2_path
from app.services.import_pipeline.canjson_parser import parse_canjson_v1
from app.services.import_pipeline.canjson_v1_stream import parse_canjson_v1_path
from app.services.import_pipeline.exporter_aligner import align_exporter_sources
from app.services.import_pipeline.exporter_json_parser import parse_exporter_json


def _document(path, content=None):
    return SourceDocument(
        artifact_id="test-source",
        filename=path.name,
        extension=path.suffix,
        content=content or b"",
        path=path,
    )


def test_path_analysis_and_normalization_match_materialized_json(tmp_path):
    payload = {
        "title": "Indexed conversation",
        "messages": [
            {"role": "user", "content": "Question", "id": "u1", "created_at": "2026-01-01"},
            {"role": "assistant", "content": ["Answer ", {"text": "with a part"}], "id": "a1"},
            {"role": "system", "content": "skip", "omit": True},
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False).encode()
    path = tmp_path / "conversation.json"
    path.write_bytes(raw)

    path_document = _document(path)
    memory_document = SourceDocument("test-source", path.name, ".json", raw)
    indexed = analyze_documents([path_document])
    materialized = analyze_documents([memory_document])
    assert indexed.signature == materialized.signature
    assert indexed.mapping_candidates == materialized.mapping_candidates

    mapping = {
        "source_mode": "JSON",
        "conversation": {"title": "$.title"},
        "messages": {
            "locator": "$.messages[*]",
            "role": "$.role",
            "content": "$.content",
            "external_id": "$.id",
            "timestamp": "$.created_at",
        },
        "role_mapping": {"user": "user", "assistant": "assistant", "system": "system"},
        "noise_rules": [{"selector": "$.omit", "equals": True, "action": "IGNORE"}],
        "transforms": {"content": []},
    }
    draft = normalize_group([path_document], mapping, "test profile")[0]
    assert draft.stream_records is not None
    assert draft.title == "Indexed conversation"
    assert [message.display_text for message in draft.messages] == [
        "Question",
        "Answer \n\nwith a part",
    ]
    assert [message.source_json_index for message in draft.messages] == [0, 1]
    assert draft.message_count == 2


def test_disk_index_scans_long_primitive_without_a_fixed_token_cap(tmp_path):
    path = tmp_path / "long-number.json"
    path.write_bytes(
        b'{"messages":[{"role":"user","content":"q"},{"role":"assistant","content":"a"}],"opaque":'
        + b"9" * 20_000
        + b"}"
    )
    with JsonDiskIndex(path) as index:
        root = index.root_id
        assert root is not None
        opaque = index.child(root, "opaque")
        assert opaque is not None
        assert index.node_kind(opaque) == "integer"


def test_path_analysis_keeps_no_message_structure_diagnostic(tmp_path):
    path = tmp_path / "not-a-conversation.json"
    path.write_text('{"items":[{"name":"one"},{"name":"two"}]}', encoding="utf-8")
    with pytest.raises(AdaptiveImportError) as caught:
        analyze_documents([_document(path)])
    assert caught.value.code == "NO_MESSAGE_STRUCTURE"


def test_exporter_json_builtin_uses_disk_index_and_spooled_messages(tmp_path):
    payload = {
        "metadata": {
            "powered_by": "ChatGPT Exporter",
            "title": "Disk-backed exporter",
            "link": "https://chatgpt.com/c/conversation-123",
            "dates": {"created": "2026-01-01", "updated": "2026-01-02", "exported": "2026-01-03"},
        },
        "messages": [
            {"role": "prompt", "say": "Question", "time": "2026-01-01T00:00:00Z"},
            {"role": "response", "say": "A" * (300 * 1024), "time": "2026-01-01T00:00:01Z"},
            {"role": "prompt", "say": "   "},
            "not an object",
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False).encode()
    path = tmp_path / "exporter.json"
    path.write_bytes(raw)

    streamed = normalize_builtin("builtin:chat-reader-exporter", [_document(path)])[0]
    materialized = align_exporter_sources(parse_exporter_json(raw), None).conversation
    assert materialized is not None
    assert streamed.stream_records is not None
    assert streamed.title == materialized.title == "Disk-backed exporter"
    assert streamed.external_source_id == materialized.external_source_id == "conversation-123"
    assert streamed.created_at == materialized.created_at == "2026-01-01"
    assert streamed.updated_at == materialized.updated_at == "2026-01-02"
    assert streamed.imported_at == materialized.imported_at == "2026-01-03"
    assert streamed.message_count == materialized.message_count == 2
    assert streamed.prompt_count == materialized.prompt_count == 1
    assert streamed.response_count == materialized.response_count == 1
    assert streamed.empty_message_count == materialized.empty_message_count == 1
    assert [(message.role, message.order_key, message.turn_index, message.display_text) for message in streamed.messages] == [
        (message.role, message.order_key, message.turn_index, message.display_text)
        for message in materialized.messages
    ]
    assert streamed.warnings == materialized.warnings


def test_exporter_json_analysis_does_not_decode_message_bodies(tmp_path, monkeypatch):
    path = tmp_path / "large-exporter.json"
    with path.open("wb") as output:
        output.write(b'{"metadata":{},"messages":[{"role":"prompt","say":"')
        output.write(b"x" * (2 * 1024 * 1024))
        output.write(b'"}]}')

    original_read = JsonDiskIndex.read

    def reject_large_node_reads(index, node_id):
        _, start, end = index._node(node_id)
        if end - start > 1024:
            raise AssertionError("analysis must not decode a message body")
        return original_read(index, node_id)

    monkeypatch.setattr(JsonDiskIndex, "read", reject_large_node_reads)
    analysis = analyze_documents([_document(path)])
    assert analysis.signature["builtin"] == "chatgpt-exporter-json"


def test_json_markdown_id_relation_joins_disk_backed_sequences(tmp_path):
    json_path = tmp_path / "conversation.json"
    json_path.write_text(
        json.dumps({
            "title": "Join by ID",
            "messages": [
                {"role": "user", "content": "JSON question", "id": "u1"},
                {"role": "assistant", "content": "JSON answer", "id": "a1"},
            ],
        }),
        encoding="utf-8",
    )
    markdown_path = tmp_path / "conversation.md"
    markdown_path.write_text(
        "# Companion\n\n"
        "## Assistant - id:a1\n\nMarkdown answer\n\n"
        "## User - id:u1\n\nMarkdown question\n",
        encoding="utf-8",
    )
    mapping = {
        "source_mode": "JSON_MARKDOWN",
        "json": {
            "source_mode": "JSON",
            "conversation": {"title": "$.title"},
            "messages": {
                "locator": "$.messages[*]",
                "role": "$.role",
                "content": "$.content",
                "external_id": "$.id",
            },
            "role_mapping": {"user": "user", "assistant": "assistant"},
            "noise_rules": [],
            "transforms": {"content": []},
        },
        "markdown": {
            "source_mode": "MARKDOWN",
            "conversation": {"title": "FIRST_H1_OR_FILENAME"},
            "messages": {
                "boundary": {"kind": "HEADING", "level": 2},
                "external_id": "BOUNDARY_METADATA_ID",
                "timestamp": "BOUNDARY_METADATA_TIMESTAMP",
            },
            "role_mapping": {"User": "user", "Assistant": "assistant"},
            "noise_rules": [{"region": "PREAMBLE", "action": "IGNORE"}],
            "transforms": {},
        },
        "relation": {
            "type": "ID",
            "content_source": "MARKDOWN",
            "role_source": "JSON",
            "timestamp_source": "JSON",
        },
    }
    draft = normalize_group(
        [_document(json_path), _document(markdown_path)],
        mapping,
        "paired profile",
    )[0]
    assert draft.stream_records is not None
    assert draft.title == "Join by ID"
    assert [(message.role, message.display_text, message.source_message_id) for message in draft.messages] == [
        ("user", "Markdown question", "u1"),
        ("assistant", "Markdown answer", "a1"),
    ]


@pytest.mark.parametrize("compressed", [False, True])
def test_canjson_v2_path_parser_spools_plain_and_gzip_sources(tmp_path, monkeypatch, compressed):
    import app.services.import_pipeline.context_canjson_stream as stream_module

    root = tmp_path / "imports"
    root.mkdir()
    monkeypatch.setattr(stream_module, "get_settings", lambda: SimpleNamespace(
        import_storage_dir=str(root),
        canjson_max_line_bytes=1024 * 1024,
        canjson_max_json_depth=64,
        canjson_max_messages=1000,
        canjson_max_compression_ratio=100,
    ))
    records = [
        {
            "record_type": "manifest",
            "format": "chat-reader-canonical-jsonl",
            "version": 2,
            "conversation": {"id": "conversation-1", "title": "Disk-backed"},
            "selection": {"message_count": 2},
        },
        {
            "record_type": "message", "id": "message-1", "seq": 1,
            "order_key": "000001", "role": "user",
            "current_version": {"id": "version-1", "content_markdown": "Question"},
        },
        {
            "record_type": "message", "id": "message-2", "seq": 2,
            "order_key": "000002", "role": "assistant",
            "current_version": {"id": "version-2", "content_markdown": "Answer"},
        },
        {"record_type": "end", "record_count": 4, "message_count": 2},
    ]
    raw = b"".join(json.dumps(item, separators=(",", ":")).encode() + b"\n" for item in records)
    path = root / ("conversation.jsonl.gz" if compressed else "conversation.jsonl")
    path.write_bytes(gzip.compress(raw) if compressed else raw)

    parsed = parse_canjson_v2_path(path, compressed=compressed).conversation
    expected = parse_canjson_v2(raw).conversation
    assert parsed.stream_records is not None
    assert parsed.title == expected.title == "Disk-backed"
    assert [(item.role, item.display_text, item.source_message_id) for item in parsed.messages] == [
        (item.role, item.display_text, item.source_message_id) for item in expected.messages
    ]


def test_canjson_v1_path_parser_indexes_messages_and_private_notes(tmp_path, monkeypatch):
    import app.services.import_pipeline.canjson_v1_stream as stream_module

    root = tmp_path / "imports-v1"
    root.mkdir()
    monkeypatch.setattr(stream_module, "get_settings", lambda: SimpleNamespace(
        import_storage_dir=str(root),
        canjson_max_json_depth=64,
        canjson_max_messages=1000,
    ))
    payload = {
        "format": "chat-reader-canonical-export",
        "version": 1,
        "conversation": {"id": "conversation-1", "title": "V1 indexed"},
        "messages": [
            {
                "id": "message-1", "role": "user", "order_key": "000001",
                "current_version": {"id": "version-1", "content_markdown": "Question"},
            },
            {
                "id": "message-2", "role": "assistant", "order_key": "000002",
                "current_version": {"id": "version-2", "content_markdown": "Answer"},
            },
        ],
        "annotations": [
            {"id": "annotation-1", "message_id": "message-2", "quote": "Answer"},
        ],
        "notebook": {"id": "notebook-1", "title": "Notes", "blocks": []},
    }
    raw = json.dumps(payload, ensure_ascii=False).encode()
    path = root / "conversation.json"
    path.write_bytes(raw)

    parsed = parse_canjson_v1_path(path).conversation
    expected = parse_canjson_v1(raw).conversation
    assert parsed.stream_records is not None
    assert parsed.title == expected.title == "V1 indexed"
    assert [(item.role, item.display_text) for item in parsed.messages] == [
        (item.role, item.display_text) for item in expected.messages
    ]
    assert parsed.notebooks == expected.notebooks
    assert parsed.stream_records[1]["annotations"] == payload["annotations"]
