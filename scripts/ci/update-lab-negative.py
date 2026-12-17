"""Destructive only inside the marked, throwaway update rehearsal. Never on a host.

Run AFTER positive UI tests. All destructive scenarios are limited to the
marked disposable lab; schema-changing candidates must be rejected before any
maintenance, backup, or data mutation.
"""
import base64
import hashlib
import http.cookiejar
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import time
from urllib.parse import urlsplit
import urllib.error
import urllib.request

spec = importlib.util.spec_from_file_location("fixture", Path(__file__).with_name("update-lab.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
P = m.LAB

program_spec = importlib.util.spec_from_file_location(
    "program_lab", Path(__file__).with_name("update-program-lab.py")
)
program_lab = importlib.util.module_from_spec(program_spec)
program_spec.loader.exec_module(program_lab)


def state():
    return json.loads((m.ROOT / "state.json").read_bytes())


def check(ok, why):
    if not ok:
        raise RuntimeError(why)


def run(*args, **kw):
    return m.run(*args, **kw)


def browser(session_state=None):
    cookies = http.cookiejar.CookieJar()
    if session_state is not None:
        source = Path(session_state)
        check(source.is_file() and not source.is_symlink(), "private browser session state is required")
        check(source.stat().st_mode & 0o077 == 0, "browser session state must be private")
        saved = json.loads(source.read_bytes())
        host = urlsplit(m.ORIGIN).hostname
        items = saved.get("cookies")
        check(isinstance(items, list) and items, "browser session has no reusable cookies")
        for item in items:
            domain = item.get("domain")
            check(
                isinstance(domain, str) and domain.lstrip(".") == host,
                "browser session cookie is outside the isolated fixture",
            )
            # urllib's cookiejar canonicalizes host-only cookies for localhost
            # to localhost.local when it receives Set-Cookie. Playwright's
            # storageState keeps the browser spelling, so mirror that mapping.
            cookie_domain = "localhost.local" if host == "localhost" else domain
            domain_specified = domain.startswith(".") and host != "localhost"
            expiry = item.get("expires")
            expires = int(expiry) if isinstance(expiry, (int, float)) and expiry > 0 else None
            rest = {}
            if item.get("httpOnly"):
                rest["HttpOnly"] = True
            if item.get("sameSite"):
                rest["SameSite"] = item["sameSite"]
            cookies.set_cookie(
                http.cookiejar.Cookie(
                    version=0,
                    name=item["name"],
                    value=item["value"],
                    port=None,
                    port_specified=False,
                    domain=cookie_domain,
                    domain_specified=domain_specified,
                    domain_initial_dot=domain_specified and domain.startswith("."),
                    path=item.get("path", "/"),
                    path_specified=True,
                    secure=bool(item.get("secure")),
                    expires=expires,
                    discard=expires is None,
                    comment=None,
                    comment_url=None,
                    rest=rest,
                    rfc2109=False,
                )
            )
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))


def request(agent, path, data=None):
    req = urllib.request.Request(
        m.ORIGIN + path,
        data=None if data is None else json.dumps(data).encode(),
        headers={"Origin": m.ORIGIN, "Content-Type": "application/json"},
    )
    try:
        with agent.open(req, timeout=40) as resp:
            return (
                resp.status,
                json.loads(resp.read()) if resp.headers.get_content_type() == "application/json" else {},
            )
    except urllib.error.HTTPError as exc:
        return exc.code, {}


def login(agent, credential):
    check(request(agent, "/api/auth/login", credential)[0] == 200, "fixture login refused")


def post(op, data=None, code=200):
    resp, out = request(root, "/api/admin/updates/" + op, {} if data is None else data)
    check(resp == code, op + " unexpected HTTP " + str(resp))
    return out


def job(op, duplicate=False):
    resp, s = request(root, "/api/admin/updates")
    check(resp == 200, "root state")
    n = secrets.token_hex(16)
    post("ticket", {"id": n})
    intent = dict(id=n, expected=s["revision"], target=s["target_id"])
    if op == "apply":
        preparation = s.get("preparation")
        check(
            isinstance(preparation, str)
            and len(preparation) == 32
            and all(c in "0123456789abcdef" for c in preparation),
            "prepared update identity is missing or invalid",
        )
        intent["preparation"] = preparation
    post(op, intent, 202)
    if duplicate:
        post(op, intent, 202)
    return n


def wait_job(n, phases, reason=None):
    until = time.monotonic() + 260
    while time.monotonic() < until:
        s = state()["Job"]
        if s and s["id"] == n:
            if s["phase"] in phases:
                if reason:
                    check(s.get("reason") == reason, "unexpected refusal category")
                return s
            if s["phase"] in {"prepared", "succeeded", "refused", "restored", "recovery_required"}:
                raise RuntimeError("unexpected outcome " + s["phase"] + " " + s.get("reason", ""))
        time.sleep(0.10)
    raise RuntimeError("phase timeout")


def restart_control():
    expected = [os.fsencode(m.LIB / "updater"), b"control", b""]
    ids = []
    for p in Path("/proc").glob("[0-9]*"):
        try:
            argv = (p / "cmdline").read_bytes().split(b"\0")
        except FileNotFoundError:
            continue
        if argv == expected:
            ids.append(int(p.name))
    check(len(ids) == 1, "unique local fixture coordinator required")
    os.kill(ids[0], signal.SIGKILL)
    subprocess.Popen(
        [str(m.LIB / "updater"), "control"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def sign(file):
    return base64.b64encode(
        run("openssl", "pkeyutl", "-sign", "-rawin", "-inkey", P / "sign.key", "-in", file)
    )


def switch_feed(folder, save):
    check(folder.parent == save.parent == P and not save.exists(), "only new fixture feeds")
    (P / "feed").rename(save)
    folder.rename(P / "feed")


def intact(baseline):
    check(not (m.PUBLIC / "maintenance").exists() and m.snapshot() == baseline, "incumbent/config changed")
    check(request(root, "/api/health")[0] == 200, "old health")


def main():
    global root
    check(
        Path("/.dockerenv").exists() and (P / "dedicated-engine").read_text() == "disposable-nested-engine",
        "disposable host required",
    )
    check(m.REPO == "fixture/chat-reader" and m.ORIGIN == "https://localhost:32481", "fixture identities")
    check(
        state()["Current"]["version"] == "v1.0.0" and state()["Job"]["phase"] == "succeeded",
        "positive rehearsal first",
    )
    baseline = m.snapshot()
    root = browser()
    root_creds = json.loads((P / "browser-login.json").read_bytes())
    login(root, root_creds)
    # Real non-root account, not a mocked guard. Never print the fixture password or cookies.
    ordinary = {"email": "update-reader@example.test", "password": secrets.token_hex(26)}
    seed = "from app.services.auth import register_user\nfrom app.core.database import SessionLocal\nimport sys,json\np=json.load(sys.stdin)\nwith SessionLocal() as db:\n register_user(db,p['email'],p['password']);db.commit()"
    run(
        "docker",
        "exec",
        "-i",
        "updatefixture-api-1",
        "python",
        "-c",
        seed,
        stdin=json.dumps(ordinary).encode(),
    )
    reader = browser()
    login(reader, ordinary)
    check(
        request(reader, "/api/admin/updates")[0] == 404
        and request(reader, "/api/admin/updates/check", {})[0] == 404,
        "non-root read/check",
    )
    check(request(reader, "/api/admin/updates/ticket", {"id": "a" * 32})[0] == 404, "non-root mutation")
    # Age only this throwaway lab's sessions past the former 10-minute freshness
    # gate. A still-valid root session must remain able to obtain its update
    # ticket without logging in again; do not weaken the non-root 404 above.
    run(
        "docker",
        "exec",
        "updatefixture-postgres-1",
        "sh",
        "-ec",
        'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "update auth_sessions set created_at=now()-interval \'15 minutes\'"',
    )
    stale_session_ticket = post("ticket", {"id": "b" * 32})
    check(
        stale_session_ticket == {"ready": True},
        "valid root session older than 10 minutes could not request update ticket",
    )
    login(root, root_creds)
    print("PASS: real non-root refusal and valid aged root session without re-login", flush=True)

    raw = P / "feed/update-v1.json"
    sig = P / "feed/update-v1.json.sig"
    good = raw.read_bytes()
    good_sig = sig.read_bytes()
    try:
        foreign = json.loads(good)
        foreign["repository"] = "fixture/another"
        raw.write_text(json.dumps(foreign))
        sig.write_bytes(sign(raw))
        post("check", code=409)
        intact(baseline)
    finally:
        raw.write_bytes(good)
        sig.write_bytes(good_sig)
    post("check")
    print("PASS: correctly signed foreign fork refused", flush=True)
    archive = P / "feed/chat-reader-images.tar.gz"
    with archive.open("r+b", buffering=0) as f:
        offset = 128
        f.seek(offset)
        original = f.read(1)
        try:
            f.seek(offset)
            f.write(bytes([original[0] ^ 1]))
            os.fsync(f.fileno())
            n = job("prepare", duplicate=True)
            wait_job(n, {"refused"}, "download_verification")
            intact(baseline)
        finally:
            f.seek(offset)
            f.write(original)
            os.fsync(f.fileno())
    check(m.sha(archive) == json.loads(good)["archive_sha256"], "restored fixture archive")
    print("PASS: damaged download and duplicate submit; no outage", flush=True)

    # Small temporary filesystem, not a fill-the-disk test. Existing job dirs
    # are hidden, NOT removed. Copy this refusal receipt back after unmount.
    jobs = m.ROOT / "jobs"
    held = P / "bounded-job-store"
    held.mkdir()
    run("mount", "-t", "tmpfs", "-o", "size=16m,nodev,nosuid,noexec", "tmpfs", held)
    try:
        run("mount", "--bind", held, jobs)
        try:
            n = job("prepare")
            wait_job(n, {"refused"}, "insufficient_space")
            intact(baseline)
        finally:
            run("umount", jobs)
        shutil.copytree(held / n, jobs / n)
    finally:
        run("umount", held)
    print("PASS: bounded disk before maintenance; existing backups retained", flush=True)
    n = job("prepare")
    wait_job(n, {"downloading", "staging"})
    restart_control()
    wait_job(n, {"refused"}, "interrupted_before_maintenance")
    intact(baseline)
    print("PASS: actual coordinator restart during preparation", flush=True)

    a = state()["Current"]["revision"]
    bad = hashlib.sha1(("bad-start" + a).encode()).hexdigest()
    m.fixture_version(a, bad, "v1.2.0", P / "bad-start", failed_start=True)
    switch_feed(P / "bad-start", P / "previous-good-feed")
    program_lab.cert("web")
    post("check")
    wait_job(job("prepare"), {"prepared"})
    wait_job(job("apply"), {"restored"}, "old_version_verified")
    intact(baseline)
    check(state()["Current"]["revision"] == a, "old pointer after startup error")
    print("PASS: signed broken Web startup safely restored old app; no database rollback", flush=True)

    before_job = state()["Job"]
    before_backups = program_lab.backups()
    before_runtime = program_lab.ids()
    broken = hashlib.sha1(("schema-transition" + a).encode()).hexdigest()
    m.fixture_version(a, broken, "v1.3.0", P / "bad-migration", failure_schema="20990101_9999")
    switch_feed(P / "bad-migration", P / "previous-bad-start-feed")
    post("check")
    code, candidate = request(root, "/api/admin/updates")
    check(
        code == 200 and candidate.get("blocked") == "program_transition_required",
        "schema-changing release was not marked unavailable to the web updater",
    )
    token = secrets.token_hex(16)
    post("ticket", {"id": token})
    intent = dict(id=token, expected=candidate["revision"], target=candidate["target_id"])
    code, _ = request(root, "/api/admin/updates/prepare", intent)
    check(code == 409, "web updater accepted a schema-changing candidate")
    check(
        state()["Current"]["revision"] == a
        and state()["Job"] == before_job
        and program_lab.backups() == before_backups
        and program_lab.ids() == before_runtime
        and not (m.PUBLIC / "maintenance").exists()
        and m.snapshot() == baseline
        and request(root, "/api/health")[0] == 200,
        "schema-changing web update changed the incumbent or its data",
    )
    print("PASS: schema-changing candidate refused before backup, migration, or maintenance", flush=True)


if __name__ == "__main__":
    main()
