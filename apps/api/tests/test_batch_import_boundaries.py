"""Selection binding, atomic publication and bounded temporary state."""
import hashlib
import io
import json
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app.api.routes import imports
from app.core.config import get_settings
from app.core.database import get_db
from app.main import app
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.export_artifact import ExportArtifact
from app.models.import_record import ImportRecord
from app.models.project_conversation import ProjectConversation
from app.services import import_queue
from app.services.adaptive_import import disk_counter, service, source_preview
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.adaptive_import.ordering import indexed_sources
from app.services.assets.scanner import AssetScanError, ScanResult
from app.services.canonical import persistence
from app.services.canonical.persistence import CommitImportError, commit_import_preview
from app.services.extension_results import public_failure
from app.services.ownership import OwnershipScope
from app.services.projects.project_service import create_project
from test_adaptive_import_api import _complete_analysis, _create, _json_bytes, _save_family_mapping, _save_mapping
from test_conversation_batch_export import queue, run, state  # noqa: F401
from test_import_preview_api import client  # noqa: F401
from test_reader_extension import ROWS, package


@pytest.fixture
def ready(state):
    factory, _, owners, _ = state
    job = queue(state)
    run(factory, job)
    with factory() as db:
        archive = db.query(ExportArtifact).filter_by(job_id=job).one()
        record = service.begin_session(db, 1, owner_user_id=owners[0])
        service.add_session_source(db, record, "sample.zip", Path(archive.storage_uri).read_bytes())
        service.finalize_session(db, record)
        assert record.session_state == "READY"
        yield db, record, owners


def test_large_fingerprints_are_bound_once_and_legacy_previews_still_verify(ready):
    db, record, _ = ready
    group = record.input_groups[0]
    family = next(item for item in record.structure_families if item.id == group.family_id)
    record.source_fingerprint = ",".join(["a" * 64] * 15000)
    with indexed_sources(record):
        source_preview.save_preview(record, group, family, [], first_conversation=0)
        preview = source_preview.read_preview(record, group, family)
        assert preview["source_fingerprint"] == "sha256:" + hashlib.sha256(record.source_fingerprint.encode()).hexdigest()
        record.source_fingerprint += ",changed"
        with pytest.raises(AdaptiveImportError, match="Sources changed"):
            source_preview.read_preview(record, group, family)

    # Simulate an existing preview with a literal multi-source fingerprint.
    record.source_fingerprint = "a" * 64 + "," + "b" * 64
    saved = group.profile_resolution[source_preview.KEY]
    path = Path(get_settings().import_storage_dir) / str(record.id) / "source-previews" / saved["filename"]
    preview["source_fingerprint"] = saved["binding"]["source_fingerprint"] = record.source_fingerprint
    path.write_bytes(json.dumps(preview).encode())
    saved["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    assert source_preview.read_preview(record, group, family) == preview


def test_invalid_ranges_fail_before_publication_and_old_drafts_keep_provenance(ready):
    db, record, _ = ready
    before = db.query(Conversation).count()
    group = record.input_groups[0]
    group.profile_resolution = {**group.profile_resolution, source_preview.KEY: {
        **group.profile_resolution[source_preview.KEY], "conversation_count": "broken",
    }}
    db.commit()
    with pytest.raises(CommitImportError, match="source range"):
        commit_import_preview(record.id, db)
    assert db.query(Conversation).count() == before
    all_ids = {str(item.id) for item in record.artifacts}
    for group in record.input_groups:
        old = dict(group.profile_resolution[source_preview.KEY])
        del old["conversation_count"], old["first_conversation"]
        group.profile_resolution = {**group.profile_resolution, source_preview.KEY: old}
    db.commit()
    result = commit_import_preview(record.id, db)
    assert len(result.conversation_ids) == 2
    for cid in result.conversation_ids:
        event = db.query(ConversationEvent).filter_by(conversation_id=cid, event_type="conversation_imported").one()
        assert set(event.payload["source_artifact_ids"]) == all_ids


def test_destination_rechecked_and_reverse_manual_order_appends_at_the_visible_end(ready):
    db, record, owners = ready
    projects = [create_project(db, name="target", description=None, color=None, icon=None,
                               ownership_scope=OwnershipScope(owner)) for owner in owners]
    own, foreign = projects
    own.is_archived = True
    own.conversation_sort = {"mode": "custom", "direction": "desc"}
    before = db.query(Conversation).count()
    for project in (foreign, own):
        record.analysis_summary = {**record.analysis_summary, "commit_options": {"project_id": str(project.id)}}
        db.commit()
        with pytest.raises(CommitImportError, match="no longer available"):
            commit_import_preview(record.id, db)
        db.rollback()
        assert db.query(Conversation).count() == before
    own.is_archived = False
    db.commit()
    result = commit_import_preview(record.id, db)
    rows = db.query(ProjectConversation).filter_by(project_id=own.id).order_by(ProjectConversation.sort_order.desc()).all()
    assert [item.conversation_id for item in rows] == list(result.conversation_ids)
    assert [item.sort_order for item in rows] == [-1024, -2048]
    assert db.query(ProjectConversation).filter_by(project_id=foreign.id).count() == 0


def test_heading_counter_spills_without_losing_repeats_and_cleans_up_on_interruption(tmp_path, monkeypatch):
    monkeypatch.setattr(disk_counter, "current_budget", lambda: SimpleNamespace(streaming=True, scratch_directory=tmp_path))
    with pytest.raises(InterruptedError), disk_counter.heading_counts() as counts:
        for i in range(64):
            counts[str(i)] = i + 1
        counts["0"] = counts.get("0", 0) + 1
        assert not list(tmp_path.iterdir())
        counts["64"] = 65
        assert list(tmp_path.glob(".heading-counts-*.sqlite"))
        assert counts.get("0", 0) == 2
        assert all(counts.get(str(i), 0) == i + 1 for i in range(1, 65))
        raise InterruptedError
    assert not list(tmp_path.iterdir())
    with disk_counter.heading_counts() as counts:
        counts["长" * 129] = 3
        assert list(tmp_path.glob(".heading-counts-*.sqlite"))
        assert counts.get("长" * 129, 0) == 3
    assert not list(tmp_path.iterdir())


@pytest.fixture
def import_factory(client):
    generator = app.dependency_overrides[get_db]()
    try:
        yield sessionmaker(bind=next(generator).get_bind(), expire_on_commit=False)
    finally:
        generator.close()


def test_web_reader_hash_mismatch_is_not_an_editable_mapping(client, import_factory):
    from app.services.background_jobs import claim_next_job, process_background_job

    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(package(ROWS))) as src, zipfile.ZipFile(buf, "w") as dst:
        for name in src.namelist():
            dst.writestr(name, b"modified,valid CRC" if name.startswith("assets/") else src.read(name))
    url = "/api/adaptive-import/sessions"
    response = client.post(url, files={"files": ("reader.zip", buf.getvalue(), "application/zip")})
    assert response.status_code == 201
    queued = response.json()
    with import_factory() as db:
        job_id = claim_next_job(db, job_type="adaptive_import_analysis")
        assert str(job_id) == queued["analysis_task_id"]
        db.commit()
    process_background_job(job_id, session_factory=import_factory)
    session = client.get(f"{url}/{queued['import_id']}").json()
    assert session["state"] == "FAILED" and session["phase"] == "analysis_failed"
    assert session["failure"] == {
        "code": "READER_PACKAGE_INVALID", "stage": "archive", "retryable": False,
        "details": {"reason": "asset_digest", "entry_index": 1},
    }
    assert not session["can_import"] and session["groups"] == []
    assert client.post(f"/api/imports/{queued['import_id']}/commit").status_code == 409
    assert client.get("/api/conversations").json() == []


@pytest.mark.parametrize("worker", [False, True])
@pytest.mark.parametrize("infected", [False, True])
def test_attachment_rejection_rolls_back_and_preserves_recovery(client, import_factory, monkeypatch, worker, infected):
    session = _create(client, [("reader.zip", package(ROWS), "application/zip")])
    assert session["state"] == "READY"
    iid = uuid.UUID(session["import_id"])
    url = f"/api/imports/{iid}"
    code = "IMPORT_ATTACHMENT_BLOCKED" if infected else "IMPORT_SCANNER_UNAVAILABLE"

    def scanner(_path):
        if infected:
            return ScanResult(status="infected", provider="synthetic", allowed_by_policy=False)
        raise AssetScanError("private-scanner-address")

    with monkeypatch.context() as patch:
        patch.setattr(persistence, "scan_attachment", scanner)
        patch.setenv("IMPORT_COMMIT_INLINE", str(not worker).lower())
        get_settings.cache_clear()
        response = client.post(url + "/commit")
        if worker:
            assert response.status_code == 202
            with import_factory() as db:
                assert import_queue.claim_next_import(db) == iid
                db.commit()
            import_queue.process_import(iid, session_factory=import_factory)
        else:
            assert response.status_code == (400 if infected else 429)
            assert response.json()["detail"]["code"] == code
            assert "private-scanner-address" not in response.text
    get_settings.cache_clear()
    status = client.get(url + "/status").json()
    assert status["status"] == "failed" and status["error_message"] == code
    assert status["conversation_ids"] == []
    with import_factory() as db:
        record = db.get(ImportRecord, iid)
        assert record.completed_at and record.session_state == "FAILED"
        assert record.analysis_summary["failure"] == {"code": code, "stage": "commit", "retryable": not infected}
        assert public_failure(record) == {
            "code": code, "stage": "commit", "recovery": "system_support" if infected else "retry_existing",
        }
        assert db.query(Conversation).count() == 0
    if not infected:
        committed = client.post(url + "/commit")
        assert committed.status_code == 200 and committed.json()["message_count"] == len(ROWS)
        assert client.post(url + "/commit").json()["conversation_ids"] == committed.json()["conversation_ids"]
        assert len(client.get("/api/conversations").json()) == 1


@pytest.mark.parametrize("failure", ["unclassified", "database", "superseded", "lost_ack"])
def test_commit_receipt_belongs_to_the_attempt_that_wrote_it(client, import_factory, monkeypatch, failure):
    session = _create(client, [("reader.zip", package(ROWS), "application/zip")])
    iid = uuid.UUID(session["import_id"])
    url = f"/api/imports/{iid}"

    def interrupt(import_id, db):
        if failure == "unclassified":
            raise CommitImportError("private-source-path")
        if failure == "superseded":
            record = db.get(ImportRecord, import_id)
            record.attempt_count += 1
            record.phase = "writing"
            db.commit()
        if failure == "lost_ack":
            commit_import_preview(import_id, db)
        raise SQLAlchemyError("private-source-path")

    with monkeypatch.context() as patch:
        patch.setattr(imports, "commit_import_preview", interrupt)
        result = client.post(url + "/commit")
    assert "private-source-path" not in result.text
    status = client.get(url + "/status")
    assert "private-source-path" not in status.text
    with import_factory() as db:
        record = db.get(ImportRecord, iid)
        assert db.query(Conversation).count() == int(failure == "lost_ack")
        if failure == "lost_ack":
            assert result.status_code == 200 and status.json()["status"] == "committed"
            assert len(result.json()["conversation_ids"]) == 1
            assert client.post(url + "/commit").json()["conversation_ids"] == result.json()["conversation_ids"]
        elif failure == "superseded":
            assert result.status_code == 202 and status.json()["status"] == "processing"
            assert record.phase == "writing" and record.error_message is None and record.completed_at is None
        else:
            assert result.status_code == (400 if failure == "unclassified" else 500)
            assert status.json()["status"] == "failed" and record.completed_at
            assert record.analysis_summary["failure"]["code"] == "TASK_FAILED"


@pytest.mark.parametrize("extension", ["TXT", "html", "htm"])
def test_transcript_unknown_length_roundtrip(client, extension):
    question = "问 Ω $x^2$ & 文字"
    answer = "答 🪶\n\n```mermaid\nflowchart LR\nA-->B\n```"
    if extension == "TXT":
        content = f"## User\n\n{question}\n\n## Assistant\n\n{answer}"
    else:
        content = (
            '<html><head><title>Not a title</title></head><body>'
            '<article data-message-author-role="user">问 Ω $x^2$ &amp; 文字</article>'
            '<div aria-hidden="true"><div>not a message</div></div><script>private()</script>'
            '<article data-message-author-role="assistant"><p>答 🪶</p>'
            '<pre><code class="language-mermaid">flowchart LR<br>A--&gt;B</code></pre></article>'
            '</body></html>'
        )
    raw = content.encode("utf-8-sig")
    name = f"示例 #1.{extension}"
    url = "/api/adaptive-import/sessions"
    form = client.build_request("POST", url, files={"files": (name, raw, "text/plain")})
    body = form.read()
    response = client.post(url, headers={"Content-Type": form.headers["content-type"]},
                           content=(body[i:i + 37] for i in range(0, len(body), 37)))
    assert "content-length" not in response.request.headers
    assert response.status_code == 201, response.text
    session = _complete_analysis(client, response.json())
    assert session["groups"][0]["files"][0]["filename"] == name
    root = Path(get_settings().import_storage_dir) / session["import_id"]
    assert not list(root.glob(".html-*"))
    assert any(f.read_bytes() == raw for f in root.iterdir() if f.is_file())
    session = _save_mapping(client, session)
    assert session["can_import"] and session["message_count"] == 2
    result = client.post(f"/api/imports/{session['import_id']}/commit")
    assert result.status_code == 200, result.text
    cid, = result.json()["conversation_ids"]
    items = client.get(f"/api/conversations/{cid}/message-window").json()["items"]
    assert [item["current_version"]["display_text"] for item in items] == [question, answer]
    assert not root.exists()


def test_html_failure_is_local_to_its_group_and_can_be_replaced(client):
    raw = "一行普通文本，保留 Unicode Ω".encode()
    session = _create(client, [
        ("same.txt", raw, "text/plain"),
        ("same.html", b"<script>only()</script>", "text/html"),
    ])
    good, = [f for f in session["families"] if f["resolution_status"] != "INVALID"]
    if good["resolution_status"] == "UNKNOWN":
        session = _save_family_mapping(client, session, good, "Plain text")
    assert session["state"] == "RESOLVING" and not session["can_import"]
    bad, = [g for g in session["groups"] if g["diagnostics"]]
    assert bad["diagnostics"][0]["code"] == "HTML_TRANSCRIPT_INVALID"
    iid = session["import_id"]
    repair = client.put(f"/api/adaptive-import/sessions/{iid}/artifacts/{bad['files'][0]['artifact_id']}",
                        files={"file": ("corrected.htm", b"<p>second</p>", "text/html")})
    assert repair.status_code == 200, repair.text
    session = repair.json()
    assert session["import_id"] == iid and session["can_import"] and session["conversation_count"] == 2
    ids = client.post(f"/api/imports/{iid}/commit").json()["conversation_ids"]
    assert len(set(ids)) == 2
    windows = [client.get(f"/api/conversations/{cid}/message-window").json()["items"] for cid in ids]
    assert [[m["current_version"]["display_text"] for m in window] for window in windows] == [[raw.decode()], ["second"]]


def test_loose_transcripts_do_not_steal_json_companion_and_can_be_regrouped(client):
    session = _create(client, [
        ("same.json", _json_bytes(), "application/json"),
        ("same.txt", b"## User\n\nHello\n\n## Assistant\n\nWorld", "text/plain"),
        ("same.htm", b"<h2>User</h2>Hello<h2>Assistant</h2>World", "text/html"),
        ("same.md", b"## User\n\nHello\n\n## Assistant\n\nWorld", "text/markdown"),
    ])
    assert [g["mode"] for g in session["groups"]] == ["JSON_MARKDOWN", "MARKDOWN", "MARKDOWN"]
    assert [f["filename"] for f in session["groups"][0]["files"]] == ["same.json", "same.md"]
    ids = {f["filename"]: f["artifact_id"] for g in session["groups"] for f in g["files"]}
    url = f"/api/adaptive-import/sessions/{session['import_id']}/groups"

    def regroup(pairs):
        return client.put(url, json={"groups": [{"artifact_ids": [ids[name] for name in pair]} for pair in pairs]})

    invalid = regroup([["same.json"], ["same.txt", "same.htm"], ["same.md"]])
    assert invalid.status_code == 422 and invalid.json()["detail"]["code"] == "GROUP_AMBIGUOUS"
    result = regroup([["same.json", "same.htm"], ["same.txt"], ["same.md"]])
    assert result.status_code == 200, result.text
    session = result.json()
    assert [f["filename"] for f in session["groups"][0]["files"]] == ["same.json", "same.htm"]
    assert all(g["grouping_status"] == "RESOLVED" for g in session["groups"])
    assert all(f["resolution_status"] != "INVALID" for f in session["families"])


def test_html_stream_boundaries_hidden_code_links_and_cleanup(tmp_path, monkeypatch):
    from app.services.adaptive_import import html_transcript as html

    monkeypatch.setattr(html, "CHUNK_BYTES", 31)
    path = tmp_path / "text.htm"
    hidden = "discard" * 400
    path.write_text(
        f"<head><script>{hidden}</script></head><!--{hidden}--><p>Hello"
        '<a href=" javascript:alert(1)">!</a></p><div hidden>ignore</div>'
        '<a href="files/演示 (1).txt">[文档]</a><img alt="A]" src="assets/one.svg">'
        '<img alt="web" src="https://example.invalid/image.png">'
        '<pre><code class="language-md">```\n## Assistant\n```</code></pre>',
        encoding="utf-8",
    )
    with html.markdown_projection(path) as converted:
        assert converted.read_text("utf-8") == (
            "Hello!\n\n[\\[文档\\]](<files/演示 (1).txt>)![A\\]](assets/one.svg)"
            "[web](https://example.invalid/image.png)\n\n````md\n```\n## Assistant\n```\n````"
        )
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("raw", [
    b"<script>no body</script>", b"<p>begin</p><pre>unterminated",
    b"<p>begin</p><!--hidden", b'<img src="data:text/html,not-local">', b"<p>\xff</p>",
])
def test_invalid_html_never_publishes_partial_projection(tmp_path, raw):
    from app.services.adaptive_import.html_transcript import markdown_projection

    path = tmp_path / "text.html"
    path.write_bytes(raw)
    with pytest.raises(AdaptiveImportError) as caught, markdown_projection(path):
        pytest.fail("an incomplete transcript escaped its parsing unit")
    assert caught.value.code == ("MARKDOWN_ENCODING_INVALID" if b"\xff" in raw else "HTML_TRANSCRIPT_INVALID")
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == raw


def test_html_does_not_turn_resource_wait_into_invalid_input(tmp_path, monkeypatch):
    from app.services.adaptive_import import html_transcript as html
    from app.services.uploads import UploadLimitError

    path = tmp_path / "example.html"
    path.write_text("<pre>code</pre>", encoding="utf-8")
    pressure = UploadLimitError("IMPORT_MEMORY_PRESSURE", "waiting", status_code=429)

    def wait():
        raise pressure

    monkeypatch.setattr(html, "checkpoint", wait)
    with pytest.raises(UploadLimitError) as caught, html.markdown_projection(path):
        pytest.fail("resource pressure must interrupt projection")
    assert caught.value is pressure and list(tmp_path.iterdir()) == [path]


def test_resumed_part_replaces_only_unacknowledged_suffix(tmp_path):
    from fastapi import HTTPException
    from app.services.adaptive_import import web_upload

    path = tmp_path / "sample.html"
    path.write_bytes(b"start-unacknowledged")

    def transfer(offset, data, digest=None):
        upload = SimpleNamespace(size=len(data), file=io.BytesIO(data))
        web_upload._write(path, offset, len(data), upload, digest or hashlib.sha256(data).hexdigest())

    transfer(6, b"new")
    assert path.read_bytes() == b"start-new"
    with pytest.raises(HTTPException) as caught:
        transfer(10, b"gap")
    assert caught.value.status_code == 409 and path.read_bytes() == b"start-new"
    with pytest.raises(HTTPException) as caught:
        transfer(9, b"wrong", "0" * 64)
    assert caught.value.status_code == 422 and path.read_bytes() == b"start-new"
    transfer(9, b"-end")
    assert path.read_bytes() == b"start-new-end"
