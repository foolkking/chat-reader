"""Account storage policy across the selection API, device staging and commit worker."""
import json
import uuid

import pytest
from pydantic import ValidationError

from app.services.adaptive_import import append_choices as choices
from app.services.adaptive_import.contracts import AdaptiveImportError
from test_append_selection_ranges import request
from test_reader_extension import EXT, ROWS, auth_client, paired  # noqa: F401
from test_selective_append import contents, endpoint, run, stage, target


def test_unscoped_parser_limits_preserve_exact_bytes_and_match_scoped_zero(monkeypatch):
    from app.core.config import get_settings as deployment_settings
    from app.services.processing_quotas import SETTING_FIELDS, get_settings, processing_values
    from app.services.quota_fields import EXTRA

    raw = deployment_settings()
    values = {key: spec[3] for key, spec in EXTRA.items()}
    names = ("bundle_entries", "bundle_objects", "canonical_messages",
             "bundle_compressed_mb", "bundle_expanded_mb", "bundle_object_mb")
    for key in names:
        monkeypatch.setattr(raw, SETTING_FIELDS[key][0], 0)
        values[key] = 0
    direct = get_settings()
    with processing_values(values):
        for key in names:
            field, _ = SETTING_FIELDS[key]
            assert getattr(raw, field) == 0
            assert getattr(direct, field) == getattr(get_settings(), field) > 0
    monkeypatch.setattr(raw, "bundle_max_compressed_bytes", 113)
    monkeypatch.setattr(raw, "bundle_max_expanded_bytes", 4 * 1024**3 + 17)
    assert get_settings().bundle_max_object_bytes == 4 * 1024**3 + 17
    monkeypatch.setattr(raw, "bundle_max_object_bytes", 37)
    assert get_settings().bundle_max_object_bytes == 37
    assert get_settings().bundle_max_compressed_bytes == 113
    assert get_settings().bundle_max_expanded_bytes == 4 * 1024**3 + 17
    assert get_settings().bundle_max_compression_ratio == raw.bundle_max_compression_ratio
    assert get_settings().bundle_max_path_depth == raw.bundle_max_path_depth


def test_capacity_selection_has_no_encoding_quota_and_keeps_source_validation():
    from app.services.processing_quotas import capacity_limits, processing_quota, processing_values
    from app.services.quota_fields import EXTRA

    values = {key: spec[3] for key, spec in EXTRA.items()}
    capacity_limits(values)
    sparse = [[2 * i, 2 * i + 1] for i in range(15000)]
    with processing_values(values):
        for name in ("append_ranges", "append_legacy_indexes", "append_decision_kib"):
            assert processing_quota(name) == 0
        assert len(request(ranges=sparse, selected_count=15000).ranges) == 15000
        assert choices.selection_ranges(list(range(15000))) == [[0, 15000]]
        with pytest.raises(ValidationError):
            request(ranges=sparse, selected_count=14999)
        with pytest.raises(AdaptiveImportError):
            choices.selection_ranges(ranges=sparse, selected_count=15000, count=29998)
        with pytest.raises(AdaptiveImportError):
            choices.selection_ranges([0, 0])
        for index in (False, "1", 1.0, -1, choices.MAX_ORDINAL + 1):
            with pytest.raises(ValidationError):
                request(indexes=[index])
    with pytest.raises(ValidationError):
        request(indexes=list(range(251)))


def test_capacity_mode_device_review_confirm_worker_and_return_to_itemized_limits(paired):
    c, grant, _ = paired
    cid = target(c)
    assert c.put("/api/admin/features", json={
        "storage_quota_enabled": True, "maximum_storage_bytes": 8 * 1024**2,
        "maximum_append_decision_kib": 1, "maximum_content_request_mb": 1,
        "maximum_append_legacy_indexes": 1, "maximum_append_ranges": 1,
    }).status_code == 200
    assert c.get(EXT + "/capabilities", headers=grant).json()["selective_append_ranges"] is True
    rows = ROWS + [("user", f"Synthetic question {i}") for i in range(248)]
    iid, fields = stage(c, cid, rows, device=grant)
    deep_page = c.get(endpoint(iid, "targets"), params={"page": 10001})
    assert deep_page.status_code == 200 and deep_page.json() == {"items": [], "more": False}
    body = {**fields, "indexes": list(range(len(rows)))}

    def send(action, data):
        # Exercise both the general content budget and the selection-specific stream.
        return c.post(endpoint(iid, action), content=b" " * 1024**2 + json.dumps(data).encode(),
                      headers={"Content-Type": "application/json"})

    preview = send("review", body)
    assert preview.status_code == 200, preview.text[:300]
    assert preview.json()["add"] == len(rows)
    caps = c.get("/api/append-imports/" + iid).json()["selection_capabilities"]
    assert caps["ranges"] and caps["max_ranges"] >= len(rows) and caps["legacy_max_indexes"] >= len(rows)
    approved = {**body, "receipt": preview.json()["receipt"]}
    assert send("confirm", approved).status_code == 202
    run(iid)
    replay = send("confirm", approved)
    assert replay.status_code == 200 and replay.json()["result"]["added"] == len(rows)
    saved = contents(cid)
    assert len(saved) == len(rows) + 2
    assert [row[3] for row in saved[5:]] == [text for _, text in rows[3:]]
    assert c.put("/api/admin/features", json={"storage_quota_enabled": False}).status_code == 200
    assert c.get("/api/append-imports/" + iid).json()["selection_capabilities"] == {
        "ranges": True, "max_ranges": 1, "legacy_max_indexes": 1}
    assert c.post(endpoint(iid, "review"), json={**fields, "indexes": [0, 1]}).status_code == 422
    assert c.post(endpoint(iid, "review"), json={**fields, "ranges": [[0, 1], [2, 3]], "selected_count": 2}).status_code == 422
    rejected = c.post(endpoint(iid, "review"), content=b" " * 1024 + b"{}",
                      headers={"Content-Type": "application/json", "Content-Length": "2"})
    assert rejected.status_code == 413 and rejected.json()["detail"]["code"] == "APPEND_SELECTION_TOO_LARGE"


def test_capacity_mode_plugin_transfer_admits_large_metadata_and_keeps_binding(paired):
    c, grant, _ = paired
    assert c.put("/api/admin/features", json={
        "storage_quota_enabled": True, "maximum_plugin_size_mb": 1,
    }).status_code == 200
    for excerpt in (True, False):
        url = f"{EXT}/transfers/{uuid.uuid4()}"
        binding = {"size": 4 * 1024**3 + 17, "sha256": "a" * 64, "excerpt": excerpt}
        response = c.post(url, headers=grant, json=binding)
        assert response.status_code == 200 and response.json()["size"] == binding["size"]
        assert c.post(url, headers=grant, json={**binding, "excerpt": not excerpt}).status_code == 409
        assert c.delete(url, headers=grant).status_code == 204
    assert c.put("/api/admin/features", json={"storage_quota_enabled": False}).status_code == 200
    denied = c.post(f"{EXT}/transfers/{uuid.uuid4()}", headers=grant, json=binding)
    assert denied.status_code == 413 and denied.json()["detail"]["max_bytes"] == 1024**2


def test_capacity_mode_selection_keeps_auth_and_memory_admission(paired, monkeypatch):
    c, _, _ = paired
    assert c.put("/api/admin/features", json={"storage_quota_enabled": True}).status_code == 200
    url = endpoint(uuid.uuid4(), "review")
    monkeypatch.setattr("app.services.uploads.available_memory_bytes", lambda: 0)
    response = c.post(url, content=b" " * (4 * 1024**2) + b"{}", headers={"Content-Type": "application/json"})
    assert response.status_code == 429 and response.json()["detail"]["code"] == "UPLOAD_MEMORY_PRESSURE"
    c.cookies.clear()
    assert c.post(url, json={}).status_code == 401
