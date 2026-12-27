"""Memory accounting and lifetime of the optional shared API/supervisor."""
import threading
import time

import pytest

from app.core import memory
from app.services import auth
from app.workers import compact_server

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
