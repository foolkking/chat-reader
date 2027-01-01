"""Separate, disposable multi-account measurement. No external HTTP or DB target."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import math
import os
from pathlib import Path
import secrets
import subprocess
import threading
import time
from urllib.parse import urlencode
from uuid import uuid4
from zipfile import ZipFile

from probe import Probe, database_client, delta
from run_matrix import case, check_host, docker_config, error_info, now, write
from truth import Reject, check, fields, loads, one, uid


TARGETS = {256: 5, 512: 100, 1024: 1000}
ROUNDS = 3
CONTROL_REVISION = "83f9c9ac2ac1b6d65b1f483c2060bc86977b0f0c"
CONTROL_TREE = "315e2502757dd138b0c00490a16080215dd276cb8d3b0c580b46693166136e67"


def distribution(samples):
    values = sorted(samples)
    if not values:
        return {"n": 0}
    return dict(n=len(values), max_s=values[-1],
                **{f"p{p}_s": values[math.ceil(len(values) * p / 100) - 1] for p in (50, 95, 99)})


class Stopped(Exception):
    """Another participant has already failed this scenario."""


class ScenarioFailed(Exception):
    """End this stage and retain its failure before testing an independent one."""


class Scenario:
    def __init__(self, run, name, users):
        self.run, self.name, self.users = run, name, users
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.timings = defaultdict(list)
        self.outcomes = Counter()
        self.failure = self.fatal = None
        self.active = self.peak = 0

    def observe(self, label, index, elapsed):
        with self.lock:
            self.timings[label].append(round(elapsed, 6))
        self.run.log("user_time", participant=index, operation=label, elapsed_s=round(elapsed, 6))

    def perform(self, user, operation, barrier):
        if barrier:
            barrier.wait(timeout=30)
        started = time.monotonic()
        outcome = "interrupted"
        try:
            if self.stop.is_set():
                return
            user.failed_operation = None
            operation(user, self)
            outcome = "completed"
            self.observe("journey", user.index, time.monotonic() - started)
        except Stopped:
            return
        except Exception as exc:
            self.stop.set()
            info = error_info(exc)
            if user.failed_operation:
                info["operation"] = user.failed_operation
            # Only explicit backpressure or an isolated transport timeout can
            # leave unrelated scenarios eligible. Never retry a mutation.
            recoverable = recoverable_error(exc)
            self.run.log("user_error", participant=user.index, recoverable=recoverable, **info)
            with self.lock:
                self.failure = self.failure or info
                if not recoverable:
                    self.fatal = self.fatal or exc
            outcome = "failed"
        finally:
            with self.lock:
                self.outcomes[outcome] += 1

    def execute(self, operation, *, ramp=False):
        n = len(self.users)
        # Provisioning is intentionally paced. All measured bursts begin from
        # a barrier, with one client per account outside the service cgroup.
        barrier = None if ramp else threading.Barrier(n)
        with ThreadPoolExecutor(max_workers=1 if ramp else n) as pool:
            try:
                futures = [pool.submit(self.perform, u, operation, barrier) for u in self.users]
                for future in futures:
                    future.result()
            except BaseException:
                self.stop.set()
                if barrier:
                    barrier.abort()
                raise
        return dict(target=n, ramp=ramp, peak_inflight=self.peak, outcomes=dict(self.outcomes),
                    first_error=self.failure, timings={k: distribution(v) for k, v in self.timings.items()})


def recoverable_error(exc):
    return isinstance(exc, TimeoutError) or (
        isinstance(exc, Reject) and exc.code.startswith(("http_429_", "http_503_")))


class Participant:
    def __init__(self, run, index):
        self.index = index
        self.email = f"reader{index}@matrix.invalid"
        self.client = Probe(run, secrets.token_urlsafe(24))
        self.marker = f"workload{index:06d}"
        self.bodies = [self.marker + " question", self.marker + " answer"]

    def call(self, scenario, label, route, method="GET", *, raw=False, timeout=60, **kwargs):
        if scenario.stop.is_set():
            raise Stopped()
        with scenario.lock:
            scenario.active += 1
            scenario.peak = max(scenario.peak, scenario.active)
        start = time.monotonic()
        try:
            with self.client.request(route, method, timeout=timeout, **kwargs) as response:
                data = response.read()
        except Exception:
            # The operation label is a fixed workload name. Never log a URL,
            # request body, exception text or user-specific identifier.
            self.failed_operation = label
            raise
        finally:
            with scenario.lock:
                scenario.active -= 1
        scenario.observe(label, self.index, time.monotonic() - start)
        return data if raw else loads(data)

    def setup(self, s):
        password = self.client.password
        row = self.call(s, "register", "/api/auth/register", "POST", status=201,
                        data=dict(email=self.email, password=password, confirm_password=password))
        check(row["authenticated"] and row["role"] == "USER" and self.client.session, "register")
        self.owner = str(uid(row["user_id"]))
        created = self.call(s, "create", "/api/conversations", "POST", status=201,
                            data=dict(title=f"Synthetic {self.index}", messages=[
                                dict(role=role, content_markdown=body)
                                for role, body in zip(("user", "assistant"), self.bodies)]))
        self.cid = str(uid(created["conversation"]["id"]))
        self.route = "/api/conversations/" + self.cid
        self.ids = [str(uid(m["id"])) for m in created["messages"]]
        check(len(set(self.ids)) == len(self.ids) == 2, "create.messages")

    def session(self, s):
        fields(self.call(s, "session", "/api/auth/session"), dict(authenticated=True, user_id=self.owner), "owner")
        other = s.users[(self.index + 1) % len(s.users)]
        self.call(s, "foreign_denied", other.route, status=404)

    def verify_messages(self, messages):
        check([m["id"] for m in messages] == self.ids, "message.order")
        check([m["current_version"]["display_text"] for m in messages] == self.bodies, "message.content")

    def mixed(self, s):
        for step in range(ROUNDS):
            turn = self.call(s, "reader", self.route + "/reader-turn")
            self.verify_messages(turn["items"])
            query = urlencode(dict(q=self.marker, conversation_id=self.cid, document_type="message",
                                   reader_find="true"))
            hits = self.call(s, "search", "/api/search?" + query)["items"]
            check(len(hits) == 2 and {h["message_id"] for h in hits} == set(self.ids)
                  and all(h["conversation_id"] == self.cid for h in hits), "search.results")
            pos = dict(message_id=self.ids[step % 2], block_index=0, scroll_offset=step + 1, anchor_data={})
            route = self.route + "/reading-position"
            saved = self.call(s, "save", route, "PUT", data=pos)
            fields(self.call(s, "readback", route)["position"],
                   dict(**pos, conversation_id=self.cid, revision=saved["revision"]), "position")
            content = self.call(s, "markdown", self.route + "/exports/markdown", raw=True)
            check(all(body.encode() in content for body in self.bodies), "export.content")

    def login(self, s):
        self.client.session = None
        self._password_once(s, 60)

    def admission(self, s):
        self.client.session = None
        started = time.monotonic()
        place = None
        while True:
            remaining = 360 - (time.monotonic() - started)
            check(remaining > 0, "admission.deadline")
            row = self.call(s, "admission_poll", "/api/auth/login/admission", "POST",
                            headers={"X-Login-Place": place} if place else {}, timeout=min(10, remaining))
            check(not self.client.session and time.monotonic() - started < 360, "admission.session_or_timeout")
            if row == {"ready": True}:
                break
            check(row.get("ready") is False and isinstance(row.get("place"), str) and len(row["place"]) == 32
                  and (not place or row["place"] == place) and type(row.get("wait_ms")) is int
                  and 400 <= row["wait_ms"] <= 20000, "admission.invalid")
            place = row["place"]
            if s.stop.wait(min(row["wait_ms"] / 1000, remaining)):
                raise Stopped()
        s.observe("admission_wait", self.index, time.monotonic() - started)
        self._password_once(s, 10)

    def _password_once(self, s, timeout):
        row = self.call(s, "login", "/api/auth/login", "POST",
                        data=dict(email=self.email, password=self.client.password), timeout=timeout)
        check(self.client.session and row["authenticated"] and row["user_id"] == self.owner, "login.identity")
        fields(self.call(s, "login_session", "/api/auth/session", timeout=timeout),
               dict(authenticated=True, user_id=self.owner), "login.session")

    def submit(self, s):
        self.submitted = time.monotonic()
        row = self.call(s, "submit", "/api/offline/packages", "POST", status=202,
                        data=dict(scope="conversation", conversation_id=self.cid,
                                  include_assets="all", known_revisions={}),
                        headers={"Idempotency-Key": str(uuid4())})
        self.job = str(uid(row["job_id"]))
        self.package = "/api/offline/packages/" + str(uid(row["package_id"]))

    def download(self, s):
        task = self.call(s, "task", "/api/tasks/" + self.job)
        check(task["status"] == "committed", "offline.terminal")
        for label, a, b in (("queue", "queued_at", "started_at"), ("execution", "started_at", "completed_at")):
            elapsed = delta(task[a], task[b])
            check(elapsed is not None and elapsed >= 0, "offline.clock")
            s.observe(label, self.index, elapsed)
        meta = self.call(s, "package", self.package)
        fields(meta, dict(scope="conversation", scope_id=self.cid, job_id=self.job, conversation_count=1),
               "offline.owner")
        data = self.call(s, "download", self.package + "/download", raw=True)
        check(len(data) == meta["byte_size"] and hashlib.sha256(data).hexdigest() == meta["sha256"], "offline.hash")
        with ZipFile(BytesIO(data)) as archive:
            conversation = one(loads(archive.read("package.json"))["conversations"], "offline.count")
            check(conversation["id"] == self.cid, "offline.identity")
            self.verify_messages(conversation["messages"])
        s.observe("submit_to_verified", self.index, time.monotonic() - self.submitted)


def collect_packages(s):
    """One read-only progress probe per interval, not N task polls each second."""
    cmd, env = database_client(s.run.work)
    pending = {u.job: u for u in s.users}
    check(len(pending) == len(s.users), "offline.duplicate")
    query = """SELECT id, status, phase, progress, attempt_count FROM background_jobs
               WHERE job_type='offline_package'"""
    last_progress = time.monotonic()
    previous = {}
    while pending:
        s.run.guard()
        rows = subprocess.check_output([*cmd, "-c", "BEGIN READ ONLY", "-c", query, "-c", "COMMIT"],
                                       text=True, env=env, stderr=subprocess.DEVNULL, timeout=8)
        for row in rows.splitlines():
            job, status, phase, progress, attempts = row.split("|")
            if job not in pending:
                continue
            check(status in ("queued", "processing", "committed"), "offline.job_failed")
            check(phase not in ("resource_paused", "waiting_resources") and int(attempts) <= 1,
                  "offline.resource_retry")
            if int(progress) > previous.get(job, -1):
                previous[job] = int(progress)
                last_progress = time.monotonic()
            if status == "committed":
                user = pending.pop(job)
                user.download(s)
                last_progress = time.monotonic()
                s.run.log("package_verified", participant=user.index, remaining=len(pending))
        if pending:
            check(time.monotonic() - last_progress < 60, "offline.no_progress")
            time.sleep(1)


def check_recovery(admin, failed):
    # A cheap liveness endpoint can return 200 even when all DB connections
    # are blocked. Require an authenticated round trip before the next burst.
    with admin.run.stage("recovery_after_" + failed):
        row = admin.get("/api/auth/session", timeout=4)
        check(row.get("authenticated") is True and row.get("role") == "ADMIN", "admin.unavailable")


def exercise(admin, result, *, admission=False):
    run = admin.run
    target = TARGETS[run.tier]
    users = [Participant(run, i) for i in range(target)]
    result.update(target_users=target, mixed_rounds=ROUNDS, scenarios={})
    scenarios = result["scenarios"]
    with run.stage("administrator"):
        auth = admin.get("/api/auth/login", "POST", data=dict(
            email="matrix@matrix.invalid", password=admin.password))
        check(auth["authenticated"] and admin.session, "admin.login")
        config = admin.get("/api/admin/access/registration", "PUT", data=dict(
            mode="OPEN", require_admin_approval=False, email_verification_enabled=False, password_reset_enabled=True))
        check(config["registration_mode"] == "OPEN", "registration")

        if admission:
            check(admin.get("/api/auth/setup/status").get("login_admission") is True, "admission.unavailable")
    login_stage = "admission" if admission else "login"
    for name in ("setup", "session", "mixed", "submit", login_stage):
        scenario = Scenario(run, name, users)
        try:
            with run.stage(name):
                summary = scenarios[name] = scenario.execute(getattr(Participant, name), ramp=name == "setup")
                run.log("scenario", **summary)
                if scenario.fatal:
                    raise scenario.fatal
                if summary["first_error"]:
                    # The controlled cohort and its private data are prerequisites.
                    if name == "setup":
                        raise Reject("setup.incomplete")
                    raise ScenarioFailed()
                check(summary["outcomes"] == {"completed": target}, "incomplete.cohort")
                if name == "setup":
                    for attr in ("owner", "cid"):
                        check(len({getattr(u, attr) for u in users}) == target, "setup.duplicate")
                    check(len({u.client.session for u in users}) == target, "session.duplicate")
            if name == "submit":
                with run.stage("offline_readback"):
                    try:
                        collect_packages(scenario)
                    finally:
                        summary["timings"] = {k: distribution(v) for k, v in scenario.timings.items()}
                    check(summary["timings"]["submit_to_verified"]["n"] == target, "offline.incomplete")
        except ScenarioFailed:
            if name != login_stage:
                check_recovery(admin, name)
            continue
        except Exception as exc:
            if name != "submit" or not recoverable_error(exc):
                raise
            scenarios[name]["first_error"] = error_info(exc)
            run.log("readback_error", **scenarios[name]["first_error"])
            check_recovery(admin, name)
            continue
        admin.sample_database()
    check(all(not row["first_error"] for row in scenarios.values()), "scenario.failed")


def paired_control(root, output, storage, source, receipt, workload):
    """Run the same driver on the pinned service in an independent, disposable stack."""
    from peer_operations import exercise as peers
    from simultaneous import exercise as burst

    profile = receipt["profile"]
    check(receipt["tier"] == 512 and profile in ("peers", "simultaneous")
          and workload is (peers if profile == "peers" else burst)
          and os.environ.get("MATRIX_COMPACT_WEB") == "1"
          and os.environ.get("MATRIX_PRELOAD") != "1" and os.environ.get("MATRIX_COMPACT_BURST") != "1"
          and os.environ.get("GITHUB_EVENT_NAME") == "push"
          and os.environ.get("GITHUB_REF", "").startswith("refs/heads/codex/core-burst-512-pair-"),
          "invalid_paired_profile")
    control = source / ".burst-control"
    check(not control.is_symlink() and control.is_dir() and (control / ".git").is_dir()
          and subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=control, text=True,
                                      timeout=10).strip() == CONTROL_REVISION, "invalid_control_revision")
    directory = output / "control"
    directory.mkdir()
    # Keep the historical 4 GiB 'baseline' variant and its source pin separate.
    result = case(root, directory, storage, "candidate", control, CONTROL_REVISION, 512, CONTROL_TREE,
                  user_workload=workload, operations=True, operation_burst=profile == "simultaneous")
    receipt["control"] = {key: result.get(key) for key in ("revision", "tree_sha256", "status", "stage", "reason")}
    # A workload failure is evidence. A setup or isolation failure invalidates
    # the pair and must not lead to a second measurement in a dirty environment.
    check(result.get("revision") == CONTROL_REVISION and result.get("tree_sha256") == CONTROL_TREE
          and result.get("removed_own_container") and result.get("removed_workspace")
          and not result.get("cleanup_error") and result.get("stage_stats"), "invalid_control_measurement")


def main():
    root = check_host()
    tier = int(os.environ["TIER"])
    check(tier in TARGETS, "unsupported_tier")
    profile = os.environ.get("MATRIX_PROFILE", "users")
    check(profile in ("operations", "users", "peers", "admission", "cohorts", "simultaneous", "expanded"),
          "unsupported_profile")
    output = root / f"reader-{profile}-{tier}"
    output.mkdir(mode=0o700)
    source = Path(os.environ["GITHUB_WORKSPACE"]).resolve(strict=True)
    sha = os.environ["GITHUB_SHA"]
    receipt = dict(start=now(), source=sha, run=os.environ["GITHUB_RUN_ID"],
                   attempt=os.environ["GITHUB_RUN_ATTEMPT"], tier=tier, profile=profile)
    if profile == "operations":
        from operations import exercise as workload
    elif profile == "peers":
        from peer_operations import exercise as workload
    elif profile == "cohorts":
        from peer_operations import exercise_cohorts as workload
    elif profile in ("simultaneous", "expanded"):
        from simultaneous import EXPANDED, exercise as simultaneous, expand
        targets = EXPANDED if profile == "expanded" else TARGETS
        check(tier in targets, "simultaneous.tier")
        receipt["target_users"] = targets[tier]
        workload = expand if profile == "expanded" else simultaneous
    else:
        from functools import partial
        receipt["target_users"] = TARGETS[tier]
        workload = partial(exercise, admission=True) if profile == "admission" else exercise
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        if soft < 2048:
            resource.setrlimit(resource.RLIMIT_NOFILE, (2048, hard))
        docker = receipt["docker"] = docker_config()
        storage = {"runner": root, "docker": Path(docker["DockerRootDir"])}
        experiment = os.environ.get("GITHUB_REF", "").startswith("refs/heads/codex/core-burst-512-byte-")
        if os.environ.get("MATRIX_PAIRED") == "1":
            paired_control(root, output, storage, source, receipt, workload)
        if experiment:
            check(profile == "simultaneous" and tier == 512 and os.environ.get("MATRIX_PAIRED") == "0", "experiment_scope")
            reverse = "-reverse-" in os.environ["GITHUB_REF"]
            os.environ["READER_PYC"] = "checked" if reverse else "off"
            directory = output / "control"
            directory.mkdir(mode=0o700)
            first = case(root, directory, storage, "candidate", source, sha, tier, None,
                         user_workload=workload, operation_burst=True, operations=True)
            receipt["control"] = {key: first.get(key) for key in ("revision", "tree_sha256", "status", "stage", "reason", "pyc")}
            check(first.get("removed_own_container") and first.get("removed_workspace") and first.get("stage_stats")
                  and not first.get("cleanup_error") and first["revision"] == sha, "control_integrity")
            os.environ["READER_PYC"] = "off" if reverse else "checked"
        result = case(root, output, storage, "candidate", source, sha, tier, None,
                      user_workload=workload,
                      operation_burst=profile in ("simultaneous", "expanded"),
                      operations=profile in ("operations", "peers", "cohorts", "simultaneous", "expanded"))
        if experiment:
            check(result["revision"] == sha and result["tree_sha256"] == first["tree_sha256"]
                  and {result["pyc"], first["pyc"]} == {"off", "checked"}, "comparison_integrity")
        receipt["status"] = result["status"]
        if "control" in receipt:
            receipt["candidate_status"] = result["status"]
            if receipt["control"]["status"] != "passed":
                receipt["status"] = "failed"
        return int(receipt["status"] != "passed")
    finally:
        write(output / "run.json", dict(receipt, end=now()))


if __name__ == "__main__":
    raise SystemExit(main())
