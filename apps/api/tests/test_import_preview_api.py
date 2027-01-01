from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.main import app
from app.models.user import User
from app.services import uploads
from app.services.ownership import LEGACY_OWNER_USER_ID


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    # Synthetic API fixtures exercise protocol/data contracts, not runner RAM.
    # Keep admission active: memory-boundary tests override this probe explicitly.
    # Do not patch the core probe used by the host/cgroup diagnostics tests.
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 16 * 1024**3)
    # Keep the existing v1/synchronous contract regressions explicit. The
    # bounded-ZIP suite enables v2 and exercises its worker/202 contract.
    monkeypatch.setenv("IMPORT_BOUNDED_ZIP_ENABLED", "false")
    monkeypatch.setenv("IMPORT_STORAGE_DIR", str(tmp_path / "storage" / "imports"))
    monkeypatch.setenv("EXPORT_STORAGE_DIR", str(tmp_path / "storage" / "exports"))
    monkeypatch.setenv("ASSET_STORAGE_DIR", str(tmp_path / "storage" / "assets"))
    monkeypatch.setenv("IMPORT_COMMIT_INLINE", "true")
    get_settings.cache_clear()

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    testing_session_local = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    # Match migration 0030: imported rows belong to a real legacy administrator.
    # Source-access checks must not be bypassed for orphaned fixture ownership.
    with testing_session_local() as db:
        db.add(User(id=LEGACY_OWNER_USER_ID, role="ADMIN", status="ACTIVE"))
        db.commit()

    def override_get_db() -> Generator[Session, None, None]:
        db = testing_session_local()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        # FastAPI can cache the override callable past this test. Break its
        # closure over the temporary database once all requests have ended.
        del testing_session_local
        engine.dispose()


def test_preview_exporter_json_and_read_artifacts(client: TestClient) -> None:
    response = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "export.json",
                b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[]}',
                "application/json",
            )
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["import_id"]
    assert payload["status"] == "previewed"
    assert len(payload["files"]) == 1

    file_payload = payload["files"][0]
    assert file_payload["artifact_id"]
    assert file_payload["source_profile"] == "chatgpt_exporter_json"
    assert file_payload["sha256"]
    assert "raw_storage_uri" not in file_payload

    artifacts_response = client.get(f"/api/imports/{payload['import_id']}/source-artifacts")
    assert artifacts_response.status_code == 200
    artifacts = artifacts_response.json()
    assert len(artifacts) == 1
    assert artifacts[0]["artifact_id"] == file_payload["artifact_id"]
    assert "raw_storage_uri" not in artifacts[0]

    warnings_response = client.get(f"/api/imports/{payload['import_id']}/warnings")
    assert warnings_response.status_code == 200
    assert warnings_response.json() == {"import_id": payload["import_id"], "warnings": []}


def test_preview_saves_raw_file(client: TestClient, tmp_path: Path) -> None:
    response = client.post(
        "/api/imports/preview",
        files={
            "files": (
                "../unsafe.json",
                b'{"metadata":{},"messages":[{"role":"Prompt","say":"hello"}]}',
                "application/json",
            )
        },
    )

    assert response.status_code == 200
    payload = response.json()
    stored_files = list((tmp_path / "storage" / "imports").glob(f"{payload['import_id']}/*"))
    stored_names = {path.name for path in stored_files}
    assert "unsafe.json" in stored_names
    assert any(name.startswith("canonical-draft-v2-") for name in stored_names)
    assert any(name.startswith("exporter-json-messages-") and name.endswith(".jsonl") for name in stored_names)
    assert all(path.parent.name == payload["import_id"] for path in stored_files)


def test_preview_empty_file_returns_400(client: TestClient) -> None:
    response = client.post(
        "/api/imports/preview",
        files={"files": ("empty.json", b"", "application/json")},
    )

    assert response.status_code == 400


def test_preview_accepts_a_file_at_the_configured_limit(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_IMPORT_FILE_SIZE_MB", "1")
    get_settings.cache_clear()
    prefix = b'{"metadata":{"powered_by":"ChatGPT Exporter","padding":"'
    suffix = b'"},"messages":[]}'
    content = prefix + (b"x" * (1024 * 1024 - len(prefix) - len(suffix))) + suffix

    response = client.post(
        "/api/imports/preview",
        files={"files": ("export.json", content, "application/json")},
    )

    assert len(content) == 1024 * 1024
    assert response.status_code == 200, response.text


def test_preview_rejects_a_file_over_the_configured_limit(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_IMPORT_FILE_SIZE_MB", "1")
    get_settings.cache_clear()

    response = client.post(
        "/api/imports/preview",
        files={"files": ("export.json", b"x" * (1024 * 1024 + 1), "application/json")},
    )

    assert response.status_code == 413


@pytest.mark.parametrize(
    ("filename", "content", "mime_type"),
    [
        ("payload.exe", b"data", "application/octet-stream"),
        ("export.csv", b"role,content\nuser,hello\n", "text/csv"),
        ("notes.txt", b"plain transcript", "text/plain"),
    ],
)
def test_preview_removed_or_unsupported_profiles_return_422(
    client: TestClient,
    filename: str,
    content: bytes,
    mime_type: str,
) -> None:
    response = client.post(
        "/api/imports/preview",
        files={"files": (filename, content, mime_type)},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsupported_source_profile"


def test_removed_crbundle_product_route_is_not_exposed(client: TestClient) -> None:
    response = client.post(
        "/api/imports/bundles/preview",
        files={"file": ("removed.crbundle", b"not-a-product-input", "application/octet-stream")},
    )

    assert response.status_code == 404


@pytest.mark.parametrize("available", [0, None])
def test_synthetic_client_still_rejects_unadmitted_commits_and_preserves_retry(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    available: int | None,
) -> None:
    preview = client.post(
        "/api/imports/preview",
        files={"files": (
            "synthetic.json",
            b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[{"role":"Prompt","say":"Synthetic admission fixture"}]}',
            "application/json",
        )},
    )
    assert preview.status_code == 200, preview.text
    import_id = preview.json()["import_id"]
    root = tmp_path / "storage" / "imports" / import_id
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    probes = []

    def pressured() -> int | None:
        probes.append(available)
        return available

    with monkeypatch.context() as patch:
        patch.setattr(uploads, "available_memory_bytes", pressured)
        rejected = client.post(f"/api/imports/{import_id}/commit")
    assert rejected.status_code == 429, rejected.text
    assert rejected.json()["detail"] == {
        "code": "UPLOAD_MEMORY_PRESSURE",
        "failure": {"code": "UPLOAD_MEMORY_PRESSURE", "stage": "commit", "retryable": True},
    }
    assert probes, "Synthetic headroom must not bypass the real admission path."
    assert client.get("/api/conversations").json() == []
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before

    # The scoped pressure override is gone; retry the retained import, not a copy.
    saved = client.post(f"/api/imports/{import_id}/commit")
    assert saved.status_code == 200, saved.text
    assert len(saved.json()["conversation_ids"]) == 1
    assert len(client.get("/api/conversations").json()) == 1


def test_preview_binds_one_live_policy_for_the_owner_and_parser(client: TestClient, monkeypatch):
    from contextlib import contextmanager

    from sqlalchemy import event
    from app.models.support_request import UserLimitOverride
    from app.services.adaptive_import import analysis
    from app.services.feature_policies import get_feature_policy
    from app.services.processing_quotas import processing_quota

    sessions = contextmanager(app.dependency_overrides[get_db])
    with sessions() as db:
        engine = db.get_bind()
        policy = get_feature_policy(db)
        policy.maximum_import_size_mb = 1
        policy.maximum_import_total_mb = 1
        db.add(UserLimitOverride(user_id=LEGACY_OWNER_USER_ID, import_size_mb=0,
                                 import_total_mb=0, canonical_messages=9))
        db.commit()

    reads, observed = [], []
    original = analysis.analyze_documents

    def analyze(*args, **kwargs):
        observed.append(processing_quota("canonical_messages"))
        return original(*args, **kwargs)

    def count_reads(_conn, _cursor, sql, *_):
        if sql.lstrip().upper().startswith("SELECT") and any(
            table in sql for table in ("instance_feature_policies", "user_limit_overrides")
        ):
            reads.append(1)

    monkeypatch.setattr(analysis, "analyze_documents", analyze)
    payload = b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[]}' + b" " * 1024**2

    def preview():
        return client.post("/api/imports/preview", files={"files": ("one.json", payload, "application/json")})

    event.listen(engine, "before_cursor_execute", count_reads)
    try:
        assert preview().status_code == 200
        assert observed == [9]
        assert 1 <= len(reads) <= 2
        with sessions() as db:
            override = db.get(UserLimitOverride, LEGACY_OWNER_USER_ID)
            override.import_total_mb = None
            db.commit()
        total = preview()
        assert total.status_code == 413 and total.json()["detail"]["code"] == "IMPORT_TOTAL_SIZE_LIMIT"
        with sessions() as db:
            override = db.get(UserLimitOverride, LEGACY_OWNER_USER_ID)
            override.import_size_mb = None
            db.commit()
        single = preview()
        assert single.status_code == 413 and single.json()["detail"]["code"] == "FILE_TOO_LARGE"
        with sessions() as db:
            get_feature_policy(db).allow_user_import = False
            db.commit()
        assert preview().status_code == 403
        assert observed == [9]
    finally:
        event.remove(engine, "before_cursor_execute", count_reads)


def test_preview_reuses_only_its_own_unchanged_json_index(client: TestClient, monkeypatch):
    from app.services.adaptive_import import analysis
    from app.services.adaptive_import.json_disk_index import JsonDiskIndex

    seen = []
    scan = JsonDiskIndex._scan

    def track(index):
        seen.append(index)
        return scan(index)

    monkeypatch.setattr(JsonDiskIndex, "_scan", track)
    source = b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[{"role":"Prompt","say":"hello"}]}'

    def preview():
        return client.post("/api/imports/preview", files={"files": ("same.json", source, "application/json")})

    for count in (1, 2):
        result = preview()
        assert result.status_code == 200 and result.json()["can_commit"]
        assert len(seen) == count
        assert seen[-1].source is None and seen[-1].db is None and not seen[-1].index_path.exists()
    assert seen[0].path != seen[1].path

    analyze = analysis.analyze_documents

    def modified(documents):
        result = analyze(documents)
        with documents[0].path.open("ab") as stream:
            stream.write(b" ")
        return result

    monkeypatch.setattr(analysis, "analyze_documents", modified)
    changed = preview()
    assert changed.status_code == 422 and changed.json()["detail"]["code"] == "invalid_exporter_json"
    assert len(seen) == 3 and seen[-1].source is None and not seen[-1].index_path.exists()
