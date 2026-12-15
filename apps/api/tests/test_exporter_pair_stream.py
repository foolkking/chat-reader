"""Synthetic parity, disk-only analysis, and replay of paired import paths."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

from app.services.adaptive_import.analysis import analyze_documents
from app.services.adaptive_import.contracts import SourceDocument
from app.services.adaptive_import.profiles import match_builtin, normalize_builtin
from app.services.import_pipeline.exporter_aligner import align_exporter_sources
from app.services.import_pipeline.exporter_json_parser import parse_exporter_json
from app.services.import_pipeline.exporter_markdown_parser import parse_exporter_markdown
from test_import_preview_api import client  # noqa: F401


def sources(*, timed=True, mismatch=False, repeat=1):
    messages = []
    lines = ["# 中文 🧭", "Created: 2026-01-01", ""]
    for i in range(repeat):
        for heading, text in [("Prompt", "问题？"), ("Response", "答案一\r\n\r\n第二段")]:
            stamp = f"2026-01-01 {i // 60:02}:{i % 60:02}:0{len(messages) % 2}" if timed else None
            messages.append({"role": heading, "time": stamp, "say": text})
            lines.extend([f"## {heading}:", stamp or "", "", "另一份文件" if mismatch and heading == "Response" else text, ""])
    return json.dumps({"metadata": {"title": "中文 🧭", "powered_by": "ChatGPT Exporter"},
                       "messages": messages}, ensure_ascii=False).encode(), "\r\n".join(lines).encode()


@pytest.mark.parametrize("timed,mismatch", [(True, False), (False, False), (True, True), (False, True)])
def test_exporter_pair_parity_after_closing_temporary_indexes(tmp_path, monkeypatch, timed, mismatch):
    raw, companion = sources(timed=timed, mismatch=mismatch)
    parsed = parse_exporter_json(raw)
    original = align_exporter_sources(parsed, parse_exporter_markdown(companion, parsed.messages)).conversation
    paths = [tmp_path / "fixture.json", tmp_path / "fixture.md"]
    paths[0].write_bytes(raw)
    paths[1].write_bytes(companion)
    documents = [SourceDocument(str(i), path.name, path.suffix, b"", path=path) for i, path in enumerate(paths)]
    original_read = Path.read_bytes

    def guard(path):
        assert path not in paths, "Source was unexpectedly materialized"
        return original_read(path)

    monkeypatch.setattr(Path, "read_bytes", guard)
    analysis = analyze_documents(documents)
    key = match_builtin(analysis, documents).key
    assert key == "builtin:chat-reader-exporter"
    indexed = normalize_builtin(key, documents)[0]
    assert indexed.stream_records is not None
    assert replace(indexed, messages=list(indexed.messages), stream_records=None) == original
    assert normalize_builtin(key, documents[::-1])[0].stream_records.path == indexed.stream_records.path
    paths[1].write_bytes(companion + b"\r\n")
    assert normalize_builtin(key, documents)[0].stream_records.path != indexed.stream_records.path


def test_legacy_markdown_first_pair_does_not_read_whole_source_and_commits(client, monkeypatch):
    raw, companion = sources(repeat=5)
    original_read = Path.read_bytes

    def guard(path):
        assert path.name not in {"pair.json", "pair.markdown"}
        return original_read(path)

    monkeypatch.setattr(Path, "read_bytes", guard)
    response = client.post("/api/imports/preview", files=[
        ("files", ("pair.markdown", companion, "text/markdown")),
        ("files", ("pair.json", raw, "application/json")),
    ])
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["can_commit"] and preview["conversation_preview"]["message_count"] == 10
    assert [item["filename"] for item in preview["files"]] == ["pair.markdown", "pair.json"]
    result = client.post(preview["commit_endpoint"])
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "committed"
    assert result.json()["message_count"] == 10


def test_indexed_preview_accepts_single_role_markdown_only_when_json_confirms_it(client):
    timestamp = "2026/8/7 20:05:18"
    source = json.dumps({
        "metadata": {"title": "Synthetic paired response", "powered_by": "ChatGPT Exporter"},
        "messages": [{"role": "Response", "say": "Matched synthetic answer", "time": timestamp}],
    }).encode()
    companion = f"# Synthetic paired response\n\n## Response\n{timestamp}\n\nMatched synthetic answer\n".encode()
    accepted = client.post("/api/imports/preview", files=[
        ("files", ("paired.json", source, "application/json")),
        ("files", ("paired.md", companion, "text/markdown")),
    ])

    assert accepted.status_code == 200, accepted.text
    preview = accepted.json()
    assert preview["can_commit"] is True
    assert preview["conversation_preview"]["message_count"] == 1
    assert preview["conversation_preview"]["alignment_status"] == "exact_match"

    dated_but_unrelated = companion.replace(timestamp.encode(), b"2026/8/8 20:05:18")
    unmatched = client.post("/api/imports/preview", files=[
        ("files", ("paired.json", source, "application/json")),
        ("files", ("notes.md", dated_but_unrelated, "text/markdown")),
    ])
    assert unmatched.status_code == 200, unmatched.text
    unmatched_preview = unmatched.json()
    assert unmatched_preview["can_commit"] is False
    assert unmatched_preview["commit_endpoint"] is None
    assert unmatched_preview["conversation_preview"]["alignment_status"] == "conflict_detected"


def test_paired_adaptive_worker_uses_path_sources(client, monkeypatch):
    from app.services.adaptive_import import service
    from test_adaptive_import_api import _create

    raw, companion = sources(repeat=4)
    original = service._group_documents
    observed = []

    def checked(record, group):
        documents = original(record, group)
        assert all(item.path and not item.content for item in documents)
        observed.append(len(documents))
        return documents

    monkeypatch.setattr(service, "_group_documents", checked)
    session = _create(client, [("pair.json", raw, "application/json"), ("pair.md", companion, "text/markdown")])
    assert 2 in observed
    assert session["groups"][0]["mode"] == "JSON_MARKDOWN"
    assert session["state"] == "READY", session["state"]
