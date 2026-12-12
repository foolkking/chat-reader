"""Release gate; *only* the separately marked, disposable nested Docker host.

Faults are external: stop the CLI parent while its real adapter owns the lock.
No fault flags, test keys, test hosts or reduced admission thresholds in the updater.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import importlib.util
import json
import os
import re
from pathlib import Path
import secrets
import signal
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request

from rehearsal_process import adapter_child, adapter_idle, request_sent


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    out = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(out)
    return out


m = load("update-lab")
ROOT, ETC, LAB, LIB = m.ROOT, m.ETC, m.LAB, m.LIB
SITE, HOST, STATE = LAB / "nginx.conf", ETC / "host.json", ROOT / "state.json"
COMPOSE = m.DIST / "docker-compose.production.yml"
ALIAS = "https://reader-alias.test:" + str(m.PORT)
NEXT_ALIAS = "https://reader-next.test:" + str(m.PORT)
ORIGINS = (m.ORIGIN, ALIAS)
INCLUDES = [LAB / "attachment.conf", LAB / "admin.conf"]
GATE = m.PUBLIC / "maintenance"


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def disposable():
    check(
        os.geteuid() == 0
        and Path("/.dockerenv").is_file()
        and (LAB / "dedicated-engine").read_text() == "disposable-nested-engine"
        and m.REPO == "fixture/chat-reader"
        and m.ORIGIN == "https://localhost:32481",
        "isolated configuration lab required",
    )


def site(name, api, web):
    return f"""server {{
  listen {socket.gethostbyname(socket.gethostname())}:443 ssl;
  listen 127.0.0.1:{m.PORT} ssl;
  server_name {name};
  ssl_certificate /lab/cert.pem;
  ssl_certificate_key /lab/tls.key;
  include {LIB}/nginx.conf;
  include {INCLUDES[0]};
  include {INCLUDES[1]};
  location /api/ {{proxy_http_version 1.1; proxy_request_buffering off; proxy_pass http://{api}; proxy_set_header Host $http_host;}}
  location / {{proxy_pass http://{web}; proxy_set_header Host $http_host;}}
}}
"""


def fixture(api, web, case=""):
    disposable()
    check(
        not HOST.exists() and not STATE.exists() and not (LAB / "reader-alias.vhost").exists(),
        "already enrolled",
    )
    check(api == "127.0.0.1:18000" and web == "127.0.0.1:13000", "nested Docker endpoints")
    legacy_line = b"      PUBLIC_WEB_ORIGIN_ALIASES: ${PUBLIC_WEB_ORIGIN_ALIASES:-}\n"
    check(
        case
        in {
            "complete",
            "ingress",
            "backup-full",
            "compose",
            "pointers",
            "partial-pointers",
            "role-health",
            "rotation",
        },
        "unknown configuration fixture",
    )
    # docker cp can retain the checkout UID. Rewriting that inode would leave
    # the runner, not the lab operator, owning the enrolled configuration.
    src = COMPOSE.lstat()
    check(stat.S_ISREG(src.st_mode) and src.st_nlink == 1 and COMPOSE.resolve() == COMPOSE, "ordinary lab Compose required")
    before = COMPOSE.read_bytes()
    check(before.count(legacy_line) == 1, "cannot model legacy Compose")
    staged = COMPOSE.with_name("operator-compose.new")
    replacement = (
        b'      PUBLIC_WEB_ORIGIN_ALIASES: "' + ALIAS.encode("ascii") + b'"\n' if case == "rotation" else b""
    )
    with staged.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        s = os.fstat(f.fileno())
        check(s.st_uid == s.st_gid == 0, "lab operator must own the legacy Compose")
        f.write(before.replace(legacy_line, replacement))
    os.replace(staged, COMPOSE)
    for i, path in enumerate(INCLUDES):
        path.write_text("location = /fixture-check-" + str(i) + " { return 404; }\n")
    SITE.write_text(site("localhost", api, web))
    (LAB / "reader-alias.vhost").write_text(site("reader-alias.test", api, web))
    Path("/etc/nginx/nginx.conf").write_text(
        "user nobody; worker_processes 1; pid /lab/nginx.pid; error_log /lab/nginx-error.log;\n"
        "events {worker_connections 128;} http {access_log off; client_body_temp_path /lab/nginx-client-body; "
        "proxy_temp_path /lab/nginx-proxy-temp; include /lab/nginx.conf;}\n"
    )
    with Path("/etc/hosts").open("a") as f:
        f.write("\n127.0.0.1 reader-alias.test\n127.0.0.1 reader-next.test\n")


def state():
    return json.loads(STATE.read_bytes())


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def private(path, data):
    check(path.parent == ETC and not path.exists(), "fixed new approval material only")
    with path.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)


def command(op, expect=True):
    p = subprocess.run(
        [str(LIB / "updater"), op],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=1800,
    )
    if (p.returncode == 0) != expect:
        for line in p.stderr.splitlines():
            if re.fullmatch(rb"adapter refused [a-z-]{1,40} at (host|gateway_config)\.py:[0-9]+", line):
                print(line.decode("ascii"), flush=True)
    check((p.returncode == 0) == expect, op + " unexpected outcome: " + str(p.returncode))
    return p.stdout


def wait_for(test, message, seconds=300):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if test():
            return
        time.sleep(0.025)
    raise RuntimeError(message)


def pause_parent(cli, operation):
    # Only this Popen's child, matched by its complete executable argv.
    p = subprocess.Popen(
        [str(LIB / "updater"), cli],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    wanted = [b"/usr/bin/python3", b"-I", os.fsencode(LIB / "host.py"), operation.encode(), b""]

    def hold():
        check(p.poll() is None, cli + " exited before " + operation)
        child = adapter_child(p.pid, wanted)
        if child is None or not request_sent(p.pid, child):
            return False
        os.kill(p.pid, signal.SIGSTOP)  # only the Popen we own, never a discovered child
        return True

    wait_for(hold, "did not observe actual adapter " + operation, 1200)
    return p


def kill_held(p):
    os.kill(p.pid, signal.SIGKILL)
    check(p.wait(timeout=20) == -signal.SIGKILL, "CLI kill not observed")
    # Observing a host/pointer rename does not mean the orphan has finished
    # post-write verification. A refusal below must be a journal refusal, not
    # the incidental EWOULDBLOCK of the preceding adapter operation.
    wait_for(lambda: adapter_idle(ROOT / "adapter.lock"), "orphan adapter still holds its lock")


def status(origin, path, data=None, source=None):
    headers = {"Origin": source or origin, "Content-Type": "application/json"}
    req = urllib.request.Request(origin + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        with e:
            return e.code


def both_fenced():
    for origin in ORIGINS:
        for path in (
            "/api/imports/preview",
            "/api/conversations/00000000-0000-0000-0000-000000000000/append-imports",
        ):
            check(status(origin, path, b"{}") == 503, "write ingress not fenced")
        check(status(origin, "/__updates/status") == 404, "ungated progress exposed")


@contextmanager
def running_control(n, agent):
    ctl = subprocess.Popen(
        [str(LIB / "updater"), "control"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:

        def ready():
            check(ctl.poll() is None, "control exited")
            code, result = n.request(agent, "/api/admin/updates")
            return code == 200 and result.get("revision") == state()["Current"]["archive_sha256"]

        wait_for(ready, "local command service unavailable", 40)
        yield
    finally:
        ctl.terminate()
        ctl.wait(timeout=15)


def issue_ticket(n, agent, job):
    with running_control(n, agent):
        check(n.request(agent, "/api/admin/updates/ticket", {"id": job})[0] == 200, "existing admin ticket")


def archive_cached_incumbent(n, agent, baseline):
    disposable()
    cmd = "archive-current-candidate"
    permit = ETC / "candidate-archive-approval.json"
    signed = m.sha(ETC / "configuration-current.json")

    def approval(data):
        return json.dumps({
            "version": 1, "state_sha256": digest(data), "current_manifest_sha256": signed,
            "expires": int(time.time()) + 3600,
        }).encode()

    def discover():
        with running_control(n, agent):
            check(n.request(agent, "/api/admin/updates/check", {})[0] == 200, "signed feed check failed")
        return STATE.read_bytes()

    genuine = discover()
    check(state()["Candidate"]["Release"]["version"] == "v1.1.0", "newer release was not cached")
    private(permit, approval(genuine))
    command(cmd, False)
    check(STATE.read_bytes() == genuine and not list(ROOT.glob("candidate-*")), "newer candidate changed")
    # Swap only the two signed, synthetic feeds; no direct journal writes.
    save = LAB / "future-feed-for-archive"
    n.switch_feed(LAB / "initial", save)
    try:
        duplicate = discover()
    finally:
        n.switch_feed(save, LAB / "initial")
    check(state()["Candidate"]["Release"] == state()["Current"], "incumbent cache not reproduced")
    command("audit-configuration", False)
    command(cmd, False)  # permission still binds the previous observation
    permit.write_bytes(approval(duplicate))
    for name in ("coordinator.lock", "adapter.lock"):
        with (ROOT / name).open("a") as held:
            fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            command(cmd, False)
    sig = ETC / "configuration-current.json.sig"
    signature = sig.read_bytes()
    sig.write_bytes(b"invalid")
    try:
        command(cmd, False)
    finally:
        sig.write_bytes(signature)
    check(STATE.read_bytes() == duplicate and not list(ROOT.glob("candidate-*")), "refusal changed journal")
    command(cmd)
    saved = ROOT / ("candidate-" + digest(duplicate) + ".before.json")
    done = ROOT / ("candidate-" + digest(duplicate) + ".done")
    check(saved.read_bytes() == duplicate and done.read_text() == digest(baseline), "incomplete archive")
    check(saved.stat().st_mode & 0o777 == 0o600 and STATE.read_bytes() == baseline, "changed unrelated state")
    command(cmd)  # already committed: evidence and new state must still match
    check(saved.read_bytes() == duplicate and STATE.read_bytes() == baseline, "invalid replay")
    # Model loss of the final receipt after the state rename. Neither the
    # sealed preimage nor the live state is rewritten during this recovery.
    held = done.with_suffix(".receipt-held-by-fixture")
    check(not held.exists(), "new private fault fixture required")
    done.rename(held)
    state_identity = (STATE.stat().st_ino, STATE.stat().st_mtime_ns)
    archive_identity = (saved.stat().st_ino, saved.stat().st_mtime_ns)
    command(cmd)
    check(
        done.read_bytes() == held.read_bytes()
        and state_identity == (STATE.stat().st_ino, STATE.stat().st_mtime_ns)
        and archive_identity == (saved.stat().st_ino, saved.stat().st_mtime_ns),
        "receipt recovery changed state or original evidence",
    )
    print("cache: signed newer release refused; exact incumbent archived with original bytes", flush=True)


def rotate_registered_gateway():
    """Exercise a real A→B TLS rebind and the exact host/state crash window."""
    old_state = STATE.read_bytes()
    previous_key = state()["GatewayAccepted"]
    check(re.fullmatch(r"[a-f0-9]{64}", previous_key), "missing accepted A binding")
    previous_record = ROOT / ("gateway-" + previous_key + ".json")
    previous_record_bytes = previous_record.read_bytes()
    old_host, old_site = HOST.read_bytes(), SITE.read_bytes()
    old_cfg = json.loads(old_host)
    binding = old_cfg["ingress_binding"]
    check(
        binding["alias"] == ALIAS
        and state().get("GatewayPending", "") == ""
        and binding["version"] == 1,
        "rotation fixture must start from the accepted legacy A registration",
    )
    target_includes = [LAB / "next-attachment.conf", LAB / "next-admin.conf"]
    for index, path in enumerate(target_includes):
        path.write_text("location = /fixture-next-check-" + str(index) + " { return 404; }\n")
    target_site = old_site.replace(b"reader-alias.test", b"reader-next.test")
    for old, new in zip(INCLUDES, target_includes):
        target_site = target_site.replace(os.fsencode(str(old)), os.fsencode(str(new)))
    check(
        target_site != old_site and target_site.count(b"reader-next.test") == 1,
        "invalid B site fixture",
    )
    approval = {
        "version": 1,
        "primary": m.ORIGIN,
        "alias": NEXT_ALIAS,
        "site": str(SITE),
        "enrolled_site_sha256": digest(old_site),
        "site_sha256": digest(target_site),
        "host_sha256": digest(old_host),
        "previous_approval_sha256": binding["approval_sha256"],
        "previous_fp": state()["Fingerprint"],
        "includes": [{"path": str(path), "sha256": m.sha(path)} for path in target_includes],
        "expires": int(time.time()) + 3600,
    }
    raw = json.dumps(approval, sort_keys=True).encode()
    approval_sha = digest(raw)
    private(
        ETC / ("gateway-rotation-" + approval_sha + "-before-host.json"),
        old_host,
    )
    private(
        ETC / ("gateway-rotation-" + approval_sha + "-before.conf"),
        old_site,
    )
    private(ETC / "gateway-rotation-approval.json", raw)

    # The operator installs B's reviewed TLS vhost first; the updater does not
    # write or reload Nginx. A remains only in the immutable preimage.
    SITE.write_bytes(target_site)
    m.run("nginx", "-t")
    m.run("nginx", "-s", "reload")

    def target_ready():
        try:
            return all(
                status(origin, path) == 200
                for origin in (m.ORIGIN, NEXT_ALIAS)
                for path in ("/login", "/api/health")
            )
        except OSError:
            return False

    wait_for(target_ready, "primary and replacement B TLS endpoints failed")
    proof = json.loads(command("audit-configuration"))
    check(
        proof["alias"] == NEXT_ALIAS
        and proof["before_fp"] == state()["Fingerprint"]
        and digest(HOST.read_bytes()) == proof["before_host"]
        and STATE.read_bytes() == old_state,
        "rotation audit changed host or journal",
    )
    p = pause_parent("accept-configuration", "gateway-rotate-accept")
    wait_for(lambda: digest(HOST.read_bytes()) == proof["after_host"], "B host CAS did not reach disk")
    kill_held(p)
    pending = state()
    check(
        pending["GatewayAccepted"] == previous_key
        and pending["GatewayPending"]
        and pending["Fingerprint"] == proof["before_fp"],
        "rotation did not retain A while pending",
    )
    command("control", False)
    command("accept-configuration")

    committed = state()
    expected = json.loads(old_state)
    expected.update(Fingerprint=proof["after_fp"], GatewayAccepted=committed["GatewayAccepted"])
    key = committed["GatewayAccepted"]
    new_record_path = ROOT / ("gateway-" + key + ".json")
    new_record_bytes = new_record_path.read_bytes()
    new_record = json.loads(new_record_bytes)
    new_binding = json.loads(HOST.read_bytes())["ingress_binding"]
    check(
        committed == expected
        and committed.get("GatewayPending", "") == ""
        and new_record["Previous"] == previous_key
        and new_record["Proof"]["alias"] == NEXT_ALIAS
        and new_binding["version"] == 2
        and new_binding["approval_sha256"] == approval_sha
        and new_binding["approval_file"]
        == str(ETC / ("gateway-approval-" + approval_sha + ".json"))
        and (ETC / ("gateway-approval-" + approval_sha + ".json")).read_bytes() == raw
        and previous_record.read_bytes() == previous_record_bytes
        and set(json.loads(HOST.read_bytes())["protected_files"]).isdisjoint(map(str, INCLUDES))
        and set(map(str, target_includes)) <= set(json.loads(HOST.read_bytes())["protected_files"])
        and SITE.read_bytes() == target_site,
        "B registration did not commit as a distinct immutable history record",
    )
    for path in (
        ETC / ("gateway-rotation-" + approval_sha + "-before-host.json"),
        ETC / ("gateway-rotation-" + approval_sha + "-before.conf"),
        ETC / ("gateway-approval-" + approval_sha + ".json"),
        new_record_path,
    ):
        info = path.lstat()
        check(info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o600, "private rotation record mode/owner")
    print(
        "gateway rotation: real primary+B TLS, immutable A/B history, killed after host CAS, exact state resume",
        flush=True,
    )
    return proof, target_site


def verify(case):
    global ORIGINS
    disposable()
    check(
        case
        in {
            "complete",
            "ingress",
            "backup-full",
            "compose",
            "pointers",
            "partial-pointers",
            "role-health",
            "rotation",
        },
        "unknown fault case",
    )
    check(
        state()["Current"]["version"] == "v1.0.0" and state()["Prepared"] is None and not GATE.exists(),
        "initial state",
    )
    oldhost, oldstate, oldsite, oldcompose = (
        HOST.read_bytes(),
        STATE.read_bytes(),
        SITE.read_bytes(),
        COMPOSE.read_bytes(),
    )
    original = m.snapshot()
    pg = original["postgres"]
    private(ETC / "gateway-before-host.json", oldhost)
    private(ETC / "gateway-before.conf", oldsite)
    newsite = oldsite + (LAB / "reader-alias.vhost").read_bytes()
    SITE.write_bytes(newsite)
    m.run("nginx", "-t")
    m.run("nginx", "-s", "reload")

    def ready():
        try:
            return all(status(o, "/login") == 200 and status(o, "/api/health") == 200 for o in ORIGINS)
        except OSError:
            return False

    wait_for(ready, "live TLS gateways failed")
    approval = {
        "version": 1,
        "primary": m.ORIGIN,
        "alias": ALIAS,
        "site": str(SITE),
        "enrolled_site_sha256": digest(oldsite),
        "site_sha256": digest(newsite),
        "host_sha256": digest(oldhost),
        "includes": [{"path": str(f), "sha256": m.sha(f)} for f in INCLUDES],
    }
    private(ETC / "gateway-approval.json", json.dumps(approval).encode())
    for name, directory in (("current", "initial"), ("target", "feed")):
        for suffix in ("", ".sig"):
            private(
                ETC / ("configuration-" + name + ".json" + suffix),
                (LAB / directory / ("update-v1.json" + suffix)).read_bytes(),
            )
    n = load("update-lab-negative")
    agent = n.browser()
    if case == "complete":
        n.login(agent, json.loads((LAB / "browser-login.json").read_bytes()))
        archive_cached_incumbent(n, agent, oldstate)
    if case == "rotation":
        check(
            status(ALIAS, "/api/auth/login", b"{}", ALIAS) == 422
            and status(ALIAS, "/api/auth/login", b"{}", NEXT_ALIAS) == 403,
            "rotation fixture must begin with A allowed and B denied by the application",
        )
    for name in ("coordinator.lock", "adapter.lock"):
        with (ROOT / name).open("a") as held:
            fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            command("audit-configuration", False)
    sig = ETC / "configuration-current.json.sig"
    original_sig = sig.read_bytes()
    sig.write_bytes(b"invalid")
    command("audit-configuration", False)
    sig.write_bytes(original_sig)
    if case == "complete":
        # Identical bytes owned by a non-root UID must still be rejected. This
        # fault is confined to the disposable fixture, before any admission.
        owned, unchanged_state = COMPOSE.lstat(), STATE.read_bytes()
        check(owned.st_uid == owned.st_gid == 0 and stat.S_IMODE(owned.st_mode) == 0o600, "enrolled lab Compose ownership")
        os.chown(COMPOSE, 65534, owned.st_gid)
        try:
            command("audit-configuration", False)
        finally:
            os.chown(COMPOSE, owned.st_uid, owned.st_gid)
        check(COMPOSE.read_bytes() == oldcompose and STATE.read_bytes() == unchanged_state, "ownership control changed Compose bytes or registration")
    ok = json.loads(command("audit-configuration"))
    check(STATE.read_bytes() == oldstate and HOST.read_bytes() == oldhost, "audit mutated state or host")
    p = pause_parent("accept-configuration", "gateway-accept")
    wait_for(lambda: m.sha(HOST) == ok["after_host"], "host CAS did not reach disk")
    kill_held(p)
    check(
        state()["GatewayPending"] and state()["Fingerprint"] == ok["before_fp"],
        "no durable cross-file intent",
    )
    command("control", False)
    command("accept-configuration")
    expected = json.loads(oldstate)
    committed = state()
    expected.update(Fingerprint=ok["after_fp"], GatewayAccepted=committed["GatewayAccepted"])
    check(
        committed == expected and SITE.read_bytes() == newsite,
        "registration replaced unrelated history or gateway",
    )
    print(
        "gateway: real dual TLS, both locks, signature refusal, killed between host and state, exact resume",
        flush=True,
    )

    active_alias = ALIAS
    if case == "rotation":
        ok, newsite = rotate_registered_gateway()
        active_alias = NEXT_ALIAS
        ORIGINS = (m.ORIGIN, NEXT_ALIAS)
        check(
            status(NEXT_ALIAS, "/api/auth/login", b"{}", NEXT_ALIAS) == 403
            and status(NEXT_ALIAS, "/api/auth/login", b"{}", ALIAS) == 422,
            "gateway A-to-B rotation must not silently change the application allow-list",
        )

    prepare, apply = secrets.token_hex(16), secrets.token_hex(16)
    auth = {
        "version": 1,
        "alias": active_alias,
        "from_alias": ALIAS if case == "rotation" else "",
        "current_manifest_sha256": m.sha(ETC / "configuration-current.json"),
        "target_manifest_sha256": m.sha(ETC / "configuration-target.json"),
        "prepare_id": prepare,
        "apply_id": apply,
        "expires": int(time.time()) + 3600,
    }
    private(ETC / "alias-authorization.json", json.dumps(auth).encode())
    if case != "complete":
        n.login(agent, json.loads((LAB / "browser-login.json").read_bytes()))
    if case == "partial-pointers":
        # Final rename of a new rollback pointer consumes the last free inode.
        # The next atomic replacement of current must get ENOSPC. Underlying
        # pointer bytes remain intact beneath this test-only tmpfs.
        check({p.name for p in m.PTR.iterdir()} == {"current-images.env"}, "fresh fixture pointer directory")
        current = (m.PTR / "current-images.env").read_bytes()
        m.run("mount", "-t", "tmpfs", "-o", "size=1m,nr_inodes=32,mode=0700", "none", m.PTR)
        (m.PTR / "current-images.env").write_bytes(current)
        for i in range(32):
            if os.statvfs(m.PTR).f_favail == 1:
                break
            (m.PTR / ("fault-inode-" + str(i))).touch(exist_ok=False)
        check(os.statvfs(m.PTR).f_favail == 1, "cannot establish exact pointer write failure")
    if case == "backup-full":
        dest = LAB / "backups"
        check(not any(dest.iterdir()), "fresh fault-only backup volume required")
        m.run("mount", "-t", "tmpfs", "-o", "size=16g,mode=0700", "none", dest)
    sentinel = LAB / "backups" / "preserve-fixture"
    sentinel.write_bytes(b"preserve")
    command("prepare-configuration", False)  # no ticket
    issue_ticket(n, agent, prepare)
    command("prepare-configuration")
    check(
        state()["Prepared"]["Plan"]["mode"] == "full"
        and COMPOSE.read_bytes() == oldcompose
        and not GATE.exists(),
        "preparation changed running configuration",
    )
    issue_ticket(n, agent, apply)
    job = ROOT / "jobs" / apply
    if case == "complete":
        command("apply-configuration")
    elif case in ("partial-pointers", "role-health"):
        command("apply-configuration", False)
        check(
            state()["Job"]["phase"] == "recovery_required" and (job / "candidate-started").exists(),
            "did not reach real candidate switch",
        )
        if case == "partial-pointers":
            check(
                (job / "alias-health-fp").is_file()
                and os.statvfs(m.PTR).f_favail == 0
                and (m.PTR / "current-images.env").read_bytes()
                == (m.PTR / "rollback-images.env").read_bytes(),
                "not the expected half-persisted pair",
            )
        else:
            check(
                not (job / "health-receipt").exists() and not (m.PTR / "rollback-images.env").exists(),
                "unhealthy web role advanced commit",
            )
        command("recover-configuration", False)
    elif case in ("ingress", "backup-full"):
        p = pause_parent("apply-configuration", "alias-preflight")
        wait_for(lambda: (job / "alias-preflight").is_file(), "preflight failure")
        if case == "ingress":
            hosts = Path("/etc/hosts")
            content = hosts.read_bytes()
            check(content.count(b"127.0.0.1 reader-alias.test") == 1, "synthetic alias")
            hosts.write_bytes(content.replace(b"127.0.0.1 reader-alias.test", b"127.0.0.3 reader-alias.test"))
        else:
            # Real ENOSPC after the normal retained-image admission; never fill a host disk.
            m.run("mount", "-t", "tmpfs", "-o", "remount,size=12k", "none", LAB / "backups")
        os.kill(p.pid, signal.SIGCONT)
        check(p.wait(timeout=600) != 0, "fault did not refuse")
        if case == "ingress":
            hosts.write_bytes(content)
            check(not (job / "backup").exists(), "unreachable origin was ignored before drain")
            check(
                m.run("docker", "inspect", "-f", "{{.State.Running}}", "updatefixture-api-1").strip()
                == b"true",
                "old writers stopped",
            )
        check(
            not (job / "alias-intent").exists() and COMPOSE.read_bytes() == oldcompose,
            "applied configuration after refusal",
        )
    else:
        op = "alias-configure" if case == "compose" else "alias-commit"
        p = pause_parent("apply-configuration", op)
        target = state()["Candidate"]["Release"]["revision"]
        wait_for(
            lambda: (job / "alias-configured").is_file()
            if case == "compose"
            else ("RELEASE_SHA=" + target + "\n").encode() in (m.PTR / "current-images.env").read_bytes(),
            "configuration fault boundary was not reached",
            600,
        )
        kill_held(p)
        both_fenced()
        check(
            state()["Current"]["version"] == "v1.0.0" and state()["Fingerprint"] == ok["after_fp"],
            "state committed before parent resume",
        )
        # Rotation reaches the same exact committed-pointer recovery boundary:
        # the verified A-to-B origin plan must finish, not be treated as refusal.
        command("recover-configuration", case in ("pointers", "rotation"))
        if case == "compose":
            check(
                not (job / "candidate-started").exists() and not (job / "schema-attempted").exists(),
                "partial cutover replayed",
            )

    check(
        SITE.read_bytes() == newsite
        and m.sha(LAB / "instance.env") == original[str(LAB / "instance.env")]
        and m.run("docker", "inspect", "-f", "{{.Id}}", "updatefixture-postgres-1").decode().strip() == pg
        and sentinel.read_bytes() == b"preserve",
        "gateway, baseline configuration, existing backup or PG replaced",
    )
    sql = 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select n from update_fixture"'
    check(
        m.run("docker", "exec", "updatefixture-postgres-1", "sh", "-ec", sql).strip() == b"7129",
        "PG sentinel",
    )
    if case in ("complete", "pointers", "rotation"):
        s = state()
        check(
            not GATE.exists()
            and s["Job"]["phase"] == "succeeded"
            and s["Previous"]["version"] == "v1.0.0"
            and s["Current"]["version"] == "v1.1.0"
            and s["Fingerprint"] != ok["after_fp"]
            and s["Prepared"] is None
            and s["ConfigPrevious"] == s["Previous"]["archive_sha256"],
            "incomplete persisted pair",
        )
        check(
            len(list((LAB / "backups").glob("update-*/chat-reader-*/MANIFEST"))) == 1,
            "expected precisely one complete new backup",
        )
        for origin in ORIGINS:
            check(
                status(origin, "/api/auth/login", b"{}") == 422
                and status(origin, "/api/auth/login", b"{}", "https://unregistered.invalid") == 403,
                "incorrect public origin boundary",
            )
            check(
                status(origin, "/api/admin/runtime-status") == 401
                and status(origin, "/__updates/status") == 404,
                "public access",
            )
            new_agent = (
                n.browser()
                if origin == m.ORIGIN
                else urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
            )
            req = urllib.request.Request(
                origin + "/api/auth/login",
                data=(LAB / "browser-login.json").read_bytes(),
                headers={"Origin": origin, "Content-Type": "application/json"},
            )
            with new_agent.open(req, timeout=10) as r:
                check(r.status == 200, "synthetic login")
        if case == "rotation":
            check(
                status(NEXT_ALIAS, "/api/auth/login", b"{}", NEXT_ALIAS) == 422
                and status(NEXT_ALIAS, "/api/auth/login", b"{}", ALIAS) == 403,
                "signed application cutover must replace A with B, not retain A",
            )
        m.run(
            "docker",
            "exec",
            "updatefixture-api-1",
            "sh",
            "-ec",
            'for n in imports exports offline assets; do test "$(cat /data/$n/update-fixture)" = "synthetic-update-preservation-$n"; done',
        )
        command("apply-configuration", False)
    else:
        both_fenced()
        check(
            sentinel.exists()
            and state()["Current"]["version"] == "v1.0.0"
            and not (job / "schema-attempted").exists(),
            "unexpected replay",
        )
    print("configuration case passed:", case, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    disposable()
    if sys.argv[1] == "fixture" and len(sys.argv) in (4, 5):
        fixture(*sys.argv[2:])
    elif sys.argv[1] == "verify" and len(sys.argv) == 3:
        verify(sys.argv[2])
    else:
        raise SystemExit("unknown lab operation")
