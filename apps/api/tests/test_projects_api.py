import json

from fastapi.testclient import TestClient

from test_import_preview_api import client  # noqa: F401


def _commit_conversation(client: TestClient, title: str = "Project API") -> str:
    preview = client.post(
        "/api/imports/preview",
        files={
            "files": (
                f"{title}.json",
                json.dumps(
                    {
                        "metadata": {"title": title, "powered_by": "ChatGPT Exporter"},
                        "messages": [{"role": "Prompt", "say": "hello"}],
                    }
                ).encode(),
                "application/json",
            )
        },
    )
    import_id = preview.json()["import_id"]
    return client.post(f"/api/imports/{import_id}/commit").json()["conversation_ids"][0]


def test_projects_default_inbox_and_create_update(client: TestClient) -> None:
    projects = client.get("/api/projects")
    assert projects.status_code == 200
    inbox = projects.json()[0]
    assert inbox["name"] == "Inbox"
    assert inbox["is_default"] is True

    created = client.post(
        "/api/projects",
        json={"name": "Research", "description": "Reading collection", "color": "#6366f1", "icon": "folder"},
    )
    assert created.status_code == 201
    project_id = created.json()["id"]

    updated = client.patch(project_id_path(project_id), json={"name": "Research Notes", "color": "#0f172a"})
    assert updated.status_code == 200
    assert updated.json()["name"] == "Research Notes"
    assert updated.json()["color"] == "#0f172a"


def test_new_projects_append_to_custom_order(client: TestClient) -> None:
    suffix = "append-order"
    created = [
        client.post("/api/projects", json={"name": f"{suffix}-{index}"}).json()
        for index in range(3)
    ]
    assert created[0]["sort_order"] < created[1]["sort_order"] < created[2]["sort_order"]

    custom = client.get("/api/projects", params={"sort": "custom", "direction": "asc"}).json()
    custom_ids = [project["id"] for project in custom if not project["is_default"]]
    positions = [custom_ids.index(project["id"]) for project in created]
    assert positions == sorted(positions)


def test_default_project_cannot_be_archived(client: TestClient) -> None:
    inbox = client.get("/api/projects").json()[0]
    response = client.patch(project_id_path(inbox["id"]), json={"is_archived": True})
    assert response.status_code == 400


def test_add_and_remove_conversation_to_project(client: TestClient) -> None:
    conversation_id = _commit_conversation(client, "Project Membership")
    inbox = client.get("/api/projects").json()[0]

    inbox_conversations = client.get(f"/api/projects/{inbox['id']}/conversations")
    assert inbox_conversations.status_code == 200
    assert inbox_conversations.json()[0]["id"] == conversation_id

    project_id = client.post("/api/projects", json={"name": "Archive"}).json()["id"]
    first_add = client.post(f"/api/projects/{project_id}/conversations/{conversation_id}")
    second_add = client.post(f"/api/projects/{project_id}/conversations/{conversation_id}")
    assert first_add.status_code == 200
    assert second_add.status_code == 200
    assert first_add.json()["id"] == second_add.json()["id"]

    project_conversations = client.get(f"/api/projects/{project_id}/conversations")
    assert len(project_conversations.json()) == 1
    assert conversation_id not in {item["id"] for item in client.get("/api/conversations", params={"scope": "history"}).json()}

    archived = client.patch(f"/api/conversations/{conversation_id}", json={"status": "archived"})
    assert archived.status_code == 200
    assert client.get(f"/api/projects/{project_id}/conversations").json() == []
    restored = client.patch(f"/api/conversations/{conversation_id}", json={"status": "active"})
    assert restored.status_code == 200
    assert [item["id"] for item in client.get(f"/api/projects/{project_id}/conversations").json()] == [conversation_id]

    removed = client.delete(f"/api/projects/{project_id}/conversations/{conversation_id}")
    assert removed.status_code == 204
    assert conversation_id in {item["id"] for item in client.get("/api/conversations", params={"scope": "history"}).json()}
    missing = client.delete(f"/api/projects/{project_id}/conversations/{conversation_id}")
    assert missing.status_code == 404


def test_archived_project_conversations_temporarily_return_to_history(client: TestClient) -> None:
    conversation_id = _commit_conversation(client, "Archived Project Membership")
    project_id = client.post("/api/projects", json={"name": "Temporary Archive"}).json()["id"]
    assert client.put(f"/api/conversations/{conversation_id}/project", json={"project_id": project_id}).status_code == 200

    assert conversation_id not in {item["id"] for item in client.get("/api/conversations", params={"scope": "history"}).json()}
    assert client.patch(project_id_path(project_id), json={"is_archived": True}).status_code == 200
    assert conversation_id in {item["id"] for item in client.get("/api/conversations", params={"scope": "history"}).json()}

    assert client.patch(project_id_path(project_id), json={"is_archived": False}).status_code == 200
    assert conversation_id not in {item["id"] for item in client.get("/api/conversations", params={"scope": "history"}).json()}
    assert [item["id"] for item in client.get(f"/api/projects/{project_id}/conversations").json()] == [conversation_id]


def test_delete_archived_project_keeps_conversations_in_unclassified(client: TestClient) -> None:
    conversation_id = _commit_conversation(client, "Delete Archived Project")
    project = client.post("/api/projects", json={"name": "Delete Archived Container"}).json()
    project_id = project["id"]
    assert client.put(f"/api/conversations/{conversation_id}/project", json={"project_id": project_id}).status_code == 200

    active_delete = client.delete(project_id_path(project_id))
    assert active_delete.status_code == 422
    assert "must be archived" in active_delete.json()["detail"]

    before_revision = client.get(f"/api/conversations/{conversation_id}").json()["offline_revision"]
    assert client.patch(project_id_path(project_id), json={"is_archived": True}).status_code == 200
    deleted = client.delete(project_id_path(project_id))
    assert deleted.status_code == 204

    projects = client.get("/api/projects", params={"include_archived": True}).json()
    assert project_id not in {item["id"] for item in projects}
    assert conversation_id in {item["id"] for item in client.get("/api/conversations", params={"scope": "history"}).json()}
    inbox = next(item for item in projects if item["is_default"])
    assert conversation_id in {item["id"] for item in client.get(f"/api/projects/{inbox['id']}/conversations").json()}
    assert client.get(f"/api/conversations/{conversation_id}").json()["offline_revision"] == before_revision + 2
    assert client.delete(project_id_path(project_id)).status_code == 404


def test_default_project_cannot_be_deleted(client: TestClient) -> None:
    inbox = next(item for item in client.get("/api/projects").json() if item["is_default"])
    response = client.delete(project_id_path(inbox["id"]))
    assert response.status_code == 422
    assert "Default project" in response.json()["detail"]


def test_project_conversation_list_supports_bulk_management_limit(client: TestClient) -> None:
    project_id = client.post("/api/projects", json={"name": "Bulk management"}).json()["id"]

    assert client.get(f"/api/projects/{project_id}/conversations", params={"limit": 5000}).status_code == 200
    assert client.get(f"/api/projects/{project_id}/conversations", params={"limit": 5001}).status_code == 422


def test_activity_sorting_and_custom_orders(client: TestClient) -> None:
    alpha_id = _commit_conversation(client, "Alpha activity")
    beta_id = _commit_conversation(client, "Beta activity")

    assert client.post(f"/api/conversations/{alpha_id}/recent").status_code == 200
    assert client.post(f"/api/conversations/{beta_id}/recent").status_code == 200
    recent = client.get("/api/conversations", params={"sort": "recent_read", "direction": "desc"}).json()
    assert recent[0]["id"] == beta_id
    assert recent[0]["last_read_at"] is not None

    title_sorted = client.get("/api/conversations", params={"sort": "title", "direction": "asc"}).json()
    assert [item["display_title"] for item in title_sorted] == sorted(
        item["display_title"] for item in title_sorted
    )
    assert client.put("/api/conversations/order", json={"conversation_ids": [beta_id, alpha_id]}).status_code == 204
    custom = client.get("/api/conversations", params={"sort": "custom", "direction": "asc"}).json()
    custom_ids = [item["id"] for item in custom]
    assert custom_ids.index(beta_id) < custom_ids.index(alpha_id)

    first_project = client.post("/api/projects", json={"name": "Alpha project"}).json()
    second_project = client.post("/api/projects", json={"name": "Beta project"}).json()
    assert client.post(f"/api/projects/{first_project['id']}/recent").status_code == 200
    projects = client.get("/api/projects", params={"sort": "recent_read", "direction": "desc"}).json()
    assert next(item for item in projects if item["id"] == first_project["id"])["last_read_at"] is not None
    assert client.put("/api/projects/order", json={"project_ids": [second_project["id"], first_project["id"]]}).status_code == 204

    assert client.put(f"/api/conversations/{alpha_id}/project", json={"project_id": first_project["id"]}).status_code == 200
    assert client.put(f"/api/conversations/{beta_id}/project", json={"project_id": first_project["id"]}).status_code == 200
    assert client.put(
        f"/api/projects/{first_project['id']}/conversations/order",
        json={"conversation_ids": [beta_id, alpha_id]},
    ).status_code == 204
    project_custom = client.get(
        f"/api/projects/{first_project['id']}/conversations",
        params={"sort": "custom", "direction": "asc"},
    ).json()
    assert [item["id"] for item in project_custom] == [beta_id, alpha_id]


def test_atomic_conversation_placement_reorders_moves_and_detects_stale_revision(client: TestClient) -> None:
    first_id = _commit_conversation(client, "Placement first")
    second_id = _commit_conversation(client, "Placement second")
    source_project = client.post("/api/projects", json={"name": "Placement source"}).json()
    target_project = client.post("/api/projects", json={"name": "Placement target"}).json()

    first_revision = client.get(f"/api/conversations/{first_id}").json()["offline_revision"]
    first_move = client.put(
        f"/api/conversations/{first_id}/placement",
        json={
            "target_project_id": source_project["id"],
            "target_section": "normal",
            "expected_offline_revision": first_revision,
        },
    )
    assert first_move.status_code == 200, first_move.text
    assert first_move.json()["placement"]["project_id"] == source_project["id"]

    second_revision = client.get(f"/api/conversations/{second_id}").json()["offline_revision"]
    second_move = client.put(
        f"/api/conversations/{second_id}/placement",
        json={
            "target_project_id": source_project["id"],
            "target_section": "normal",
            "before_conversation_id": first_id,
            "expected_offline_revision": second_revision,
        },
    )
    assert second_move.status_code == 200, second_move.text
    custom = client.get(
        f"/api/projects/{source_project['id']}/conversations",
        params={"sort": "custom", "direction": "asc"},
    ).json()
    assert [item["id"] for item in custom] == [second_id, first_id]

    stale = client.put(
        f"/api/conversations/{first_id}/placement",
        json={
            "target_project_id": target_project["id"],
            "target_section": "normal",
            "expected_offline_revision": first_revision,
        },
    )
    assert stale.status_code == 409

    current_revision = client.get(f"/api/conversations/{first_id}").json()["offline_revision"]
    cross_project = client.put(
        f"/api/conversations/{first_id}/placement",
        json={
            "target_project_id": target_project["id"],
            "target_section": "normal",
            "expected_offline_revision": current_revision,
        },
    )
    assert cross_project.status_code == 200, cross_project.text
    assert cross_project.json()["source_project_count"] == 1
    assert cross_project.json()["target_project_count"] == 1

    history_revision = cross_project.json()["placement"]["offline_revision"]
    history = client.put(
        f"/api/conversations/{first_id}/placement",
        json={
            "target_project_id": None,
            "target_section": "normal",
            "expected_offline_revision": history_revision,
        },
    )
    assert history.status_code == 200, history.text
    assert history.json()["placement"]["project_id"] is None
    assert first_id in {
        item["id"] for item in client.get("/api/conversations", params={"scope": "history"}).json()
    }


def project_id_path(project_id: str) -> str:
    return f"/api/projects/{project_id}"


def test_placement_uses_unclassified_rank_and_rolls_back_stale_anchors(client: TestClient) -> None:
    first, middle, last, moving = [_commit_conversation(client, f"Rank {i}") for i in range(4)]
    project = client.post("/api/projects", json={"name": "Manual placement"}).json()["id"]

    def order():
        response = client.get("/api/conversations", params={
            "scope": "unclassified", "sort": "custom", "direction": "asc",
        })
        assert response.status_code == 200, response.text
        return [row["id"] for row in response.json()]

    url = f"/api/conversations/{moving}"
    revision = client.get(url).json()["offline_revision"]
    moved = client.put(f"{url}/placement", json={
        "target_project_id": project, "expected_offline_revision": revision,
    })
    assert moved.status_code == 200, moved.text
    revision = moved.json()["placement"]["offline_revision"]
    assert order() == [first, middle, last]

    def move_back(before=None, after=None):
        return client.put(f"{url}/placement", json={
            "target_project_id": None, "before_conversation_id": before, "after_conversation_id": after,
            "expected_offline_revision": revision,
        })

    assert move_back(last, first).status_code == 422  # Another row now separates these anchors.
    assert move_back(moving).status_code == 422
    assert client.patch(f"/api/conversations/{first}/pin", json={"is_pinned": True}).status_code == 200
    assert move_back(first).status_code == 422
    current = client.get(url).json()
    assert current["project_id"] == project
    assert current["offline_revision"] == revision
    result = move_back(last, middle)
    assert result.status_code == 200, result.text
    assert order() == [first, middle, moving, last]
    assert result.json()["placement"]["offline_revision"] == revision + 1


def test_placement_checks_project_neighbors_and_preserves_manual_order(client: TestClient) -> None:
    first, second, third, incoming = [_commit_conversation(client, f"Neighbor {i}") for i in range(4)]
    project = client.post("/api/projects", json={"name": "Neighbors"}).json()["id"]

    def insert(row, before=None, after=None):
        url = f"/api/conversations/{row}"
        revision = client.get(url).json()["offline_revision"]
        return client.put(f"{url}/placement", json={
            "target_project_id": project, "before_conversation_id": before, "after_conversation_id": after,
            "expected_offline_revision": revision,
        })

    for item in (first, second, third):
        assert insert(item).status_code == 200
    assert insert(incoming, third, first).status_code == 422
    assert insert(incoming, first, third).status_code == 422
    assert insert(incoming, after=second).status_code == 200
    response = client.get(f"/api/projects/{project}/conversations?sort=custom&direction=desc")
    assert [item["id"] for item in response.json()] == [third, incoming, second, first]
    # Repeated bisection consumes the original 1024-wide gap. Keep the same
    # visual slot across normalization without changing any other neighbor.
    nested = []
    for index in range(11):
        row = _commit_conversation(client, f"Dense {index}")
        placed = insert(row, before=second, after=nested[-1] if nested else first)
        assert placed.status_code == 200, placed.text
        nested.append(row)
    response = client.get(f"/api/projects/{project}/conversations?sort=custom&direction=asc")
    assert [item["id"] for item in response.json()] == [first, *nested, second, incoming, third]
