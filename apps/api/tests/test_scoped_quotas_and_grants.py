"""Exercise the real HTTP admission, account override and owner-only grant boundaries."""
import secrets
from urllib.parse import urlsplit, parse_qs
import uuid
from datetime import datetime, timezone, timedelta
import pytest
from app.core import auth_middleware
from app.models.reader_extension import ExtensionDevice
from app.services.extension_transfer import _identity
from test_auth import auth_client, owner_login  # noqa: F401
from test_reader_extension import (
    CLIENT,
    EXT,
    paired,
    package,
    ROWS,
    drive_analysis,
    commit,
    pkce,
)  # noqa: F401
from test_support_requests import user, sign_in
from test_extension_transfer import transfer, send_chunk


@pytest.mark.parametrize("via", ["sessions", "tasks"])
def test_reader_cancel_before_finish_reconciles_original_key_and_same_grant_accepts_next(
    paired,
    via,
):
    c, h, grant = paired
    data = package(ROWS)
    key, path, binding, _ = transfer(c, h, data)
    assert c.get(f"{EXT}/requests/{key}", headers=h).json() == {"id": None}
    iid = _identity(grant["device_id"], key)
    # Web session explicitly cancels a staged transfer before there is an analysis job.
    assert send_chunk(c, h, path, data, 0).status_code == 200
    from pathlib import Path
    from app.core.config import get_settings

    staged = Path(get_settings().import_storage_dir) / str(iid) / "reader.zip"
    assert staged.is_file()
    if via == "tasks":
        assert any(
            row["job_id"] == str(iid) and row["cancellable"]
            for row in c.get("/api/tasks/active").json()
        )
        response = c.post(f"/api/tasks/{iid}/cancel")
        assert (
            response.status_code == 200 and response.json()["status"] == "cancelled"
        ), response.text
    else:
        response = c.delete(f"/api/adaptive-import/sessions/{iid}")
        assert response.status_code == 204, response.text
    assert not staged.exists()
    assert c.get(f"{EXT}/requests/{key}", headers=h).json() == {
        "id": None,
        "status": "canceled",
    }
    assert (
        c.post(path, headers=h, json=binding).json()["detail"]["code"]
        == "READER_TRANSFER_CANCELED"
    )
    # Use a fresh key but the same grant and source. Exercise the real worker through committed.
    newkey, newpath, _, _ = transfer(c, h, data)
    assert newkey != key and send_chunk(c, h, newpath, data, 0).status_code == 200
    new_id = c.post(newpath + "/finish", headers=h).json()["id"]
    drive_analysis()
    review = c.get(EXT + "/imports/" + new_id, headers=h).json()["review"]
    assert commit(c, h, new_id, review)
    assert c.get(EXT + "/imports/" + new_id, headers=h).json()["status"] == "committed"
    assert c.get(EXT + "/requests/" + key, headers=h).json() == {
        "id": None,
        "status": "canceled",
    }
    assert c.get(EXT + "/projects", headers=h).status_code == 200


def test_admin_can_lower_or_raise_without_affecting_other_users(auth_client):
    c = auth_client
    assert owner_login(c).status_code == 200
    assert (
        c.put(
            "/api/admin/features",
            json={
                "maximum_merge_message_count": 0,
                "maximum_import_files": 5,
                "maximum_append_size_mb": 0,
                "maximum_plugin_size_mb": 10,
                "maximum_extension_devices": 4,
                "extension_grant_days": 12,
            },
        ).status_code
        == 200
    )
    aid, a = user(c)
    _, b = user(c)
    assert owner_login(c).status_code == 200
    addr = f"/api/admin/users/{aid}/limit-overrides"
    change = {
        "base_revision": 0,
        "limits": {
            "import_size_mb": 1,
            "import_files": 2,
            "merge_message_count": 3,
            "append_size_mb": 1,
            "plugin_size_mb": 0,
            "attachment_size_mb": 1,
            "extension_devices": 1,
            "extension_grant_days": 2,
        },
        "reason": "Synthetic test",
    }
    result = c.put(addr, json=change, headers={"Idempotency-Key": "scoped-quota-one"})
    assert result.status_code == 200, result.text
    from app.services.quota_fields import EXTRA
    assert result.json()["extra_effective"] == {
        **{key: spec[3] for key, spec in EXTRA.items()},
        "import_files": 2,
        "append_size_mb": 1,
        "plugin_size_mb": 0,
        "attachment_size_mb": 1,
        "export_batch_count": 5000,
        "export_selected_count": 100000,
        "attachment_batch_count": 500,
        "attachment_batch_mb": 2048,
        "import_total_mb": result.json()["extra_effective"]["import_total_mb"],
        "extension_devices": 1,
        "extension_grant_days": 2,
    }
    sign_in(c, a)
    caps = c.get("/api/auth/capabilities").json()
    assert (
        caps["maximum_merge_message_count"],
        caps["maximum_append_size_mb"],
        caps["maximum_import_files"],
    ) == (3, 1, 2)
    response = c.post(
        "/api/adaptive-import/sessions",
        files=[("files", (f"qa{i}.md", b"test")) for i in range(3)],
    )
    assert (
        response.status_code == 422
        and response.json()["detail"]["code"] == "FILE_COUNT_LIMIT"
    ), response.text
    assert c.get(f"/api/admin/users/{aid}/extension-devices").status_code == 404
    sign_in(c, b)
    caps = c.get("/api/auth/capabilities").json()
    assert (
        caps["maximum_merge_message_count"],
        caps["maximum_append_size_mb"],
        caps["maximum_import_files"],
    ) == (0, 0, 5)


def test_admin_can_inspect_shorten_revoke_but_not_resurrect_a_grant(paired):
    c, h, grant = paired
    u = grant["user_id"]
    d = grant["device_id"]
    addr = f"/api/admin/users/{u}/extension-devices"
    item = f"{addr}/{d}"
    listing = c.get(addr)
    assert listing.headers["cache-control"] == "no-store"
    g = listing.json()["items"][0]
    assert g["status"] == "valid" and g["last_refreshed_at"]
    assert set(g) == {
        "id",
        "name",
        "expires_at",
        "created_at",
        "last_refreshed_at",
        "status",
        "project_management",
    }
    assert g["project_management"] is False
    assert (
        c.put(item, json={"days": 2, "expected_expiry": g["expires_at"]}).status_code
        == 200
    )
    assert (
        c.put(item, json={"days": 2, "expected_expiry": g["expires_at"]}).status_code
        == 409
    )
    g = c.get(addr).json()["items"][0]
    until = datetime.fromisoformat(g["expires_at"])
    assert timedelta(days=1) < until - datetime.now(timezone.utc) <= timedelta(days=2)
    assert (
        c.put(
            f"/api/admin/users/{uuid.uuid4()}/extension-devices/{d}",
            json={"revoke": True, "expected_expiry": g["expires_at"]},
        ).status_code
        == 404
    )
    with auth_middleware.SessionLocal() as db:
        row = db.get(ExtensionDevice, uuid.UUID(d))
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    g = c.get(addr).json()["items"][0]
    assert g["status"] == "expired"
    assert (
        c.put(item, json={"days": 1, "expected_expiry": g["expires_at"]}).status_code
        == 409
    )
    assert c.get(EXT + "/projects", headers=h).status_code == 401
    assert (
        c.put(
            item, json={"revoke": True, "expected_expiry": g["expires_at"]}
        ).status_code
        == 200
    )
    assert not c.get(addr).json()["items"]


def test_policy_lifetime_works_for_both_pairing_flows_and_does_not_renew_on_refresh(
    paired,
):
    c, h, original = paired
    origin = {"Origin": h["Origin"]}
    uid = original["user_id"]
    assert (
        c.put(
            "/api/admin/features",
            json={"extension_grant_days": 4, "maximum_extension_devices": 2},
        ).status_code
        == 200
    )
    v = secrets.token_urlsafe(32)

    def authorize():
        return c.post(
            "/api/extension-devices/authorize",
            json={
                "client": CLIENT,
                "challenge": pkce(v),
                "state": secrets.token_urlsafe(32),
                "expected_user_id": uid,
            },
        )

    code = parse_qs(urlsplit(authorize().json()["redirect"]).query)["code"][0]
    second = c.post(
        EXT + "/token",
        headers=origin,
        json={"client": CLIENT, "code": code, "verifier": v},
    ).json()
    assert authorize().status_code == 409
    # A permanently invalid credential cannot consume a device slot or require a disconnect.
    with auth_middleware.SessionLocal() as db:
        obsolete = db.get(ExtensionDevice, uuid.UUID(original["device_id"]))
        obsolete.credential_version -= 1
        db.commit()
    listed = c.get("/api/admin/users/" + uid + "/extension-devices").json()["items"]
    assert (
        next(g["status"] for g in listed if g["id"] == original["device_id"])
        == "invalid"
    )
    new_reservation = authorize()
    assert new_reservation.status_code == 200, new_reservation.text
    assert authorize().status_code == 409  # still-valid reservations count

    def expiry(d):
        rows = c.get("/api/admin/users/" + uid + "/extension-devices").json()["items"]
        return datetime.fromisoformat(
            next(g["expires_at"] for g in rows if g["id"] == d)
        )

    until = expiry(second["device_id"])
    assert timedelta(days=3) < until - datetime.now(timezone.utc) <= timedelta(days=4)
    assert (
        c.post(
            EXT + "/token",
            headers=origin,
            json={"client": CLIENT, "refresh": second["refresh_token"]},
        ).status_code
        == 200
    )
    assert expiry(second["device_id"]) == until
    change = c.put(
        f"/api/admin/users/{uid}/limit-overrides",
        json={
            "base_revision": 0,
            "limits": {"extension_devices": 0, "extension_grant_days": 2},
            "reason": "Synthetic quota",
        },
        headers={"Idempotency-Key": "synthetic-grant-policy"},
    )
    assert change.status_code == 200, change.text
    issued = c.post(
        EXT + "/pair/start",
        headers=origin,
        json={"client": CLIENT, "device_name": "Chat Reader · Chromium"},
    )
    assert issued.status_code == 200, issued.text
    ticket = issued.json()
    assert (
        c.post(
            "/api/extension-devices/pair/approve",
            json={"code": ticket["code"], "expected_user_id": uid},
        ).status_code
        == 204
    )
    other = c.post(
        EXT + "/pair/poll",
        headers=origin,
        json={"client": CLIENT, "device_code": ticket["device_code"]},
    ).json()
    assert (
        timedelta(days=1)
        < expiry(other["device_id"]) - datetime.now(timezone.utc)
        <= timedelta(days=2)
    )
    assert expiry(second["device_id"]) == until


def test_zero_quotas_remove_product_bounds_and_support_partial_updates(auth_client):
    c = auth_client
    assert owner_login(c).status_code == 200
    assert (
        c.put(
            "/api/admin/features",
            json={
                "maximum_import_size_mb": 0,
                "maximum_import_files": 0,
                "maximum_merge_message_count": 0,
                "maximum_attachment_batch_count": 0,
                "maximum_attachment_batch_mb": 0,
            },
        ).status_code
        == 200
    )
    aid, tok = user(c)
    assert owner_login(c).status_code == 200
    url = f"/api/admin/users/{aid}/limit-overrides"

    def put(rev, limits, key):
        return c.put(
            url,
            json={"base_revision": rev, "limits": limits, "reason": "Test"},
            headers={"Idempotency-Key": key},
        )

    assert (
        put(
            0,
            {
                "import_size_mb": 1,
                "merge_message_count": 9,
                "attachment_batch_count": 2,
            },
            "scoped-a",
        ).status_code
        == 200
    )
    assert put(1, {"attachment_batch_mb": 1}, "scoped-b").json()["approved"] == {
        "import_size_mb": 1,
        "merge_message_count": 9,
    }
    assert (
        put(
            2, {"import_size_mb": 0, "merge_message_count": None}, "scoped-c"
        ).status_code
        == 200
    )
    caps = c.get("/api/auth/capabilities").json()
    assert caps["maximum_import_files"] == 0 and caps["maximum_import_size_mb"] == 0
    sign_in(c, tok)
    caps = c.get("/api/auth/capabilities").json()
    assert (
        caps["maximum_merge_message_count"] == 0
        and caps["maximum_attachment_batch_count"] == 2
        and caps["maximum_attachment_batch_mb"] == 1
    )


@pytest.mark.parametrize(
    "decision,expected", [("retain", "paused"), ("discard", "canceled")]
)
def test_task_center_stop_is_visible_to_the_bound_device_and_leaves_other_requests_free(
    paired, decision, expected
):
    from app.models.import_record import ImportRecord

    c, h, _ = paired
    data = package(ROWS)
    key, path, _, _ = transfer(c, h, data)
    assert send_chunk(c, h, path, data, 0).status_code == 200
    iid = c.post(path + "/finish", headers=h).json()["id"]
    with auth_middleware.SessionLocal() as db:
        jid = db.get(ImportRecord, uuid.UUID(iid)).analysis_summary["analysis_task_id"]
    reply = c.post(
        "/api/tasks/" + jid + "/cancel", json={"source_disposition": decision}
    )
    assert reply.status_code == 200, reply.text
    for _ in range(2):
        state = c.get(EXT + "/imports/" + iid, headers=h).json()
        assert state["status"] in (
            {"canceled", "cancelled"} if expected == "canceled" else {"paused"}
        ), state
        assert bool(state.get("user_paused")) == (decision == "retain")
        assert c.get(EXT + "/requests/" + key, headers=h).json()["id"] == iid
    second, other, _, _ = transfer(c, h, data)
    assert second != key and send_chunk(c, h, other, data, 0).status_code == 200


def test_attachment_batch_policy_is_enforced_at_admission_and_can_be_removed(
    auth_client,
    monkeypatch,
):
    from app.core.config import get_settings

    monkeypatch.setenv(
        "IMPORT_COMMIT_INLINE", "true"
    )  # The synthetic seed helper expects synchronous commit.
    get_settings.cache_clear()
    from test_attachment_upload_api import _conversation_with_message
    from test_attachment_renderer_contract import _promote

    c = auth_client
    assert owner_login(c).status_code == 200
    cid, _ = _conversation_with_message(c)
    first = _promote(c, cid, "one.txt", b"one")
    second = _promote(c, cid, "two.txt", b"two")
    assert (
        c.put(
            "/api/admin/features", json={"maximum_attachment_batch_count": 1}
        ).status_code
        == 200
    )
    url = f"/api/conversations/{cid}/attachment-downloads"
    payload = {"attachment_ids": [first["id"], second["id"]]}
    assert c.post(url, json=payload).status_code == 422
    assert (
        c.put(
            "/api/admin/features",
            json={
                "maximum_attachment_batch_count": 0,
                "maximum_attachment_batch_mb": 0,
            },
        ).status_code
        == 200
    )
    assert c.post(url, json=payload).status_code == 202


def test_export_quotas_are_account_scoped_and_full_export_is_not_a_selected_export(
    auth_client, tmp_path
):
    from app.models.message import Message
    from app.models.conversation import Conversation
    from app.services.ownership import OwnershipScope
    from app.services.exporting.selection_scope import uuid_members
    from sqlalchemy import select
    from test_conversation_batch_export import seed

    c = auth_client
    assert owner_login(c).status_code == 200
    owners, sources = seed(auth_middleware.SessionLocal)
    # Use owned fixtures and the real services so a foreign ID never validates.
    from app.services.exporting.conversation_batch import (
        queue_conversation_batch_export,
    )
    from app.services.exporting.export_service import ExportError, _validate_message_ids

    assert (
        c.put(
            "/api/admin/features",
            json={"maximum_export_batch_count": 1, "maximum_export_selected_count": 1},
        ).status_code
        == 200
    )
    with auth_middleware.SessionLocal() as db:
        ids = list(
            db.scalars(select(Message.id).where(Message.conversation_id == sources[0]))
        )
        assert len(ids) == 2
        with pytest.raises(ExportError) as err:
            queue_conversation_batch_export(
                db,
                conversation_ids=sources[:2],
                ownership_scope=OwnershipScope(owners[0]),
                idempotency_key="scoped-many",
            )
        assert err.value.status_code == 422
        with pytest.raises(ExportError) as err:
            _validate_message_ids(db, sources[0], ids)
        assert err.value.status_code == 422
        _validate_message_ids(db, sources[0], [])
    path = f"/api/admin/users/{owners[0]}/limit-overrides"
    r = c.put(
        path,
        json={
            "base_revision": 0,
            "reason": "Synthetic export test",
            "limits": {"export_batch_count": 0, "export_selected_count": 0},
        },
        headers={"Idempotency-Key": "export-scoped-limit"},
    )
    assert r.status_code == 200, r.text
    with auth_middleware.SessionLocal() as db:
        assert queue_conversation_batch_export(
            db,
            conversation_ids=sources[:2],
            ownership_scope=OwnershipScope(owners[0]),
            idempotency_key="scoped-many",
        ).id
        _validate_message_ids(db, sources[0], ids)
        others = list(
            db.scalars(select(Message.id).where(Message.conversation_id == sources[2]))
        )
        with pytest.raises(ExportError) as denied:
            _validate_message_ids(db, sources[2], others)
        assert denied.value.status_code == 422
        with pytest.raises(ExportError):
            _validate_message_ids(db, sources[0], others)
        # Reading-scope .context.zip passes a SQL subquery, not a client list. Keep it in SQL.
        import zipfile, json
        from app.services.exporting.context_package import create_context_package

        tail = db.scalar(
            select(Message.id)
            .where(Message.conversation_id == sources[0])
            .order_by(Message.order_key.desc())
            .limit(1)
        )
        artifact = create_context_package(
            db,
            conversation_id=sources[0],
            job_id=uuid.uuid4(),
            scope_kind="reading_scope",
            start_message_id=tail,
            ownership_scope=OwnershipScope(owners[0]),
            output_directory=tmp_path / "context",
            record_artifact=False,
            include_attachments=False,
        )
        with zipfile.ZipFile(artifact.storage_uri) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert (
                manifest["scope"]["kind"] == "reading_scope"
                and manifest["scope"]["message_count"] == 1
            )
        # Crossing both the old 100,000 quota and DB bind limits preserves exact membership.
        big = [uuid.UUID(int=i) for i in range(100001)] + [sources[0]]
        assert list(
            db.scalars(
                select(Conversation.id).where(uuid_members(db, Conversation.id, big))
            )
        ) == [sources[0]]


def test_support_request_no_longer_has_a_second_100k_merge_limit(auth_client):
    from test_support_requests import create, decision

    c = auth_client
    assert owner_login(c).status_code == 200
    assert (
        c.put(
            "/api/admin/features", json={"maximum_merge_message_count": 2}
        ).status_code
        == 200
    )
    owner, token = user(c)
    r = create(c, kind="LIMIT", limits={"merge_message_count": 100001})
    assert r.status_code == 201, r.text
    assert owner_login(c).status_code == 200
    approved = decision(c, r.json(), limits={"merge_message_count": 100001})
    assert approved.status_code == 200, approved.text
    sign_in(c, token)
    assert (
        c.get("/api/auth/capabilities").json()["maximum_merge_message_count"] == 100001
    )
