"""Global scan idempotency under actual PostgreSQL concurrent transactions."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy.orm import Session
from app.models.background_job import BackgroundJob
from app.models.content_cleanup import ContentCleanupScan
from app.models.user import User
from app.services.cleanup_scan_requests import queue_global_scan
from app.services.content_cleanup import ensure_builtin_rules
from app.services.editing.message_edit_service import create_manual_conversation
from app.services.ownership import OwnershipScope
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_selective_append_postgres import pg_client  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1", reason="requires disposable PostgreSQL")


def test_concurrent_request_creates_one_job_and_snapshot(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        user = User(normalized_email="global-scan-postgres@example.test")
        db.add(user)
        db.flush()
        owner = user.id
        create_manual_conversation(db, title="Synthetic global scan", user_text="Synthetic question",
            assistant_text="Before cite turn12search4 after.", ownership_scope=OwnershipScope(owner))
        ensure_builtin_rules(db)
        db.commit()
    key, barrier = uuid.uuid4(), Barrier(2)
    def admit(_):
        with Session(engine) as db:
            barrier.wait(timeout=10)
            scan, job = queue_global_scan(db, OwnershipScope(owner), key)
            db.commit()
            return scan.id, job.id
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(admit, range(2)))
    assert result[0] == result[1]
    with Session(engine) as db:
        assert db.query(ContentCleanupScan).filter_by(owner_user_id=owner).count() == 1
        assert db.query(BackgroundJob).filter_by(owner_user_id=owner, idempotency_key=str(key)).count() == 1


def test_scan_limits_use_owned_active_snapshot_and_replay_before_limits(pg_client):
    from app.models.conversation import Conversation
    from app.models.import_record import utc_now
    from test_selective_append import target

    client, factory = pg_client
    url = "/api/content-cleanup/scans"
    global_url = "/api/content-cleanup/rules/scan-existing"
    all_active = {"scope_type": "ALL_ACTIVE", "source": "BATCH", "conversation_ids": []}
    assert client.post(url, json=all_active).status_code == 422
    first, second, archived, deleted, foreign = [target(client) for _ in range(5)]
    with factory() as db:
        other = User(normalized_email="unrelated-scan@example.test")
        db.add(other)
        db.flush()
        db.get(Conversation, uuid.UUID(archived)).status = "archived"
        db.get(Conversation, uuid.UUID(deleted)).deleted_at = utc_now()
        db.get(Conversation, uuid.UUID(foreign)).owner_user_id = other.id
        db.commit()

    def limit(n):
        assert client.put("/api/admin/features", json={"maximum_batch_action_count": n}).status_code == 200

    limit(1)
    key = {"Idempotency-Key": str(uuid.uuid4())}
    for response in (client.post(url, json=all_active), client.post(global_url, headers=key)):
        assert response.status_code == 422
        assert "batch_action_count" in response.json()["detail"]
    with factory() as db:
        assert not db.query(ContentCleanupScan).count()
    selected = {**all_active, "scope_type": "SELECTED_CONVERSATIONS"}
    assert client.post(url, json={**selected, "conversation_ids": [foreign]}).status_code == 404
    assert client.post(url, json={**selected, "conversation_ids": [archived]}).status_code == 422
    assert client.post(url, json={**selected, "conversation_ids": [first, second]}).status_code == 422
    limit(2)
    response = client.post(global_url, headers=key)
    assert response.status_code == 202
    scan = response.json()
    assert scan["target_count"] == 2 and scan["excluded_archived_count"] == 1 and scan["total_messages"] == 4
    # Older clients include a possibly stale page for ALL_ACTIVE. It is never authoritative.
    stale = client.post(url, json={**all_active, "conversation_ids": [archived, first, foreign]})
    assert stale.status_code == 202 and stale.json()["id"] == scan["id"]
    selection_key = {"Idempotency-Key": str(uuid.uuid4())}
    request = {**selected, "conversation_ids": [first, second]}
    accepted = client.post(url, json=request, headers=selection_key)
    assert accepted.status_code == 202
    assert client.post(global_url, headers=selection_key).status_code == 422
    assert client.post(url, json={**selected, "conversation_ids": [first]}, headers=selection_key).status_code == 422
    receipt = client.get(f"{global_url}/requests/{selection_key['Idempotency-Key']}").json()
    assert receipt["scan"]["id"] == accepted.json()["id"]
    limit(1)
    replay = client.post(url, json={**selected, "conversation_ids": [second, first]}, headers=selection_key)
    assert replay.json()["id"] == accepted.json()["id"]
    assert client.post(global_url, headers=key).json()["id"] == scan["id"]
    rescan_url = f"{url}/{scan['id']}/rescan"
    assert client.post(rescan_url).status_code == 422
    limit(0)
    target(client)
    assert client.post(rescan_url).json()["target_count"] == 2
    assert client.post(url, json=all_active).json()["target_count"] == 3


def test_large_scan_candidates_and_worker_do_not_expand_identifiers(pg_client):
    from sqlalchemy import select, text
    from app.models.content_cleanup import ContentCleanupScanTarget
    from app.models.conversation import Conversation
    from app.services.content_cleanup import process_scan_chunk
    from test_selective_append import target

    client, factory = pg_client
    first = uuid.UUID(target(client))
    assert client.put("/api/admin/features", json={"maximum_batch_action_count": 0}).status_code == 200
    with factory() as db:
        other = User(normalized_email="scan-moved@example.test")
        db.add(other)
        db.flush()
        owner = db.get(Conversation, first).owner_user_id
        db.execute(text("""
            INSERT INTO conversations (id,owner_user_id,title,display_title,source_type,source_profile,
                parser_version,status,imported_at,message_count,turn_count,render_version,
                manual_sort_order,unclassified_sort_order,offline_revision,is_global_pinned)
            SELECT gen_random_uuid(), :owner, 'Synthetic', 'Synthetic', 'manual', 'manual',
                'test', 'active', now(), 0, 0, 1, n, n, 1, false FROM generate_series(1,65536) n
        """), {"owner": owner})
        ids = [str(i) for i in db.scalars(select(Conversation.id))]
        other_id = other.id
        db.commit()
    assert len(ids) == 65537
    url = "/api/content-cleanup/scans"
    body = {"scope_type": "SELECTED_CONVERSATIONS", "source": "BATCH", "conversation_ids": ids}
    response = client.post(url, json=body)
    assert response.status_code == 202
    scan = response.json()
    assert scan["target_count"] == len(ids) and scan["total_messages"] == 2
    assert client.post(url, json={**body, "conversation_ids": ids[::-1]}).json()["id"] == scan["id"]
    with factory() as db:
        sid = uuid.UUID(scan["id"])
        assert db.query(ContentCleanupScanTarget).filter_by(scan_id=sid).count() == len(ids)
        first_page = process_scan_chunk(db, sid, chunk_size=1)
        assert first_page["processed"] == 1 and not first_page["done"]
        db.get(Conversation, first).owner_user_id = other_id
        db.commit()
        done = process_scan_chunk(db, sid, chunk_size=1)
        assert done["done"] and done["processed"] == 1
