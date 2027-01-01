"""One pair per fresh GitHub-hosted Linux runner. No Git, no deploy, no existing container reuse."""

import argparse
from collections import Counter, deque
import json
import hashlib
import math
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from fixture import SHA, LENGTH, verify
from monitor import Run, classify, now, MIB, FLOOR
from probe import Probe
from source_inputs import BASELINE, fingerprint, check_identity
from truth import check, Reject

HERE = Path(__file__).resolve().parent
DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]
PRIOR_UPLOAD_PEAK = 8_422_572_032


def write(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def command(args, *, diagnostics=False, **options):
    if diagnostics:
        return _container_diagnostics(args, **options)
    return subprocess.run(
        DOCKER + args, check=True, text=True, stdout=subprocess.PIPE, **options
    ).stdout.strip()


def docker_config():
    doc = json.loads(command(["info", "--format", "{{json .}}"], timeout=25))
    check(doc["OSType"] == "linux" and str(doc["CgroupVersion"]) == "2", "preflight")
    check(int(doc["MemTotal"]) >= 2 * 1024**3, "host_memory")
    return {
        k: doc[k]
        for k in ("ServerVersion", "CgroupVersion", "CgroupDriver", "MemTotal", "NCPU", "DockerRootDir")
    }


def check_host():
    check(
        sys.platform == "linux"
        and os.environ.get("GITHUB_ACTIONS") == "true"
        and os.environ.get("RUNNER_OS") == "Linux"
        and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
        "requires_disposable_actions_linux",
    )
    check(
        os.getuid() >= 1000 and not os.environ.get("DOCKER_HOST") and not os.environ.get("DOCKER_CONTEXT"),
        "requires_local_docker",
    )
    check(
        Path("/var/run/docker.sock").is_socket() and shutil.which("docker") and shutil.which("psql"),
        "preflight",
    )
    check(Path("/sys/fs/cgroup/cgroup.controllers").exists(), "preflight")
    where = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    check(where.is_dir() and where != Path("/") and "," not in str(where), "preflight")
    return where


def guard_space(storage):
    free = {k: shutil.disk_usage(v).free for k, v in storage.items()}
    check(min(free.values()) > PRIOR_UPLOAD_PEAK + FLOOR, "insufficient_disk")
    return free


def create_args(image, work, token, tier):
    check(tier in (256, 512, 1024) and re.fullmatch("[0-9a-f]{24}", token), "inputs")
    check(re.fullmatch("sha256:[0-9a-f]{64}", image), "image")
    return [
        "create",
        "--network=none",
        "--cgroupns=private",
        "--cpu-period=100000",
        "--cpu-quota=100000",
        f"--memory={tier}m",
        f"--memory-swap={tier}m",
        "--shm-size=64m",
        "--restart=no",
        "--label",
        f"reader.matrix.owner={token}",
        "--name",
        f"reader-matrix-{token}",
        "--mount",
        f"type=bind,src={work}/wire,dst=/probe",
        "--mount",
        f"type=bind,src={work}/data,dst=/data",
        "--mount",
        "type=volume,dst=/var/lib/postgresql/data",
        "--env",
        f"GROUP_BYTES={tier * MIB}",
        "--env",
        "ADMIN_PASSWORD",
        image,
    ]


def error_info(error):
    code = error.code if isinstance(error, Reject) else type(error).__name__
    trace = traceback.extract_tb(error.__traceback__)
    result = dict(reason=code, at=[f"{Path(f.filename).name}:{f.lineno}" for f in trace[-5:]])
    if isinstance(error, subprocess.CalledProcessError):
        result["exit"] = error.returncode
    if isinstance(error, Reject) and isinstance(error.index, int):
        result["index"] = error.index
    return result


def log_diagnostics(text):
    """Return only allowlisted classifications. Never persist log lines or exception messages."""
    errors = (
        "ModuleNotFoundError", "ImportError", "SyntaxError", "PermissionError", "FileNotFoundError",
        "OperationalError", "ProgrammingError", "IntegrityError", "ValidationError", "RuntimeError", "TimeoutError",
        "MemoryError", "OSError", "TypeError", "ValueError", "AttributeError", "KeyError", "AssertionError",
    )
    observed = set(re.findall(r"(?m)^(?:[\w.]+\.)?(\w+Error):", text))
    signatures = {
        "storage_module_missing": "No module named 'app.services.storage",
        "web_module_missing": "Cannot find module",
        "address_in_use": "Address already in use",
        "out_of_space": "No space left on device",
        "permission_denied": "Permission denied",
        "postgres_fatal": "FATAL:",
        "database_pool_timeout": "QueuePool limit of size",
        "nginx_emergency": "[emerg]",
        "node_heap": "JavaScript heap out of memory",
        "asgi_load_failed": "Error loading ASGI app",
    }
    result = {
        "exceptions": [name for name in errors if name in observed],
        "signals": [key for key, pattern in signatures.items() if pattern in text],
    }
    # Keep only complete fixed-format measurements, never raw log lines.
    counter = r"(None|[0-9]{1,16})"
    matches = re.findall(
        r"bounded_import_pressure phase=(analysis|commit) point=(unit|final)"
        + "".join(f" {key}={counter}" for key in ("available", "admitted", "anon", "pending"))
        + r"$", text, re.MULTILINE,
    )
    if matches:
        result["pressure_bytes"] = [
            dict(phase=phase, point=point, **{
                key: None if raw == "None" else int(raw)
                for key, raw in zip(("available", "admitted", "anon", "pending"), values)
            }) for phase, point, *values in matches
        ]
    return result


class CycleMeasurements:
    """Fixed categories and numeric statistics only. No request or task identity."""

    def __init__(self):
        self.outcomes = Counter()
        self.timings = {}

    def observe(self, text):
        if not text.startswith("{") or ("_worker_cycle" not in text and '"verify_ms"' not in text):
            return
        try:
            row = json.loads(text)
        except (ValueError, RecursionError):
            return
        if not isinstance(row, dict):
            return
        if row.get("event") in ("offline_worker_cycle", "data_worker_cycle") and type(row.get("forked")) is bool:
            category = "offline"
            if row["event"] == "data_worker_cycle":
                category = row.get("category")
                if category not in ("auto_scan", "scan", "append", "import"):
                    return
            family = category + ("_fork" if row["forked"] else "_cold")
            outcome = "clean_exit" if row.get("exited_cleanly") is True else "failed_exit"
            if outcome == "failed_exit" and row.get("reconciliation_pending") is True:
                self.outcomes[f"{family}_reconciliation_pending"] += 1
            names = ("prepare_ms", "claim_ms", "execution_exit_ms")
        elif (row.get("event") == "api_request_completed" and row.get("route_template") == "/api/auth/login"
              and row.get("method") == "POST"):
            family = "login"
            reason = row.get("busy_reason")
            if reason in ("memory_unknown", "memory_shortfall", "allocation_failed", "queue_timeout", "lock_timeout"):
                outcome = reason
            elif row.get("status") == 200 and row.get("committed") is True:
                outcome = "committed"
            else:
                outcome = "other"
            names = ("queue_depth", "queue_ms", "lock_ms", "verify_ms", "lookup_ms", "finalize_ms",
                     "duration_ms", "available_bytes", "required_bytes")
        else:
            return
        key = f"{family}_{outcome}"
        self.outcomes[key] += 1
        for name in names:
            value = row.get(name)
            if type(value) in (float, int) and 0 <= value <= 2**53:
                self.timings.setdefault((key, name), deque(maxlen=4096)).append(value)

    def summary(self):
        result = {key: {"count": count} for key, count in self.outcomes.items()}
        for (key, name), samples in self.timings.items():
            ordered = sorted(samples)
            n = len(ordered)
            result[key][name] = {"n": n, "p50": ordered[(n - 1) // 2],
                                 "p95": ordered[math.ceil(n * .95) - 1], "max": ordered[-1]}
        return result


def _scan_log(stream):
    """Scan all worker rejections, retaining only counters and the usual error tail."""
    tail = deque(maxlen=128)
    pressure = deque(maxlen=256)
    refusals = deque(maxlen=256)
    cycles = CycleMeasurements()
    template_events = Counter()
    lab_gates = deque(maxlen=160)
    admission = re.compile(r"bounded_import_admission available=(None|[0-9]{1,16}) required=([0-9]{1,16})$")
    count = 0
    refused = 0
    # No whole-file read, raw log file or unbounded line allocation. Discard an
    # oversized line in full, even if its suffix happens to match a counter.
    while line := stream.readline(4097):
        if len(line) > 4096:
            while line and not line.endswith(b"\n"):
                line = stream.readline(4097)
            tail.append("")
            continue
        if not line.endswith(b"\n"):
            # A stopped container can leave the numeric suffix incomplete.
            tail.append(line.decode("utf8", "replace") + " [incomplete]")
            break
        text = line.decode("utf8", "replace").rstrip("\r\n")
        if text in ("worker_template_ready_timeout", "worker_template_retry_eligible",
                    "compact_template_unavailable", "offline_template_unavailable"):
            template_events[text] += 1
        if re.fullmatch(r'lab_gate [0-9]{1,22} (before|preview|gate|rejected) [0-9]{1,12} [0-9]{1,12}',text):
            lab_gates.append(text.split()[1:])
        cycles.observe(text)
        tail.append(text)
        if "bounded_import_pressure " in text:
            for row in log_diagnostics(text).get("pressure_bytes", ()):
                pressure.append(row)
                count += 1
        elif match := admission.search(text):
            available, required = match.groups()
            refusals.append(dict(available=None if available == "None" else int(available), required=int(required)))
            refused += 1
    result = log_diagnostics("\n".join(tail))
    if lab_gates:
        result["lab_gates"] = list(lab_gates)
    if template_events:
        result["template_events"] = dict(template_events)
    if cycles.outcomes:
        result["cycles"] = cycles.summary()
    if count:
        result.update(pressure_bytes=list(pressure), pressure_count=count)
    if refused:
        result.update(admission_bytes=list(refusals), admission_count=refused)
    return result


def _container_diagnostics(args, *, timeout):
    """Read the owned container's finite log history outside its cgroup."""
    with subprocess.Popen(DOCKER + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        try:
            result = _scan_log(proc.stdout)
            if proc.wait():
                raise subprocess.CalledProcessError(proc.returncode, proc.args)
            return result
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


class Owned:
    def __init__(self, token, result):
        self.token = token
        self.cid = None
        self.result = result
        self.removed = False
        self.lock = threading.Lock()

    def inspect(self):
        check(self.cid and re.fullmatch("[0-9a-f]{64}", self.cid), "container_id")
        # Only ask Docker about this run's newly created container. Never log Config.Env.
        meta = json.loads(
            command(
                [
                    "inspect",
                    "--type=container",
                    "--format",
                    "[{{json .Id}},{{json .Config.Labels}},{{json .State}},{{json .HostConfig.NetworkMode}},{{json .Mounts}}]",
                    self.cid,
                ],
                timeout=15,
            )
        )
        check(meta[0] == self.cid and meta[1].get("reader.matrix.owner") == self.token, "container_owner")
        return meta

    def remove(self):
        with self.lock:
            if not self.cid or self.removed:
                return
            meta = self.inspect()
            state = meta[2]
            self.result["before_cleanup"] = {
                k: state.get(k) for k in ("Running", "ExitCode", "OOMKilled")
            }
            self.result["before_cleanup"]["has_runtime_error"] = bool(state.get("Error"))
            check(meta[3] == "none", "network")
            check(
                all(
                    m["Type"] == "bind"
                    or (m["Type"] == "volume" and m["Destination"] == "/var/lib/postgresql/data")
                    for m in meta[4]
                ),
                "unexpected_mount",
            )
            try:
                # A successful retry can also conceal earlier resource waits.
                self.result["process_errors"] = command(["logs", self.cid], diagnostics=True, timeout=15)
            except Exception as error:
                self.result["diagnostics_error"] = error_info(error)
            command(["rm", "--force", "--volumes", self.cid], timeout=60)
            self.removed = True
            self.result["removed_own_container"] = True


def build(source, work, out, variant, revision, expected, token, result):
    stage = work / "stage"
    f = fingerprint(source, stage)
    write(out / "inputs.json", f)
    digest = f["tree_sha256"]
    result.update(tree_sha256=digest, source_files=f["files"])
    check_identity(variant, revision, digest, expected)
    for filename in ("Matrix.Dockerfile", "boot.sh", "matrix.nginx.conf", "preload.py"):
        (stage / filename).write_bytes((HERE / filename).read_text(encoding="utf-8-sig").encode("utf-8"))
    extra=stage/'backup';extra.mkdir()
    src=source/'deploy'/'core_backup'
    for file in ['__init__.py','__main__.py','capture.py','logical_replay.py','logical_replication.py','provision.py','restore.py','schedule.py','storage.py','requirements.lock']:
        assert (src/file).is_file() and not (src/file).is_symlink()
        shutil.copyfile(src/file,extra/file)
    shutil.copyfile(HERE/'capture_window.py',stage/'capture_window.py')
    result['backup_inputs']={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (*extra.iterdir(),stage/'capture_window.py')}
    actual_rev = revision if variant == "baseline" or revision not in (BASELINE, "workspace") else ""
    cmd = [
        "build",
        "--file",
        str(stage / "Matrix.Dockerfile"),
        "--iidfile",
        str(work / "image.id"),
        "--label",
        "reader.matrix.build=" + token,
        "--build-arg",
        "RUNNER_UID=" + str(os.getuid()),
        "--build-arg",
        "BUILD_REVISION=" + actual_rev,
        "--build-arg",
        "TREE_SHA256=" + digest,
        str(stage),
    ]
    subprocess.run(DOCKER + cmd, check=True, timeout=1800)
    image = (work / "image.id").read_text().strip()
    check(re.fullmatch("sha256:[a-f0-9]{64}", image), "image_id")
    labels = json.loads(
        command(["image", "inspect", "--format", "{{json .Config.Labels}}", image], timeout=20)
    )
    check(
        labels.get("reader.matrix.source") == digest
        and labels.get("reader.matrix.build") == token
        and labels.get("reader.matrix.revision") == actual_rev,
        "image_identity",
    )
    return image


def remove_workspace(work, root, token):
    check(
        shutil.rmtree.avoids_symlink_attacks
        and not work.is_symlink()
        and work.resolve() == root / ("m-" + token)
        and (work / ".matrix-owner").read_text() == token
        and not (work / ".matrix-owner").is_symlink(),
        "cleanup_scope",
    )
    shutil.rmtree(work)


def require_compact_profile(tier, user_workload, operations):
    allowed = (tier, operations) in ((256, False), (512, True))
    if tier == 256 and operations:
        # Only the two audited operation drivers can exercise this tier.
        # Keep unrelated workloads, including the 4 GiB control, separate.
        from operations import exercise
        from peer_operations import exercise as peers
        allowed = user_workload is exercise or user_workload is peers
    check(user_workload is not None and allowed
          and os.environ.get("MATRIX_PRELOAD") != "1", "invalid_compact_profile")


def require_compact_archive(variant, tier, user_workload, operations):
    # The pinned historical release has no compact launcher. Keep this
    # candidate-only experiment separate from the unchanged paired control.
    check(variant == "candidate" and tier in (256, 512) and user_workload is None
          and not operations and os.environ.get("MATRIX_PRELOAD") != "1"
          and os.environ.get("MATRIX_COMPACT_WEB") != "1", "invalid_archive_experiment")


def require_compact_burst(variant, tier, workload, operations, operation_burst, compact_archive):
    # Separate opt-in, never extend the existing compact profiles to arbitrary
    # operation drivers or change the standard 256 MiB control.
    from simultaneous import exercise
    from run_users import TARGETS
    check(variant == "candidate" and tier == 256 and TARGETS[tier] == 5
          and workload is exercise and operations and operation_burst and not compact_archive
          and os.environ.get("MATRIX_PROFILE") == "simultaneous"
          and os.environ.get("MATRIX_PRELOAD") != "1" and os.environ.get("MATRIX_COMPACT_WEB") != "1",
          "invalid_compact_burst")


def attach_round_metrics(path, result):
    """Never allow incomplete evidence to certify a pass or hide the original failure."""
    try:
        from round_metrics import attach
        attach(path, result)
    except Exception as exc:
        result["round_metrics_error"] = error_info(exc)
        if result["status"] == "passed":
            result.update(status="failed", reason="round_evidence")


def attach_queue_snapshot(work, result):
    try:
        from queue_snapshot import snapshot
        result["queue_after_stop"] = snapshot(work)
    except Exception as exc:
        result["queue_snapshot_error"] = error_info(exc)
        if result["status"] == "passed":
            result.update(status="failed", reason="queue_evidence")


def verify_compact_web(run, result, activity, stage):
    # A compact Web renderer may legitimately retire during background work.
    # Demand a real response and the complete service set in the same window.
    require_heartbeat(activity)
    with run.stage(stage):
        with Probe(run, None).request("/login", timeout=15) as response:
            html = response.read()
            check(b"<!DOCTYPE html>" in html and b"</html>" in html, "web.return")
        run.require_services("service_exit")
        result[stage + "_bytes"] = len(html)


def case(root, output, storage, variant, src, revision, tier, expected, *, user_workload=None,
         operations=False, compact_archive=False, measure_sql=False, catalog_recovery=False,
         operation_burst=False):
    out = output / variant
    out.mkdir()
    token = secrets.token_hex(12)
    work = root / ("m-" + token)
    work.mkdir(mode=0o700)
    (work / ".matrix-owner").write_text(token)
    result = dict(
        start=now(),
        variant=variant,
        revision=revision,
        tier_mib=tier,
        vcpu=1,
        swap=0,
        status="not_run",
        stage="preflight",
    )
    if operations:
        check(user_workload is not None, "missing_operations")
        result["profile"] = "core_operations"
    elif user_workload is None:
        result.update(input_sha256=SHA, input_bytes=LENGTH)
        if catalog_recovery:
            result["profile"] = "catalog_recovery"
    else:
        result["profile"] = "concurrent_users"
    owned = Owned(token, result)
    run = None
    try:
        compact_burst = os.environ.get("MATRIX_COMPACT_BURST") == "1"
        compact = compact_burst or compact_archive or os.environ.get("MATRIX_COMPACT_WEB") == "1"
        if compact_burst:
            require_compact_burst(variant, tier, user_workload, operations, operation_burst, compact_archive)
        elif compact_archive:
            require_compact_archive(variant, tier, user_workload, operations)
        elif compact:
            require_compact_profile(tier, user_workload, operations)
        result["initial_free"] = guard_space(storage)
        for name in ("wire", "data"):
            (work / name).mkdir()
        check(len(os.fsencode(work / "wire" / "db" / ".s.PGSQL.5432")) < 104, "socket_length")
        result["stage"] = "build"
        image = build(src, work, out, variant, revision, expected, token, result)
        result.update(image=image, build_end=now(), stage="create")
        result["free_after_build"] = guard_space(storage)
        pw = secrets.token_urlsafe(32)
        args = create_args(image, work, token, tier)
        if measure_sql:
            args[-1:-1] = ["--env", "MATRIX_SQL=1"]
        if compact_archive:
            args[-1:-1] = ["--env", "MATRIX_ARCHIVE=1"]
        if compact:
            result["launch"] = "compact_web_pg4_old48"
            args[-1:-1] = ["--env", "MATRIX_COMPACT_WEB=1"]
        elif user_workload is not None and tier == 256 and os.environ.get("MATRIX_PRELOAD") == "1":
            result["launch"] = "preload_pg4_old48_thin_parent"
            args[-1:-1] = ["--env", "MATRIX_PRELOAD=1"]
        if operations:
            args[-1:-1] = ["--env", "MATRIX_OPERATIONS=1"]
            # Operation bursts need both the test extension and the multi-user
            # gateway backlog. Keep the compact layout preflight unchanged.
            if operation_burst:
                args[-1:-1] = ["--env", "MATRIX_OPERATION_BURST=1"]
        elif user_workload is not None:
            args[-1:-1] = ["--env", "MATRIX_MULTI_USER=1"]
        owned.cid = command(args, env={**os.environ, "ADMIN_PASSWORD": pw}, timeout=60)
        check(owned.inspect()[3] == "none", "network")
        run = Run(work, out, tier, storage, owned.remove, compact=compact)
        run.measure_sql = measure_sql
        command(["start", owned.cid], timeout=30)
        state = owned.inspect()[2]
        check(state["Running"], "container_start")
        run.attach(state["Pid"], owned.cid)
        client = Probe(run, pw)
        def collect_backup(mode):
            start=time.monotonic()
            run.log('backup_started',mode=mode)
            assert owned.cid and owned.inspect()[3]=='none'
            def inspect_phases(raw):
                reply = None
                for line in (raw or b'').splitlines():
                    try:
                        value = json.loads(line)
                    except ValueError:
                        continue
                    if 'timeline' in value:
                        run.log('backup_phase', mode=mode, **value)
                    elif 'ok' in value:
                        reply = value
                return reply
            try:
                out=subprocess.run(DOCKER+['exec','--user','chatreader','--env','PYTHONPATH=/app:/lab',owned.cid,'python','-B','/lab/capture_window.py',mode],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=40)
            except subprocess.TimeoutExpired as failure:
                inspect_phases(failure.stdout)
                run.log('backup_timeout', mode=mode)
                raise
            row=inspect_phases(out.stdout)
            check(row is not None,'backup.response')
            row['wall_s']=round(time.monotonic()-start,5)
            run.log('backup_ended',mode=mode,**row)
            result.setdefault('backups',[]).append(row)
            check(out.returncode==0 and row['ok'] and row['generation']==len(result['backups']),'backup.capture')
        run.collect_backup=collect_backup
        client.startup()
        with run.stage('backup_baseline'):
            run.collect_backup('initial')
        initial = client.sample_database()
        if compact:
            require_heartbeat(initial)
        if os.environ.get("GITHUB_REF", "").startswith("refs/heads/codex/core-burst-512-pair-worker-idle-"):
            check(os.environ.get("MATRIX_PAIRED") == "1" and tier == 512 and compact
                  and operations and user_workload is not None, "invalid_idle_pair")
            result["idle_transactions_including_probes"] = measure_idle(client)
        if catalog_recovery:
            check(variant == "candidate" and tier == 1024 and not compact and user_workload is None,
                  "invalid_catalog_profile")
            client.verify_catalog_recovery()
        elif user_workload is None:
            truth = client.execute()
            if tier == 1024 and measure_sql:
                # Do this last: the original workload checks the entire
                # catalog and expects exactly one imported conversation.
                from operations import archive_followup
                result["archive_elapsed_s"] = round(time.monotonic() - run.start, 4)
                archive_followup(client, truth)
        else:
            actors = user_workload(client, result)
        run.guard()
        final = client.sample_database()
        result["wal_bytes"] = final["wal_position"] - initial["wal_position"]
        if measure_sql:
            result["sql_including_probes"] = dict(
                initial=initial["statement_calls"], final=final["statement_calls"],
                evictions=final["statement_evictions"],
                calls=(final["statement_calls"] - initial["statement_calls"]
                       if not final["statement_evictions"] else None),
            )
        if compact:
            verify_compact_web(run, result, final, "web_return")
        else:
            run.require_services("service_exit")
        if operation_burst:
            from queue_snapshot import drain

            # Keep the user-facing end time comparable with earlier runs.
            # Continue measuring the entire stack until the worker catches up.
            result["foreground_elapsed_s"] = round(time.monotonic() - run.start, 4)
            with run.stage("queue_drain"):
                drain(run, result)
            with run.stage('backup_after'):
                run.collect_backup('after')
                check(result['backups'][-1]['frames']>0 and result['backups'][-1]['objects']>0,'backup.delta')
            if compact:
                verify_compact_web(run, result, client.sample_database(), "post_drain_web_return")
            else:
                run.require_services("service_exit")
            # Explicit opt-in. Keep the original rounds, readbacks, first
            # drain and Web checks intact, including on the smallest stack.
            if os.environ.get("GITHUB_REF", "").startswith((
                "refs/heads/codex/core-burst-compact-256-flow-",
                "refs/heads/codex/core-burst-512-flow-",
                "refs/heads/codex/core-burst-1024-flow-",
            )):
                from continuous_users import exercise as continuous
                from simultaneous import exercise

                check(operations and user_workload is exercise and variant == "candidate"
                      and os.environ.get("GITHUB_EVENT_NAME") == "push", "continued.mode")
                continuous(run, actors, result)
                if compact:
                    verify_compact_web(run, result, client.sample_database(), "continued_web_return")
                else:
                    run.require_services("service_exit")
        result["status"] = "passed"
    except Exception as error:
        result.update(error_info(error))
        result["status"] = classify(result["reason"])
    finally:
        if run:
            result.update(run.finish())
            if run.reason:
                result.update(status=classify(run.reason), reason=run.reason)
            if operation_burst and "rotation" in result:
                attach_queue_snapshot(work, result)
        try:
            owned.remove()
            if result.get("before_cleanup", {}).get("OOMKilled"):
                result.update(status="oom", reason="docker_oom_kill")
            remove_workspace(work, root, token)
            result["removed_workspace"] = True
        except Exception as error:
            result["cleanup_error"] = error_info(error)
            if result["status"] == "passed":
                result.update(status="failed", reason="cleanup_failed")
        result["end"] = now()
        result["free_after_cleanup"] = {k: shutil.disk_usage(v).free for k, v in storage.items()}
        if operation_burst and ("rotation" in result or result["status"] == "passed"):
            attach_round_metrics(out / "events.jsonl", result)
        write(out / "result.json", result)
        print(variant, result["status"], result.get("reason", ""), result["stage"], flush=True)
    return result


def require_heartbeat(activity):
    age = activity["heartbeat_age_ms"]
    check(type(age) is int and 0 <= age <= 45_000, "missing_compact_heartbeat")


def measure_idle(client):
    """Let the startup handoff expire. Keep DB probes outside the service cgroup."""
    from probe import database_client

    run = client.run
    cmd, env = database_client(run.work)
    query = "SELECT xact_commit+xact_rollback FROM pg_stat_database WHERE datname=current_database()"

    def transactions():
        return int(subprocess.check_output([*cmd, "-c", query], env=env, timeout=8))

    with run.stage("idle_startup"):
        time.sleep(8)
    with run.stage("no_clients"):
        before = transactions()
        for _ in range(5):
            time.sleep(14)
            run.guard()
            require_heartbeat(client.sample_database())
        delta = transactions() - before
        check(delta >= 0, "idle_counters_reset")
        return delta


def compare(first, second):
    if first.get("tree_sha256") and first.get("tree_sha256") == second.get("tree_sha256"):
        return {"comparable": False, "reason": "identical_build_inputs"}
    if any(x["status"] != "passed" for x in (first, second)):
        return {"comparable": False, "reason": "incomplete_pair"}
    check(
        first["tier_mib"] == second["tier_mib"] and first["input_sha256"] == second["input_sha256"] == SHA,
        "mismatch",
    )

    def difference(x, y):
        return dict(
            baseline=x, candidate=y, delta=round(y - x, 5), percent=round((y - x) / x * 100, 3) if x else None
        )

    stats = {
        k: difference(v["seconds"], second["stage_stats"][k]["seconds"])
        for k, v in first["stage_stats"].items()
    }
    return dict(
        comparable=True,
        stage_seconds=stats,
        elapsed=difference(first["elapsed_s"], second["elapsed_s"]),
        memory_peak=difference(first["group_memory_peak"], second["group_memory_peak"]),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "candidate"):
        parser.add_argument("--" + name, type=Path, required=True)
        parser.add_argument("--" + name + "-sha", required=True)
        parser.add_argument("--" + name + "-tree")
    parser.add_argument("--mib", type=int, choices=[256, 512, 1024], required=True)
    parser.add_argument("--compact-archive", action="store_true")
    parser.add_argument("--measure-sql", action="store_true")
    parser.add_argument("--verify-catalog-recovery", action="store_true")
    a = parser.parse_args()
    if a.verify_catalog_recovery and (a.mib != 1024 or a.compact_archive):
        parser.error("Catalog recovery requires the 1 GiB pair.")
    root = check_host()
    output = root / ("reader-matrix-" + str(a.mib))
    output.mkdir(mode=0o700, exist_ok=False)
    receipt = dict(
        started=now(),
        profile="compact_archive" if a.compact_archive else "standard_pair",
        measure_sql=a.measure_sql,
        tier=a.mib,
        platform=platform.platform(),
        python=platform.python_version(),
        tools={
            n: hashlib.sha256((HERE / n).read_bytes()).hexdigest()
            for n in [
                "run_matrix.py",
                "monitor.py",
                "probe.py",
                "operations.py",
                "source_inputs.py",
                "fixture.py",
                "wire.py",
                "truth.py",
                "formats.py",
                "boot.sh",
                "matrix.nginx.conf",
                "Matrix.Dockerfile",
            ]
        },
        actions={
            k: os.environ.get(k)
            for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB", "ImageVersion", "ImageOS")
        },
    )
    try:
        check(a.baseline_sha == BASELINE and a.baseline.resolve() != a.candidate.resolve(), "source_inputs")
        receipt["docker"] = docker_config()
        receipt["replay"] = verify()
        receipt["machine"] = dict(
            cpu=next(
                (
                    s.split(":")[-1].strip()
                    for s in Path("/proc/cpuinfo").read_text().splitlines()
                    if s.startswith("model name")
                ),
                None,
            ),
            kernel=platform.release(),
        )
        storage = {"runner": root, "docker": Path(receipt["docker"]["DockerRootDir"])}
        records = []
        if a.compact_archive:
            require_compact_archive("candidate", a.mib, None, False)
        for variant in (("candidate",) if a.compact_archive else ("baseline", "candidate")):
            try:
                records.append(
                    case(
                        root,
                        output,
                        storage,
                        variant,
                        getattr(a, variant),
                        getattr(a, variant + "_sha"),
                        a.mib,
                        getattr(a, variant + "_tree"),
                        compact_archive=a.compact_archive,
                        measure_sql=a.measure_sql,
                    )
                )
            except Exception as error:
                err = {"variant": variant, "status": "failed", **error_info(error)}
                records.append(err)
                write(output / (variant + "-harness-error.json"), err)
        receipt["results"] = [
            {k: r.get(k) for k in ("variant", "status", "reason", "tree_sha256", "revision", "stage")}
            for r in records
        ]
        if a.compact_archive:
            receipt["comparison"] = {"comparable": False, "reason": "compact_candidate_only"}
            return int(records[0]["status"] != "passed")
        receipt["comparison"] = compare(*records)
        if not receipt["comparison"]["comparable"]:
            return 1
        if a.verify_catalog_recovery:
            # Keep the timed control and candidate identical. Run the destructive
            # stop and reclassification scenario in its own empty instance.
            extra = output / "catalog-recovery"
            extra.mkdir()
            recovery = case(root, extra, storage, "candidate", a.candidate, a.candidate_sha,
                            a.mib, a.candidate_tree, catalog_recovery=True)
            receipt["catalog_recovery"] = {k: recovery.get(k) for k in ("status", "reason", "stage", "revision")}
            if recovery["status"] != "passed":
                return 1
        return 0
    except Exception as error:
        receipt["preflight_error"] = error_info(error)
        print(receipt["preflight_error"], flush=True)
        return 2
    finally:
        receipt["finished"] = now()
        write(output / "pair.json", receipt)


if __name__ == "__main__":
    sys.exit(main())
