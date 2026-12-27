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
