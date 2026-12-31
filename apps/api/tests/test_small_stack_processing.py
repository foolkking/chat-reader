"""Resource-sensitive paths under the same ownership, lease and atomicity rules."""
import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
import os
import sys
from types import SimpleNamespace
import uuid

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.main import app
from app.models.attachment import Attachment, MessageVersionAttachment
from app.models.background_job import BackgroundJob
from app.models.import_record import ImportRecord
from app.models.user import User
from app.services import import_queue, worker_supervisor as supervisor
from app.services.canonical.stream_persistence import _message_units
from app.services.import_pipeline.record_spool import MappedSequence, RecordSpool
from app.services.worker_liveness import refresh_active_task_heartbeat
from test_attachment_upload_api import _conversation_with_message
from test_auth import auth_client as _auth_client, owner_login
from test_import_analysis_postgres import controlled_analysis as _controlled_analysis
from test_import_preview_api import client as _client
from test_import_profile_postgres import isolated_schema as _isolated_schema
from test_prepared_worker_execution import _prepared_loop
from test_reader_extension import paired as _paired

client = _client
auth_client = _auth_client
paired = _paired
controlled_analysis = _controlled_analysis
isolated_schema = _isolated_schema


def test_small_database_cache_evicts_plans_without_losing_rows_or_reusing_parameters():
    from sqlalchemy import text
    from app.core.database import _statement_cache_options

    for capacity in (None, 0, (512 << 20) + 1, 1 << 30):
        assert _statement_cache_options(capacity) == {}
    for capacity in (256 << 20, 512 << 20):
        options = _statement_cache_options(capacity)
        assert options == {"query_cache_size": 96}
    engine = create_engine("sqlite://", **options)
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE sample (id INTEGER PRIMARY KEY, value INTEGER)"))
            connection.execute(text("INSERT INTO sample VALUES (:key, :value)"),
                               [{"key": i, "value": 3 * i} for i in range(192)])
            for i in range(192):
                stmt = text(f"SELECT value AS v{i} FROM sample WHERE id = :key")
                assert connection.scalar(stmt, {"key": i}) == 3 * i
            # Revisit an evicted shape and the most recent shape with different bindings.
            for i in (0, 191):
                stmt = text(f"SELECT value AS v{i} FROM sample WHERE id = :key")
                assert connection.scalar(stmt, {"key": 191 - i}) == 3 * (191 - i)
            assert len(engine._compiled_cache) <= 144  # SQLAlchemy's default 50% LRU slack.
    finally:
        engine.dispose()


def test_preview_can_follow_a_commit_before_its_executor_exits(client, monkeypatch):
    from app.services import uploads
    from app.services.adaptive_import import memory_budget as budget

    mib = 1024**2
    monkeypatch.setattr(budget, "effective_total_memory_bytes", lambda: 512 * mib)
    remaining = [125 * mib]
    probes = []
    releases = []

    def release_child(delay):
        assert budget.current_budget() is None
        probes.append(delay)
        remaining[0] = 194 * mib

    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: remaining[0])
    monkeypatch.setattr(budget, "time", SimpleNamespace(sleep=release_child))
    monkeypatch.setattr(budget, "_release_idle_heap", lambda: releases.append(budget.current_budget()))
    data = b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[{"role":"Prompt","say":"next"}]}'
    response = client.post("/api/imports/preview", files={"files": ("next.json", data, "application/json")})
    assert response.status_code == 200
    assert response.json()["status"] == "previewed"
    assert len(probes) == 1
    assert releases == [None]
    sources = client.get(f"/api/imports/{response.json()['import_id']}/source-artifacts")
    assert sources.status_code == 200 and len(sources.json()) == 1


def test_preview_grace_preserves_the_full_reserve_and_stops_on_missing_metrics(monkeypatch):
    from app.services import uploads
    from app.services.adaptive_import import memory_budget as budget

    mib = 1024**2
    monkeypatch.setattr(budget, "effective_total_memory_bytes", lambda: 512 * mib)
    delays = []
    monkeypatch.setattr(budget, "time", SimpleNamespace(sleep=delays.append))
    for value in (None, 0, 127 * mib):
        delays.clear()
        monkeypatch.setattr(uploads, "available_memory_bytes", lambda: value)
        with pytest.raises(uploads.UploadLimitError) as failure:
            with budget.bounded_unit_admission(None, SimpleNamespace(id=uuid.uuid4()), stage="analysis",
                                               preview=True):
                pytest.fail("An incomplete workspace cannot be used.")
        assert failure.value.code == "UPLOAD_MEMORY_PRESSURE"
        if not value:
            assert delays == []
        else:
            assert 0 < sum(delays) <= 1
        assert budget.current_budget() is None


def test_endpoint_waiters_do_not_occupy_threads_or_starve_health_and_downloads(monkeypatch):
    from app.api import request_slots

    fake = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), pool=SimpleNamespace(size=lambda: 2))
    monkeypatch.setattr(request_slots, "engine", fake)

    async def exercise():
        release = asyncio.Event()
        entered = []

        async def endpoint(index, path="/api/search"):
            request = SimpleNamespace(url=SimpleNamespace(path=path), method="GET")
            async for _ in request_slots.request_slot(request):
                entered.append(index)
                if type(index) is int:
                    await release.wait()

        jobs = [asyncio.create_task(endpoint(i)) for i in range(100)]
        while len(entered) < 2:
            await asyncio.sleep(0)
        assert entered == [0, 1]
        jobs[2].cancel()
        with pytest.raises(asyncio.CancelledError):
            await jobs[2]
        await endpoint("health", "/api/health")
        await endpoint("download", "/api/exports/example/download")
        assert await request_slots.short_query(lambda: 12) == 12
        assert entered == [0, 1, "health", "download"]
        release.set()
        await asyncio.gather(*jobs[:2], *jobs[3:])
        assert sorted(entered[4:]) == list(range(3, 100))
        assert all(limit.borrowed_tokens == 0 for limit in request_slots._limits().values())

    asyncio.run(asyncio.wait_for(exercise(), timeout=5))

    async def check_stream_budget(capacity, expected):
        fake.pool.size = lambda: 5
        monkeypatch.setattr(request_slots, "effective_total_memory_bytes", lambda: capacity)
        limits = request_slots._limits()
        assert limits["stream"].total_tokens == expected
        assert limits["file"].total_tokens == 2
        request = SimpleNamespace(url=SimpleNamespace(path="/api/conversations/example/exports/markdown"), method="GET")
        async for _ in request_slots.request_slot(request):
            assert limits["stream"].borrowed_tokens == 1 and limits["file"].borrowed_tokens == 0
        request.url.path = "/api/attachments/example/content"
        async for _ in request_slots.request_slot(request):
            assert limits["stream"].borrowed_tokens == limits["file"].borrowed_tokens == 1
        assert all(limit.borrowed_tokens == 0 for limit in limits.values())

    for capacity, expected in ((None, 2), (256 << 20, 2), (512 << 20, 2), (1024 << 20, 3)):
        asyncio.run(check_stream_budget(capacity, expected))


def test_read_only_quota_snapshot_keeps_each_override_even_without_instance_defaults(isolated_schema):
    from app.models.administration import InstanceFeaturePolicy
    from app.models.support_request import UserLimitOverride
    from app.services.feature_policies import get_feature_policy, resolve_policy, scoped_policy

    engine, migrate = isolated_schema
    migrate("head")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as writer:
        writer.query(InstanceFeaturePolicy).delete()
        users = [User(normalized_email=f"quiet-{i}@example.test") for i in range(2)]
        writer.add_all(users)
        writer.flush()
        first, second = [user.id for user in users]
        override = UserLimitOverride(user_id=first, storage_bytes=17, import_size_mb=0)
        writer.add(override)
        writer.commit()

        def snapshot(owner, expected):
            with factory() as db:
                queries = []
                event.listen(db.connection(), "before_cursor_execute", lambda *args: queries.append(1))
                assert scoped_policy(db, owner, initialize=False) == expected
                assert len(queries) == 1 and not db.new and not db.dirty

        snapshot(first, resolve_policy(None, override))
        snapshot(second, resolve_policy(None, None))
        assert writer.get(InstanceFeaturePolicy, 1) is None
        defaults = get_feature_policy(writer)
        defaults.storage_quota_enabled = True
        defaults.maximum_storage_bytes = 4096
        writer.commit()
        snapshot(first, resolve_policy(defaults, override))
        snapshot(second, resolve_policy(defaults, None))
        with factory() as polling:
            cached = polling.get(UserLimitOverride, first)
            assert scoped_policy(polling, first, initialize=False)["storage_bytes"] == 17
            override.storage_bytes = 0
            writer.commit()
            assert cached.storage_bytes == 17
            assert scoped_policy(polling, first, initialize=False)["storage_bytes"] == 0
            cached.storage_bytes = 13
            assert scoped_policy(polling, first, initialize=False)["storage_bytes"] == 13
            assert cached in polling.dirty
            with polling.no_autoflush:
                local_defaults = polling.get(InstanceFeaturePolicy, 1)
            defaults.maximum_storage_bytes = 8192
            writer.commit()
            assert scoped_policy(polling, second, initialize=False)["storage_bytes"] == 8192
            assert local_defaults.maximum_storage_bytes == 4096 and cached in polling.dirty
            local_defaults.maximum_storage_bytes = 23
            assert scoped_policy(polling, second, initialize=False)["storage_bytes"] == 23
            assert local_defaults in polling.dirty and cached in polling.dirty
        snapshot(first, resolve_policy(defaults, override))


def test_status_polls_bind_parser_limits_only_when_needed(paired, monkeypatch):
    from app.api import processing_policy
    from app.services import extension_import, feature_policies, processing_quotas
    from test_reader_extension import EXT, ROWS, drive_analysis, package

    client, headers, grant = paired
    response = client.post(EXT + "/imports", files={"files": ("reader.zip", package(ROWS), "application/zip")},
                           headers={**headers, "Idempotency-Key": str(uuid.uuid4())})
    assert response.status_code == 201
    iid = response.json()["id"]
    path = EXT + "/imports/" + iid
    calls = []
    original = feature_policies.scoped_policy

    def policy(db, user_id=None, *, initialize=True):
        calls.append((str(user_id), initialize))
        values = original(db, user_id, initialize=initialize)
        return {**values, "storage_quota_enabled": False, "canonical_depth": 41}

    monkeypatch.setattr(processing_policy, "scoped_policy", policy)
    monkeypatch.setattr(feature_policies, "scoped_policy", policy)
    assert client.get(path, headers=headers).json()["review"] is None
    assert client.get("/api/imports/" + iid + "/status").status_code == 200
    assert client.get(EXT + "/imports/" + str(uuid.uuid4()), headers=headers).status_code == 404
    assert calls == []
    # Append metadata advertises effective selection limits, even on GET.
    assert client.get("/api/append-imports/" + iid).status_code == 404
    assert calls == [(str(grant["user_id"]), False)]
    drive_analysis()
    calls.clear()
    inspect = extension_import.inspect
    depths = []

    def review(db, record):
        depths.append(processing_quotas.get_settings().canjson_max_json_depth)
        return inspect(db, record)

    monkeypatch.setattr(extension_import, "inspect", review)
    assert client.get(path, headers=headers).json()["review"]
    assert depths == [41] and calls == [(str(grant["user_id"]), False)]
    calls.clear()
    assert client.get(path, headers=headers).json()["review"]
    assert depths == [41, 41] and calls == [(str(grant["user_id"]), False)]


def test_postgres_preview_burst_queues_before_connections_without_blocking_reads(monkeypatch):
    from app.api import request_slots

    fake = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), pool=SimpleNamespace(size=lambda: 5))
    monkeypatch.setattr(request_slots, "engine", fake)
    monkeypatch.setattr(request_slots, "effective_total_memory_bytes", lambda: 512 << 20)
    request = SimpleNamespace(url=SimpleNamespace(path="/api/imports/preview"), method="POST")

    async def exercise():
        release = asyncio.Event()
        entered = []
        limits = request_slots._limits()

        async def preview(index):
            async for _ in request_slots.request_slot(request):
                assert limits["request"].borrowed_tokens == limits["preview"].borrowed_tokens == 1
                assert request_slots.preview_handoff.get() is (index not in (0, 19))
                assert await asyncio.to_thread(request_slots.preview_handoff.get) is (index not in (0, 19))
                entered.append(index)
                await release.wait()
            assert not request_slots.preview_handoff.get()

        jobs = [asyncio.create_task(preview(i)) for i in range(20)]
        while not entered or limits["preview"].statistics().tasks_waiting < 19:
            await asyncio.sleep(0)
        assert entered == [0]
        assert limits["request"].total_tokens == 4
        jobs[1].cancel()
        with pytest.raises(asyncio.CancelledError):
            await jobs[1]
        for path, method in (("/api/search", "GET"), ("/api/imports/preview", "GET"),
                             ("/api/imports/example/commit", "POST")):
            other = SimpleNamespace(url=SimpleNamespace(path=path), method=method)
            async for _ in request_slots.request_slot(other):
                assert limits["request"].borrowed_tokens == 2
        release.set()
        await asyncio.gather(jobs[0], *jobs[2:])
        assert entered == [0, *range(2, 20)]
        assert limits["request"].total_tokens == 5
        assert all(not slot.borrowed_tokens and not slot.statistics().tasks_waiting for slot in limits.values())

    asyncio.run(asyncio.wait_for(exercise(), timeout=5))


def test_preview_handoff_trims_young_objects_only_with_a_full_spare_workspace(client, monkeypatch):
    import gzip
    from app.api import request_slots
    from app.services import uploads
    from app.services.adaptive_import import memory_budget as budget
    from test_canjson_parser import _jsonl, _manifest, _message

    mib = 1024**2
    remaining = [192 * mib]
    releases = []

    def release(*, young_only=False):
        assert budget.current_budget() is None
        releases.append(young_only)
        if young_only and len(remaining) > 1:
            remaining.pop(0)

    # This client overrides get_db with SQLite. Keep its request dispatcher
    # on that same dialect even when the surrounding suite uses PostgreSQL.
    monkeypatch.setattr(request_slots, "engine", SimpleNamespace(dialect=SimpleNamespace(name="sqlite")))
    monkeypatch.setattr(budget, "effective_total_memory_bytes", lambda: 512 * mib)
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: remaining[0])
    monkeypatch.setattr(budget, "_release_idle_heap", release)
    data = b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[{"role":"Prompt","say":"small"}]}'

    def preview(expected, content=data, name="sample.json"):
        releases.clear()
        response = client.post("/api/imports/preview", files={"files": (name, content, "application/json")})
        assert response.status_code == 200
        assert response.json()["status"] == "previewed" and response.json()["can_commit"]
        assert response.json()["files"][0]["byte_size"] == len(content)
        assert releases == expected

    preview([False])
    token = request_slots.preview_handoff.set(True)
    try:
        preview([True])
        remaining[:] = [192 * mib - 1]
        preview([False])
        remaining[:] = [194 * mib]
        packed = gzip.compress(_jsonl(_manifest(), _message(), {"record_type": "end", "message_count": 1}))
        preview([False], packed, "sample.canonical.jsonl.gz")
        preview([False], data + b" " * mib)
        for new in (191 * mib, None):
            remaining[:] = [194 * mib, new]
            preview([True, False])
    finally:
        request_slots.preview_handoff.reset(token)
    remaining[:] = [192 * mib]
    preview([False])


def test_postgres_preview_timeout_and_endpoint_failure_release_only_owned_permits(monkeypatch):
    from fastapi import HTTPException
    from app.api import request_slots
    from app.core import config

    fake = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), pool=SimpleNamespace(size=lambda: 5))
    monkeypatch.setattr(request_slots, "engine", fake)
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(upload_queue_wait_seconds=0.02))
    request = SimpleNamespace(url=SimpleNamespace(path="/api/imports/preview"), method="POST")

    async def exercise():
        from contextlib import asynccontextmanager
        slot = asynccontextmanager(request_slots.request_slot)
        limits = request_slots._limits()
        async with slot(request):
            with pytest.raises(HTTPException) as expired:
                await asyncio.create_task(anext(request_slots.request_slot(request)))
            assert expired.value.status_code == 429 and expired.value.detail["code"] == "UPLOAD_QUEUE_TIMEOUT"
            assert expired.value.headers["Retry-After"] == "2"
            assert limits["request"].borrowed_tokens == limits["preview"].borrowed_tokens == 1
        with pytest.raises(TimeoutError, match="endpoint"):
            async with slot(request):
                raise TimeoutError("endpoint")
        async with slot(request):
            assert limits["request"].borrowed_tokens == limits["preview"].borrowed_tokens == 1
        assert all(not slot.borrowed_tokens and not slot.statistics().tasks_waiting for slot in limits.values())

    asyncio.run(asyncio.wait_for(exercise(), timeout=5))


def test_postgres_preview_handoff_does_not_let_pollers_retire_the_next_turn_or_leak_a_slot():
    from anyio import CapacityLimiter
    from app.api.request_slots import _PreviewRequests

    async def exercise():
        queue = _PreviewRequests()
        requests = CapacityLimiter(2)
        limits = {"request": requests, "preview": CapacityLimiter(1)}
        entered = []

        async def poll():
            async with requests:
                entered.append("poll")

        async def preview():
            async with queue.admit(limits, timeout=2):
                entered.append("preview")

        async with requests:
            async with queue.admit(limits, timeout=2):
                polling = asyncio.create_task(poll())
                following = asyncio.create_task(preview())
                while not requests.statistics().tasks_waiting or queue.pending < 2:
                    await asyncio.sleep(0)
            await asyncio.gather(following, polling)
            assert entered == ["preview", "poll"]
            # Cancel while the first preview still waits for a request slot.
            extra = object()
            await requests.acquire_on_behalf_of(extra)
            try:
                waiting = asyncio.create_task(preview())
                while not requests.statistics().tasks_waiting:
                    await asyncio.sleep(0)
                waiting.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await waiting
                assert not queue.reserved and queue.pending == limits["preview"].borrowed_tokens == 0
            finally:
                requests.release_on_behalf_of(extra)
        assert not requests.borrowed_tokens

    asyncio.run(asyncio.wait_for(exercise(), timeout=5))


def test_postgres_parser_wait_queues_ahead_of_later_previews_and_recovers_on_cancel(isolated_schema, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue
    from threading import Event
    from time import monotonic, sleep

    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    from app.services import execution_control, uploads

    engine, _ = isolated_schema

    def wait_for_lane(cancel, channel, release):
        with sessionmaker(bind=engine)() as waiting:
            waiting.execute(text("SET LOCAL lock_timeout = '3s'"))
            pid = waiting.scalar(text("SELECT pg_backend_pid()"))
            connection = waiting.connection().connection.driver_connection
            pending = User(normalized_email="not-yet-written@example.test")
            waiting.add(pending)
            channel.put((pid, connection))
            if cancel:
                with pytest.raises(DBAPIError) as error:
                    uploads.reserve_analysis_before_writes(waiting)
                assert error.value.orig.sqlstate == "57014"
            else:
                uploads.reserve_analysis_before_writes(waiting)
            assert waiting.scalar(text("SHOW lock_timeout")) == "3s"
            assert waiting.scalar(text("SELECT 1")) == 1
            assert pending in waiting.new
            channel.put("ready")
            assert release.wait(5)

    with sessionmaker(bind=engine)() as first, ThreadPoolExecutor(max_workers=1) as pool:
        for cancel, shared in ((False, False), (False, True), (True, False)):
            monkeypatch.setattr(execution_control, "shared_parser_allowed", lambda: shared)
            channel, release = Queue(), Event()
            assert uploads.try_analysis_lane(first, shared=False)
            future = pool.submit(wait_for_lane, cancel, channel, release)
            try:
                pid, connection = channel.get(timeout=5)
                deadline = monotonic() + 2
                while not first.scalar(text(
                    "SELECT EXISTS (SELECT FROM pg_locks WHERE pid = :pid AND locktype = 'advisory' AND NOT granted)"
                ), {"pid": pid}):
                    if future.done():
                        future.result()
                    assert monotonic() < deadline
                    sleep(0.005)
                if cancel:
                    connection.cancel()
                else:
                    first.commit()
                    assert not uploads.try_analysis_lane(first, shared=False)
                assert channel.get(timeout=5) == "ready"
                if not cancel:
                    assert uploads.try_analysis_lane(first, shared=True) is shared
            finally:
                release.set()
                first.rollback()
            future.result(timeout=5)
            assert uploads.try_analysis_lane(first, shared=False)
            first.rollback()


def test_postgres_parser_busy_keeps_shorter_deadline_and_outer_transaction(isolated_schema):
    from sqlalchemy import text
    from app.services import uploads

    engine, _ = isolated_schema
    factory = sessionmaker(bind=engine)
    with factory() as active, factory() as waiting:
        assert uploads.try_analysis_lane(active, shared=False)
        waiting.execute(text("SET LOCAL lock_timeout = '80ms'"))
        waiting.execute(text("CREATE TEMP TABLE parser_wait_marker AS SELECT 17 AS value"))
        with pytest.raises(uploads.UploadLimitError) as busy:
            uploads.reserve_analysis_before_writes(waiting)
        assert busy.value.code == "UPLOAD_QUEUE_FULL"
        assert waiting.scalar(text("SHOW lock_timeout")) == "80ms"
        assert waiting.scalar(text("SELECT value FROM parser_wait_marker")) == 17
        active.rollback()
        uploads.reserve_analysis_before_writes(waiting)
        assert not uploads.try_analysis_lane(active, shared=True)


def test_login_admission_times_out_before_checking_out_a_connection(monkeypatch):
    from app.api import request_slots
    from app.services.auth import PasswordBusy

    fake = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), pool=SimpleNamespace(size=lambda: 5))
    monkeypatch.setattr(request_slots, "engine", fake)
    monkeypatch.setattr(request_slots, "effective_total_memory_bytes", lambda: 512 << 20)
    monkeypatch.setattr(request_slots, "PASSWORD_WAIT_SECONDS", 0.03)

    async def exercise():
        request = SimpleNamespace(url=SimpleNamespace(path="/api/auth/login"), method="POST")
        slot = request_slots._limits()["password"]
        async with slot:
            with pytest.raises(PasswordBusy):
                await asyncio.create_task(anext(request_slots.request_slot(request)))
            assert request_slots._limits()["request"].borrowed_tokens == 0
        async for _ in request_slots.request_slot(request):
            assert slot.borrowed_tokens == 1
        assert slot.borrowed_tokens == 0

    asyncio.run(asyncio.wait_for(exercise(), timeout=5))


def test_password_pressure_preserves_sessions_and_attempts(auth_client, monkeypatch):
    from app.core import auth_middleware
    from app.models.auth import AuthLoginThrottle, AuthRateLimit, AuthSession
    from app.services import auth

    assert owner_login(auth_client).status_code == 200

    def counters():
        with auth_middleware.SessionLocal() as db:
            return (db.query(AuthRateLimit).one().attempt_count,
                    db.query(AuthLoginThrottle).count(), db.query(AuthSession).count())

    assert counters() == (1, 0, 1)
    with monkeypatch.context() as patch:
        patch.setattr(auth, "effective_total_memory_bytes", lambda: 256 << 20)
        patch.setattr(auth, "available_memory_bytes", lambda: 63 << 20)
        for email, password in (("admin@example.test", "correct horse battery staple"),
                                ("admin@example.test", "wrong password"),
                                ("missing@example.test", "unknown"), ("invalid", "unknown")):
            response = auth_client.post("/api/auth/login", json={"email": email, "password": password})
            assert response.status_code == 503
            assert response.json() == {"detail": "Password verification temporarily unavailable."}
            assert response.headers["cache-control"] == "no-store"
            assert int(response.headers["retry-after"]) > 0
            assert "set-cookie" not in response.headers
        assert auth_client.get("/api/auth/session").json()["authenticated"] is True
        assert auth_client.get("/api/auth/sessions").status_code == 200
        assert auth_client.post("/api/auth/password", json={
            "current_password": "correct horse battery staple",
            "new_password": "synthetic new password",
            "confirm_password": "synthetic new password",
        }).status_code == 503
        with pytest.raises(auth.PasswordBusy):
            auth.hash_password("synthetic new password")
        assert counters() == (1, 0, 1)
    assert owner_login(auth_client, "wrong password").status_code == 401
    assert counters() == (2, 1, 1)
    assert owner_login(auth_client).status_code == 200
    assert counters() == (3, 0, 2)


def test_password_allocation_failure_rolls_back_attempt(auth_client, monkeypatch):
    from argon2 import PasswordHasher
    from argon2.exceptions import HashingError, VerificationError
    from app.core import auth_middleware
    from app.models.auth import AuthLoginThrottle, AuthRateLimit, AuthSession
    from app.services import auth

    def fail_verify(*args):
        raise VerificationError("Memory allocation error")

    def fail_hash(*args):
        raise HashingError("Memory allocation error")

    with monkeypatch.context() as patch:
        patch.setattr(PasswordHasher, "verify", fail_verify)
        patch.setattr(PasswordHasher, "hash", fail_hash)
        assert owner_login(auth_client).status_code == 503
        with pytest.raises(auth.PasswordBusy):
            auth.hash_password("synthetic new password")
        with auth_middleware.SessionLocal() as db:
            assert all(db.query(model).count() == 0 for model in (AuthLoginThrottle, AuthRateLimit, AuthSession))
    assert owner_login(auth_client).status_code == 200
    assert not auth.verify_password("invalid-hash", "synthetic new password")


def test_password_workspace_bounds_parallel_hash_and_verify(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from argon2 import PasswordHasher
    from app.services import auth

    monkeypatch.setattr(auth, "effective_total_memory_bytes", lambda: 512 << 20)
    monkeypatch.setattr(auth, "available_memory_bytes", lambda: 128 << 20)
    entered, release = threading.Event(), threading.Event()
    original = PasswordHasher.hash

    def hold(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(PasswordHasher, "hash", hold)
    monkeypatch.setattr(auth, "PASSWORD_WAIT_SECONDS", 0.05)
    with ThreadPoolExecutor(max_workers=2) as pool:
        hashing = pool.submit(auth.hash_password, "synthetic new password")
        try:
            assert entered.wait(3)
            with pytest.raises(auth.PasswordBusy):
                auth.verify_password(auth._dummy_password_hash, "wrong password")
        finally:
            release.set()
        stored = hashing.result(timeout=3)
        assert auth.verify_password(stored, "synthetic new password")
        assert not auth.verify_password(stored, "wrong password")
        monkeypatch.setattr(auth, "available_memory_bytes", lambda: None)
        with pytest.raises(auth.PasswordBusy):
            auth.verify_password(stored, "synthetic new password")


def test_auth_import_does_not_allocate_a_password_workspace(monkeypatch):
    import runpy
    from argon2 import PasswordHasher
    from app.services import auth

    def unexpected_hash(*args, **kwargs):
        pytest.fail("loading an API or worker must not generate a password hash")

    monkeypatch.setattr(PasswordHasher, "hash", unexpected_hash)
    imported = runpy.run_path(auth.__file__)
    assert not imported["_password_hasher"].check_needs_rehash(imported["_dummy_password_hash"])
    assert imported["verify_password"](imported["_dummy_password_hash"], "chat-reader-dummy-credential-check")


def test_missing_account_still_verifies_once_and_always_rejects(monkeypatch):
    from unittest.mock import Mock
    from app.services import auth

    verify = Mock(wraps=auth.verify_password)
    monkeypatch.setattr(auth, "verify_password", verify)
    db = Mock()
    db.query.return_value.filter.return_value.one_or_none.return_value = None
    for email in ("invalid", "unknown@example.test"):
        verify.reset_mock()
        candidate = "chat-reader-dummy-credential-check"
        assert auth.verify_login_for_email(db, email, candidate) is None
        verify.assert_called_once_with(auth._dummy_password_hash, candidate)
    db.add.assert_not_called()
    db.commit.assert_not_called()


def test_defer_routes_on_a_busy_shared_host_as_well_as_a_small_stack():
    from app.api.route_groups import defer_routes

    assert defer_routes(1024 << 20, None)
    assert defer_routes(1870 << 20, 280 << 20)
    assert defer_routes(None, 512 << 20)
    assert not defer_routes(1870 << 20, 513 << 20)
    assert not defer_routes(None, None)


def test_deferred_api_has_all_eager_operations_in_original_order():
    from app.api.route_groups import GROUPS, ReaderAPI, load_router, segment

    eager = ReaderAPI(deferred=False)
    lazy = ReaderAPI(deferred=True)
    for module, export, names in reversed(GROUPS):
        router = load_router(module, export)
        assert not router.on_startup and not router.on_shutdown
        assert {segment(route.path) for route in router.routes} == set(names.split())
        for name in names.split():
            lazy.load(name)
    assert not lazy._pending
    expected = eager.openapi()
    assert lazy.openapi() == expected
    assert list(lazy.openapi()["paths"]) == list(expected["paths"])
    # Documentation and reverse lookups must also work before any HTTP call.
    assert ReaderAPI(deferred=True).openapi() == expected
    assert ReaderAPI(deferred=True).url_path_for("api_health") == eager.url_path_for("api_health")


def test_cold_api_uses_auth_dependency_validation_and_method_matching():
    from fastapi import Depends, HTTPException
    from fastapi.testclient import TestClient
    from app.api.route_groups import ReaderAPI

    def deny():
        raise HTTPException(403, "synthetic")

    api = ReaderAPI(deferred=True, dependencies=[Depends(deny)])
    with TestClient(api, root_path="/reader") as client:
        assert client.get("/reader/api/tasks/not-a-uuid").status_code == 403
        assert ("tasks", "router") not in api._pending
        assert ("admin_system", "router") in api._pending
        assert client.put("/reader/api/tasks/not-a-uuid").status_code == 405
        assert client.get("/reader/api/no-such-endpoint").status_code == 404
        api.dependency_overrides[deny] = lambda: None
        api.dependency_overrides[get_db] = lambda: None
        invalid = client.get("/reader/api/tasks/not-a-uuid")
        assert invalid.status_code == 422
        assert any(item["loc"] == ["path", "job_id"] for item in invalid.json()["detail"])


def test_every_registered_path_loads_all_matching_groups_before_method_selection():
    from app.api.route_groups import GROUPS, load_router, path_groups
    import re

    routes = [(module, route) for module, export, _ in GROUPS
              for route in load_router(module, export).routes]
    for module, route in routes:
        path = re.sub(r"\{[^}]+\}", "11111111-2222-4333-a444-555555555555", route.path)
        narrow = path_groups(path)
        if narrow is not None:
            assert module in narrow, route.path
            assert {name for name, candidate in routes if candidate.path_regex.fullmatch(path)} <= set(narrow)
            assert path_groups(path + "/") == narrow


def test_small_server_loads_only_requested_routes_and_keeps_priority_and_auth():
    from fastapi import Depends, HTTPException
    from fastapi.testclient import TestClient
    from app.api.route_groups import ReaderAPI

    def deny():
        raise HTTPException(403, "synthetic")

    api = ReaderAPI(deferred=True, dependencies=[Depends(deny)])
    with TestClient(api, root_path="/reader") as client:
        assert client.put("/reader/api/admin/access/registration", json={}).status_code == 403
        assert ("admin_access", "router") not in api._pending
        assert ("admin_system", "router") in api._pending
        assert ("adaptive_imports", "router") in api._pending
        path = "/reader/api/conversations/not-a-uuid"
        assert client.get(path + "/reader-turn").status_code == 403
        assert client.patch(path + "/reader-turn").status_code == 405
        assert ("conversations", "router") not in api._pending
        assert ("attachments", "router") in api._pending
        assert ("archive_exports", "router") in api._pending
        assert client.get(path + "/reading-position/").status_code == 403
        assert client.get(path + "/exports/markdown").status_code == 403
        assert client.get(path + "/attachments").status_code == 403
        assert ("reading", "router") not in api._pending
        assert ("archive_exports", "router") not in api._pending
        assert ("attachments", "router") not in api._pending
        assert ("context_continuation", "router") in api._pending
        assert client.get("/reader/api/attachments/item/content").status_code == 403
        assert client.get("/reader/api/messages/item").status_code == 403
        assert ("markdown_copy", "router") in api._pending
        assert client.get("/reader/api/attachments/item/image-display/").status_code == 403
        assert ("markdown_copy", "router") not in api._pending
        assert client.put("/reader/api/attachments/item/markdown-copy-preview").status_code == 403
        assert client.get("/reader/api/messages/item/markdown-copy").status_code == 403
        assert client.delete("/reader/api/messages/item/markdown-copy").status_code == 405
        assert client.get("/reader/api/admin/features").status_code == 403
        assert ("admin_system", "router") not in api._pending
        assert client.get(path + "/nonexistent").status_code == 404
    assert api.openapi() == ReaderAPI(deferred=False, dependencies=[Depends(deny)]).openapi()


def test_first_requests_for_overlapping_groups_do_not_duplicate_or_lose_routes(monkeypatch):
    from collections import Counter
    from concurrent.futures import ThreadPoolExecutor
    from app.api import route_groups

    expected = route_groups.ReaderAPI(deferred=False).openapi()
    api = route_groups.ReaderAPI(deferred=True)
    calls = Counter()
    load = route_groups.load_router

    def observed(module, export):
        calls[module, export] += 1
        if module == "attachments" and calls[module, export] == 1:
            raise ImportError("synthetic cold import failure")
        return load(module, export)

    monkeypatch.setattr(route_groups, "load_router", observed)
    with pytest.raises(ImportError):
        api.load("attachments")
    assert ("attachments", "router") in api._pending
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(api.load, ["attachments", "conversations", "shared", "messages"] * 3))
    assert calls.pop(("attachments", "router")) == 2
    assert calls and set(calls.values()) == {1}
    assert ("admin_updates", "router") in api._pending
    assert api.openapi() == expected


def test_only_serial_executor_can_use_measured_anonymous_workspace(monkeypatch):
    from app.services import execution_control, uploads
    from app.services.adaptive_import import memory_budget as budget

    mib = 1024**2
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: 80 * mib)
    monkeypatch.setattr(execution_control, "_monitor", None)
    assert budget._workspace_baseline(128 * mib) is None
    monkeypatch.setattr(execution_control, "_monitor", SimpleNamespace(bounded_plugin=True))
    assert budget._workspace_baseline(128 * mib) is None
    monkeypatch.setattr(execution_control, "_monitor", SimpleNamespace(bounded_plugin=False))
    assert budget._workspace_baseline(256 * mib) is None
    baseline = budget._workspace_baseline(128 * mib)
    assert baseline == 80 * mib
    active = budget.SmallImportBudget(90 * mib, "analysis", streaming=True, admitted_anon=baseline)
    assert active.has_room(128 * mib)
    assert not active.has_room(127 * mib)
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: 104 * mib)
    assert active.has_room(104 * mib)
    assert not active.has_room(104 * mib - 1)
    assert not budget.SmallImportBudget(90 * mib, "commit", admitted_anon=baseline).has_room(104 * mib)
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: 180 * mib)
    assert active.has_room(64 * mib)
    assert not active.has_room(64 * mib - 1)
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: None)
    assert not active.has_room(127 * mib)
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: None)
    with pytest.raises(uploads.UploadLimitError) as rejected:
        active.checkpoint()
    assert rejected.value.code == "UPLOAD_MEMORY_PRESSURE"

    # Returning memory is a hint only. The normal admission must independently
    # observe the entire reserve even if the allocator says it trimmed pages.
    record = SimpleNamespace(id=uuid.uuid4(), draft_summary={"format_version": 2})
    monkeypatch.setattr(budget, "effective_total_memory_bytes", lambda: 512 * mib)
    released = []
    remaining = [127 * mib]
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: remaining[0])
    monkeypatch.setattr(budget, "_release_idle_heap", lambda: released.append(budget.current_budget()))
    checkpoints = []
    control = SimpleNamespace(bounded_plugin=False, check=lambda: checkpoints.append(remaining[0]))
    for monitor, value in ((None, 127 * mib), (SimpleNamespace(bounded_plugin=True), 127 * mib),
                           (control, None), (control, 0)):
        monkeypatch.setattr(execution_control, "_monitor", monitor)
        remaining[0] = value
        with pytest.raises(uploads.UploadLimitError):
            with budget.bounded_unit_admission(None, record, stage="commit"):
                pytest.fail("An incomplete workspace cannot be used.")
    assert not released
    remaining[0] = 127 * mib
    with pytest.raises(uploads.UploadLimitError):
        with budget.bounded_unit_admission(None, record, stage="commit"):
            pytest.fail("An allocator hint is not admission.")
    assert released == [None]
    monkeypatch.setattr(budget, "_release_idle_heap", lambda: remaining.__setitem__(0, 128 * mib))
    with budget.bounded_unit_admission(None, record, stage="commit"):
        assert budget.current_budget().reserve_bytes == remaining[0] == 128 * mib
    assert checkpoints and all(size == 128 * mib for size in checkpoints)


def test_serial_streaming_rechecks_pressure_without_restarting_the_job(monkeypatch):
    from app.core import memory
    from app.services import execution_control, uploads
    from app.services.adaptive_import import memory_budget as budget

    mib = 1024**2
    control = SimpleNamespace(bounded_plugin=False, initial_anon=56 * mib)
    monkeypatch.setattr(execution_control, "_monitor", control)
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: 80 * mib)
    baseline = budget._workspace_baseline(128 * mib)
    assert baseline == 56 * mib
    active = budget.SmallImportBudget(90 * mib, "commit", streaming=True, admitted_anon=baseline)
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 90 * mib)
    probes = iter([90 * mib, 98 * mib, 104 * mib])
    monkeypatch.setattr(memory, "available_memory_bytes", lambda *, streaming: next(probes) if streaming else None)
    sleeps, checks = [], []
    monkeypatch.setattr(budget.time, "sleep", sleeps.append)
    monkeypatch.setattr(execution_control, "execution_checkpoint", lambda: checks.append(1))
    active.checkpoint()
    assert sleeps == [0.05] and len(checks) == 2
    monkeypatch.setattr(memory, "available_memory_bytes", lambda *, streaming: 89 * mib)
    with pytest.raises(uploads.UploadLimitError, match="memory"):
        active.checkpoint()
    assert sum(sleeps) < 2.5

    # Search and the canonical writes can finish while pages are still dirty.
    # A pending write may justify waiting, but never supplies admission credit.
    monkeypatch.setattr(memory, "pending_file_write_bytes", lambda: 10 * mib)
    sleeps.clear()
    with pytest.raises(uploads.UploadLimitError, match="memory"):
        active.checkpoint(finishing=True)  # deficit is 15 MiB
    assert sum(sleeps) < 2.5
    sleeps.clear()
    monkeypatch.setattr(memory, "available_memory_bytes",
                        lambda *, streaming: (104 if sum(sleeps) >= 5 else 100) * mib)
    active.checkpoint(finishing=True)
    assert 5 <= sum(sleeps) < 6
    sleeps.clear()
    monkeypatch.setattr(memory, "available_memory_bytes", lambda *, streaming: 100 * mib)
    with pytest.raises(uploads.UploadLimitError, match="memory"):
        active.checkpoint(finishing=True)
    assert 32 <= sum(sleeps) < 35

    def stop():
        if sum(sleeps) >= 3:
            raise execution_control.ExecutionStopped()

    sleeps.clear()
    monkeypatch.setattr(execution_control, "execution_checkpoint", stop)
    with pytest.raises(execution_control.ExecutionStopped):
        active.checkpoint(finishing=True)
    assert sum(sleeps) < 4
    monkeypatch.setattr(execution_control, "execution_checkpoint", lambda: pytest.fail("Unexpected retry"))
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: None)
    with pytest.raises(uploads.UploadLimitError):
        active.checkpoint()
    with pytest.raises(uploads.UploadLimitError):
        active.checkpoint(finishing=True)


def test_only_serial_stream_counts_unmapped_clean_active_file_cache(tmp_path, monkeypatch):
    from app.core import memory
    from app.core.memory import _linux_cgroup_reclaimable_file_bytes as reclaimable

    stat = tmp_path / "memory.stat"
    values = ("active_file 90\ninactive_file 10\nfile 125\nfile_mapped 21\nshmem 30\n"
              "file_dirty 4\nfile_writeback 1\nslab_reclaimable 500\n")
    stat.write_text(values, encoding="ascii")
    assert reclaimable(tmp_path, streaming=True) == 5  # missing unevictable
    stat.write_text(values + "unevictable 3\n", encoding="ascii")
    assert reclaimable(tmp_path) == 5
    assert reclaimable(tmp_path, streaming=True) == 66
    monkeypatch.setattr(memory.sys, "platform", "linux")
    monkeypatch.setattr(memory, "_current_memory_mounts",
                        lambda: (True, [("cgroup2", None, None, tmp_path)]))
    assert memory.pending_file_write_bytes() == 5
    for raw in ("file_dirty 4\n", "file_dirty -1\nfile_writeback 7\n", "bad\n"):
        stat.write_text(raw, encoding="ascii")
        assert memory.pending_file_write_bytes() == 0
    stat.unlink()
    assert memory.pending_file_write_bytes() == 0


def test_commit_writeback_can_resume_mid_transaction_without_spending_dirty_pages(monkeypatch):
    from app.core import memory
    from app.services import execution_control, uploads
    from app.services.adaptive_import import memory_budget as budget

    mib = 1024**2
    waits, checks = [], []
    active = budget.SmallImportBudget(80 * mib, "commit", streaming=True, admitted_anon=56 * mib)
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: 80 * mib)
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 100 * mib)
    monkeypatch.setattr(memory, "pending_file_write_bytes", lambda: 8 * mib)
    monkeypatch.setattr(budget.time, "sleep", lambda delay: waits.append(delay))
    monkeypatch.setattr(execution_control, "execution_checkpoint", lambda: checks.append(len(waits)))
    token = budget._active.set(active)
    try:
        budget.record_stream_write()
        # Reach the extra wait only after all short probes have failed.
        monkeypatch.setattr(memory, "available_memory_bytes",
                            lambda *, streaming: (104 if sum(waits) >= 5 else 100) * mib)
        budget.checkpoint()
        assert 5 <= sum(waits) < 6
        assert len(checks) >= len(waits)
        first = sum(waits)
        waits.clear()
        # Recording a second batch must not replenish the transaction's budget.
        budget.record_stream_write()
        monkeypatch.setattr(memory, "available_memory_bytes", lambda *, streaming: 100 * mib)
        with pytest.raises(uploads.UploadLimitError) as refused:
            budget.checkpoint()
        assert refused.value.code == "UPLOAD_MEMORY_PRESSURE"
        # Both normal 2.2 s retries and one shared 32 s writeback window.
        assert first + sum(waits) == pytest.approx(36.4)
        waits.clear()
        budget.record_stream_write()
        with pytest.raises(uploads.UploadLimitError):
            budget.checkpoint()
        assert sum(waits) < 2.5
    finally:
        budget._active.reset(token)


def test_writeback_recheck_requires_serial_write_and_preserves_cancellation(monkeypatch):
    from app.core import memory
    from app.services import execution_control, uploads
    from app.services.adaptive_import import memory_budget as budget

    mib = 1024**2
    waits = []
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: 80 * mib)
    monkeypatch.setattr(memory, "pending_file_write_bytes", lambda: 10 * mib)
    monkeypatch.setattr(budget.time, "sleep", waits.append)
    monkeypatch.setattr(execution_control, "execution_checkpoint", lambda: None)
    for phase, baseline, free in (("analysis", 56, 100), ("commit", None, 100),
                                  ("commit", 56, 63), ("commit", 56, 93)):
        active = budget.SmallImportBudget(80 * mib, phase, streaming=True,
                                          admitted_anon=baseline * mib if baseline else None)
        monkeypatch.setattr(uploads, "available_memory_bytes", lambda free=free: free * mib)
        monkeypatch.setattr(memory, "available_memory_bytes", lambda *, streaming, free=free: free * mib)
        token = budget._active.set(active)
        try:
            budget.record_stream_write()
            waits.clear()
            with pytest.raises(uploads.UploadLimitError):
                budget.checkpoint()
            assert sum(waits) < 2.5
        finally:
            budget._active.reset(token)

    waits.clear()
    active = budget.SmallImportBudget(80 * mib, "commit", streaming=True, admitted_anon=56 * mib)
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 100 * mib)
    monkeypatch.setattr(memory, "available_memory_bytes", lambda *, streaming: 100 * mib)

    def cancel():
        if sum(waits) >= 3:
            raise execution_control.ExecutionStopped()

    token = budget._active.set(active)
    try:
        budget.record_stream_write()
        with pytest.raises(execution_control.ExecutionStopped), budget.control_checkpoints(cancel):
            budget.checkpoint()
        assert 3 <= sum(waits) < 4
    finally:
        budget._active.reset(token)


def test_linux_anonymous_pages_exclude_file_shared_and_unreadable(monkeypatch):
    from app.core import memory
    from io import StringIO

    monkeypatch.setattr(sys, "platform", "linux")
    contents = "VmRSS:\t987 kB\nRssAnon:\t123 kB\nRssFile:\t864 kB\n"
    monkeypatch.setattr(memory, "open", lambda *_a, **_k: StringIO(contents), raising=False)
    assert memory.process_anonymous_memory_bytes() == 123 * 1024
    for contents in ("VmRSS: 123 kB", "RssAnon: -1 kB", "RssAnon: ??? kB", "RssAnon: 123 MB"):
        assert memory.process_anonymous_memory_bytes() is None


def test_attachment_spool_closed_on_send_failure():
    from app.api.routes.attachments import _AttachmentListResponse

    async def disconnected(_event):
        raise RuntimeError("synthetic disconnection")

    body = BytesIO(b"temporary directory")
    with pytest.raises(RuntimeError, match="synthetic disconnection"):
        asyncio.run(_AttachmentListResponse(body, 19)({"asgi": {"spec_version": "2.4"}}, None, disconnected))
    assert body.closed


@pytest.mark.parametrize("spec,header", [("2.3", None), ("2.4", "bytes=17-")])
def test_attachment_reader_closed_immediately_on_disconnect(tmp_path, spec, header):
    from starlette.requests import ClientDisconnect

    from app.api.routes.attachments import _content_response

    path = tmp_path / "large.bin"
    with path.open("wb") as out:
        out.truncate(3 * 1024 * 1024)
    opened = []

    def open_reader(mode):
        opened.append(path.open(mode))
        return opened[-1]

    response = _content_response(
        SimpleNamespace(stat=path.stat, open=open_reader),
        "application/octet-stream", path.name, "GET", "attachment", header,
    )
    assert not opened
    first_chunk = asyncio.Event()

    async def receive():
        await first_chunk.wait()
        return {"type": "http.disconnect"}

    async def send(event):
        if event["type"] == "http.response.body":
            assert len(event["body"]) == 1024 * 1024
            assert len(opened) == 1 and not opened[0].closed
            first_chunk.set()
            if spec == "2.4":
                raise OSError("client left")
            await asyncio.Event().wait()

    async def run():
        stream = response({"asgi": {"spec_version": spec}}, receive, send)
        if spec == "2.4":
            with pytest.raises(ClientDisconnect):
                await asyncio.wait_for(stream, 5)
        else:
            await asyncio.wait_for(stream, 5)
        # Check before asyncio.run finalizes any outstanding async generators.
        assert first_chunk.is_set() and opened[0].closed

    asyncio.run(run())


@pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
                    reason="requires explicitly selected disposable PostgreSQL")
def test_analysis_unit_progress_preserves_worker_wait_across_real_claims(controlled_analysis, monkeypatch):
    from app.services.adaptive_import import service
    from app.services.adaptive_import.memory_budget import processing_unit
    from app.services.background_jobs import claim_next_job, process_background_job
    from app.services.uploads import _memory_pressure_error

    factory, _, import_id, job_id, root = controlled_analysis

    def blocked_after_progress(*args, **kwargs):
        with processing_unit("recognition", 1, 1):
            raise _memory_pressure_error()

    with monkeypatch.context() as scoped:
        scoped.setattr(service, "analyze_initial_session", blocked_after_progress)
        for attempt, delay in enumerate((15, 30, 60, 60), 1):
            process_background_job(job_id, session_factory=factory)
            with factory() as db:
                job = db.get(BackgroundJob, job_id)
                wait = job.result["resource_wait"]
                assert job.status == "queued" and job.attempt_count == 0
                assert job.result["analysis_progress"]["stage"] == "recognition"
                assert wait["checks"] == attempt
                assert wait.get("waited_seconds", 0) >= (attempt - 1) * 60
                assert job.next_run_at - datetime.fromisoformat(wait["waiting_since"]) == timedelta(seconds=delay)
                assert db.get(ImportRecord, import_id).analysis_summary["resource_wait"] == wait
                assert claim_next_job(db, job_type=job.job_type) is None
                job.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                job.result = {**job.result, "resource_wait": {
                    **wait, "waiting_since": (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat(),
                }}
                db.commit()
                assert claim_next_job(db, job_type=job.job_type) == job_id
                db.commit()
    assert (root / "synthetic.json").is_file()
    process_background_job(job_id, session_factory=factory)
    with factory() as db:
        job = db.get(BackgroundJob, job_id)
        assert job.status == "committed" and "resource_wait" not in job.result
        assert db.get(ImportRecord, import_id).session_state == "READY"
        assert db.query(BackgroundJob).filter_by(job_type=job.job_type).count() == 1


def test_standby_releases_private_pages_with_hysteresis(monkeypatch):
    mib = 1024**2
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: 512 * mib)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 190 * mib)
    assert not supervisor._room_for_standby(running=True)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 240 * mib)
    assert supervisor._room_for_standby(running=True)
    assert not supervisor._room_for_standby(running=False)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 280 * mib)
    assert supervisor._room_for_standby(running=False)
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: None)
    assert not supervisor._room_for_standby(running=False)


def test_pressure_only_defers_preparation_until_work_is_due(monkeypatch):
    loop, prepare, _ = _prepared_loop(monkeypatch, jobs=1, stop_after_waits=2)
    monkeypatch.setattr(sys.modules["__main__"], "__spec__", SimpleNamespace(name="app.workers.import_worker"))
    monkeypatch.setattr(supervisor, "prepare_execution_child", prepare)
    monkeypatch.setattr(supervisor, "_room_for_standby", lambda **kw: False)
    monkeypatch.setattr(supervisor, "_queue_state", lambda: (loop.wait_count == 1 and bool(loop.jobs), False))
    supervisor.run_task_worker_forever(shutdown=loop.shutdown)
    events = [e[0] for e in loop.events]
    assert events.count("prepared") == events.count("activate") == events.count("claim") == 1
    assert events.index("poll_wait") < events.index("prepared") < events.index("claim") < events.index("activate")
    assert loop.completed == 1 and not loop.held


@pytest.mark.parametrize("capacity", [512, 1024])
def test_no_second_queue_probe_under_standby_pressure(monkeypatch, capacity):
    loop, prepare, _ = _prepared_loop(monkeypatch, jobs=1, stop_after_waits=2)
    spec = SimpleNamespace(name="app.workers.import_worker")
    monkeypatch.setattr(supervisor, "sys", SimpleNamespace(
        platform="linux", modules={"__main__": SimpleNamespace(__spec__=spec)},
    ))
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: capacity << 20)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: (256 << 20) - 1)
    monkeypatch.setattr(supervisor, "prepare_execution_child", prepare)
    monkeypatch.setattr(supervisor, "_standalone_backlog",
                        lambda: pytest.fail("A second queued row cannot enable a template under pressure"))
    monkeypatch.setattr(supervisor, "_queue_state", lambda: (loop.wait_count == 1 and bool(loop.jobs), False))
    supervisor.run_task_worker_forever(shutdown=loop.shutdown)
    events = [event[0] for event in loop.events]
    assert events.count("prepared") == events.count("activate") == events.count("claim") == 1
    assert events.index("poll_wait") < events.index("prepared") < events.index("claim") < events.index("activate")
    assert loop.completed == 1 and not loop.held


def test_shared_host_only_keeps_the_child_during_a_real_handoff(monkeypatch):
    loop, prepare, children = _prepared_loop(monkeypatch, jobs=1, stop_after_waits=5)
    spec = SimpleNamespace(name="app.workers.import_worker")
    monkeypatch.setattr(supervisor, "sys", SimpleNamespace(
        platform="linux", modules={"__main__": SimpleNamespace(__spec__=spec)},
    ))
    monkeypatch.setattr(supervisor, "prepare_execution_child", prepare)
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: 640 << 20)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 280 << 20)
    probes = []

    def hint():
        probes.append(loop.wait_count)
        return loop.wait_count == 1 and bool(loop.jobs), False

    def wait(seconds):
        loop.wait(seconds)
        if loop.wait_count == 2:
            loop.clock += supervisor.HANDOFF_SECONDS
        if loop.wait_count >= 3:
            assert not any(child.alive for child in children)

    monkeypatch.setattr(supervisor, "_queue_state", hint)
    monkeypatch.setattr(supervisor, "_standalone_backlog", lambda: False)
    loop.shutdown.wait = wait
    supervisor.run_task_worker_forever(shutdown=loop.shutdown)
    events = [e[0] for e in loop.events]
    assert events.index("poll_wait") < events.index("prepared") < events.index("claim") < events.index("activate")
    assert events.count("prepared") == 2 and events.count("retire_prepared") == 1
    assert events.count("claim") == 2 and loop.completed == 1 and not loop.held
    assert probes == [0, 1, 2, 3, 4]
    assert ("poll_wait", 0.25) in loop.events


def test_idle_child_release_does_not_cause_another_cold_start(monkeypatch):
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: 640 << 20)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 383 << 20)
    assert not supervisor._room_for_idle_child(running=True)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 447 << 20)
    assert not supervisor._room_for_idle_child(running=False)
    assert supervisor._room_for_idle_child(running=True)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 448 << 20)
    assert supervisor._room_for_idle_child(running=False)


def test_standalone_worker_reserves_sibling_api_space_on_host_only_when_safe(monkeypatch):
    mib = 1024**2
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: 320 * mib)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 264 * mib)
    monkeypatch.setattr(supervisor, "linux_host_available_bytes", lambda: 448 * mib)
    assert supervisor._room_for_idle_child(running=False)
    assert supervisor._room_for_standby(running=False)
    monkeypatch.setattr(supervisor, "linux_host_available_bytes", lambda: 447 * mib)
    assert not supervisor._room_for_idle_child(running=False)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 208 * mib)
    monkeypatch.setattr(supervisor, "linux_host_available_bytes", lambda: 384 * mib)
    assert supervisor._room_for_idle_child(running=True)
    for host in (383 * mib, None):
        monkeypatch.setattr(supervisor, "linux_host_available_bytes", lambda: host)
        assert not supervisor._room_for_idle_child(running=True)
    monkeypatch.setattr(supervisor, "linux_host_available_bytes", lambda: 2048 * mib)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 191 * mib)
    assert not supervisor._room_for_idle_child(running=True)
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: 640 * mib)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 280 * mib)
    assert not supervisor._room_for_idle_child(running=False)
    assert not supervisor._room_for_idle_child(running=True)
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: None)
    assert not supervisor._room_for_idle_child(running=False)


def test_standalone_pressure_does_not_starve_maintenance_or_legacy_recovery(monkeypatch):
    loop, prepare, children = _prepared_loop(monkeypatch, stop_after_waits=4)
    spec = SimpleNamespace(name="app.workers.import_worker")
    monkeypatch.setattr(supervisor, "sys", SimpleNamespace(
        platform="linux", modules={"__main__": SimpleNamespace(__spec__=spec)},
    ))
    monkeypatch.setattr(supervisor, "prepare_execution_child", prepare)
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: 640 << 20)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: (512 if not loop.wait_count else 200) << 20)
    monkeypatch.setattr(supervisor, "_standalone_backlog", lambda: False)
    monkeypatch.setattr(supervisor, "_queue_state", lambda: (False, loop.wait_count == 2))

    def wait(seconds):
        loop.wait(seconds)
        if loop.wait_count == 2:
            assert all(not c.alive for c in children)
            loop.clock += 31

    loop.shutdown.wait = wait
    supervisor.run_task_worker_forever(shutdown=loop.shutdown)
    assert [e[1] for e in loop.events if e[0] == "spawn"] == ["maintenance", "recovery"]
    assert len(children) == 1 and not children[0].alive and not loop.held


def test_cold_queue_hint_distinguishes_backoff_and_legacy_recovery(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'queue.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    monkeypatch.setattr(supervisor, "SessionLocal", factory)
    with factory() as db:
        task = ImportRecord(source_profile="synthetic", source_fingerprint="synthetic",
                            status="queued", next_run_at=datetime.now(timezone.utc) + timedelta(days=1))
        db.add(task)
        db.commit()
        assert tuple(supervisor._queue_state()) == (False, False)
        task.next_run_at = None
        db.commit()
        assert tuple(supervisor._queue_state()) == (True, False)
        task.status = "processing"
        db.commit()
        assert tuple(supervisor._queue_state()) == (False, True)
    engine.dispose()


def test_batched_spool_keeps_duplicate_ids_complex_messages_and_long_bodies_separate(tmp_path, monkeypatch):
    def records():
        for i in range(59):
            yield {
                "message": {"source_message_id": str(1 if i == 2 else i), "versions": [],
                            "display_text": "x" * (16_384 if i == 32 else 2), "plain_text": str(i)},
                "annotations": [{"marker": "separate"}] if i == 48 else [],
                "source_refs": [{"message_id": "different"}] if i == 11 else [],
            }

    spool = RecordSpool.write(tmp_path, records(), prefix="small-stack")
    decoded = []
    original = spool._decode

    def decode(raw):
        decoded.append(len(raw))
        return original(raw)

    monkeypatch.setattr(spool, "_decode", decode)
    messages = MappedSequence(spool, lambda r: r["message"])
    draft = SimpleNamespace(stream_records=spool, context_restore={},
                            messages=MappedSequence(messages, lambda m: SimpleNamespace(**m)))
    batches = list(_message_units(draft, None))
    assert len(decoded) == len(spool)
    assert 1 < max(map(len, batches)) <= 25
    assert [int(m.plain_text) for batch in batches for m, _ in batch] == list(range(59))
    assert all(len({m.source_message_id for m, _ in batch}) == len(batch) for batch in batches)
    assert {11, 32, 48} <= {int(b[0][0].plain_text) for b in batches if len(b) == 1}
    draft.context_restore = {"preserved": True}
    assert all(len(b) == 1 for b in _message_units(draft, None))


def test_directory_streams_across_cursor_and_spool_boundaries(client):
    cid, message = _conversation_with_message(client)
    path = f"/api/conversations/{cid}/attachments"
    generator = app.dependency_overrides[get_db]()
    db = next(generator)
    ids = [uuid.UUID(int=i + 1) for i in range(540)]
    created = datetime.now(timezone.utc)
    try:
        bind = db.get_bind()
        db.add_all(Attachment(
            id=identity, conversation_id=uuid.UUID(cid), original_filename='a "file".bin',
            display_name="测试" * 100, created_at=created,
        ) for identity in reversed(ids))
        db.flush()
        db.add_all(MessageVersionAttachment(
            attachment_id=ids[0], message_version_id=uuid.UUID(message["current_version"]["id"]),
            display_order=i, occurrence_key=f"ref-{i:04d}",
        ) for i in range(1100))
        db.commit()
    finally:
        generator.close()
    statements = []

    def observe(conn, cursor, statement, *unused):
        if "message_version_attachments" in statement:
            statements.append(statement)

    event.listen(bind, "before_cursor_execute", observe)
    try:
        response = client.get(path)
    finally:
        event.remove(bind, "before_cursor_execute", observe)
    assert response.status_code == 200
    assert int(response.headers["content-length"]) == len(response.content) > 512 * 1024
    items = response.json()["items"]
    assert [v["id"] for v in items] == list(map(str, ids))
    assert len(statements) == 1
    assert items[0]["occurrence_count"] == items[0]["current_occurrence_count"] == 1100
    assert items[0]["message_count"] == 1
    assert [v["occurrence_key"] for v in items[0]["occurrences"]] == [f"ref-{i:04d}" for i in range(1100)]
    assert all(not v["occurrences"] and not v["is_used"] for v in items[1:])
    assert client.get(f"/api/conversations/{uuid.uuid4()}/attachments").status_code == 404


@pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
                    reason="requires explicitly selected disposable PostgreSQL")
def test_progress_shares_fk_lock_but_skips_a_writer(isolated_schema, monkeypatch):
    from app.services.import_pipeline.commit_progress import commit_units

    engine, migrate = isolated_schema
    migrate("head")
    factory = sessionmaker(engine, autoflush=False, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    with factory() as db:
        owner = User(normalized_email="synthetic-progress@example.test")
        db.add(owner)
        db.flush()
        task = ImportRecord(owner_user_id=owner.id, status="processing", source_profile="synthetic",
                            session_state="IMPORTING", draft_summary={"format_version": 2, "message_count": 13},
                            source_fingerprint="synthetic", attempt_count=1, started_at=now)
        db.add(task)
        db.commit()
        task_id = task.id
    observed = []

    def commit_under_fk_lock(identity, db, progress_callback):
        db.query(ImportRecord.id).filter_by(id=identity).with_for_update(read=True, key_share=True).one()
        progress_callback.checking_draft(5, 13)
        with factory() as observer:
            row = observer.get(ImportRecord, identity)
            assert commit_units(row) == {"stage": "checking_draft", "done": 5, "total": 13}
            assert (row.processed_messages, row.total_messages) == (0, 13)
        advance = progress_callback.source_counter(2**32, 13)
        with factory() as observer:
            row = observer.get(ImportRecord, identity)
            assert commit_units(row) == {"stage": "checking_sources", "done": 0, "total": 2**32}
            assert row.draft_summary["format_version"] == 2 and row.draft_summary["message_count"] == 13
        advance(2**31)
        progress_callback("persisting", 45, 7, 13)
        with factory() as observer:
            row = observer.get(ImportRecord, identity)
            assert commit_units(row) is None
            observed.append(row.processed_messages)
            observed.append(refresh_active_task_heartbeat(
                observer, task_kind="import", task_id=identity, execution=(1, now, None)))
            observer.commit()
        db.query(ImportRecord.id).filter_by(id=identity).with_for_update().one()
        progress_callback("search", 88, 13, 13)
        with factory() as observer:
            observed.append(observer.get(ImportRecord, identity).processed_messages)
            observed.append(refresh_active_task_heartbeat(
                observer, task_kind="import", task_id=identity, execution=(1, now, None)))
        raise ValueError("synthetic rollback")

    monkeypatch.setattr(import_queue, "commit_import_preview", commit_under_fk_lock)
    assert import_queue.process_import(task_id, factory) is None
    assert observed == [7, True, 7, False]
    with factory() as db:
        failed = db.get(ImportRecord, task_id)
        assert failed.status == "failed"
        assert commit_units(failed) is None


def test_cold_device_and_library_requests_do_not_load_export_or_restore_handlers():
    # Use a fresh interpreter. Earlier test modules import every router, which
    # would hide an eager transitive import inside the device facade.
    import subprocess
    from pathlib import Path

    check = """
import sys
from fastapi import Depends, HTTPException
from fastapi.testclient import TestClient
from app.api.route_groups import ReaderAPI

def deny():
    raise HTTPException(403)

api = ReaderAPI(deferred=True, dependencies=[Depends(deny)])
with TestClient(api, root_path='/reader') as client:
    path = '/reader/api/'
    assert client.post(path + 'extension-devices/authorize', json={}).status_code == 403
    assert client.post(path + 'extension/v1/token', json={}).status_code == 403
    assert client.get(path + 'extension/v1/token').status_code == 405
    assert client.get(path + 'extension/v1/projects').status_code == 403
    assert client.get(path + 'me/storage').status_code == 403
    assert client.get(path + 'projects').status_code == 403
    assert client.get(path + 'preferences').status_code == 403
    assert client.post(path + 'system/archive/exports', json={}).status_code == 403
    assert client.get(path + 'admin/features').status_code == 403
    assert client.post(path + 'admin/backups', json={}).status_code == 403
    assert 'app.services.exporting.system_archive' not in sys.modules
    for name in ('conversations', 'attachments', 'archive_exports', 'extension_projects',
                 'extension_distribution', 'personal_archives', 'system_archive_tasks'):
        assert 'app.api.routes.' + name not in sys.modules, name
    assert client.get(path + 'extension/v1/distribution/').status_code == 403
    assert client.get(path + 'extension/v1/project-management').status_code == 403
    assert client.put(path + 'extension-devices/test/project-access', json={}).status_code == 403
    assert client.get(path + 'projects/test/export-preview').status_code == 403
    assert client.get(path + 'system/archive/tasks').status_code == 403
    assert client.get(path + 'me/archive/capabilities').status_code == 403
    assert client.get(path + 'extension/v1/unknown').status_code == 404
assert api.openapi() == ReaderAPI(deferred=False, dependencies=[Depends(deny)]).openapi()
"""
    subprocess.run([sys.executable, "-B", "-c", check], cwd=Path(__file__).resolve().parents[1],
                   check=True, timeout=45)
