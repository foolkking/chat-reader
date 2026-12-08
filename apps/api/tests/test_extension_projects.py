"""Project management is an optional, revocable device permission, not a Web cookie proxy."""
import uuid

from test_reader_extension import EXT, paired, auth_client, owner_login  # noqa: F401


def permission(c, grant, allowed=True):
    return c.put(f"/api/extension-devices/{grant['device_id']}/project-access", json={
        "expected_user_id": grant["user_id"], "allowed": allowed,
    })


def test_management_defaults_to_read_only_and_cannot_self_grant(paired):
    c, h, grant = paired
    assert c.get(EXT + "/capabilities", headers=h).json().get("project_management") is True
    catalog = c.get(EXT + "/project-management", headers=h)
    assert catalog.status_code == 200 and catalog.json()["allowed"] is False
    payload = {"id": str(uuid.uuid4()), "name": "Synthetic project"}
    assert c.post(EXT + "/project-management/projects", json=payload, headers=h).status_code == 403
    assert c.post(EXT + "/project-management/projects", json=payload, headers={"Origin": h["Origin"]}).status_code == 401
    assert c.put(f"/api/extension-devices/{grant['device_id']}/project-access",
                 json={"expected_user_id": grant["user_id"], "allowed": True}, headers=h).status_code == 403
    assert c.put(f"/api/extension-devices/{grant['device_id']}/project-access",
                 json={"expected_user_id": str(uuid.uuid4()), "allowed": True}).status_code == 403
    assert permission(c, grant).status_code == 200
    assert c.get(EXT + "/project-management", headers=h).json()["allowed"] is True
    assert c.get("/api/extension-devices").json()["items"][0]["project_management"] is True
    assert permission(c, grant, False).status_code == 200
    assert c.post(EXT + "/project-management/projects", json=payload, headers=h).status_code == 403


def test_create_is_idempotent_and_name_conflicts_never_merge(paired):
    c, h, grant = paired
    assert permission(c, grant).status_code == 200
    path = EXT + "/project-management/projects"
    payload = {"id": str(uuid.uuid4()), "name": "  合成 <name> & 中文  "}
    r = c.post(path, json=payload, headers=h)
    assert r.status_code == 200, r.text
    created = r.json()
    assert created["name"] == payload["name"].strip()
    assert c.post(path, json=payload, headers=h).json() == created
    assert c.post(path, json={**payload, "id": str(uuid.uuid4())}, headers=h).status_code == 409
    assert c.post(path, json={**payload, "owner_user_id": grant["user_id"]}, headers=h).status_code == 422
    assert c.post(path, json={**payload, "name": " \t "}, headers=h).status_code == 422
    assert c.post(path, json={**payload, "name": "bad\x00name"}, headers=h).status_code == 422
    assert len([p for p in c.get(EXT + "/projects", headers=h).json() if not p["default"]]) == 1


def test_rename_archive_restore_are_versioned_and_do_not_delete(paired):
    c, h, grant = paired
    assert permission(c, grant).status_code == 200
    base = EXT + "/project-management/projects"
    p = c.post(base, json={"id": str(uuid.uuid4()), "name": "Original"}, headers=h).json()
    path = base + "/" + p["id"]
    updated = c.patch(path, json={"version": p["version"], "name": "Renamed"}, headers=h)
    assert updated.status_code == 200, updated.text
    q = updated.json()
    assert c.patch(path, json={"version": p["version"], "archived": True}, headers=h).status_code == 409
    archived = c.patch(path, json={"version": q["version"], "archived": True}, headers=h)
    assert archived.status_code == 200 and archived.json()["archived"] is True
    assert p["id"] not in [row["id"] for row in c.get(EXT + "/projects", headers=h).json()]
    assert p["id"] in [row["id"] for row in c.get(EXT + "/project-management", headers=h).json()["items"]]
    restored = c.patch(path, json={"version": archived.json()["version"], "archived": False}, headers=h)
    assert restored.status_code == 200 and restored.json()["archived"] is False
    assert c.delete(path, headers=h).status_code == 405
    assert c.patch(path, json={"version": restored.json()["version"], "name": "", "archived": False}, headers=h).status_code == 422


def test_default_and_foreign_projects_cannot_be_changed(paired):
    from app.core import auth_middleware
    from app.models.project import Project
    from app.models.user import User
    c, h, grant = paired
    assert permission(c, grant).status_code == 200
    items = c.get(EXT + "/project-management", headers=h).json()["items"]
    default = next(p for p in items if p["default"])
    base = EXT + "/project-management/projects/"
    assert c.patch(base + default["id"], json={"version": default["version"], "name": "Wrong"}, headers=h).status_code == 403
    with auth_middleware.SessionLocal() as db:
        other = User(id=uuid.uuid4(), normalized_email="other-project@example.test", display_name="Other", role="USER", status="ACTIVE")
        db.add(other); db.flush()
        project = Project(id=uuid.uuid4(), owner_user_id=other.id, name="Private")
        db.add(project); db.commit(); foreign = str(project.id)
    assert foreign not in [p["id"] for p in c.get(EXT + "/project-management", headers=h).json()["items"]]
    assert c.patch(base + foreign, json={"version": "0"*64, "name": "Wrong"}, headers=h).status_code == 404


def test_device_can_relinquish_but_not_enable_management(paired):
    c, h, grant = paired
    assert permission(c, grant).status_code == 200
    assert c.delete(EXT + "/project-management/access", headers=h).status_code == 204
    assert c.get(EXT + "/project-management", headers=h).json()["allowed"] is False
    assert c.put(EXT + "/project-management/access", json={"allowed": True}, headers=h).status_code == 405
    assert c.get(EXT + "/projects", headers=h).status_code == 200


def test_revoked_device_cannot_be_reenabled(paired):
    c, h, grant = paired
    assert permission(c, grant).status_code == 200
    assert c.delete("/api/extension-devices/" + grant["device_id"]).status_code == 204
    assert permission(c, grant).status_code == 403
    assert c.get(EXT + "/project-management", headers=h).status_code == 401
