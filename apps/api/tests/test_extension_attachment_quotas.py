"""Synthetic Reader packages with assets larger than the archive parser's object limit."""
import hashlib
import io
import json
from types import SimpleNamespace
import uuid
import zipfile

import pytest
import test_reader_extension as extension

from app.core import auth_middleware
from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.services.adaptive_import.archive_sources import inspect_archive
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.adaptive_import.reader_package import CHUNK, INDEX
from app.services.processing_quotas import processing_values
from app.services.quota_fields import EXTRA
from test_append_create import project
from test_extension_transfer import send_chunk, transfer
from test_reader_extension import EXT, ROWS, commit, drive_analysis, package, run_queued
from test_selective_append import endpoint, review, target

MIB = 1024**2
ASSET = "assets/report.csv"
auth_client = extension.auth_client
paired = extension.paired


def members(content):
    with zipfile.ZipFile(io.BytesIO(package(ROWS, file=content))) as source:
        files = {name: source.read(name) for name in source.namelist()}
    # The one-chunk fixture needs the real chain for these multi-chunk assets.
    manifest = json.loads(files["manifest.json"])
    chain = bytes(32)
    for offset in range(0, len(content), CHUNK):
        chain = hashlib.sha256(chain + content[offset:offset + CHUNK]).digest()
    manifest["assets"][0]["root"] = chain.hex()
    files["manifest.json"] = json.dumps(manifest).encode()
    return files


def encode(files, compression=zipfile.ZIP_STORED):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=compression) as archive:
        for path, data in files.items():
            archive.writestr(path, data)
    return output.getvalue()


def configure(client, attachment_mb, object_mb=1):
    response = client.put("/api/admin/features", json={
        "maximum_bundle_object_mb": object_mb, "maximum_attachment_size_mb": attachment_mb,
        "maximum_plugin_size_mb": -1, "maximum_import_size_mb": 0,
    })
    assert response.status_code == 200


def analyze(client, headers, files, mode="chunks"):
    data = encode(files)
    if mode == "chunks":
        _, route, _, state = transfer(client, headers, data)
        while state["offset"] < len(data):
            response = send_chunk(client, headers, route, data, state["offset"])
            assert response.status_code == 200 and response.json()["offset"] > state["offset"]
            state = response.json()
        accepted = client.post(route + "/finish", headers=headers)
        assert accepted.status_code == 200
    else:
        accepted = client.post(EXT + "/" + mode, files={"files": ("reader.zip", data, "application/zip")},
                               headers={**headers, "Idempotency-Key": str(uuid.uuid4())})
        assert accepted.status_code == 201
    iid = accepted.json()["id"]
    drive_analysis()
    return iid, client.get(f"{EXT}/imports/{iid}", headers=headers).json()


def check_stored(content):
    with auth_middleware.SessionLocal() as db:
        assert db.query(MessageVersionAttachment).count() == 1
        assert db.query(Attachment).filter_by(status="available").count() == 1
        asset = db.query(AssetObject).one()
        assert (asset.byte_size, asset.sha256) == (len(content), hashlib.sha256(content).hexdigest())


def check_empty():
    with auth_middleware.SessionLocal() as db:
        for model in (Conversation, Attachment, MessageVersionAttachment, AssetObject):
            assert db.query(model).count() == 0


@pytest.mark.parametrize(("mode", "limit"), [("chunks", 0), ("imports", 2)])
def test_plugin_asset_uses_unlimited_or_exact_attachment_limit(paired, mode, limit):
    c, h, _ = paired
    configure(c, limit)
    content = b"a" * (2 * MIB)
    iid, state = analyze(c, h, members(content), mode)
    assert state["failure"] is None and state["review"]["action"] == "new"
    assert commit(c, h, iid, state["review"])
    check_stored(content)


@pytest.mark.parametrize(("ordinary", "plugin"), [(1, -1), (0, 1)])
def test_unlimited_attachments_cannot_bypass_the_total_plugin_upload_limit(paired, ordinary, plugin):
    c, h, _ = paired
    assert c.put("/api/admin/features", json={
        "maximum_import_size_mb": ordinary, "maximum_plugin_size_mb": plugin, "maximum_attachment_size_mb": 0,
    }).status_code == 200
    data = encode(members(b"x" * MIB))
    response = c.post(f"{EXT}/transfers/{uuid.uuid4()}", headers=h,
                      json={"size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    assert response.status_code == 413
    assert response.json()["detail"] == {"code": "FILE_TOO_LARGE", "max_bytes": MIB}
    check_empty()


@pytest.mark.parametrize("create", [True, False])
def test_selected_message_keeps_its_large_attachment(paired, create):
    c, h, _ = paired
    configure(c, 0)
    content = b"x" * (MIB + 1)
    iid, _ = analyze(c, h, members(content), "append-imports")
    state = c.get("/api/append-imports/" + iid).json()
    assert state["state"] == "READY"
    destination = {"new_project_id": project(c)} if create else {"target": target(c)}
    body = {**destination, "edition": state["edition"], "volume": 0, "indexes": [1]}
    preview = review(c, iid, body)
    approved = {**body, "receipt": preview["receipt"]}
    assert c.post(endpoint(iid, "confirm"), json=approved).status_code == 202
    run_queued(iid)
    assert c.post(endpoint(iid, "confirm"), json=approved).json()["result"]["added"] == 1
    check_stored(content)


@pytest.mark.parametrize("override", [0, 1])
def test_account_override_can_raise_or_lower_attachment_limit(paired, override):
    c, h, grant = paired
    configure(c, 1 if override == 0 else 0, object_mb=2)
    response = c.put(f"/api/admin/users/{grant['user_id']}/limit-overrides", json={
        "base_revision": 0, "limits": {"attachment_size_mb": override}, "reason": "Synthetic asset policy",
    }, headers={"Idempotency-Key": "test-asset-override"})
    assert response.status_code == 200
    content = b"b" * (MIB + 1)
    iid, state = analyze(c, h, members(content))
    if override == 0:
        assert state["failure"] is None and commit(c, h, iid, state["review"])
        check_stored(content)
    else:
        assert state["phase"] == "analysis_failed" and state["failure"]["code"] == "ZIP_MEMBER_TOO_LARGE"
        check_empty()


def test_tightened_attachment_limit_is_rechecked_by_commit_worker(paired):
    c, h, _ = paired
    configure(c, 0, object_mb=2)
    iid, state = analyze(c, h, members(b"c" * (MIB + 1)))
    route = f"{EXT}/imports/{iid}"
    assert c.post(route + "/commit", headers=h, json={"receipt": state["review"]["receipt"]}).status_code == 202
    configure(c, 1, object_mb=2)
    run_queued(iid)
    failed = c.get(route, headers=h).json()
    assert failed["status"] == "failed" and failed["failure"]["code"] == "ZIP_MEMBER_TOO_LARGE"
    check_empty()


def test_large_asset_still_requires_the_declared_hash_chain(paired):
    c, h, _ = paired
    configure(c, 0)
    files = members(b"d" * (MIB + 1))
    files[ASSET] = files[ASSET][:-1] + b"e"
    _, failed = analyze(c, h, files)
    assert failed["phase"] == "analysis_failed" and failed["failure"]["code"] == "READER_PACKAGE_INVALID"
    check_empty()


@pytest.mark.parametrize(("case", "code"), [
    ("manual", "ZIP_MEMBER_TOO_LARGE"),
    ("ordinary", "ZIP_MEMBER_TOO_LARGE"),
    ("manifest.json", "ZIP_MEMBER_TOO_LARGE"),
    ("conversation.md", "ZIP_MEMBER_TOO_LARGE"),
    (INDEX, "ZIP_MEMBER_TOO_LARGE"),
    ("undeclared", "READER_PACKAGE_INVALID"),
    ("unreferenced", "READER_PACKAGE_INVALID"),
    ("expanded", "ZIP_EXPANDED_LIMIT"),
    ("ratio", "ZIP_COMPRESSION_UNSAFE"),
    ("path", "ZIP_PATH_UNSAFE"),
])
def test_only_declared_plugin_assets_change_size_policy(tmp_path, monkeypatch, case, code):
    large = b"a" * (MIB + 1)
    files = members(large)
    if case == "ordinary":
        files = {"conversation.md": files["conversation.md"], ASSET: large}
    elif case in ("manifest.json", "conversation.md", INDEX):
        files[case] += large
    elif case == "undeclared":
        files["assets/other.zip"] = large
    elif case == "unreferenced":
        files[INDEX] = files[INDEX].replace(json.dumps([ASSET]).encode(), b"[]")
    elif case == "path":
        files["../extra"] = b"x"
    path = tmp_path / "reader.zip"
    path.write_bytes(encode(files, zipfile.ZIP_DEFLATED if case == "ratio" else zipfile.ZIP_STORED))
    monkeypatch.setattr("app.services.adaptive_import.archive_sources._artifact_path", lambda *_: path)
    record = SimpleNamespace(id=uuid.uuid4(), analysis_summary={} if case == "manual" else {"extension_device": str(uuid.uuid4())})
    artifact = SimpleNamespace(id=uuid.uuid4(), safe_filename=path.name)
    values = {key: definition[3] for key, definition in EXTRA.items()}
    values.update(bundle_object_mb=1, bundle_expanded_mb=1 if case == "expanded" else 8, attachment_size_mb=0)
    with processing_values(values), pytest.raises(AdaptiveImportError) as failure:
        inspect_archive(record, artifact)
    assert failure.value.code == code
