"""Faults only in the explicitly marked disposable program acceptance host."""

import concurrent.futures
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import subprocess
import threading
import time
import urllib.request

from program_origins import ProgramOrigins


def module(alias, name):
    spec = importlib.util.spec_from_file_location(alias, Path(__file__).with_name(name))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


p = module("program", "update-program-lab.py")
n = module("negative", "update-lab-negative.py")
m = p.lab


def submit(action, double=False):
    s = n.request(n.root, "/api/admin/updates")[1]
    token = secrets.token_hex(16)
    n.post("ticket", {"id": token})
    body = {
        "id": token,
        "expected": s["revision"],
        "target": s["previous_id"] if action == "rollback" else s["target_id"],
    }
    if action == "apply":
        body["preparation"] = s["preparation"]
    n.post(action, body, 202)
    if double:
        n.post(action, body, 202)
    return token


def prepare():
    n.post("check")
    n.wait_job(submit("prepare"), {"prepared"})
    assert n.request(n.root, "/api/admin/updates")[1]["plan"]["mode"] == "program"


def upload(release, entered, prompt):
    # Real slow multipart upload through canonical HTTPS. Send headers and all
    # but the last multipart boundary; release the same request during SIGTERM.
    boundary = "----cr-program-proof"
    payload = json.dumps(
        {
            "metadata": {"title": "Slow program upload", "powered_by": "ChatGPT Exporter"},
            "messages": [{"role": "Prompt", "say": prompt}, {"role": "Response", "say": "intact"}],
        }
    ).encode()
    start = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="pair.json"\r\n'
        "Content-Type: application/json\r\n\r\n"
    ).encode() + payload
    start += b" " * (256 << 10)  # Above the real multipart spool rollover threshold.
    end = f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(m.ORIGIN + "/api/imports/preview")
    for h in n.root.handlers:
        if hasattr(h, "cookiejar"):
            h.cookiejar.add_cookie_header(req)
    conn = http.client.HTTPSConnection("localhost", m.PORT, timeout=60, context=ssl.create_default_context())
    try:
        conn.putrequest("POST", "/api/imports/preview")
        for k, v in {
            "Origin": m.ORIGIN,
            "Content-Type": "multipart/form-data; boundary=" + boundary,
            "Content-Length": str(len(start) + len(end)),
            "Cookie": req.get_header("Cookie"),
        }.items():
            conn.putheader(k, v)
        conn.endheaders(start)
        entered.set()
        assert release.wait(35)
        conn.send(end)
        r = conn.getresponse()
        assert r.status == 200, r.status
        return json.loads(r.read())["import_id"], hashlib.sha256(payload + b" " * (256 << 10)).hexdigest()
    finally:
        conn.close()


def intact(baseline):
    assert n.state()["Current"]["version"] == "v1.0.0" and p.backups() == baseline
    assert not (m.PUBLIC / "maintenance").exists() and n.request(n.root, "/api/health")[0] == 200


def commit_upload(imp):
    status, reply = n.request(n.root, "/api/imports/" + imp + "/commit", {})
    assert status in (200, 202)
    for _ in range(200):
        if reply.get("status") == "committed" and reply.get("conversation_ids"):
            assert len(reply["conversation_ids"]) == 1 and reply["message_count"] == 2
            return reply["conversation_ids"][0], None
        if reply.get("status") == "failed":
            # Never log user data, IDs or an arbitrary error string.
            return None, "UPLOAD_MEMORY_PRESSURE" if reply.get(
                "error_message"
            ) == "UPLOAD_MEMORY_PRESSURE" else "import_failed"
        time.sleep(0.3)
        status, reply = n.request(n.root, "/api/imports/" + imp + "/status")
        assert status == 200
    return None, "commit_not_finished"


def assert_bytes(imp, digest):
    code, artifacts = n.request(n.root, "/api/imports/" + imp + "/source-artifacts")
    assert code == 200 and len(artifacts) == 1
    artifact = artifacts[0]
    assert artifact["sha256"] == digest and artifact["byte_size"] > 256 << 10
    name = artifact["safe_filename"]
    assert name and Path(name).name == name and name not in (".", "..")
    stored = m.run("docker", "exec", "updatefixture-api-1", "sha256sum", f"/data/imports/{imp}/{name}")
    assert stored.split()[0].decode() == digest


def assert_messages(cid, prompt, response):
    code, messages = n.request(n.root, "/api/conversations/" + cid + "/messages")
    assert code == 200
    assert [(msg["role"], msg["current_version"]["display_text"]) for msg in messages] == [
        ("user", prompt), ("assistant", response)
    ]


def assert_committed(imp, cid, prompt):
    # The canonical commit is visible just before the cleanup transaction.
    # Require both the source rows and the whole per-import directory to go.
    deadline = time.monotonic() + 10
    while True:
        code, artifacts = n.request(n.root, "/api/imports/" + imp + "/source-artifacts")
        assert code == 200
        if artifacts == []:
            break
        assert time.monotonic() < deadline, "committed source metadata was not retired"
        time.sleep(0.1)
    m.run("docker", "exec", "updatefixture-api-1", "test", "!", "-e", "/data/imports/" + imp)
    assert n.request(n.root, "/api/conversations/" + cid)[0] == 200
    assert_messages(cid, prompt, "intact")


def verify_recovery_independently():
    # Exercise the real validator on a damaged copy, leaving the verified
    # recovery point and its file identities unchanged.
    proof = json.loads((m.ETC / "program-recovery.json").read_text())
    original = m.LAB / "backups" / proof["backup"]
    assert p.backups() == [str((original / "MANIFEST").relative_to(m.LAB))]
    damaged = m.LAB / "program-scratch" / "damaged-recovery"
    shutil.copytree(original, damaged)
    (damaged / "imports.tar.gz").write_bytes(b"damaged fixture copy")
    env = dict(os.environ, LC_ALL="C", UPDATER_BATCH_READER="0")
    result = subprocess.run(
        ["sh", m.LIB / "verify_backup.sh", damaged], env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    assert result.returncode != 0 and b"imports.tar.gz: FAILED" in result.stdout
    m.run("sh", m.LIB / "verify_backup.sh", original, env=env)
    print("PASS: independent recovery validation rejected a damaged copy and verified the original", flush=True)


def refuse_changed_plan(baseline):
    prepare()
    stage = n.request(n.root, "/api/admin/updates")[1]["preparation"]
    assert re.fullmatch(r"[a-f0-9]{32}", stage)
    path = m.ROOT / "jobs" / stage / "plan.json"
    saved = path.read_bytes()
    plan = json.loads(saved)
    assert plan["mode"] == "program" and plan["roles"] == ["web"]
    before = p.ids()
    try:
        plan["roles"] = ["api"]
        path.write_text(json.dumps(plan))
        n.wait_job(submit("apply"), {"refused"}, "recovery_or_profile")
        assert p.ids() == before
        intact(baseline)
    finally:
        path.write_bytes(saved)
    print("PASS: changed prepared roles refused before stopping any container", flush=True)


def main():
    p.guard()
    session_state = os.environ.get("UPDATE_LAB_SESSION_STATE")
    assert session_state == "/lab/program-root-session.json"
    n.root = n.browser(session_state)
    assert n.request(n.root, "/api/admin/updates")[0] == 200, "reused root browser session is not authorized"
    origins = ProgramOrigins(m, n.browser, session_state)
    baseline = p.backups()
    no_delay = threading.Event()
    no_delay.set()
    control_id, control_sha = upload(no_delay, threading.Event(), "control-kept")
    assert_bytes(control_id, control_sha)
    control_cid, control_error = commit_upload(control_id)
    if control_cid:
        assert_committed(control_id, control_cid, "control-kept")
    print("Control (no update) exporter commit: " + (control_error or "succeeded"), flush=True)
    p.cert("api")
    prepare()
    release = threading.Event()
    entered = threading.Event()
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        f = pool.submit(upload, release, entered, "upload-kept")
        try:
            assert entered.wait(5)
            time.sleep(0.8)
            job = submit("apply", True)
            n.wait_job(job, {"program-switch"})
            time.sleep(1.5)
            assert not f.done()
        finally:
            release.set()
        imp, digest = f.result()
    n.wait_job(job, {"succeeded"})
    assert_bytes(imp, digest)
    committed, error = commit_upload(imp)
    if committed:
        assert_committed(imp, committed, "upload-kept")
    code, created = n.request(
        n.root,
        "/api/conversations",
        dict(
            title="Isolated concurrent write",
            messages=[
                {"role": "user", "content_markdown": "kept"},
                {"role": "assistant", "content_markdown": "verified"},
            ],
        ),
    )
    assert code == 201
    cid = created["conversation"]["id"]
    origins.verify("API update")
    n.wait_job(submit("rollback"), {"succeeded"})
    origins.verify("API rollback")
    assert n.request(n.root, "/api/conversations/" + cid)[0] == 200
    assert_messages(cid, "kept", "verified")
    if committed:
        assert_committed(imp, committed, "upload-kept")
    else:
        assert_bytes(imp, digest)
    if control_cid:
        assert_committed(control_id, control_cid, "control-kept")
    intact(baseline)
    print(
        "Active upload hash verified before commit; program rollback retained current data. Exporter commit: "
        + (error or "succeeded"),
        flush=True,
    )

    p.cert("web")
    prepare()
    job = submit("apply")
    n.wait_job(job, {"program-health"})
    n.restart_control()
    n.wait_job(job, {"restored"})
    intact(baseline)
    print("PASS: coordinator restarted mid-cutover; reconciled actual old programs", flush=True)

    # Deliberately unbootable signed candidate, generated only by the lab key.
    a = n.state()["Current"]["revision"]
    bad = hashlib.sha1(("program-bad" + a).encode()).hexdigest()
    m.fixture_version(a, bad, "v1.2.0", m.LAB / "bad-program", failed_start=True)
    n.switch_feed(m.LAB / "bad-program", m.LAB / "before-bad-program")
    p.cert("web")
    prepare()
    n.wait_job(submit("apply"), {"restored"})
    assert n.request(n.root, "/api/conversations/" + cid)[0] == 200
    intact(baseline)
    print("PASS: broken Web startup restored program only; newer data survived", flush=True)

    n.switch_feed(m.LAB / "before-bad-program", m.LAB / "failed-program-feed")
    p.cert("web")
    signature = m.LAB / "feed/program-transition-v1.json.sig"
    trusted = signature.read_bytes()
    try:
        signature.write_bytes(b"invalid")
        n.post("check", code=409)
        intact(baseline)
    finally:
        signature.write_bytes(trusted)
    n.post("check")
    small = m.LAB / "program-scratch/space-test"
    small.mkdir()
    jobs = m.ROOT / "jobs"
    m.run("mount", "-t", "tmpfs", "-o", "size=16m,noexec,nodev,nosuid", "tmpfs", small)
    try:
        m.run("mount", "--bind", small, jobs)
        try:
            denied = submit("prepare")
            n.wait_job(denied, {"refused"}, "insufficient_space")
            intact(baseline)
        finally:
            m.run("umount", jobs)
        shutil.copytree(small / denied, jobs / denied)
    finally:
        m.run("umount", small)
    print("PASS: invalid pair signature and bounded fast staging disk refused without fencing", flush=True)
    verify_recovery_independently()
    refuse_changed_plan(baseline)
    # Exercise the entire same-schema transition without a recovery point.
    (m.ETC / "program-recovery.json").unlink()
    (m.ROOT / "program-recovery-seal.json").unlink()
    prepare()
    n.wait_job(submit("apply"), {"succeeded"})
    assert n.state()["Current"]["version"] == "v1.1.0"
    origins.verify("Web update")
    n.wait_job(submit("rollback"), {"succeeded"})
    origins.verify("Web rollback")
    intact(baseline)
    p.verify("web")
    assert_messages(cid, "kept", "verified")
    if committed:
        assert_committed(imp, committed, "upload-kept")
    if control_cid:
        assert_committed(control_id, control_cid, "control-kept")
    print("PASS: program prepare, update and rollback succeeded without a recovery receipt or seal", flush=True)
    # Verify every byte of the large post-backup data after all mutations.
    seed = json.loads((m.LAB / "program-scratch/baseline.json").read_text())["mib"]
    b = b"".join(hashlib.sha256(str(i).encode()).digest() for i in range(32768))
    h = hashlib.sha256()
    for _ in range(seed // 4):
        h.update(b)
    for k in ("imports", "exports", "offline", "assets"):
        assert (
            m.run("docker", "exec", "updatefixture-api-1", "sha256sum", "/data/" + k + "/program-load.bin")
            .split()[0]
            .decode()
            == h.hexdigest()
        )
    print("PASS: all four post-restore-point volumes reread and matched", flush=True)
    # Independent fault scenarios above still execute. A failed control or
    # mid-update import remains a HARD release failure, never a skip/xfail.
    if control_error or error:
        raise RuntimeError("exporter commit gate: control=%s cutover=%s" % (control_error, error))


if __name__ == "__main__":
    main()
