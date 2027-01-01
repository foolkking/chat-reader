"""All accounts start every measured round together. Use only on a fresh matrix database."""
import time

from operations import EXT, raw, wait
from peer_operations import ROLES, configure, prepare, verify
from probe import request_observer
from run_users import Participant, Scenario, Stopped, TARGETS
from truth import check


EXPANDED = {512: 150, 1024: 1100}


class Activity:
    """Count completely sent requests still awaiting a response or its body."""

    def __init__(self, scenario, index, role):
        self.scenario, self.index, self.role = scenario, index, role

    def check_stop(self):
        if self.scenario.stop.is_set():
            raise Stopped()

    def sent(self):
        s = self.scenario
        with s.lock:
            s.outstanding += 1
            s.peak_outstanding = max(s.peak_outstanding, s.outstanding)
            s.requests += 1
            s.senders.add(self.index)
            s.run.log("request_sent", participant=self.index, role=self.role, outstanding=s.outstanding)

    def closed(self, elapsed):
        s = self.scenario
        with s.lock:
            s.outstanding -= 1
            s.run.log("request_closed", participant=self.index, role=self.role,
                      outstanding=s.outstanding, elapsed_s=round(elapsed, 6))


def read_and_download(user, scenario):
    user.mixed(scenario)
    user.submit(scenario)
    wait(user.client, "/api/tasks/" + user.job)
    user.download(scenario)


def rotation():
    return tuple(read_and_download if role is Participant.mixed else role for role in ROLES)


def check_access(user, scenario):
    verify(user, scenario)
    other = scenario.users[(user.index + 1) % len(scenario.users)]
    raw(user.client, other.route + "/reading-position", "PUT", status=404,
        data=dict(message_id=other.ids[0], block_index=0, scroll_offset=1, anchor_data={}))


def logout_and_replay(user):
    previous = user.client.session
    check(bool(previous), "simultaneous.no_session")
    raw(user.client, "/api/auth/logout", "POST", status=204)
    # Explicitly replay the pre-logout cookie, including if the server cleared it.
    user.client.session = previous
    check(user.client.get("/api/auth/session")["authenticated"] is False, "simultaneous.logout")
    user.client.session = previous
    raw(user.client, user.route, status=401)
    user.client.session = None


def reopen(user, scenario):
    logout_and_replay(user)
    user.admission(scenario)
    check_access(user, scenario)
    raw(user.device, EXT + "/device", "DELETE", headers=user.headers, status=204)
    raw(user.device, EXT + "/catalog", headers=user.headers, status=401)
    logout_and_replay(user)


def _stage(run, users, result, name, select, *, ramp=False):
    scenario = Scenario(run, name, users)
    scenario.requests = scenario.outstanding = scenario.peak_outstanding = 0
    scenario.senders = set()

    def perform(user, s):
        action = select(user)
        role = user.failed_operation = action.__name__
        token = request_observer.set(Activity(s, user.index, role))
        started = time.monotonic()
        try:
            action(user, s)
            s.observe(role, user.index, time.monotonic() - started)
        finally:
            request_observer.reset(token)

    with run.stage(name):
        summary = scenario.execute(perform, ramp=ramp)
        # Scenario.call tracks only browser calls. Count extension and helper
        # traffic at the transport instead, and keep every interrupted actor.
        del summary["peak_inflight"]
        summary.update(peak_outstanding=scenario.peak_outstanding, sent_requests=scenario.requests,
                       sending_users=len(scenario.senders), pending=scenario.outstanding)
        result["scenarios"][name] = summary
        run.log("scenario", **summary)
        if scenario.fatal:
            raise scenario.fatal
        check(not summary["first_error"] and summary["outcomes"] == {"completed": len(users)},
              "simultaneous.incomplete")
        check(scenario.outstanding == 0 and scenario.senders == {u.index for u in users},
              "simultaneous.dispatch")
        return summary


def exercise(admin, result, *, expanded=False):
    run = admin.run
    targets = EXPANDED if expanded else TARGETS
    check(run.tier in targets, "simultaneous.tier")
    target = targets[run.tier]
    roles = rotation()
    check(target >= len(roles) and target % len(roles) == 0, "simultaneous.size")
    users = [Participant(run, index) for index in range(target)]
    result.update(profile="expanded" if expanded else "simultaneous",
                  target_users=target, completed_rounds=0, scenarios={},
                  rotation=[role.__name__ for role in roles])
    configure(admin)
    _stage(run, users, result, "setup", lambda _: prepare, ramp=True)
    for field in ("owner", "cid", "project"):
        check(len({getattr(u, field) for u in users}) == target, "simultaneous.duplicate")
    check(len({u.client.session for u in users}) == target, "simultaneous.session")
    for i in range(len(roles)):
        if i in (0,2,4) and hasattr(run,'collect_backup'):
            from concurrent.futures import ThreadPoolExecutor
            def capture():
                time.sleep(3)
                run.collect_backup('active')
            with ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(capture)
                summary = _stage(run, users, result, f"round_{i}", lambda u: roles[(u.index + i) % len(roles)])
                future.result()
        else:
            summary = _stage(run, users, result, f"round_{i}", lambda u: roles[(u.index + i) % len(roles)])
        for role in roles:
            check(summary["timings"][role.__name__]["n"] == target // len(roles), "simultaneous.role")
        result["completed_rounds"] += 1
        admin.sample_database()
    _stage(run, users, result, "verify", lambda _: check_access)
    _stage(run, users, result, "reopen", lambda _: reopen)
    return users


def expand(admin, result):
    exercise(admin, result, expanded=True)
