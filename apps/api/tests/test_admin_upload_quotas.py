"""Admin quotas, not obsolete deployment defaults, decide upload admission."""
import hashlib
import uuid

import pytest

from app.core import auth_middleware
from app.core.config import get_settings
from app.models.import_record import ImportRecord
from app.models.source_artifact import SourceArtifact
from test_auth import auth_client, owner_login  # noqa: F401
from test_support_requests import user, sign_in


@pytest.mark.parametrize("quota", [0, 8])
def test_admin_file_and_total_settings_override_legacy_environment(auth_client, monkeypatch, quota):
    c = auth_client
    assert owner_login(c).status_code == 200
    # Small controlled legacy caps exercise the same min() branches as 500/512 MiB.
    for key in ("max_import_file_size_mb", "import_gateway_file_limit_mb", "max_adaptive_import_total_mb"):
        monkeypatch.setattr(get_settings(), key, 1)
    saved = c.put("/api/admin/features", json={
        "maximum_import_size_mb": quota, "maximum_import_total_mb": quota,
    })
    assert saved.status_code == 200, saved.text
    caps = c.get("/api/auth/capabilities").json()
    assert caps["maximum_import_size_mb"] == quota
    assert caps["maximum_import_total_mb"] == quota
    body = b"# Synthetic\n\n" + b"text\n" * (420_000)
    key = str(uuid.uuid4())
    uploaded = c.post("/api/adaptive-import/sessions", files={"files": ("sample.md", body)},
                      headers={"Idempotency-Key": key})
    assert uploaded.status_code == 201, uploaded.text
    repeat = c.post("/api/adaptive-import/sessions", files={"files": ("sample.md", body)},
                   headers={"Idempotency-Key": key})
    assert repeat.status_code == 201 and repeat.json()["import_id"] == uploaded.json()["import_id"]
    with auth_middleware.SessionLocal() as db:
        row = db.get(ImportRecord, uuid.UUID(uploaded.json()["import_id"]))
        assert row.total_bytes == len(body)
        artifact = db.query(SourceArtifact).filter_by(import_id=row.id).one()
        assert artifact.sha256 == hashlib.sha256(body).hexdigest()
        assert db.query(ImportRecord).count() == 1


def test_user_override_above_old_ceiling_and_unlimited_are_isolated(auth_client):
    from app.schemas.support_request import RequestedLimits

    c = auth_client
    assert owner_login(c).status_code == 200
    assert RequestedLimits.model_validate({"import_size_mb": 0}).import_size_mb == 0
    assert c.put("/api/admin/features", json={"maximum_import_size_mb": 1}).status_code == 200
    aid, a = user(c)
    _, b = user(c)
    assert owner_login(c).status_code == 200
    path = f"/api/admin/users/{aid}/limit-overrides"
    def put(revision, value):
        return c.put(path, json={"base_revision": revision, "limits": {"import_size_mb": value},
                                "reason": "Synthetic quota verification"},
                     headers={"Idempotency-Key": str(uuid.uuid4())})
    changed = put(0, 20480)
    assert changed.status_code == 200, changed.text
    assert changed.json()["effective"]["import_size_mb"] == 20480
    assert put(1, 0).json()["effective"]["import_size_mb"] == 0
    sign_in(c, a)
    assert c.get("/api/auth/capabilities").json()["maximum_import_size_mb"] == 0
    sign_in(c, b)
    assert c.get("/api/auth/capabilities").json()["maximum_import_size_mb"] == 1
    assert owner_login(c).status_code == 200
    assert put(2, None).json()["effective"]["import_size_mb"] == 1


def test_user_merge_override_accepts_one_and_zero(auth_client):
    from app.models.support_request import UserLimitOverride

    c = auth_client
    assert owner_login(c).status_code == 200
    identity, _ = user(c)
    assert owner_login(c).status_code == 200
    path = f"/api/admin/users/{identity}/limit-overrides"
    for revision, value in ((0, 1), (1, 0)):
        response = c.put(
            path,
            json={
                "base_revision": revision,
                "limits": {"merge_message_count": value},
                "reason": "Synthetic merge quota verification",
            },
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert response.status_code == 200, response.text
        assert response.json()["effective"]["merge_message_count"] == value
    with auth_middleware.SessionLocal() as db:
        assert db.get(UserLimitOverride, identity).merge_message_count == 0


def test_attachment_quota_has_no_second_environment_cap(auth_client, monkeypatch):
    c = auth_client
    assert owner_login(c).status_code == 200
    monkeypatch.setattr(get_settings(), "max_attachment_file_size_mb", 1)
    for value in (8, 0):
        r = c.put("/api/admin/features", json={"maximum_attachment_size_mb": value})
        assert r.status_code == 200, r.text
        assert c.get("/api/auth/capabilities").json()["maximum_attachment_size_mb"] == value


def test_limits_are_independent_and_setting_zero_does_not_disable_other_quotas(auth_client):
    c = auth_client
    assert owner_login(c).status_code == 200
    assert c.put("/api/admin/features", json={"maximum_import_size_mb": 0,
                                             "maximum_import_total_mb": 1}).status_code == 200
    result = c.post("/api/adaptive-import/sessions", files={"files": ("sample.md", b"x" * (1024**2 + 1))})
    assert result.status_code == 413 and result.json()["detail"]["code"] == "SESSION_TOO_LARGE"
    with auth_middleware.SessionLocal() as db:
        assert db.query(ImportRecord).count() == 0


def test_unlimited_file_count_survives_multipart_parser_and_lowering(auth_client):
    c = auth_client
    assert owner_login(c).status_code == 200
    assert c.put("/api/admin/features", json={"maximum_import_files": 0}).status_code == 200
    files = [("files", (f"synthetic-{i}.md", b"# example")) for i in range(1001)]
    result = c.post("/api/adaptive-import/sessions", files=files)
    assert result.status_code == 201, result.text
    with auth_middleware.SessionLocal() as db:
        record = db.get(ImportRecord, uuid.UUID(result.json()["import_id"]))
        assert record.file_count == 1001 and len(record.artifacts) == 1001
    assert c.put("/api/admin/features", json={"maximum_import_files": 2}).status_code == 200
    blocked = c.post("/api/adaptive-import/sessions", files=files[:3])
    assert blocked.status_code == 422 and blocked.json()["detail"]["code"] == "FILE_COUNT_LIMIT"


def test_attachment_upload_uses_live_quota_and_preserves_bytes(auth_client, monkeypatch):
    from test_attachment_upload_api import _create_session
    from test_my_shares import conversation
    c = auth_client
    assert owner_login(c).status_code == 200
    cid = conversation(c, "Synthetic attachment quotas")["id"]
    session = _create_session(c, cid)
    monkeypatch.setattr(get_settings(), "max_attachment_file_size_mb", 1)
    payload = b"synthetic " * (120_000)
    path = f"/api/attachment-upload-sessions/{session['id']}/items"
    for quota, status in [(1, 413), (2, 201), (0, 201)]:
        assert c.put("/api/admin/features", json={"maximum_attachment_size_mb": quota}).status_code == 200
        caps = c.get("/api/capabilities")
        assert caps.headers["cache-control"].endswith("no-store")
        assert caps.json()["attachments"]["max_file_size_bytes"] == quota * 1024**2
        result = c.post(path, files={"file": ("synthetic.txt", payload, "text/plain")})
        assert result.status_code == status, result.text
        if status == 201:
            assert result.json()["byte_size"] == len(payload)


def test_collection_and_message_edit_limits_are_real_controls(auth_client):
    c = auth_client
    assert owner_login(c).status_code == 200
    assert c.put("/api/admin/features", json={"maximum_saved_search_count": 1,
        "maximum_message_edit_chars": 4}).status_code == 200
    def save_search():
        return c.put(f"/api/user-feature-entries/saved-search/{uuid.uuid4()}",
                     json={"expected_revision": 0, "value": {"name": "Synthetic", "q": "example"}})
    assert save_search().status_code == 200
    assert save_search().status_code == 409
    payload = {"title": "Synthetic", "messages": [
        {"role": "user", "content_markdown": "question"},
        {"role": "assistant", "content_markdown": "answer"}]}
    rejected = c.post("/api/conversations", json=payload)
    assert rejected.status_code == 400 and "too large" in rejected.text
    assert c.put("/api/admin/features", json={"maximum_saved_search_count": 0,
        "maximum_message_edit_chars": 0}).status_code == 200
    assert save_search().status_code == 200
    assert c.post("/api/conversations", json=payload).status_code == 201


def test_notebook_and_skill_schema_no_longer_override_admin(auth_client):
    from test_my_shares import conversation
    c = auth_client
    assert owner_login(c).status_code == 200
    cid = conversation(c, "Synthetic policy")['id']
    assert c.put("/api/admin/features", json={"maximum_notebook_block_chars": 3,
        "maximum_skill_text_kib": 1}).status_code == 200
    body = {"base_revision": 0, "blocks": [{"id": str(uuid.uuid4()), "type": "markdown", "markdown": "abcd"}]}
    url = f"/api/conversations/{cid}/notebook"
    assert c.put(url, json=body).status_code == 422
    skill = lambda: c.post('/api/skills', data={'category': 'EXPORT_CONTEXT', 'locale': 'en', 'name': 'Synthetic'},
                          files={'file': ('synthetic.md', b'x' * 1100, 'text/markdown')})
    assert skill().status_code == 422
    assert c.put("/api/admin/features", json={"maximum_notebook_block_chars": 0,
        "maximum_skill_text_kib": 2}).status_code == 200
    assert c.put(url, json=body).status_code == 200
    assert skill().status_code == 201


def test_scoped_parser_settings_are_isolated_and_reset_after_failure(auth_client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.services.processing_quotas import processing_policy, get_settings as active_settings
    from app.services.feature_policies import get_feature_policy
    from app.models.support_request import UserLimitOverride
    c = auth_client
    owner_login(c)
    a, _ = user(c)
    b, _ = user(c)
    with auth_middleware.SessionLocal() as db:
        get_feature_policy(db).maximum_bundle_object_mb = 3
        db.add(UserLimitOverride(user_id=a, bundle_object_mb=7))
        db.commit()
    baseline = get_settings().bundle_max_object_bytes
    barrier = Barrier(2)
    def resolve(owner, expected):
        with auth_middleware.SessionLocal() as db:
            with pytest.raises(RuntimeError, match="synthetic"):
                with processing_policy(db, owner):
                    barrier.wait(timeout=10)
                    assert active_settings().bundle_max_object_bytes == expected * 1024**2
                    assert get_settings().bundle_max_object_bytes == baseline
                    raise RuntimeError("synthetic")
            assert active_settings().bundle_max_object_bytes == baseline
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(resolve, a, 7)
        second = pool.submit(resolve, b, 3)
        first.result(timeout=20)
        second.result(timeout=20)


def test_optional_archive_limits_can_be_removed_without_disabling_expansion_or_account_policy(auth_client):
    from app.services.processing_quotas import processing_policy, get_settings as active_settings
    c = auth_client
    assert owner_login(c).status_code == 200
    aid, _ = user(c)
    assert owner_login(c).status_code == 200
    names = ('bundle_compressed_mb', 'bundle_expanded_mb', 'bundle_object_mb',
             'bundle_entries', 'bundle_objects', 'canonical_messages')
    disabled = {'maximum_' + key: 0 for key in names}
    saved = c.put('/api/admin/features', json=disabled)
    assert saved.status_code == 200, saved.text
    caps = c.get('/api/auth/capabilities').json()
    assert all(caps[name] == 0 for name in disabled)
    response = c.put(f'/api/admin/users/{aid}/limit-overrides', json={
        'base_revision': 0, 'limits': {'bundle_compressed_mb': 0, 'bundle_expanded_mb': 0,
                                       'bundle_object_mb': 4096, 'bundle_entries': 15000,
                                       'bundle_objects': 15000, 'canonical_messages': 15000},
        'reason': 'Synthetic archive settings'}, headers={'Idempotency-Key': str(uuid.uuid4())})
    assert response.status_code == 200, response.text
    with auth_middleware.SessionLocal() as db:
        with processing_policy(db, None):
            assert active_settings().bundle_max_compressed_bytes > 4 * 1024**3
            assert active_settings().bundle_max_object_bytes > 4 * 1024**3
            assert active_settings().bundle_max_expanded_bytes > 4 * 1024**3
            assert active_settings().bundle_max_entries > 15000
            assert active_settings().bundle_max_objects > 15000
            assert active_settings().canjson_max_messages > 15000
        with processing_policy(db, aid):
            assert active_settings().bundle_max_compressed_bytes > 4 * 1024**3
            assert active_settings().bundle_max_expanded_bytes > 4 * 1024**3
            assert active_settings().bundle_max_object_bytes == 4096 * 1024**2
            assert active_settings().bundle_max_entries == 15000
            assert active_settings().bundle_max_objects == 15000
            assert active_settings().canjson_max_messages == 15000


def test_personal_and_system_archive_routes_use_admin_upload_limit(auth_client, monkeypatch, tmp_path):
    c = auth_client
    assert owner_login(c).status_code == 200
    monkeypatch.setattr(get_settings(), "export_storage_dir", str(tmp_path / "archive-uploads"))
    payload = b"synthetic archive upload" * 45_000
    assert len(payload) > 1024**2
    routes = (
        ("/api/me/archive", "personal"),
        ("/api/system/archive", "system"),
    )

    # A low configured value must be enforced by both upload paths, even though
    # the deployment parser defaults are much higher.
    assert c.put("/api/admin/features", json={"maximum_bundle_compressed_mb": 1}).status_code == 200
    for prefix, scope in routes:
        response = c.post(
            f"{prefix}/previews",
            files={"file": (f"synthetic-{scope}.cr", payload, "application/octet-stream")},
            headers={"Idempotency-Key": f"synthetic-{scope}-too-large"},
        )
        assert response.status_code == 413, response.text

    # Raising the administrator setting above the legacy 512 MiB baseline is
    # reflected in capabilities and admits uploads on both endpoints.
    configured = 4096 * 1024**2
    assert c.put("/api/admin/features", json={"maximum_bundle_compressed_mb": 4096}).status_code == 200
    assert c.get("/api/me/archive/capabilities").json()["maximum_upload_bytes"] == configured
    assert c.get("/api/system/archive/capabilities").json()["maximum_upload_bytes"] == configured
    for prefix, scope in routes:
        response = c.post(
            f"{prefix}/previews",
            files={"file": (f"synthetic-{scope}.cr", payload, "application/octet-stream")},
            headers={"Idempotency-Key": f"synthetic-{scope}-within-limit"},
        )
        assert response.status_code == 202, response.text


def test_every_quota_has_matching_admin_account_and_database_contract():
    import re
    from pathlib import Path
    from app.services.quota_fields import EXTRA
    from app.models.administration import InstanceFeaturePolicy
    from app.models.support_request import UserLimitOverride
    from app.api.routes.admin_system import FeaturePolicyUpdate
    from app.schemas.support_request import AdministrativeLimits
    frontend = (Path(__file__).parents[2] / "web/lib/quota-fields.ts").read_text(encoding="utf8")
    for account, (instance, lo, hi, default) in EXTRA.items():
        assert len(re.findall(r'\[\s*"' + account + r'"\s*,\s*"' + instance + r'"', frontend)) == 1
        assert hasattr(InstanceFeaturePolicy, instance) and hasattr(UserLimitOverride, account)
        assert getattr(FeaturePolicyUpdate.model_validate({instance: hi}), instance) == hi
        assert getattr(AdministrativeLimits.model_validate({account: max(0, lo)}), account) == max(0, lo)
        assert getattr(InstanceFeaturePolicy, instance).property.columns[0].default.arg == default
        with pytest.raises(ValueError):
            FeaturePolicyUpdate.model_validate({instance: hi + 1})


def test_frozen_share_quota_can_be_lowered_and_removed(auth_client):
    from test_my_shares import conversation
    c = auth_client
    owner_login(c)
    cid = conversation(c, "Synthetic frozen limits")["id"]
    path = f"/api/conversations/{cid}/shares"
    assert c.put("/api/admin/features", json={"maximum_frozen_share_messages": 1}).status_code == 200
    blocked = c.post(path, json={"content_mode": "frozen"})
    assert blocked.status_code == 422 and "FROZEN_SHARE_LIMIT" in blocked.text
    assert c.put("/api/admin/features", json={"maximum_frozen_share_messages": 0}).status_code == 200
    saved = c.post(path, json={"content_mode": "frozen"})
    assert saved.status_code == 200, saved.text


def test_worker_reads_current_archive_budget_not_environment(auth_client, monkeypatch):
    import io
    import zipfile
    from app.services.background_jobs import claim_next_job, process_background_job
    from app.models.background_job import BackgroundJob
    c = auth_client
    owner_login(c)
    monkeypatch.setattr(get_settings(), "bundle_max_object_bytes", 1024**2)
    assert c.put("/api/admin/features", json={"maximum_bundle_object_mb": 2, "maximum_markdown_message_mb": 2}).status_code == 200
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr("synthetic.md", b"# Synthetic\n\n" + b"sample " * 160000)
    result = c.post("/api/adaptive-import/sessions", files={"files": ("synthetic.zip", payload.getvalue())})
    assert result.status_code == 201, result.text
    with auth_middleware.SessionLocal() as db:
        job_id = claim_next_job(db, job_type="adaptive_import_analysis")
        db.commit()
    assert job_id is not None
    process_background_job(job_id, auth_middleware.SessionLocal)
    with auth_middleware.SessionLocal() as db:
        job = db.get(BackgroundJob, job_id)
        assert job.status == "committed", job.error_message
        record = db.get(ImportRecord, uuid.UUID(result.json()["import_id"]))
        assert record.session_state in {"READY", "RESOLVING"}
    assert get_settings().bundle_max_object_bytes == 1024**2


def test_multipart_rejects_during_receipt_without_consuming_or_persisting_the_rest():
    import asyncio
    from starlette.datastructures import Headers
    from app.services.fixed_append_upload import AppendMultipartParser
    from app.services.uploads import UploadLimitError
    consumed = []
    async def chunks():
        for value in [b'--x\r\nContent-Disposition: form-data; name="files"; filename="a.md"\r\n\r\n',
                      b"a" * 1025, b"not-consumed", b"\r\n--x--\r\n"]:
            consumed.append(len(value))
            yield value
    parser = AppendMultipartParser(Headers({"Content-Type": "multipart/form-data; boundary=x"}),
                                   chunks(), file_limit=1024)
    try:
        with pytest.raises(UploadLimitError) as failure:
            asyncio.run(parser.parse())
        assert failure.value.code == "FILE_TOO_LARGE" and failure.value.status_code == 413
        assert len(consumed) == 2
    finally:
        for handle in parser._files_to_close_on_error:
            handle.close()


def test_markdown_line_and_message_budget_can_be_raised_without_truncation(tmp_path):
    from app.services.processing_quotas import processing_values
    from app.services.quota_fields import EXTRA
    from app.services.adaptive_import.bounded_io import text_lines
    from app.services.adaptive_import.contracts import AdaptiveImportError
    source = tmp_path / "synthetic.md"
    body = "Synthetic " * 120000
    source.write_text(body, encoding="utf-8")
    values = {name: spec[3] for name, spec in EXTRA.items()}
    with processing_values(values), pytest.raises(AdaptiveImportError) as failure:
        list(text_lines(source))
    assert failure.value.code == "IMPORT_MESSAGE_TOO_LARGE"
    values["markdown_message_mb"] = 2
    with processing_values(values):
        assert "".join(text_lines(source)) == body
    values["markdown_message_mb"] = 0
    with processing_values(values):
        assert "".join(text_lines(source)) == body


def test_lowering_limits_preserves_saved_notebooks_and_checklists(auth_client):
    from test_my_shares import conversation
    c = auth_client
    owner_login(c)
    cid = conversation(c, "Synthetic saved content")["id"]
    url = f"/api/conversations/{cid}/notebook"
    body = {"base_revision": 0, "blocks": [{"id": str(uuid.uuid4()), "type": "markdown", "markdown": "abcd"}]}
    assert c.put(url, json=body).status_code == 200
    entry_id = uuid.uuid4()
    entry_url = f"/api/user-feature-entries/offline-checklist/{entry_id}"
    value = {"name": "Synthetic", "targets": [{"scope": "conversation", "id": cid},
                                               {"scope": "project", "id": str(uuid.uuid4())}]}
    assert c.put(entry_url, json={"expected_revision": 0, "value": value}).status_code == 200
    assert c.put("/api/admin/features", json={"maximum_notebook_block_chars": 1,
        "maximum_offline_checklist_targets": 1}).status_code == 200
    saved = c.get(url)
    assert saved.status_code == 200 and saved.json()["blocks"][0]["markdown"] == "abcd"
    saved = c.get("/api/user-feature-entries/offline-checklist")
    assert saved.status_code == 200 and saved.json()[0]["value"] == {**value, "include_assets": "small"}
    rejected = c.put(entry_url, json={"expected_revision": 1, "value": value})
    # A configured size/count violation is validation (422), not a stale
    # revision conflict (409). Both the stored data and revision must survive.
    assert rejected.status_code == 422
    assert rejected.json()["detail"] == "Saved entry fields are invalid."
    unchanged = c.get("/api/user-feature-entries/offline-checklist").json()[0]
    assert unchanged["value"] == {**value, "include_assets": "small"}
    assert unchanged["revision"] == 1
    assert c.put("/api/admin/features", json={"maximum_offline_checklist_targets": 0}).status_code == 200
    assert c.put(entry_url, json={"expected_revision": 1, "value": value}).status_code == 200


@pytest.mark.parametrize("chunked", [False, True])
def test_content_request_budget_rejects_before_write_and_zero_removes_only_quota(auth_client, chunked):
    import json
    from app.models.conversation import Conversation
    c = auth_client
    owner_login(c)
    assert c.put("/api/admin/features", json={"maximum_content_request_mb": 1,
        "maximum_message_edit_chars": 0}).status_code == 200
    raw = json.dumps({"title": "Synthetic", "messages": [{"role": "user",
        "content_markdown": "x" * (1024**2 + 1)}, {"role": "assistant", "content_markdown": "answer"}]}).encode()
    def send():
        content = iter(raw[i:i + 65536] for i in range(0, len(raw), 65536)) if chunked else raw
        return c.post("/api/conversations", content=content, headers={"Content-Type": "application/json"})
    rejected = send()
    assert rejected.status_code == 413 and rejected.json()["detail"]["code"] == "CONTENT_REQUEST_TOO_LARGE"
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 0
    assert c.put("/api/admin/features", json={"maximum_content_request_mb": 0}).status_code == 200
    created = send()
    assert created.status_code == 201, created.text
    with auth_middleware.SessionLocal() as db:
        assert db.query(Conversation).count() == 1


def test_request_body_quota_does_not_replace_authentication(auth_client, monkeypatch):
    from app.api import processing_policy
    def forbidden(*args, **kwargs):
        raise AssertionError("Unauthenticated body must not read account policy")
    monkeypatch.setattr(processing_policy, "scoped_policy", forbidden)
    response = auth_client.post("/api/conversations", content=b"x" * 1024,
        headers={"Content-Type": "application/json"})
    assert response.status_code == 401


def test_offline_download_reports_owner_budget_without_changing_package(auth_client):
    from test_my_shares import conversation
    from app.services.background_jobs import claim_next_job, process_background_job
    c = auth_client
    owner_login(c)
    cid = conversation(c, "Synthetic offline budget")["id"]
    assert c.put("/api/admin/features", json={"maximum_offline_compressed_mb": 1024,
        "maximum_offline_expanded_mb": 2048, "maximum_offline_entry_mb": 512}).status_code == 200
    queued = c.post("/api/offline/packages", json={"scope": "conversation", "conversation_id": cid})
    assert queued.status_code == 202, queued.text
    with auth_middleware.SessionLocal() as db:
        job_id = claim_next_job(db, job_type="offline_package")
        db.commit()
    assert job_id is not None
    process_background_job(job_id, auth_middleware.SessionLocal)
    downloaded = c.get(f"/api/offline/packages/{queued.json()['package_id']}/download")
    assert downloaded.status_code == 200, downloaded.text[:500]
    assert downloaded.headers["X-Reader-Offline-Budget-MiB"] == "1024,512,2048"
    assert downloaded.content.startswith(b"PK")
    # Changing the quota mode does not regenerate or modify an existing package.
    assert c.put("/api/admin/features", json={"storage_quota_enabled": True}).status_code == 200
    url = f"/api/offline/packages/{queued.json()['package_id']}/download"
    bounded = c.get(url)
    assert bounded.status_code == 200 and bounded.content == downloaded.content
    assert bounded.headers["X-Reader-Offline-Budget-MiB"] == "1,1,1"
    from app.api.routes.offline import archive_budget_mib
    assert archive_budget_mib(2**32 + 1, 2**32 + 17, 2**32 + 2**20) == "4097,4097,4097"
    assert archive_budget_mib(512 * 2**20, 256 * 2**20 + 1, 513 * 2**20 + 1) == "512,257,514"
    assert c.put("/api/admin/features", json={"storage_quota_enabled": False}).status_code == 200
    assert c.get(url).headers["X-Reader-Offline-Budget-MiB"] == "1024,512,2048"


def test_archive_owner_budget_includes_previously_selected_links(monkeypatch):
    from app.services.adaptive_import import archive_sources
    from app.services.adaptive_import.contracts import AdaptiveImportError
    from app.services.processing_quotas import processing_values
    from app.services.quota_fields import EXTRA
    from types import SimpleNamespace

    values = {name: item[3] for name, item in EXTRA.items()}
    values.update(import_files=1, archive_catalog_links=2)
    catalog = {"archive_kind": "markdown_zip", "classification_version": 1, "members": [
        {"member_id": "a", "kind": "markdown", "use": "conversation"},
        {"member_id": "b", "kind": "markdown", "use": "conversation"},
        {"member_id": "x", "kind": "file", "use": "attachment", "owner_document_ids": ["a"]},
        {"member_id": "y", "kind": "file", "use": "excluded"},
    ]}
    monkeypatch.setattr(archive_sources, "archive_catalog", lambda *_: catalog)
    with processing_values(values), pytest.raises(AdaptiveImportError) as failure:
        archive_sources.update_archive_classification(
            None, None, SimpleNamespace(id=uuid.uuid4()), expected_version=1,
            changes=[{"member_id": "y", "use": "attachment", "owner_document_ids": ["a", "b"]}],
        )
    assert failure.value.code == "ZIP_METADATA_LIMIT"


def test_archive_owners_count_as_links_not_uploaded_files():
    from app.api.routes.adaptive_imports import ArchiveMemberChange
    from app.services.processing_quotas import processing_values
    from app.services.quota_fields import EXTRA

    values = {name: item[3] for name, item in EXTRA.items()}
    values.update(import_files=1, archive_catalog_links=2)
    owners = [uuid.uuid4(), uuid.uuid4()]
    with processing_values(values):
        change = ArchiveMemberChange(member_id=uuid.uuid4(), use="attachment", owner_document_ids=owners)
        assert change.owner_document_ids == owners
        with pytest.raises(ValueError, match="archive_catalog_links"):
            ArchiveMemberChange(member_id=uuid.uuid4(), use="attachment", owner_document_ids=owners + [uuid.uuid4()])


def test_append_encoding_budgets_are_adjustable_and_integrity_remains_required():
    from app.api.routes.append_imports import Selection
    from app.services.adaptive_import.append_choices import selection_ranges
    from app.services.processing_quotas import processing_values
    from app.services.quota_fields import EXTRA
    values = {name: item[3] for name, item in EXTRA.items()}
    args = {"target": uuid.uuid4(), "edition": "a" * 64, "volume": 0}
    with processing_values(values), pytest.raises(ValueError):
        Selection(**args, indexes=list(range(251)))
    values.update(append_ranges=5000, append_legacy_indexes=300)
    ranges = [[i * 2, i * 2 + 1] for i in range(4097)]
    with processing_values(values):
        assert len(Selection(**args, indexes=list(range(251))).indexes) == 251
        assert selection_ranges(list(range(251))) == [[0, 251]]
        assert len(Selection(**args, ranges=ranges, selected_count=4097).ranges) == 4097
        with pytest.raises(ValueError):
            Selection(**args, ranges=ranges, selected_count=4098)


def test_append_selection_stream_uses_admin_budget_before_reading_record(auth_client):
    c = auth_client
    owner_login(c)
    assert c.put("/api/admin/features", json={"maximum_append_decision_kib": 1}).status_code == 200
    # Legal whitespace proves the streaming budget runs before JSON and source lookup.
    raw = b" " * 1100 + b"{}"
    url = f"/api/append-imports/{uuid.uuid4()}/review"
    response = c.post(url, content=raw, headers={"Content-Type": "application/json"})
    assert response.status_code == 413 and response.json()["detail"]["code"] == "APPEND_SELECTION_TOO_LARGE"
    assert c.put("/api/admin/features", json={"maximum_append_decision_kib": 2}).status_code == 200
    response = c.post(url, content=raw, headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert "target" in response.text and "APPEND_SELECTION_TOO_LARGE" not in response.text


def test_content_gateway_and_api_cover_the_same_budgeted_routes():
    from pathlib import Path
    from app.api.processing_policy import CONTENT_WRITE_PATH
    config = (Path(__file__).parents[3] / "deploy/nginx-chat-reader.conf").read_text(encoding="utf8")
    assert f"location ~ {CONTENT_WRITE_PATH.pattern} {{" in config
    cid = str(uuid.uuid4())
    for path in ["/api/conversations", f"/api/messages/{cid}", "/api/messages/merge",
                 f"/api/conversations/{cid}/notebook", f"/api/conversations/{cid}/split-workspace/requests",
                 f"/api/conversations/{cid}/shares/preview", f"/api/conversations/{cid}/exports",
                 f"/api/conversations/{cid}/exports/annotations", "/api/conversations/batch-export",
                 f"/api/append-imports/{cid}/review", "/api/annotations/sync", "/api/me/requests"]:
        assert CONTENT_WRITE_PATH.fullmatch(path), path
    for path in ["/api/auth/login", "/api/admin/features", "/api/public-images/anything", "/api/adaptive-import/sessions",
                 f"/api/conversations/{cid}/exports/unknown", f"/api/conversations/{cid}/shares/preview/more",
                 f"/api/conversations/{cid}/append-imports", "/api/conversations/batch-export/other"]:
        assert not CONTENT_WRITE_PATH.fullmatch(path), path


def test_archive_metadata_budget_controls_package_manifest_and_central_directory():
    import io
    import json
    import zipfile
    from app.services.adaptive_import.reader_package import package_header, PROFILE
    from app.services.adaptive_import.memory_budget import preflight_directory
    from app.services.adaptive_import.contracts import AdaptiveImportError
    from app.services.processing_quotas import processing_values
    from app.services.quota_fields import EXTRA
    values = {name: item[3] for name, item in EXTRA.items()}
    manifest = {"version": PROFILE, "source_id": "synthetic", "title": "Synthetic",
                "lineage": "list", "messages": [], "assets": [], "partial": False}
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as writer:
        writer.writestr("manifest.json", b" " * (1024**2 + 1) + json.dumps(manifest).encode())
        writer.writestr("conversation.md", "Synthetic")
        writer.writestr("reader/source.jsonl", "")
    catalog = io.BytesIO()
    with zipfile.ZipFile(catalog, "w") as writer:
        for i in range(600):
            writer.writestr(f"{i}-" + "x" * 1800, b"")
    for maximum in [1, 2]:
        values["archive_catalog_mb"] = maximum
        with processing_values(values), zipfile.ZipFile(stream) as archive:
            if maximum == 1:
                with pytest.raises(AdaptiveImportError):
                    package_header(archive)
                with pytest.raises(AdaptiveImportError) as failure:
                    preflight_directory(catalog)
                assert failure.value.code == "ZIP_ENTRY_LIMIT"
            else:
                assert package_header(archive) == manifest
                preflight_directory(catalog)


def test_support_text_quota_does_not_truncate_or_hide_saved_requests(auth_client):
    from test_support_requests import create
    c = auth_client
    owner_login(c)
    assert c.put("/api/admin/features", json={"maximum_support_message_chars": 3}).status_code == 200
    _, token = user(c)
    assert create(c, body="abcd").status_code == 422
    owner_login(c)
    assert c.put("/api/admin/features", json={"maximum_support_message_chars": 0}).status_code == 200
    sign_in(c, token)
    text = "Synthetic " * 2100
    created = create(c, body=text)
    assert created.status_code == 201, created.text
    assert created.json()["messages"][0]["body"] == text.strip()
    identity = created.json()["id"]
    owner_login(c)
    assert c.put("/api/admin/features", json={"maximum_support_message_chars": 1}).status_code == 200
    sign_in(c, token)
    saved = c.get(f"/api/me/requests/{identity}")
    assert saved.status_code == 200 and saved.json()["messages"][0]["body"] == text.strip()


@pytest.mark.parametrize("chunked", [False, True])
def test_preview_and_export_bodies_honor_the_same_request_budget(auth_client, chunked):
    import json
    from test_selective_append import target

    c = auth_client
    assert c.post("/api/conversations/batch-export", json={}).status_code == 401
    owner_login(c)
    cid = target(c)
    cases = [
        (f"/api/conversations/{cid}/shares/preview", {"scope": "conversation"}, 200),
        (f"/api/conversations/{cid}/exports", {"format": "markdown_v2"}, 200),
        ("/api/conversations/batch-export", {"conversation_ids": [cid]}, 202),
    ]

    def send(path, payload, size):
        body = json.dumps(payload).encode().ljust(size)
        data = (body[i:i + 65536] for i in range(0, len(body), 65536)) if chunked else body
        return c.post(path, content=data, headers={
            "Content-Type": "application/json", "Idempotency-Key": str(uuid.uuid4())})

    limit = 1024**2
    assert c.put("/api/admin/features", json={"maximum_content_request_mb": 1}).status_code == 200
    for path, payload, expected in cases:
        rejected = send(path, payload, limit + 1)
        assert rejected.status_code == 413 and rejected.json()["detail"]["code"] == "CONTENT_REQUEST_TOO_LARGE"
        assert send(path, payload, limit).status_code == expected
    assert c.put("/api/admin/features", json={"maximum_content_request_mb": 0}).status_code == 200
    for path, payload, expected in cases:
        assert send(path, payload, limit + 1).status_code == expected


def test_large_message_edit_insert_and_split_use_the_same_effective_limit(auth_client):
    c = auth_client
    assert owner_login(c).status_code == 200
    source = c.post("/api/conversations", json={"title": "Long edits", "messages": [
        {"role": "user", "content_markdown": "First question"},
        {"role": "assistant", "content_markdown": "Original answer"}]})
    assert source.status_code == 201
    cid = source.json()["conversation"]["id"]
    mid = source.json()["messages"][1]["id"]
    path = f"/api/messages/{mid}"
    text = "正文 ab " * 33_333 + "终点。"
    assert len(text) == 200_001
    insert = {"anchor_message_id": mid, "position": "after", "mode": "single",
              "messages": [{"role": "assistant", "content_markdown": text}]}
    insert_url = f"/api/conversations/{cid}/messages/insert"

    def limit(count):
        assert c.put("/api/admin/features", json={"maximum_message_edit_chars": count}).status_code == 200

    def current(message_id):
        response = c.get(f"/api/messages/{message_id}")
        assert response.status_code == 200
        return response.json()["current_version"]["display_text"]

    limit(200_000)
    assert c.patch(path, json={"display_text": text}).status_code == 400
    assert c.post(insert_url, json=insert).status_code == 400
    assert current(mid) == "Original answer"
    limit(len(text))
    edited = c.patch(path, json={"display_text": text})
    assert edited.status_code == 200 and current(mid) == text
    added = c.post(insert_url, json=insert)
    assert added.status_code == 201
    inserted = added.json()["messages"][0]["id"]
    assert current(inserted) == text
    limit(0)
    assert c.patch(path, json={"display_text": text + text}).status_code == 200
    limit(200_000)
    assert c.post(path + "/split", json={"split_offset": len(text)}).status_code == 400
    assert current(mid) == text + text and current(inserted) == text
    limit(len(text))
    result = c.post(path + "/split", json={"split_offset": len(text)})
    assert result.status_code == 200
    assert current(mid) == current(result.json()["new_message_id"]) == text


def test_chunked_message_save_hash_matches_saved_receipts_and_binds_order():
    import json
    from app.api.routes.messages import _message_save_hash
    from app.schemas.editing import MessageEditRequest

    ids = [uuid.uuid4() for _ in range(1001)]
    for size in (0, 500, 501, 1000, 1001):
        chosen = ids[:size]
        payload = MessageEditRequest(
            operation_id=uuid.uuid4(), content_markdown='中文 "quoted" 🎯\ntext\\',
            upload_item_ids=chosen, base_version_id=ids[-1],
            attachment_occurrences=[{"attachment_id": key, "occurrence_key": str(i), "alt_text": "图\n示"}
                                    for i, key in enumerate(chosen)],
            removed_attachment_actions=[{"attachment_id": key, "action": "keep_in_conversation"} for key in chosen],
        )
        previous = hashlib.sha256(json.dumps(
            payload.model_dump(mode="json", exclude={"operation_id"}),
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode()).hexdigest()
        assert _message_save_hash(payload) == previous
        payload.operation_id = uuid.uuid4()
        assert _message_save_hash(payload) == previous
        if size:
            payload.attachment_occurrences.reverse()
            assert _message_save_hash(payload) != previous
