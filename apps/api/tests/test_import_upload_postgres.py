"""Real upload admission/receipt races on the disposable PostgreSQL harness."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event

import pytest
from fastapi import HTTPException, Response, UploadFile
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.api.routes.adaptive_imports import create_adaptive_import_session, get_adaptive_upload_receipt
from app.core.config import get_settings
from app.models.background_job import BackgroundJob
from app.models.import_record import ImportRecord
from app.models.user import User
from app.services.ownership import OwnershipScope
from test_import_profile_postgres import isolated_schema as _isolated_schema

isolated_schema = _isolated_schema

pytestmark = pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
                              reason="requires explicitly selected disposable PostgreSQL")


@pytest.mark.parametrize("first_commits", [True, False])
def test_inflight_same_key_never_waits_or_duplicates_and_read_receipt_never_takes_write_lock(
    isolated_schema, tmp_path, monkeypatch, first_commits,
):
    engine, migrate = isolated_schema
    migrate("head")
    monkeypatch.setenv("IMPORT_STORAGE_DIR", str(tmp_path / "imports"))
    monkeypatch.setattr("app.services.uploads.available_memory_bytes", lambda: 16 * 1024**3)
    get_settings.cache_clear()
    with Session(engine) as db:
        user = User(normalized_email="synthetic-upload-race@example.test")
        db.add(user); db.commit(); owner_id = user.id
    key, scope = uuid.uuid4(), OwnershipScope(owner_id)
    held, release = Event(), Event()

    def admit(*, hold=False):
        with Session(engine) as db:
            db.execute(text("SET LOCAL statement_timeout = '1500ms'"))
            if hold:
                def before_commit(_db):
                    held.set()
                    assert release.wait(15)
                    if not first_commits:
                        raise RuntimeError("synthetic pre-commit failure")
                event.listen(db, "before_commit", before_commit)
            source = UploadFile(filename="synthetic.md", file=BytesIO(b"# Synthetic\n\n## User\nQuestion"))
            try:
                return create_adaptive_import_session(files=[source], repair_profile_id=None,
                    target_project_id=None, idempotency_key=key, db=db, ownership_scope=scope)
            finally:
                source.file.close()
                db.rollback()

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(admit, hold=True)
            try:
                assert held.wait(10)
                with Session(engine) as db:
                    db.execute(text("SET LOCAL statement_timeout = '1500ms'"))
                    response = Response()
                    result = get_adaptive_upload_receipt(key, response, db, scope)
                    assert result == {"receipt": None}
                    assert response.headers["cache-control"] == "no-store"
                with pytest.raises(HTTPException) as error:
                    admit()
                assert error.value.status_code == 409
                assert error.value.detail["code"] == "IMPORT_UPLOAD_REQUEST_PENDING"
            finally:
                release.set()
            if first_commits:
                original = first.result(timeout=10)
            else:
                with pytest.raises(HTTPException) as error:
                    first.result(timeout=10)
                assert error.value.status_code == 500
                original = None
        repeated = admit()
        if original:
            assert repeated["import_id"] == original["import_id"]
        with Session(engine) as db:
            assert db.query(ImportRecord).count() == 1
            assert db.query(BackgroundJob).filter_by(job_type="adaptive_import_analysis").count() == 1
            receipt = get_adaptive_upload_receipt(key, Response(), db, scope)["receipt"]
            assert receipt["import_id"] == repeated["import_id"]
            assert receipt["task_id"] == repeated["analysis_task_id"]
    finally:
        get_settings.cache_clear()


def test_web_part_commit_lock_and_rolled_back_suffix_resume(isolated_schema, tmp_path, monkeypatch):
    import hashlib
    from app.models.source_artifact import SourceArtifact
    from app.services.adaptive_import import web_upload
    from app.services.adaptive_import.contracts import AdaptiveImportError

    engine, migrate = isolated_schema
    migrate('head')
    monkeypatch.setenv('IMPORT_STORAGE_DIR', str(tmp_path / 'imports'))
    get_settings.cache_clear()
    with Session(engine) as db:
        user = User(normalized_email='synthetic-chunks@example.test')
        db.add(user)
        db.commit()
        scope = OwnershipScope(user.id)
    key = uuid.uuid4()
    data = b'## User\n\nSynthetically staged file.'
    sha = hashlib.sha256(data)
    manifest = web_upload.Manifest(files=[web_upload.Source(
        name='test.md', size=len(data), root=hashlib.sha256(sha.digest()).hexdigest())])
    try:
        with Session(engine) as db:
            assert web_upload.start(db, scope, key, manifest) == {'offset': 0}
        with Session(engine) as holder, Session(engine) as db:
            web_upload.lock_upload_request(holder, scope, key)
            db.execute(text("SET LOCAL statement_timeout = '1500ms'"))
            with pytest.raises(AdaptiveImportError) as error:
                web_upload.start(db, scope, key, manifest)
            assert error.value.code == 'IMPORT_UPLOAD_REQUEST_PENDING'
            assert get_adaptive_upload_receipt(key, Response(), db, scope)['receipt'] is None

        def receive(db):
            with BytesIO(data) as body:
                upload = UploadFile(filename='part', file=body, size=len(data))
                return web_upload.receive(db, scope, key, 0, upload, sha.hexdigest())

        with Session(engine) as db:
            def interrupt(_db):
                raise RuntimeError('synthetic commit interruption')
            event.listen(db, 'before_commit', interrupt)
            with pytest.raises(RuntimeError, match='synthetic commit interruption'):
                receive(db)
            db.rollback()
        with Session(engine) as db:
            assert db.query(SourceArtifact).count() == db.query(BackgroundJob).count() == 0
            assert web_upload.start(db, scope, key, manifest) == {'offset': 0}
            session = receive(db)['session']
            assert web_upload.start(db, scope, key, manifest)['session']['import_id'] == session['import_id']
            assert db.query(SourceArtifact).one().sha256 == sha.hexdigest()
            assert db.query(ImportRecord).one().total_bytes == len(data)
            assert db.query(BackgroundJob).count() == 1
    finally:
        get_settings.cache_clear()
