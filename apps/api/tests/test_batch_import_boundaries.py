"""Selection binding, atomic publication and bounded temporary state."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import get_settings
from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.models.export_artifact import ExportArtifact
from app.models.project_conversation import ProjectConversation
from app.services.adaptive_import import disk_counter, service, source_preview
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.adaptive_import.ordering import indexed_sources
from app.services.canonical.persistence import CommitImportError, commit_import_preview
from app.services.ownership import OwnershipScope
from app.services.projects.project_service import create_project
from test_conversation_batch_export import queue, run, state  # noqa: F401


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
