"""The actual scheduling loop with controlled leases/children, never a service."""
from collections import deque
from contextlib import contextmanager
import errno
from types import SimpleNamespace
import uuid

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.services import worker_supervisor as supervisor


def test_template_is_optional_and_rechecks_live_memory(monkeypatch):
    mib = 1024**2
    monkeypatch.setattr(supervisor, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: 256*mib)
    monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: 225*mib)
    assert not supervisor._can_prepare_offline(False)
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: 512*mib)
    for available, before, after in [(None, False, False), (111, False, False), (112, False, True),
                                     (191, False, True), (192, True, True)]:
        monkeypatch.setattr(supervisor, "available_memory_bytes", lambda: available and available*mib)
        assert supervisor._can_prepare_offline(False) is before
        assert supervisor._can_prepare_offline(True) is after


class Loop:
    def __init__(self, monkeypatch, *, jobs=0, stop_after_waits=None):
        self.events = []
        self.clock = 100.0
        self.shutdown = SimpleNamespace(requested=False, wait=self.wait)
        self.reporter = SimpleNamespace(
            superseded=False,
            start=lambda: self.events.append(("reporter_start",)),
            stop=lambda: self.events.append(("reporter_stop",)),
            set_idle=lambda: self.events.append(("idle",)),
            set_busy=lambda kind, ident, **kwargs: self.events.append(("busy", ident, kwargs["execution"])),
        )
        self.jobs = deque(("job", uuid.UUID(int=index + 1), uuid.UUID(int=index + 101)) for index in range(jobs))
        self.guards = deque()
        self.execution_leases = deque()
        self.reconciliations = deque()
        self.held = set()
        self.active_child = None
        self.completed = 0
        self.wait_count = 0
        self.stop_after_waits = stop_after_waits
        self.after_child = lambda: None
        self.maintenance_timeout = False
        self.spawn_error = False
        self.spawn_error_once = False
        loop = self

        class Session:
            def __enter__(self):
                self.info = {}
                loop.events.append(("session_enter",))
                return self

            def __exit__(self, *args):
                loop.events.append(("session_exit",))

        monkeypatch.setattr(supervisor, "engine", object())
        monkeypatch.setattr(supervisor, "SessionLocal", Session)
        monkeypatch.setattr(supervisor, "get_settings", lambda: SimpleNamespace(
            worker_heartbeat_interval_seconds=30, import_worker_poll_seconds=1.0,
        ))
        monkeypatch.setattr(supervisor, "WorkerHeartbeatReporter", lambda **kwargs: self.reporter)
        monkeypatch.setattr(supervisor.time, "monotonic", lambda: self.clock)
        monkeypatch.setattr(supervisor, "session_lease", self.lease)
        monkeypatch.setattr(supervisor, "reconcile_pending", self.reconcile)
        monkeypatch.setattr(supervisor, "claim", self.claim)
        monkeypatch.setattr(supervisor, "spawn", self.spawn)
        monkeypatch.setattr(supervisor, "supervise", self.supervise)

    def wait(self, seconds):
        if self.shutdown.requested:
            return
        self.events.append(("poll_wait", seconds))
        self.clock += seconds
        self.wait_count += 1
        # An accidental busy-spin fails rather than hanging this unit test.
        assert self.wait_count <= 6
        if self.stop_after_waits is not None and self.wait_count >= self.stop_after_waits:
            self.shutdown.requested = True

    @contextmanager
    def lease(self, engine, key):
        lane = "guard" if key == supervisor.SUPERVISION_LOCK else "execution"
        assert key in (supervisor.SUPERVISION_LOCK, supervisor.EXECUTION_LOCK)
        assert self.active_child is None
        values = self.guards if lane == "guard" else self.execution_leases
        acquired = values.popleft() if values else True
        self.events.append(("lease_enter", lane, acquired))
        if acquired:
            assert lane not in self.held
            self.held.add(lane)
        try:
            yield object() if acquired else None
        finally:
            if acquired:
                self.held.remove(lane)
            self.events.append(("lease_exit", lane))

    def reconcile(self):
        assert "guard" in self.held and self.active_child is None
        self.events.append(("reconcile",))
        result = self.reconciliations.popleft() if self.reconciliations else True
        if isinstance(result, Exception):
            raise result
        return result

    def claim(self, db):
        assert self.held == {"guard", "execution"} and self.active_child is None
        assert sum(event[0] == "claim" for event in self.events) <= 6
        identity = self.jobs.popleft() if self.jobs else None
        self.events.append(("claim", identity))
        if identity:
            db.info["supervised_execution"] = (1, "synthetic-start", identity[2].hex)
        return identity

    def spawn(self, kind, ident, token):
        assert self.held == {"guard"} and self.active_child is None
        self.events.append(("spawn", kind, ident))
        if (self.spawn_error or self.spawn_error_once) and kind == "job":
            self.spawn_error_once = False
            raise OSError(errno.ENOMEM, "Cannot allocate memory")
        loop = self

        class Child:
            returncode = None

            def wait(self, *, timeout):
                loop.events.append(("child_wait", kind, timeout))
                if kind == "maintenance" and loop.maintenance_timeout and self.returncode is None:
                    raise supervisor.subprocess.TimeoutExpired("synthetic-maintenance", timeout)
                if self.returncode is None:
                    self.returncode = 0
                loop.active_child = None
                return self.returncode

            def kill(self):
                loop.events.append(("child_kill", kind))
                self.returncode = -9

        child = Child()
        child.identity = kind, ident, token
        self.active_child = child
        return child

    def supervise(self, child, token, reporter, shutdown):
        assert self.held == {"guard"} and self.active_child is child
        assert child.identity[2] == token and reporter is self.reporter and shutdown is self.shutdown
        self.events.append(("supervise", child.identity[1]))
        child.returncode = 0
        self.active_child = None
        self.completed += 1
        self.events.append(("child_exited", child.identity[1]))
        self.after_child()

    def run(self):
        supervisor.run_task_worker_forever(shutdown=self.shutdown)
        assert self.active_child is None and not self.held
        assert self.events[-1] == ("reporter_stop",)


@pytest.mark.parametrize(("outcome", "reason"), [
    ("timeout", "standby_timeout"), ("invalid", "standby_unavailable"),
    ("exited", "standby_unavailable"), ("shutdown", None), ("io", "system_io"),
])
def test_standby_failure_reports_only_the_observed_reason_before_claim(monkeypatch, outcome, reason):
    loop = Loop(monkeypatch, jobs=1, stop_after_waits=2)
    closes, pauses = [], []

    def prepare():
        started = loop.clock

        def wait(timeout):
            assert timeout == 0.05
            if outcome == "shutdown":
                loop.shutdown.requested = True
            if outcome == "timeout":
                loop.clock += 1
            return outcome not in {"shutdown", "timeout"}

        return SimpleNamespace(
            ready=SimpleNamespace(wait=wait), valid=outcome != "invalid",
            process=SimpleNamespace(poll=lambda: 1 if outcome == "exited" else None),
            close=lambda: closes.append(loop.clock - started),
        )

    def start(*args):
        if outcome == "io":
            raise OSError(errno.EIO, "private process detail")
        return prepare()

    monkeypatch.setattr(supervisor, "spawn", start)
    monkeypatch.setattr(supervisor, "PreparedExecution", lambda child: child)
    monkeypatch.setattr(supervisor, "structured_event",
                        lambda _, level, event, **data: pauses.append((event, data)))
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, prepare_child=supervisor.prepare_execution_child)
    assert not loop.held and len(loop.jobs) == 1
    assert not any(event[0] in {"reporter_start", "claim", "busy"} for event in loop.events)
    assert closes == {"timeout": [5, 5], "shutdown": [0], "io": []}.get(outcome, [0, 0])
    assert [e for e in loop.events if e[0] == "poll_wait"] == ([("poll_wait", 1.0)] * 2 if reason else [])
    assert pauses == ([("worker_scheduling_paused", {"reason": reason, "retry_after_seconds": 1.0})]
                      if reason else [])


def test_speculative_standby_timeout_only_retires_the_unused_child(monkeypatch):
    loop = Loop(monkeypatch)
    closed = []

    def wait(timeout):
        loop.clock += 1
        return False

    child = SimpleNamespace(ready=SimpleNamespace(wait=wait), close=lambda: closed.append(loop.clock))
    assert supervisor._await_prepared(child, loop.shutdown) is None
    assert closed == [105] and not loop.shutdown.requested


def test_busy_queue_rechecks_guard_reconciliation_and_lease_without_mandatory_poll(monkeypatch):
    loop = Loop(monkeypatch, jobs=2)
    identities = list(loop.jobs)
    loop.after_child = lambda: setattr(loop.shutdown, "requested", loop.completed == 2)
    loop.run()
    assert loop.wait_count == 0
    first_exit = loop.events.index(("child_exited", identities[0][1]))
    next_claim = loop.events.index(("claim", identities[1]))
    assert loop.events[first_exit + 1:next_claim] == [
        ("lease_exit", "guard"),
        ("lease_enter", "guard", True),
        ("reconcile",),
        ("lease_enter", "execution", True),
        ("session_enter",),
    ]
    assert [event for event in loop.events if event[0] == "busy"] == [
        ("busy", identity[1], (1, "synthetic-start", identity[2].hex)) for identity in identities
    ]


def test_empty_queue_keeps_original_poll_deadline_and_does_not_busy_spin(monkeypatch):
    loop = Loop(monkeypatch, stop_after_waits=3)
    loop.run()
    assert [event for event in loop.events if event[0] == "poll_wait"] == [("poll_wait", 1.0)] * 3
    assert len([event for event in loop.events if event[0] == "claim"]) == 3
    assert len([event for event in loop.events if event[0] == "idle"]) == 3
    assert len([event for event in loop.events if event[:2] == ("spawn", "recovery")]) == 1


def test_completed_child_immediately_checks_empty_queue_then_backs_off(monkeypatch):
    loop = Loop(monkeypatch, jobs=1, stop_after_waits=1)
    loop.run()
    assert loop.completed == 1 and loop.wait_count == 1
    assert len([event for event in loop.events if event[0] == "claim"]) == 2
    assert ("idle",) in loop.events
    assert loop.events.index(("idle",)) < loop.events.index(("poll_wait", 1.0))


@pytest.mark.parametrize("blocked_at", ["guard", "reconciliation", "execution", "database"])
def test_unavailable_scheduling_boundary_keeps_poll_and_never_claims(monkeypatch, blocked_at):
    loop = Loop(monkeypatch, jobs=1, stop_after_waits=3)
    pauses = []
    monkeypatch.setattr(supervisor, "structured_event",
                        lambda _, level, event, **values: pauses.append((event, values)))
    if blocked_at == "guard":
        loop.guards.extend([False] * 3)
    elif blocked_at == "reconciliation":
        loop.reconciliations.extend([False] * 3)
    elif blocked_at == "execution":
        loop.execution_leases.extend([False] * 3)
    else:
        loop.reconciliations.extend([SQLAlchemyError("synthetic database unavailable")] * 3)
    loop.run()
    assert loop.wait_count == 3 and loop.completed == 0
    assert not any(event[0] in {"claim", "spawn"} for event in loop.events)
    expected = {"guard": "supervision_lease", "execution": "execution_lease",
                "reconciliation": "reconciliation", "database": "database"}[blocked_at]
    reasons = [values["reason"] for event, values in pauses if event == "worker_scheduling_paused"]
    assert reasons == [expected]  # an unchanged busy lease must not flood the log
    assert "synthetic database" not in repr(pauses)


@pytest.mark.parametrize("blocked_at", ["guard", "reconciliation", "execution", "database"])
def test_os_exit_does_not_bypass_next_iterations_failed_boundary(monkeypatch, blocked_at):
    loop = Loop(monkeypatch, jobs=2)
    if blocked_at == "guard":
        loop.guards.extend([True, False, True])
    elif blocked_at == "reconciliation":
        loop.reconciliations.extend([True, False, True])
    elif blocked_at == "execution":
        loop.execution_leases.extend([True, False, True])
    else:
        loop.reconciliations.extend([True, SQLAlchemyError("synthetic database unavailable"), True])
    loop.after_child = lambda: setattr(loop.shutdown, "requested", loop.completed == 2)
    loop.run()
    assert loop.completed == 2 and loop.wait_count == 1
    exited = [index for index, event in enumerate(loop.events) if event[0] == "child_exited"]
    assert any(event == ("poll_wait", 1.0) for event in loop.events[exited[0]:exited[1]])
    assert len([event for event in loop.events if event[0] == "claim"]) == 2


@pytest.mark.parametrize("stop_kind", ["shutdown", "superseded"])
def test_after_child_stop_prevents_any_next_admission(monkeypatch, stop_kind):
    loop = Loop(monkeypatch, jobs=2)
    loop.after_child = lambda: setattr(
        loop.shutdown if stop_kind == "shutdown" else loop.reporter,
        "requested" if stop_kind == "shutdown" else "superseded", True,
    )
    loop.run()
    assert loop.completed == 1
    assert len([event for event in loop.events if event[0] == "claim"]) == 1
    assert len([event for event in loop.events if event[0] == "reconcile"]) == 1


@pytest.mark.parametrize("timeout", [False, True])
def test_busy_queue_still_runs_bounded_single_lane_maintenance_and_checks_lease(monkeypatch, timeout):
    loop = Loop(monkeypatch, jobs=2)
    loop.maintenance_timeout = timeout
    if timeout:
        # A killed helper's OS exit does not prove PostgreSQL teardown.
        loop.execution_leases.extend([True, False, True])

    def after_child():
        if loop.completed == 1:
            loop.clock += 31
        else:
            loop.shutdown.requested = True

    loop.after_child = after_child
    loop.run()
    assert loop.completed == 2
    assert loop.wait_count == (1 if timeout else 0)
    maintenance = [index for index, event in enumerate(loop.events) if event[:2] == ("spawn", "maintenance")]
    assert len(maintenance) == 1
    index = maintenance[0]
    assert loop.events[index + 1] == ("child_wait", "maintenance", 5)
    if timeout:
        assert loop.events[index + 2:index + 6] == [
            ("child_kill", "maintenance"), ("child_wait", "maintenance", 5),
            ("lease_enter", "execution", False), ("poll_wait", 1.0),
        ]
    else:
        assert loop.events[index + 2] == ("lease_enter", "execution", True)


@pytest.mark.parametrize("timeout", [False, True])
def test_guarded_maintenance_yields_workspace_before_claim_even_after_slow_download(monkeypatch, timeout):
    from app.core import memory

    loop = Loop(monkeypatch, jobs=2)
    loop.maintenance_timeout = timeout
    spec = SimpleNamespace(name="app.workers.compact_server")
    monkeypatch.setattr(supervisor, "sys", SimpleNamespace(
        platform="linux", modules={"__main__": SimpleNamespace(__spec__=spec)},
    ))
    monkeypatch.setattr(supervisor, "engine", SimpleNamespace(clear_compiled_cache=lambda: None))
    monkeypatch.setattr(memory, "release_idle_heap", lambda: None)
    monkeypatch.setattr(supervisor, "_room_for_standby", lambda **kw: False)
    monkeypatch.setattr(supervisor, "_queue_state", lambda: (bool(loop.jobs), False))

    def prepare(shutdown, *, compact_serial):
        assert compact_serial and loop.held == {"guard", "execution"}
        return SimpleNamespace(activate=loop.spawn)

    class Workspace:
        def __enter__(self):
            assert not loop.held and loop.active_child is None
            loop.events.append(("acquire_workspace",))

        def __exit__(self, *_):
            assert not loop.held and loop.active_child is None
            loop.events.append(("release_workspace",))
            # The next foreground request can itself take a full cleanup
            # interval. User work must still get the next eligible poll.
            if not loop.shutdown.requested:
                loop.clock += 31
            assert len(loop.events) < 100

    loop.after_child = lambda: setattr(loop.shutdown, "requested", loop.completed == 2)
    monkeypatch.setattr(supervisor, "prepare_execution_child", prepare)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, execution_guard=Workspace())
    assert loop.completed == 2 and not loop.wait_count
    assert [e[1] for e in loop.events if e[0] == "spawn"] == ["job", "maintenance", "job"]
    index = max(i for i, e in enumerate(loop.events) if e[:2] == ("child_wait", "maintenance"))
    assert loop.events[index + 1:index + 7] == [
        ("lease_exit", "guard"), ("release_workspace",), ("acquire_workspace",),
        ("lease_enter", "guard", True), ("reconcile",), ("lease_enter", "execution", True),
    ]
    assert (("child_kill", "maintenance") in loop.events) is timeout


def test_spawn_error_backs_off_instead_of_busy_retrying_claimed_work(monkeypatch):
    loop = Loop(monkeypatch, jobs=1, stop_after_waits=3)
    pauses = []
    monkeypatch.setattr(supervisor, "structured_event",
                        lambda _, level, event, **values: pauses.append((event, values)))
    loop.spawn_error = True
    loop.reconciliations.extend(
        [True, OSError(errno.ENOMEM, "Cannot allocate memory"), OSError(errno.ENOMEM, "Cannot allocate memory")]
    )
    loop.run()
    assert loop.completed == 0 and loop.wait_count == 3
    assert len([event for event in loop.events if event[0] == "claim"]) == 1
    assert not any(event[0] == "supervise" for event in loop.events)
    assert [event for event in loop.events if event[0] == "poll_wait"] == [
        ("poll_wait", 1.0),
        ("poll_wait", 2.0),
        ("poll_wait", 4.0),
    ]
    assert [(v["reason"], v["retry_after_seconds"]) for event, v in pauses if event == "worker_scheduling_paused"] == [
        ("memory", 1.0), ("memory", 2.0), ("memory", 4.0),
    ]
    assert "Cannot allocate memory" not in repr(pauses)


def test_resource_backoff_is_bounded_and_resets_after_recovery(monkeypatch):
    loop = Loop(monkeypatch, jobs=2, stop_after_waits=6)
    loop.spawn_error = True
    loop.reconciliations.extend([True] + [OSError(errno.ENOMEM, "Cannot allocate memory")] * 5)
    loop.run()
    assert [event for event in loop.events if event[0] == "poll_wait"] == [
        ("poll_wait", 1.0),
        ("poll_wait", 2.0),
        ("poll_wait", 4.0),
        ("poll_wait", 8.0),
        ("poll_wait", 16.0),
        ("poll_wait", 30.0),
    ]

    loop = Loop(monkeypatch, jobs=2, stop_after_waits=3)
    loop.spawn_error_once = True
    loop.reconciliations.extend([True, OSError(errno.ENOMEM, "Cannot allocate memory"), True])
    loop.run()
    claims = [event[1][1] for event in loop.events if event[0] == "claim" and event[1]]
    assert claims == [uuid.UUID(int=1), uuid.UUID(int=2)]
    assert loop.completed == 1
    assert [event for event in loop.events if event[0] == "poll_wait"] == [
        ("poll_wait", 1.0),
        ("poll_wait", 2.0),
        ("poll_wait", 1.0),
    ]


def test_startup_stop_never_registers_or_queries(monkeypatch):
    loop = Loop(monkeypatch)
    loop.shutdown.requested = True
    supervisor.run_task_worker_forever(shutdown=loop.shutdown)
    assert loop.events == []


def _compact_loop(monkeypatch, **kwargs):
    from app.workers import offline_template

    loop = Loop(monkeypatch, **kwargs)
    spec = SimpleNamespace(name="app.workers.compact_server")
    monkeypatch.setattr(supervisor, "sys", SimpleNamespace(
        platform="linux", modules={"__main__": SimpleNamespace(__spec__=spec)},
    ))
    monkeypatch.setattr(supervisor, "reconcile_pending", lambda **kw: loop.reconcile())
    monkeypatch.setattr(supervisor, "_queue_state", lambda: (bool(loop.jobs), False))
    monkeypatch.setattr(supervisor, "_room_for_standby", lambda *, running: True)
    monkeypatch.setattr(supervisor, "_can_prepare_offline", lambda running: True)
    monkeypatch.setattr(supervisor, "_offline_waiting", lambda *, starting: bool(loop.jobs))

    def spawn(kind, ident, token):
        assert loop.held == {"guard", "execution"} and loop.active_child is None
        assert kind in ("offline_template", "compact_template")
        loop.events.append(("start_template", kind))
        return kind

    class Template:
        def __init__(self, kind):
            self.kind = kind
            self.offline_only = kind == "offline_template"
            self.state = "idle"

        @property
        def ready(self):
            return self.state == "ready"

        def prepare(self, shutdown):
            assert loop.held == {"guard", "execution"} and not self.ready
            loop.events.append(("fork", self.kind))
            self.state = "ready"
            return True

        def ready_for_claim(self, shutdown):
            return self.ready or self.prepare(shutdown)

        def activate(self, *identity):
            assert self.ready
            self.state = "idle"
            return loop.spawn(*identity)

        def close(self):
            assert loop.active_child is None
            loop.events.append(("close", self.kind, loop.clock))

    monkeypatch.setattr(supervisor, "spawn", spawn)
    monkeypatch.setattr(offline_template, "WorkerTemplate", Template)
    monkeypatch.setattr(offline_template, "OfflineTemplate", Template)
    return loop, Template


@pytest.mark.parametrize("standalone", [False, True])
def test_parser_wait_keeps_only_the_unassigned_child_and_reselects_under_both_leases(monkeypatch, standalone):
    loop, _ = _compact_loop(monkeypatch, jobs=2)
    if standalone:
        supervisor.sys.modules["__main__"].__spec__.name = "app.workers.import_worker"
        monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: 1024 * supervisor.MIB)
        monkeypatch.setattr(supervisor, "_standalone_backlog", lambda: len(loop.jobs) >= 2)
    cancelled, remaining = loop.jobs

    def claim(db):
        assert loop.held == {"guard", "execution"}
        if loop.wait_count < 2:
            db.info.update(legacy_recovery_needed=False, parser_blocked=True)
            return None
        return loop.claim(db)

    def wait(seconds):
        assert not loop.held and loop.active_child is None and seconds == 1
        assert loop.events[-1] == ("lease_exit", "guard")
        loop.wait(seconds)
        if loop.wait_count == 2:
            assert loop.jobs.popleft() == cancelled

    monkeypatch.setattr(supervisor, "claim", claim)
    loop.shutdown.wait = wait
    loop.after_child = lambda: setattr(loop.shutdown, "requested", True)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=not standalone)
    assert loop.events.count(("start_template", "compact_template")) == 1
    assert loop.events.count(("fork", "compact_template")) == 1
    assert loop.events.count(("reconcile",)) == 3
    assert [e[1] for e in loop.events if e[0] == "claim"] == [remaining]
    assert loop.completed == 1 and not loop.held


def test_parser_wait_after_delivery_forks_a_fresh_child_and_shutdown_discards_it(monkeypatch):
    loop, _ = _compact_loop(monkeypatch, jobs=2, stop_after_waits=1)
    first, pending = loop.jobs

    def claim(db):
        if loop.completed:
            db.info.update(legacy_recovery_needed=False, parser_blocked=True)
            return None
        return loop.claim(db)

    monkeypatch.setattr(supervisor, "claim", claim)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=True)
    assert [e[0] for e in loop.events if e[0] in {"fork", "child_exited", "poll_wait", "close"}] == [
        "fork", "child_exited", "fork", "poll_wait", "close",
    ]
    assert [e[1] for e in loop.events if e[0] == "claim"] == [first]
    assert list(loop.jobs) == [pending] and loop.completed == 1 and not loop.held


@pytest.mark.parametrize("reason", ["expiry", "pressure", "election", "empty"])
def test_unassigned_template_retires_without_renewing_the_handoff(monkeypatch, reason):
    waits = {"expiry": 6, "pressure": 1, "election": 2, "empty": 1}
    loop, _ = _compact_loop(monkeypatch, jobs=2, stop_after_waits=waits[reason])
    if reason == "election":
        loop.guards.extend([True, False])

    def claim(db):
        db.info.update(legacy_recovery_needed=False, parser_blocked=reason != "empty")
        if reason == "pressure":
            monkeypatch.setattr(supervisor, "_room_for_standby", lambda *, running: False)

    monkeypatch.setattr(supervisor, "claim", claim)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=True)
    closes = [e for e in loop.events if e[0] == "close"]
    if reason == "expiry":
        assert len(closes) == 2 and 100 < closes[0][2] <= 100 + supervisor.HANDOFF_SECONDS
    else:
        assert loop.events.index(closes[0]) < max(i for i, e in enumerate(loop.events) if e[0] == "poll_wait")
    assert not loop.completed and len(loop.jobs) == 2 and not loop.held


def test_compact_empty_polls_neither_prepare_again_nor_extend_first_ready(monkeypatch):
    loop, _ = _compact_loop(monkeypatch, stop_after_waits=6)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=True)
    assert [e for e in loop.events if e[0] in {"fork", "close", "claim", "reporter_start"}] == [
        ("fork", "compact_template"), ("reporter_start",), ("close", "compact_template", 105.0),
    ]
    assert loop.wait_count == 6 and not loop.held


@pytest.mark.parametrize("registered", [True, False])
def test_compact_readiness_requires_current_election_and_committed_heartbeat(monkeypatch, registered):
    from threading import Event

    loop, _ = _compact_loop(monkeypatch, stop_after_waits=2)
    loop.guards.extend([False, True])
    loop.reporter.maintenance_allowed = registered
    ready = Event()
    observed = []

    def wait(seconds):
        observed.append(ready.is_set())
        loop.wait(seconds)

    loop.shutdown.wait = wait
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=True, ready=ready)
    assert observed == [False, registered]
    assert loop.events.count(("reporter_start",)) == 1
    assert not loop.held


@pytest.mark.parametrize("exited", [False, True])
def test_compact_listener_cannot_report_healthy_ahead_of_supervisor(exited):
    from threading import Event
    from app.workers import compact_server

    entered, registered = Event(), Event()
    observed = []

    class Ready:
        def wait(self, timeout):
            entered.set()
            return registered.wait(timeout)

    def supervisor(*, shutdown):
        assert entered.wait(2)
        if not exited:
            registered.set()
            shutdown.wait(2)
            assert shutdown.requested

    server = SimpleNamespace(started=True, should_exit=False, run=lambda: observed.append(registered.is_set()))
    assert compact_server.serve(server, supervisor, worker_ready=Ready()) == (3 if exited else 0)
    assert observed == ([] if exited else [True])


@pytest.mark.parametrize("timeout", [False, True])
def test_compact_maintenance_uses_one_fresh_child_between_leased_jobs(monkeypatch, timeout):
    loop, template = _compact_loop(monkeypatch, jobs=2)
    loop.maintenance_timeout = timeout

    def after_child():
        if loop.completed == 1:
            loop.clock += 31
        else:
            loop.shutdown.requested = True

    def start_maintenance(self, lane):
        assert not self.ready and not self.offline_only and loop.completed == 1
        assert loop.held == {"guard"} and lane == 0
        return loop.spawn("maintenance", uuid.UUID(int=lane), uuid.UUID(int=0))

    monkeypatch.setattr(template, "state", "idle", raising=False)
    monkeypatch.setattr(template, "start_maintenance", start_maintenance, raising=False)
    loop.after_child = after_child
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=True)
    assert not loop.held and loop.active_child is None and loop.completed == 2
    assert [e[1] for e in loop.events if e[0] == "spawn"] == ["job", "maintenance", "job"]
    assert [e[0] for e in loop.events if e[0] in {"child_wait", "child_kill"}] == (
        ["child_wait", "child_kill", "child_wait"] if timeout else ["child_wait"])
    assert loop.events.count(("start_template", "compact_template")) == (2 if timeout else 1)
    assert [e for e in loop.events if e[0] == "lease_enter" and e[1] == "execution"] == [
        ("lease_enter", "execution", True), ("lease_enter", "execution", True)]


def test_compact_burst_reuses_only_the_clean_parent_and_switches_offline_profile(monkeypatch):
    loop, _ = _compact_loop(monkeypatch, jobs=4, stop_after_waits=1)
    identities = list(loop.jobs)

    def claim(db, *, offline_only=False):
        if offline_only and loop.completed == 3:
            # The hint is stale. The locked winner needs a regular executor.
            db.info["needs_regular_child"] = True
            loop.events.append(("profile_miss",))
            return None
        assert offline_only == (loop.completed == 2)
        db.info["offline_package"] = loop.completed in (1, 2)
        return loop.claim(db)

    monkeypatch.setattr(supervisor, "claim", claim)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=True)
    assert [e[1] for e in loop.events if e[0] == "claim"] == identities
    assert loop.events.count(("profile_miss",)) == 1
    assert [e[1] for e in loop.events if e[0] == "fork"] == [
        "compact_template", "compact_template", "offline_template", "offline_template", "compact_template",
    ]
    assert [e[:2] for e in loop.events if e[0] in {"start_template", "close"}] == [
        ("start_template", "compact_template"), ("close", "compact_template"),
        ("start_template", "offline_template"), ("close", "offline_template"),
        ("start_template", "compact_template"), ("close", "compact_template"),
    ]
    assert loop.completed == 4 and loop.wait_count == 1 and not loop.held


@pytest.mark.parametrize("pressure", [False, True])
def test_single_offline_job_before_regular_work_keeps_only_an_eligible_clean_parent(monkeypatch, pressure):
    loop, _ = _compact_loop(monkeypatch, jobs=3)
    identities = list(loop.jobs)
    probes = []

    def claim(db, *, offline_only=False):
        assert not offline_only
        db.info["offline_package"] = loop.completed == 1
        return loop.claim(db)

    def pending(*, starting):
        assert loop.held == {"guard", "execution"} and starting
        probes.append(loop.completed)
        return False

    def room(*, running):
        return not (pressure and running and loop.completed == 2)

    def fallback(shutdown):
        assert loop.events[-1][:2] == ("close", "compact_template")
        return SimpleNamespace(activate=loop.spawn)

    monkeypatch.setattr(supervisor, "claim", claim)
    monkeypatch.setattr(supervisor, "_offline_waiting", pending)
    monkeypatch.setattr(supervisor, "_room_for_standby", room)
    monkeypatch.setattr(supervisor, "prepare_execution_child", fallback)
    loop.after_child = lambda: setattr(loop.shutdown, "requested", loop.completed == 3)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=True)
    assert probes == [2]
    assert [e[1] for e in loop.events if e[0] == "claim"] == identities
    assert loop.events.count(("start_template", "compact_template")) == 1
    assert loop.events.count(("fork", "compact_template")) == (2 if pressure else 3)
    assert loop.events.count(("reconcile",)) == 3
    assert [e[1] for e in loop.events if e[0] == "child_exited"] == [i[1] for i in identities]
    assert loop.completed == 3 and not loop.held and loop.active_child is None and not loop.wait_count


@pytest.mark.parametrize("reason", ["pressure", "broken", "shutdown"])
def test_compact_failure_before_claim_retires_child_before_fallback(monkeypatch, reason):
    loop, template = _compact_loop(monkeypatch, jobs=1)
    if reason == "pressure":
        monkeypatch.setattr(supervisor, "_room_for_standby", lambda *, running: not running)
    else:
        def fail(self, shutdown):
            shutdown.requested = reason == "shutdown"
            return False
        monkeypatch.setattr(template, "ready_for_claim", fail)

    def prepare(shutdown):
        assert loop.events[-1][:2] == ("close", "compact_template")
        loop.events.append(("standby",))
        return SimpleNamespace(activate=loop.spawn)

    monkeypatch.setattr(supervisor, "prepare_execution_child", prepare)
    loop.after_child = lambda: setattr(loop.shutdown, "requested", True)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=True)
    assert [e[0] for e in loop.events if e[0] in {"close", "standby", "reporter_start", "claim"}] == (
        ["close"] if reason == "shutdown" else ["close", "standby", "reporter_start", "claim"]
    )
    assert loop.completed == (0 if reason == "shutdown" else 1) and not loop.held


def test_standalone_linux_worker_reuses_clean_template_only_with_measured_capacity(monkeypatch):
    for size in (None, 256, 511, 512, 1024, 1025):
        with monkeypatch.context() as local:
            loop, _ = _compact_loop(local, jobs=2)
            supervisor.sys.modules["__main__"].__spec__.name = "app.workers.import_worker"
            local.setattr(supervisor, "_standalone_backlog", lambda: len(loop.jobs) >= 2)
            local.setattr(supervisor, "effective_total_memory_bytes", lambda: size and size * supervisor.MIB)
            local.setattr(supervisor, "prepare_execution_child", lambda _: SimpleNamespace(activate=loop.spawn))
            loop.after_child = lambda: setattr(loop.shutdown, "requested", loop.completed == 2)
            supervisor.run_task_worker_forever(shutdown=loop.shutdown)
            warm = size in (512, 1024)
            assert loop.events.count(("start_template", "compact_template")) == int(warm)
            assert loop.events.count(("fork", "compact_template")) == 2 * int(warm)
            assert loop.completed == 2 and not loop.held and loop.active_child is None


def test_standalone_lone_job_uses_prepared_child_without_template(monkeypatch):
    loop, _ = _compact_loop(monkeypatch, jobs=1)
    supervisor.sys.modules["__main__"].__spec__.name = "app.workers.import_worker"
    monkeypatch.setattr(supervisor, "effective_total_memory_bytes", lambda: 640 * supervisor.MIB)
    monkeypatch.setattr(supervisor, "_standalone_backlog", lambda: False, raising=False)
    monkeypatch.setattr(supervisor, "prepare_execution_child", lambda _: SimpleNamespace(activate=loop.spawn))
    loop.after_child = lambda: setattr(loop.shutdown, "requested", True)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown)
    assert loop.completed == 1 and not loop.held and loop.active_child is None
    assert not any(event[0] in {"start_template", "fork"} for event in loop.events)


def test_standalone_backlog_includes_only_due_rows_across_both_queues(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    monkeypatch.setattr(supervisor, "SessionLocal", sessionmaker(engine))
    with engine.begin() as db:
        for name in ("imports", "background_jobs"):
            db.exec_driver_sql(f"CREATE TABLE {name} (id int, status text, next_run_at datetime)")
            db.exec_driver_sql(f"INSERT INTO {name} VALUES (1, 'queued', '2999-01-01'), (2, 'processing', NULL)")
        db.exec_driver_sql("INSERT INTO imports VALUES (3, 'queued', NULL)")
    assert not supervisor._standalone_backlog()
    with engine.begin() as db:
        db.exec_driver_sql("INSERT INTO background_jobs VALUES (3, 'queued', '2000-01-01')")
    assert supervisor._standalone_backlog()
    with engine.begin() as db:
        db.exec_driver_sql("DELETE FROM imports")
        db.exec_driver_sql("INSERT INTO background_jobs VALUES (4, 'queued', NULL)")
    assert supervisor._standalone_backlog()


def test_pressure_reasons_use_only_known_signals_and_back_off_on_exhaustion(monkeypatch):
    from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout

    class DatabaseFailure(Exception):
        def __init__(self, state):
            super().__init__("sensitive server response")
            self.sqlstate = state

    def failure(state):
        return OperationalError("sensitive sql", {}, DatabaseFailure(state))

    cases = [
        (OSError(errno.ENOSPC, "private"), "disk"),
        (OSError(errno.EMFILE, "private"), "file_descriptors"),
        (OSError(errno.EAGAIN, "private"), "process_resources"),
        (OSError(errno.EIO, "private"), "system_io"),
        (supervisor.subprocess.TimeoutExpired("private command", 1), "child_timeout"),
        (PoolTimeout("private connection"), "connection_pool"),
        (failure("08006"), "connection"),
        (failure("53300"), "connection_limit"),
        (failure("53100"), "disk"),
        (failure("53200"), "memory"),
        (failure("55P03"), "lock_unavailable"),
        (failure("57014"), "database"),
        (failure(None), "database"),
    ]
    for error, expected in cases:
        assert supervisor._scheduling_reason(error) == expected

    loop = Loop(monkeypatch, jobs=1, stop_after_waits=4)
    loop.reconciliations.extend([failure("53300"), failure("53300"), failure("53100"), failure("08006")])
    loop.run()
    assert [e[1] for e in loop.events if e[0] == "poll_wait"] == [1.0, 2.0, 4.0, 1.0]
    assert not any(event[0] in {"claim", "spawn"} for event in loop.events)

    # A claimed partner whose process failed to start still owns its slot.
    # Neither repeat the claim nor interrupt the healthy primary during a
    # reconciliation outage. Once recovered, reset the probe delay.
    calls, clock = [], [0]
    partner = ("job", uuid.uuid4(), uuid.uuid4())

    def admit(db, **kwargs):
        calls.append(("claim", clock[0]))
        return partner if clock[0] == 0 else None

    def unable_to_start(*args):
        raise OSError(errno.ENOMEM, "sensitive command line")

    def reconcile(slot, factory, retire):
        assert slot == supervisor.SECONDARY
        calls.append(("reconcile", clock[0]))
        if clock[0] <= 3:
            raise failure("53300")
        return True

    def monitor(*args, on_tick):
        for second in range(1, 10):
            clock[0] = second
            on_tick()

    monkeypatch.setattr(supervisor, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(supervisor, "spawn", unable_to_start)
    monkeypatch.setattr(supervisor, "claim", admit)
    monkeypatch.setattr(supervisor, "reconcile_slot", reconcile)
    monkeypatch.setattr(supervisor, "supervise", monitor)
    supervisor.supervise_pair(SimpleNamespace(poll=lambda: None), uuid.uuid4(),
                              SimpleNamespace(superseded=False), SimpleNamespace(requested=False))
    assert calls == [("claim", 0), ("reconcile", 1), ("reconcile", 3), ("reconcile", 7),
                     ("claim", 7), ("claim", 8), ("claim", 9)]
    calls.clear()
    clock[0] = 0
    child = SimpleNamespace(terminate=lambda: calls.append(("terminate", clock[0])),
                            wait=lambda timeout: calls.append(("wait", timeout)))

    def unavailable():
        raise RuntimeError("thread unavailable")

    monkeypatch.setattr(supervisor, "spawn", lambda *_: child)
    monkeypatch.setattr(supervisor, "threading",
                        SimpleNamespace(Thread=lambda **_: SimpleNamespace(start=unavailable)))
    supervisor.supervise_pair(SimpleNamespace(poll=lambda: None), uuid.uuid4(),
                              SimpleNamespace(superseded=False), SimpleNamespace(requested=False))
    assert calls == [("claim", 0), ("terminate", 0), ("wait", 2),
                     ("reconcile", 1), ("reconcile", 3), ("reconcile", 7),
                     ("claim", 7), ("claim", 8), ("claim", 9)]


def test_abnormal_exit_reports_cgroup_deltas_without_attributing_a_kill(monkeypatch, tmp_path):
    from app.core import memory

    mount = ("cgroup2", None, None, tmp_path)
    monkeypatch.setattr(memory, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(memory, "_current_memory_mounts", lambda: (None, [mount]))
    cpu, events = tmp_path / "cpu.stat", tmp_path / "memory.events"
    cpu.write_text("nr_throttled 10\nthrottled_usec 200\n")
    events.write_text("oom 5\noom_kill 2\n")
    before = memory.worker_pressure_snapshot()
    assert before is not None
    events.write_text("oom 5\noom_kill 3\n")
    cpu.write_text("nr_throttled 11\nthrottled_usec 20200\n")
    observed = []
    monkeypatch.setattr(supervisor, "structured_event",
                        lambda _, level, event, **values: observed.append((event, values)))
    supervisor._observe_exit(before, 137, "primary", None)
    event, meta = observed.pop()
    assert event == "worker_execution_exit" and meta["exit_code"] == 137
    assert meta["cgroup_throttled_us"] == 20_000 and meta["cgroup_oom_kills"] == 1
    assert meta["reason"] == "abnormal_exit"
    assert str(tmp_path) not in repr(meta)
    events.write_text("oom_kill 0\n")
    cpu.write_text("throttled_usec bad\n")
    supervisor._observe_exit(before, -9, "primary", "stalled")
    _, meta = observed.pop()
    assert meta["reason"] == "stalled" and "cgroup_oom_kills" not in meta and "cgroup_throttled_us" not in meta
    events.unlink()
    cpu.unlink()
    assert memory.worker_pressure_snapshot() is None
    supervisor._observe_exit(None, 0, "primary", None)
    assert not observed


def test_idle_probe_requires_both_slots_finished_and_no_due_or_active_rows(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    monkeypatch.setattr(supervisor, "SessionLocal", sessionmaker(engine))
    with engine.begin() as db:
        db.exec_driver_sql("CREATE TABLE task_execution_controls (slot text, finished_at datetime)")
        for table in ("imports", "background_jobs"):
            db.exec_driver_sql(f"CREATE TABLE {table} (id int, status text, next_run_at datetime)")
            db.exec_driver_sql(f"INSERT INTO {table} VALUES (1, 'queued', '2999-01-01'), (2, 'committed', NULL)")
    assert supervisor._still_idle()
    for slot in (supervisor.SLOT, supervisor.SECONDARY):
        with engine.begin() as db:
            db.exec_driver_sql("INSERT INTO task_execution_controls VALUES (?, NULL)", (slot,))
        assert not supervisor._still_idle()
        with engine.begin() as db:
            db.exec_driver_sql("UPDATE task_execution_controls SET finished_at = '2020-01-01'")
        assert supervisor._still_idle()
    for table in ("imports", "background_jobs"):
        for state, when in (("processing", None), ("cancelling", None), ("queued", None), ("queued", "2000-01-01")):
            with engine.begin() as db:
                db.exec_driver_sql(f"INSERT INTO {table} VALUES (3, ?, ?)", (state, when))
            assert not supervisor._still_idle()
            with engine.begin() as db:
                db.exec_driver_sql(f"DELETE FROM {table} WHERE id=3")
            assert supervisor._still_idle()
    engine.dispose()


@pytest.mark.parametrize("change", ["new", "lost", "error", "empty", "maintenance", "heartbeat"])
def test_idle_probe_never_grants_a_claim_or_delays_maintenance(monkeypatch, change):
    loop, _ = _compact_loop(monkeypatch, stop_after_waits=4)
    loop.reporter.maintenance_allowed = True
    probes = []
    spawn = supervisor.spawn

    def wait(seconds):
        assert seconds == 1
        loop.wait(seconds)
        if loop.wait_count == 1:
            loop.clock += supervisor.HANDOFF_SECONDS
        if loop.wait_count == 2:
            if change == "maintenance":
                loop.clock += 30
            elif change == "heartbeat":
                loop.reporter.maintenance_allowed = False

    def probe():
        assert not loop.held and any(event[0] == "close" for event in loop.events)
        probes.append(loop.clock)
        if change == "lost":
            loop.guards.append(False)
            return False
        if change == "error":
            raise SQLAlchemyError("unavailable")
        if change == "new":
            loop.jobs.append(("job", uuid.uuid4(), uuid.uuid4()))
            return False
        return True

    def start(kind, *args):
        return (loop.spawn if kind == "maintenance" else spawn)(kind, *args)

    monkeypatch.setattr(supervisor, "spawn", start)
    monkeypatch.setattr(supervisor, "_still_idle", probe)
    loop.shutdown.wait = wait
    loop.after_child = lambda: setattr(loop.shutdown, "requested", True)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=True)
    assert not loop.held and loop.completed == int(change == "new")
    assert len(probes) == {"empty": 2, "heartbeat": 0}.get(change, 1)
    if change == "lost":
        assert ("lease_enter", "guard", False) in loop.events
    if change == "maintenance":
        assert [e[1] for e in loop.events if e[0] == "spawn"] == ["maintenance"]
    assert loop.events.count(("reconcile",)) == {"empty": 2, "heartbeat": 4}.get(change, 3)


def test_mixed_queue_keeps_general_template_without_claiming_or_deferring_due_work(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    monkeypatch.setattr(supervisor, "SessionLocal", sessionmaker(engine))
    hints = []
    monkeypatch.setattr(supervisor, "_offline_next", lambda db: hints.append("offline") or True)
    with engine.begin() as db:
        db.exec_driver_sql("CREATE TABLE imports (id int, status text, next_run_at datetime)")
        db.exec_driver_sql("CREATE TABLE background_jobs (id int, status text, next_run_at datetime, job_type text)")
        db.exec_driver_sql("INSERT INTO background_jobs VALUES (1,'queued',NULL,'offline_package'),"
                           "(2,'queued',NULL,'content_noise_scan'),(3,'queued','2999-01-01','append')")
    assert supervisor._offline_waiting(starting=True)
    for table, row in (("imports", "4, 'queued', NULL"), ("background_jobs", "4, 'queued', NULL, 'append'")):
        with engine.begin() as db:
            db.exec_driver_sql(f"INSERT INTO {table} VALUES ({row})")
        assert not supervisor._offline_waiting(starting=True)
        assert supervisor._offline_waiting(starting=False)
        with engine.begin() as db:
            assert db.exec_driver_sql(f"SELECT status FROM {table} WHERE id=4").scalar() == "queued"
            db.exec_driver_sql(f"DELETE FROM {table} WHERE id=4")
    assert hints == ["offline"]
    engine.dispose()


@pytest.mark.parametrize("reason", ["deadline", "eof", "protocol", "exited", "shutdown"])
def test_template_retry_reason_requires_a_live_process_at_the_original_deadline(monkeypatch, reason):
    from io import BytesIO
    from app.workers import offline_template

    clock = [0.0]
    shutdown = SimpleNamespace(requested=False)
    process = SimpleNamespace(stdin=BytesIO(), poll=lambda: 1 if reason == "exited" else None)
    handle = offline_template.WorkerTemplate(process)

    def response(timeout):
        assert timeout == 0.05
        clock[0] += 0.5
        shutdown.requested = reason == "shutdown"
        return {"eof": b"", "protocol": b"E"}.get(reason)

    monkeypatch.setattr(offline_template, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(handle, "_response", response)
    assert not handle.prepare(shutdown)
    assert process.stdin.getvalue() == b"S"
    assert clock[0] == (5 if reason in {"deadline", "exited"} else 0.5)
    assert (handle.state == "timed_out") is (reason == "deadline")
    with pytest.raises(RuntimeError):
        handle.activate("job", uuid.uuid4(), uuid.uuid4())


@pytest.mark.parametrize("reason", ["timeout", "repeated", "protocol", "pending"])
def test_template_recovery_needs_one_fenced_fallback_and_never_replays_work(monkeypatch, reason):
    loop, template = _compact_loop(monkeypatch, jobs=4)
    identities = list(loop.jobs)
    attempts = []
    ready = template.ready_for_claim

    def prepare(self, shutdown):
        if self.ready:
            return ready(self, shutdown)
        attempts.append(loop.completed)
        if len(attempts) == 1 or reason == "repeated":
            self.state = "starting" if reason == "protocol" else "timed_out"
            return False
        assert loop.events.count(("reconcile",)) > loop.completed
        return ready(self, shutdown)

    def supervise(child, token, reporter, shutdown):
        loop.supervise(child, token, reporter, shutdown)
        if reason == "pending" and loop.completed == 1:
            child.returncode = 2

    monkeypatch.setattr(template, "ready_for_claim", prepare)
    monkeypatch.setattr(supervisor, "prepare_execution_child", lambda _: SimpleNamespace(activate=loop.spawn))
    monkeypatch.setattr(supervisor, "supervise", supervise)
    loop.after_child = lambda: setattr(loop.shutdown, "requested", loop.completed == 4)
    supervisor.run_task_worker_forever(shutdown=loop.shutdown, compact_template=True)
    assert attempts == {"timeout": [0, 1, 2, 3], "repeated": [0, 1], "protocol": [0], "pending": [0, 2, 3]}[reason]
    assert [e[1] for e in loop.events if e[0] == "claim"] == identities
    assert [e[1] for e in loop.events if e[0] == "child_exited"] == [i[1] for i in identities]
    assert loop.completed == 4 and not loop.held and not loop.wait_count
