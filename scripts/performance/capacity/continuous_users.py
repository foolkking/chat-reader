"""Continue a verified five-role run with independent, uninterrupted journeys."""
from dataclasses import dataclass
import time

from operations import CAPACITY, CLIENT, CONVERSATIONS, EXT, create, pair, raw, window
from peer_operations import PAYLOAD, expected_bytes
from probe import request_observer
from queue_snapshot import drain
from run_users import TARGETS
from simultaneous import Activity, _stage, logout_and_replay, rotation
from truth import check, fields, uid


@dataclass(frozen=True, repr=False)
class Cycle:
    # No client, session, pending request or mutable participant in the history.
    conversations: dict
    message_bytes: int
    project: str
    imports: tuple
    asset: str
    append_url: str
    import_url: str

    @classmethod
    def capture(cls, user):
        expected = {
            user.cid: user.bodies.copy(), user.source: user.suffix.copy(),
            user.target: user.original + user.suffix, user.imported: user.import_text.copy(),
            user.captured: user.plugin_text.copy(),
        }
        check(len(expected) == 5, "continued.duplicate")
        return cls(expected, expected_bytes(user), user.project, (user.imported, user.captured),
                   user.asset, user.append_url, user.import_url)


def restart(user, scenario):
    user.admission(scenario)
    user.history = [Cycle.capture(user)]
    user.device, user.headers, user.project = pair(user.client, user.owner, continued=True)


def refresh(user):
    """Rotate between operations. Never replay a mutation after an error."""
    device = user.device
    if time.monotonic() < device.refresh_at:
        return
    grant = device.get(EXT + "/token", "POST", headers={"Origin": user.headers["Origin"]},
                       data=dict(client=CLIENT, refresh=device.refresh_token))
    check(not device.session and grant["user_id"] == user.owner, "continued.identity")
    device.refresh_token = grant["refresh_token"]
    device.refresh_at = time.monotonic() + 420
    user.headers["Authorization"] = "Bearer " + grant["access_token"]


def new_content(user, cycle):
    user.marker = f"continuation{user.index:06d}run{cycle:04d}"
    user.bodies = [user.marker + " question", user.marker + " answer"]
    user.original = user.bodies.copy()
    user.suffix = [user.marker + " more", user.marker + " done"]
    user.cid = create(user.client, "Synthetic", user.original)
    user.route = CONVERSATIONS + "/" + user.cid
    user.ids = [str(uid(m["id"])) for m in window(user.client, user.cid, user.original)]
    user.source = create(user.client, "Source", user.suffix)
    user.target = create(user.client, "Target", user.original)


def nonstop(user, scenario, roles, loops):
    # No barrier between roles or cycles. Retain the outer request observer
    # for setup and restore it even when a role times out or is cancelled.
    for cycle in range(loops):
        user.failed_operation = "new_private_content"
        cycle_start = time.monotonic()
        new_content(user, cycle)
        for offset in range(len(roles)):
            action = roles[(user.index + cycle + offset) % len(roles)]
            user.failed_operation = action.__name__
            started = time.monotonic()
            token = request_observer.set(Activity(scenario, user.index, user.failed_operation))
            try:
                refresh(user)
                action(user, scenario)
                scenario.observe(action.__name__, user.index, time.monotonic() - started)
            finally:
                request_observer.reset(token)
        user.history.append(Cycle.capture(user))
        scenario.run.log("cycle_complete", participant=user.index, cycle=cycle,
                         elapsed_s=round(time.monotonic() - cycle_start, 6))


def recheck(user, scenario):
    user.session(scenario)
    client = user.client
    expected = {cid for cycle in user.history for cid in cycle.conversations}
    library = client.get(CONVERSATIONS)
    check(len(expected) == len(library) == 5 * len(user.history)
          and {row["id"] for row in library} == expected, "continued.library")
    for cycle in user.history:
        for cid, texts in cycle.conversations.items():
            window(client, cid, texts)
        for cid in cycle.imports:
            fields(client.get(f"{CONVERSATIONS}/{cid}"), dict(project_id=cycle.project), "continued.project")
        check(raw(client, f"/api/attachments/{cycle.asset}/content") == PAYLOAD, "continued.asset")

    other = scenario.users[(user.index + 1) % len(scenario.users)]
    raw(client, other.route + "/reading-position", "PUT", status=404,
        data=dict(message_id=other.ids[0], block_index=0, scroll_offset=1, anchor_data={}))
    for cycle in other.history:
        for url in (cycle.append_url, cycle.import_url, f"/api/attachments/{cycle.asset}/content"):
            raw(client, url, status=404)
    refresh(user)
    raw(user.device, other.plugin_url, headers=user.headers, status=404)
    messages = sum(cycle.message_bytes for cycle in user.history)
    used = messages + len(PAYLOAD)  # Same attachment in every cycle, counted once per account.
    usage = client.get("/api/me/storage")
    fields(usage["breakdown"], dict(messages=messages, attachments=len(PAYLOAD)), "continued.breakdown")
    fields(usage, dict(used_bytes=used, limit_bytes=CAPACITY, available_bytes=CAPACITY - used), "continued.total")
    raw(user.device, EXT + "/device", "DELETE", headers=user.headers, status=204)
    raw(user.device, EXT + "/catalog", headers=user.headers, status=401)
    logout_and_replay(user)


def exercise(run, users, result):
    roles = rotation()
    check(result["completed_rounds"] == len(roles) == 5 and result["target_users"] == len(users) == TARGETS[run.tier]
          and result["queue_drain"]["samples"] > 0, "continued.precondition")
    loops = {256: 6, 512: 2, 1024: 2}[run.tier]
    extra = result["continued"] = dict(scenarios={}, accounts=len(users), loops=loops)
    _stage(run, users, extra, "reauthorize", lambda _: restart)

    def rotate(user, scenario):
        nonstop(user, scenario, roles, loops)
        check(len(user.history) == loops + 1, "continued.cycles")

    row = _stage(run, users, extra, "continuous", lambda _: rotate)
    for role in roles:
        check(row["timings"][role.__name__]["n"] == loops * len(users), "continued.roles")
    _stage(run, users, extra, "recheck", lambda _: recheck)
    # The drain counts tasks per kind. Do not inflate the original user count.
    expected = dict(target_users=(loops + 1) * len(users))
    extra["expected_tasks_per_kind"] = expected["target_users"]
    with run.stage("continued_drain"):
        try:
            drain(run, expected)
        finally:
            extra["queue_drain"] = expected.get("queue_drain")
