import hashlib
import json
from pathlib import Path
import uuid
import zipfile

from test_import_preview_api import client  # noqa: F401
from test_message_editing_api import commit_edit_sample
from app.core.database import get_db
from app.main import app
from app.services.exporting.context_package import create_context_package


def test_actual_context_export_is_readable_by_acquisition(client):
    sample = commit_edit_sample(client)
    generator = app.dependency_overrides[get_db]()
    db = next(generator)
    try:
        artifact = create_context_package(db, conversation_id=uuid.UUID(sample['conversation_id']),
                                          job_id=uuid.uuid4(), scope_kind='full_conversation', start_message_id=None)
        path = Path(artifact.storage_uri)
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read('manifest.json'))
            assert manifest["format_version"] == "1.1"
            assert manifest["included_content"]["annotation_document"] is True
            assert manifest["extensions"]["chat_reader_annotation_export"]["status"] == "included"
            assert manifest["extensions"]["chat_reader_annotation_export"]["path"] == "annotations.md"
            assert "annotations.md" in z.namelist()
            assert manifest['conversation']['id'] == sample['conversation_id']
            for member, info in manifest['files'].items():
                data = z.read(member)
                assert hashlib.sha256(data).hexdigest() == info['sha256']
                assert len(data) == info['byte_size']
        from app.services.context_protocol.source import PackageSource
        from app.services.context_protocol.manifest import load_package_manifest
        from app.services.context_protocol.canonical_v2 import select_adapter
        with PackageSource(path) as source:
            parsed = load_package_manifest(source)
            adapter = select_adapter(source, parsed.entrypoint)
            messages = list(adapter.iter_messages())
            assert len(messages) == manifest['conversation']['message_count']
            assert all(m.descriptor.body_available for m in messages)
            assert any('Original user question' in (m.body_text or '') for m in messages)
        from app.services.context_protocol.inspection import inspect_package
        report = inspect_package(str(path), verify_hashes="all")
        assert report["annotation_document"]["status"] == "verified"
    finally:
        db.rollback()
        generator.close()


def test_context_reader_uses_scoped_archive_limits_without_leaking_to_other_readers(tmp_path):
    import pytest
    from app.services.context_protocol.source import PackageError, PackageSource
    from app.services.context_return import extract_direct_files
    from app.services.continuation_candidates import ContinuationError
    from app.services.processing_quotas import processing_values
    from app.services.quota_fields import EXTRA

    mib = 1024**2
    limits = {key: spec[3] for key, spec in EXTRA.items()}
    package = tmp_path / "return.context.zip"
    line = b'{"text":"' + b"x" * (8 * mib) + b'"}\n'
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("manifest.json", b"{}")
        archive.writestr("conversation.canjsonl", line)
        archive.writestr("continuation/current.md", b"saved")

    with processing_values({**limits, "bundle_entries": 2}):
        with pytest.raises(ContinuationError, match="CONTEXT_RETURN_TOO_LARGE") as failure:
            extract_direct_files(package)
        assert failure.value.status_code == 413
    with processing_values({**limits, "bundle_entries": 3, "bundle_object_mb": 9,
                            "bundle_expanded_mb": 9, "canonical_line_mb": 9}):
        assert extract_direct_files(package) == {"current": b"saved"}
        with PackageSource(package) as source:
            assert list(source.iter_record_lines("conversation.canjsonl")) == [line]
        with processing_values({**limits, "bundle_object_mb": 8}):
            with pytest.raises(PackageError, match="member resource limit"):
                PackageSource(package)
        assert extract_direct_files(package) == {"current": b"saved"}
    with processing_values({**limits, "bundle_object_mb": 0, "bundle_expanded_mb": 0,
                            "bundle_entries": 0, "archive_catalog_mb": 20}):
        with PackageSource(package) as source:
            assert source.limits.member > 4 * 1024**3
            assert source.limits.expanded > 4 * 1024**3
            assert source.limits.entries > 100_000
            assert source.limits.catalog == 20 * mib
    with PackageSource(package) as standalone:
        with pytest.raises(PackageError, match="JSONL record resource limit"):
            list(standalone.iter_record_lines("conversation.canjsonl"))

    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", b"{}")
        archive.writestr("conversation.canjsonl", b"x" * 65536)
        archive.writestr("continuation/current.md", b"saved")
    with processing_values({**limits, "bundle_ratio": 2}):
        with pytest.raises(ContinuationError, match="CONTEXT_RETURN_INVALID"):
            extract_direct_files(package)
    with processing_values({**limits, "bundle_ratio": 2000}):
        assert extract_direct_files(package) == {"current": b"saved"}
    for filename, reason in [("manifest.json", "CONTEXT_RETURN_TOO_LARGE"),
                             ("continuation/current.md", "CONTEXT_MEMBER_TOO_LARGE")]:
        with zipfile.ZipFile(package, "w") as archive:
            for name, data in [("manifest.json", b"{}"), ("conversation.canjsonl", b"{}"),
                               ("continuation/current.md", b"saved")]:
                archive.writestr(name, b"x" * (mib + 1) if name == filename else data)
        with processing_values({**limits, "archive_catalog_mb": 1}):
            with pytest.raises(ContinuationError, match=reason) as failure:
                extract_direct_files(package)
            assert failure.value.status_code == 413
