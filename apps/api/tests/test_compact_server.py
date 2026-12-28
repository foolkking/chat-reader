"""Memory accounting and lifetime of the optional shared API/supervisor."""
import threading
import time
from unittest.mock import MagicMock, Mock, call

import pytest

from app.core import memory
from app.services import auth
from app.workers import compact_server, compact_web

MIB = 1024**2


def test_compact_cache_credit_is_limited_to_regular_clean_leaf_pages(tmp_path, monkeypatch):
    group = tmp_path / "app"
    group.mkdir()
    stat = group / "memory.stat"
    fields = dict(file=116, shmem=16, inactive_file=40, active_file=60, file_mapped=64,
                  file_dirty=5, file_writeback=3, unevictable=2, slab_reclaimable=120)

    def write(counters):
        stat.write_text("".join(f"{key} {n*MIB}\n" for key, n in counters.items()), encoding="ascii")

    write(fields)
    reclaim = memory._linux_cgroup_reclaimable_file_bytes
    assert reclaim(group) == 32 * MIB
    assert reclaim(group, streaming=True) == 32 * MIB
    assert reclaim(group, compact_password=True) == 74 * MIB
    write({**fields, "inactive_file": 10, "active_file": 90})
    assert reclaim(group, compact_password=True) == 74 * MIB
    write({**fields, "file_mapped": 20})
    assert reclaim(group, compact_password=True) == 78 * MIB
    for name in ("unevictable", "shmem", "file", "file_mapped", "active_file"):
        write({k: n for k, n in fields.items() if k != name})
        assert reclaim(group, compact_password=True) == 32 * MIB
    write(fields)
    for folder in (group, tmp_path):
        (folder / "memory.max").write_text(str(256*MIB))
        (folder / "memory.current").write_text(str(250*MIB))
    (tmp_path / "memory.stat").write_bytes(stat.read_bytes())
    monkeypatch.setattr(memory, "_current_memory_mounts", lambda: (
        True, [("cgroup2", tmp_path, tmp_path, group)],
    ))
    # A shared parent never contributes extra active page credit.
    assert memory._linux_cgroup_available_bytes(compact_password=True) == 38 * MIB
    (tmp_path / "memory.max").write_text("max")
    assert memory._linux_cgroup_available_bytes(compact_password=True) == 80 * MIB


def test_compact_workspace_requires_exclusive_lock_and_honors_stored_cost(monkeypatch):
    monkeypatch.setattr(auth, "effective_total_memory_bytes", lambda: 256*MIB)
    monkeypatch.setattr(auth, "available_memory_bytes",
                        lambda *, compact_password=False: (68 if compact_password else 40)*MIB)
    monkeypatch.setattr(auth, "PASSWORD_WAIT_SECONDS", .05)
    with pytest.raises(auth.PasswordBusy):
        auth.check_password_memory()
    with auth.compact_workspace() as guard:
        with auth.password_workspace():
            pass
        with pytest.raises(auth.PasswordBusy):
            with auth.password_workspace(65537):
                pytest.fail("The stored cost must not be rounded down")
        held, release = threading.Event(), threading.Event()

        def worker():
            with guard:
                held.set()
                release.wait(3)

        thread = threading.Thread(target=worker)
        thread.start()
        try:
            assert held.wait(2)
            with pytest.raises(auth.PasswordBusy):
                with auth.password_workspace():
                    pytest.fail("The supervisor owns the workspace")
        finally:
            release.set()
            thread.join(3)
    with pytest.raises(auth.PasswordBusy):
        auth.check_password_memory()


@pytest.mark.parametrize("exit_first", ["worker", "server", "startup_error"])
def test_compact_service_tears_down_both_roles(exit_first):
    started, stopped = threading.Event(), threading.Event()

    def supervisor(*, shutdown):
        started.set()
        if exit_first != "worker":
            shutdown.wait(3)
            assert shutdown.requested
        stopped.set()

    class Server:
        should_exit = False

        def run(self):
            self.started = exit_first != "startup_error"
            assert started.wait(2)
            if exit_first == "worker":
                end = time.monotonic() + 2
                while not self.should_exit and time.monotonic() < end:
                    time.sleep(.01)
                assert self.should_exit

    assert compact_server.serve(Server(), supervisor) == (0 if exit_first == "server" else 3)
    assert stopped.is_set()


def test_small_postgres_pool_keeps_peak_and_does_not_change_other_dialects():
    from app.core.database import _pool_options

    postgres = "postgresql+psycopg://"
    options = _pool_options(postgres, 256 * MIB)
    assert options["pool_size"] == 3 and options["pool_use_lifo"] is True
    assert options["pool_size"] + options["max_overflow"] == 15
    assert _pool_options("sqlite://", 256 * MIB) == {}
    for capacity in (None, 0, 256 * MIB + 1, 512 * MIB):
        assert _pool_options(postgres, capacity) == {}


def test_compact_login_rechecks_memory_after_page_drain(monkeypatch):
    monkeypatch.setattr(auth, "effective_total_memory_bytes", lambda: 256 * MIB)
    drain, rendering, free = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(auth, "available_memory_bytes",
                        lambda **kw: (68 if free.is_set() else 32) * MIB)
    with auth.compact_workspace(web_drain=drain) as guard:
        def render():
            with guard:
                rendering.set()
                if drain.wait(2):
                    free.set()

        thread = threading.Thread(target=render)
        thread.start()
        try:
            assert rendering.wait(2)
            auth.check_login_memory()
            assert free.is_set()
            free.clear()
            with pytest.raises(auth.PasswordBusy):
                auth.check_login_memory()
        finally:
            thread.join(3)
    drain.clear()
    with pytest.raises(auth.PasswordBusy):
        auth.check_login_memory()
    assert not drain.is_set()


def test_web_child_environment_and_listener_do_not_inherit_database_or_auth_secrets(monkeypatch):
    for name in ("AUTH_SESSION_SECRET", "ADMIN_PASSWORD", "NODE_OPTIONS", "DATABASE_URL", "PGPASSWORD"):
        monkeypatch.setenv(name, "synthetic-private-value")
    child = compact_web._environment(9)
    assert "synthetic-private-value" not in child.values()
    assert child["READER_LISTENER_FD"] == "9"
    assert child["HOSTNAME"] == "127.0.0.1"
    assert child["API_INTERNAL_URL"] == "http://127.0.0.1:8000"


def test_supervisor_requests_drain_and_releases_guard_on_failure():
    lock, drain = Mock(), threading.Event()
    lock.acquire.side_effect = [False, True]
    with pytest.raises(RuntimeError, match="poll failure"):
        with compact_web.SupervisorGuard(lock, drain):
            assert drain.is_set()
            raise RuntimeError("poll failure")
    assert lock.acquire.call_args_list == [call(timeout=5), call()]
    lock.release.assert_called_once_with()


def test_web_child_failure_is_terminal_and_not_relaunched(monkeypatch):
    child = MagicMock()
    child.__enter__.return_value = child
    child.returncode = child.poll.return_value = 0
    popen = Mock(return_value=child)
    monkeypatch.setattr(compact_web.subprocess, "Popen", popen)
    with pytest.raises(RuntimeError, match="Unexpected standalone Web exit"):
        compact_web._render(["node"], 11, compact_server.WorkerShutdown(), threading.Event())
    popen.assert_called_once()
    assert popen.call_args.kwargs["pass_fds"] == (11,)


def test_web_listener_early_exit_stops_compact_service():
    server = Mock(should_exit=False, started=True)
    stopped = threading.Event()

    def supervisor(*, shutdown):
        shutdown.wait(3)
        if shutdown.requested:
            stopped.set()

    def run():
        end = time.monotonic() + 2
        while not server.should_exit and time.monotonic() < end:
            time.sleep(.01)

    server.run.side_effect = run
    assert compact_server.serve(server, supervisor, web=lambda *, shutdown: None) == 3
    assert stopped.is_set() and server.should_exit


def test_compact_workspace_orders_waiters_and_removes_a_timed_out_turn():
    from app.core.compact import CompactWorkspace

    lock = CompactWorkspace(None)
    seen = []

    def take(name, timeout):
        if lock.acquire(timeout):
            try:
                with lock:
                    seen.append(name)
            finally:
                lock.release()

    with lock:
        expired = threading.Thread(target=take, args=("expired", .01))
        expired.start()
        expired.join(2)
        assert not expired.is_alive() and not lock._pending
        threads = []
        for i, label in enumerate(("login", "preview", "worker"), 1):
            thread = threading.Thread(target=take, args=(label, 5))
            threads.append(thread)
            thread.start()
            deadline = time.monotonic() + 2
            while len(lock._pending) < i and time.monotonic() < deadline:
                time.sleep(.001)
            assert len(lock._pending) == i
    for thread in threads:
        thread.join(3)
        assert not thread.is_alive()
    assert seen == ["login", "preview", "worker"] and not lock._pending
    with pytest.raises(RuntimeError):
        lock.release()


def test_compact_password_routes_share_one_deadline_and_release_on_cancel(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app.api import request_slots

    fake = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), pool=SimpleNamespace(size=lambda: 3))
    monkeypatch.setattr(request_slots, "engine", fake)
    monkeypatch.setattr(request_slots, "effective_total_memory_bytes", lambda: 256 * MIB)

    async def exercise():
        for path in ("register", "password-reset", "password", "login"):
            request = SimpleNamespace(url=SimpleNamespace(path="/api/auth/" + path), method="POST")
            with auth.compact_workspace() as guard:
                before = time.monotonic()
                slot = request_slots.request_slot(request)
                await anext(slot)
                try:
                    deadline = auth.login_deadline.get()
                    assert before < deadline <= time.monotonic() + request_slots.PASSWORD_WAIT_SECONDS
                    assert request_slots._limits()["password"].borrowed_tokens == 1
                    assert not guard.yield_to_credentials(timeout=0)
                    other = request_slots.request_slot(request)
                    waiting = asyncio.create_task(anext(other))
                    await asyncio.sleep(0)
                    assert guard._credentials == 2
                    waiting.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await waiting
                    assert guard._credentials == 1
                finally:
                    await slot.aclose()
                assert guard.yield_to_credentials(timeout=0)
            assert auth.login_deadline.get() is None
            assert request_slots._limits()["password"].borrowed_tokens == 0

    asyncio.run(exercise())


def test_compact_preview_queues_before_database_and_hands_one_turn_to_the_sync_parser(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app.api import request_slots
    from app.services.adaptive_import import memory_budget as budget

    fake = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), pool=SimpleNamespace(size=lambda: 2))
    monkeypatch.setattr(request_slots, "engine", fake)
    for module in (request_slots, budget):
        monkeypatch.setattr(module, "effective_total_memory_bytes", lambda: 256 * MIB)
    request = SimpleNamespace(url=SimpleNamespace(path="/api/imports/preview"), method="POST")

    async def exercise():
        drain = threading.Event()
        with auth.compact_workspace(web_drain=drain) as guard:
            def parse():
                with budget._stream_workspace(preview=True, legacy_workspace=False) as compact:
                    assert compact
                    assert not guard.acquire(timeout=0), "the workspace must remain reserved by this request"

            async def preview():
                async for _ in request_slots.request_slot(request):
                    assert request_slots._limits()["request"].borrowed_tokens == 1
                    await asyncio.to_thread(parse)
                    assert not await asyncio.to_thread(guard.acquire, 0)

            with guard:
                pending = asyncio.create_task(preview())
                await asyncio.sleep(0)
                assert request_slots._limits()["request"].borrowed_tokens == 0
                assert drain.is_set() and len(guard._pending) == 1
                assert not pending.done()
            await asyncio.wait_for(pending, timeout=2)
            assert not guard._pending and guard._owner is None
            assert request_slots._limits()["request"].borrowed_tokens == 0

    asyncio.run(exercise())


def test_compact_preview_removes_cancelled_and_expired_waiters(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException
    from app.api import request_slots
    from app.core import config

    fake = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), pool=SimpleNamespace(size=lambda: 2))
    monkeypatch.setattr(request_slots, "engine", fake)
    monkeypatch.setattr(request_slots, "effective_total_memory_bytes", lambda: 256 * MIB)
    limits = SimpleNamespace(upload_queue_wait_seconds=1, upload_queue_max_size=1)
    monkeypatch.setattr(config, "get_settings", lambda: limits)
    request = SimpleNamespace(url=SimpleNamespace(path="/api/imports/preview"), method="POST")

    async def exercise():
        with auth.compact_workspace() as guard, guard:
            waiting = asyncio.create_task(anext(request_slots.request_slot(request)))
            await asyncio.sleep(0)
            assert len(guard._pending) == 1
            with pytest.raises(HTTPException) as full:
                await anext(request_slots.request_slot(request))
            assert full.value.status_code == 429 and full.value.detail["code"] == "UPLOAD_QUEUE_FULL"
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            assert not guard._pending
            limits.upload_queue_wait_seconds = 0.01
            with pytest.raises(HTTPException) as expired:
                await anext(request_slots.request_slot(request))
            assert expired.value.status_code == 429 and expired.value.detail["code"] == "UPLOAD_QUEUE_TIMEOUT"
            assert not guard._pending and request_slots._limits()["request"].borrowed_tokens == 0
        assert guard._owner is None

    asyncio.run(exercise())


def test_compact_stream_requires_a_guard_and_never_admits_an_unmeasured_or_legacy_reader(monkeypatch):
    from types import SimpleNamespace
    from app.services import execution_control, uploads
    from app.services.adaptive_import import memory_budget as budget

    monkeypatch.setattr(budget, "effective_total_memory_bytes", lambda: 256 * MIB)
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: 70 * MIB)
    monkeypatch.setattr(budget, "_release_idle_heap", lambda: None)
    available = [32 * MIB]
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda **kw: available[0])
    record = SimpleNamespace(id="synthetic")

    def admit(**kwargs):
        return budget.bounded_unit_admission(None, record, stage="analysis", **kwargs)

    with pytest.raises(uploads.UploadLimitError):
        with admit():
            pytest.fail("An unguarded parser must retain the normal reserve")
    with auth.compact_workspace() as guard:
        with admit(preview=True):
            assert budget.current_budget().compact and budget.current_budget().admitted_anon is None
            assert guard._owner == threading.get_ident()
        assert guard._owner is None
        with pytest.raises(uploads.UploadLimitError):
            with admit(preview=True, legacy_workspace=True):
                pytest.fail("A whole draft cannot use the streaming budget")
    monitor = SimpleNamespace(compact_serial=True, bounded_plugin=True, check=lambda **kwargs: None)
    monkeypatch.setattr(execution_control, "_monitor", monitor)
    with pytest.raises(uploads.UploadLimitError):
        with admit():
            pytest.fail("A shared execution cannot use the streaming budget")
    monitor.bounded_plugin = False
    with admit():
        assert budget.current_budget().compact and budget.current_budget().admitted_anon == 70 * MIB
    for available[0] in (None, 0, budget.COMPACT_RESERVE - 1):
        with pytest.raises(uploads.UploadLimitError):
            with admit():
                pytest.fail("Insufficient live headroom")
    available[0] = 40 * MIB
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: None)
    with pytest.raises(uploads.UploadLimitError):
        with admit():
            pytest.fail("A missing anonymous memory probe cannot grant compact admission")
    assert budget.current_budget() is None


def test_compact_stream_accounts_only_for_its_own_growth_above_the_floor(monkeypatch):
    from app.services.adaptive_import import memory_budget as budget

    admitted = 60 * MIB
    b = budget.SmallImportBudget(0, "commit", streaming=True, reserve_bytes=budget.COMPACT_RESERVE,
                                 compact=True, admitted_anon=admitted)
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: admitted + 8 * MIB)
    assert b.has_room(budget.COMPACT_FLOOR)
    assert not b.has_room(budget.COMPACT_FLOOR - 1)
    monkeypatch.setattr(budget, "process_anonymous_memory_bytes", lambda: admitted)
    assert not b.has_room(budget.COMPACT_RESERVE - 1)
    assert not b.has_room(None)


def test_compact_pool_reclaims_only_surplus_idle_backends_and_reuses_empty_holders(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import QueuePool
    from app.core.database import release_surplus_connections

    engine = create_engine("sqlite://", poolclass=QueuePool, pool_size=3, max_overflow=12, pool_use_lifo=True)
    monkeypatch.setattr(engine.dialect, "name", "postgresql")
    available = [100 * MIB]
    monkeypatch.setattr(memory, "available_memory_bytes", lambda **kwargs: available[0])
    release_surplus_connections(engine)
    try:
        with engine.connect() as lease, engine.connect() as first, engine.connect() as extra:
            raw = first.connection.driver_connection
            surplus = extra.connection.driver_connection
            first.close()
            available[0] = 30 * MIB
            extra.close()
            assert raw.execute("select 1").fetchone() == (1,)
            import sqlite3
            with pytest.raises(sqlite3.ProgrammingError):
                surplus.execute("select 1")
            assert lease.exec_driver_sql("select 2").scalar() == 2
            with engine.connect() as restored, engine.connect() as reused:
                assert reused.connection.driver_connection is raw
                assert restored.exec_driver_sql("select 3").scalar() == 3
                assert engine.pool.checkedout() == 3
            assert lease.exec_driver_sql("select 4").scalar() == 4
        assert engine.pool.checkedout() == 0 and engine.pool.size() == 3
    finally:
        engine.dispose()


def test_closed_object_estimate_requires_promotions_new_slab_and_the_same_leaf(tmp_path, monkeypatch):
    from app.services.adaptive_import import memory_budget as budget

    monkeypatch.setattr(memory.sys, "platform", "linux")
    leaf = tmp_path / "compact"
    leaf.mkdir()
    monkeypatch.setattr(memory, "_current_memory_mounts",
                        lambda: (True, [("cgroup2", tmp_path, tmp_path, leaf)]))
    monkeypatch.setattr(memory, "_linux_host_available_bytes", lambda: 100 * MIB)
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 1048576 kB\n", encoding="ascii")
    monkeypatch.setattr(memory, "open", lambda path, **kw: open(
        meminfo if path == "/proc/meminfo" else path, **kw,
    ), raising=False)
    for directory in (tmp_path, leaf):
        (directory / "memory.max").write_text(str(256 * MIB))
        (directory / "memory.current").write_text(str(248 * MIB))
    (tmp_path / "memory.current").write_text(str(230 * MIB))
    stat = leaf / "memory.stat"
    fields = dict(active_file=0, inactive_file=8, file=8, file_mapped=0, shmem=0,
                  file_dirty=5, file_writeback=3, unevictable=0, kernel=52,
                  slab_reclaimable=8, slab_unreclaimable=2)

    def write(**overrides):
        stat.write_text("".join(f"{k} {v * MIB}\n" for k, v in (fields | overrides).items()))

    write()
    cache = memory.ClosedObjectCache.start()
    assert cache is not None
    b = budget.SmallImportBudget(0, "commit", streaming=True, compact=True, admitted_anon=60 * MIB,
                                 reserve_bytes=budget.COMPACT_RESERVE, object_cache=cache)
    token = budget._active.set(b)
    try:
        write(slab_reclaimable=38)
        budget.record_stream_write()
        assert b._serial_available() == 8 * MIB
        budget.record_stream_write(published_objects=1024)
        assert b._serial_available() == 9 * MIB
        budget.record_stream_write(published_objects=14000)
        assert b._serial_available() == 18 * MIB
        assert memory.available_memory_bytes(streaming=True) == 8 * MIB
        assert memory.available_memory_bytes(compact_password=True) == 8 * MIB
        write(slab_reclaimable=50)
        assert b._serial_available() == 20 * MIB
        for invalid in (dict(slab_reclaimable=7), dict(slab_reclaimable=51),
                        dict(slab_reclaimable=38, slab_unreclaimable=-1)):
            write(**invalid)
            assert b._serial_available() == 8 * MIB
        write(slab_reclaimable=38)
        (tmp_path / "memory.current").write_text(str(249 * MIB))
        (tmp_path / "memory.stat").write_text(stat.read_text())
        assert b._serial_available() == 7 * MIB
        assert memory.effective_total_memory_bytes() == 256 * MIB
        measured = {k: int(v) for k, v in map(str.split, stat.read_text().splitlines())}
        assert cache.estimate(leaf, measured) == 10 * MIB
        assert cache.estimate(tmp_path, measured) == 0
        stat.unlink()
        assert memory.ClosedObjectCache.start() is None
    finally:
        budget._active.reset(token)
