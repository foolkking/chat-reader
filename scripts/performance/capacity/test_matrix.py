"""Isolated tests: no network, Docker, live app or PostgreSQL. Keep all temporary data under TEMP."""

import ast
from contextlib import contextmanager, nullcontext
import gzip
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock
from urllib.parse import parse_qs, urlsplit

import fixture
import monitor
import probe
import run_matrix
from samples import Sample, ident, js, jsonl, zipped, info
from source_inputs import BASELINE, FILES, DIRS, check_identity, fingerprint, walk
from truth import Reject


class Contracts(unittest.TestCase):
    def test_sparse_append_requires_reused_objects_new_links_and_exact_body_order(self):
        from operations import verify_sparse_append
        t = Sample(project=False).truth()
        target, turns, original = ident(1000), (0, 1, 2), ["untouched"]
        assets = []
        messages = [dict(id=ident(1001), current_version=dict(display_text=original[0]))]
        for i in turns:
            aid = ident(1100 + i)
            for k in (2 * i, 2 * i + 1):
                messages.append(dict(id=ident(1200 + k), role=("user", "assistant")[k % 2],
                                     conversation_id=target, current_version=dict(
                                         id=ident(1300 + k), display_text=t.body(k).replace(t.aid[i], aid))))
            assets.append(dict(id=aid, conversation_id=target, current_occurrence_count=1,
                               asset_object=dict(id=t.oid[i], status="available", **t.object(i)),
                               occurrences=[dict(message_id=messages[-2]["id"], is_current_version=True,
                                                 message_version_id=messages[-2]["current_version"]["id"])]))

        def verify():
            client = Mock()
            client.get.side_effect = [dict(items=assets[::-1]), dict(items=messages, total=len(messages))]
            verify_sparse_append(client, t, target, original, turns)
            self.assertEqual(client.consume.call_count, len(turns))

        verify()
        for row, key, value in [
            (assets[1]["asset_object"], "id", ident(1500)),
            (assets[1]["occurrences"][0], "message_id", t.mid[2]),
            (messages[3]["current_version"], "display_text", t.body(2)),
            (messages[4]["current_version"], "display_text", t.body(1)),
        ]:
            with self.subTest(field=key), patch.dict(row, {key: value}), self.assertRaises(Reject):
                verify()

    def test_archive_recovery_reads_every_page_and_rejects_duplicate_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Mock()
            client.run.work = Path(tmp)
            client.run.stage.side_effect = lambda name: nullcontext()
            sid, aid = str(probe.uuid4()), str(probe.uuid4())
            client.analyze_archive.return_value = ("/api/adaptive-import/sessions", sid, aid, {}, None)
            root = Path(tmp) / "data" / "imports" / sid
            root.mkdir(parents=True)
            (root / f"archive-{aid}-old.json").write_bytes(b"previous")
            names = ["conversation.md", "manifest.json", *(fixture.asset_name(i) for i in range(fixture.N))]
            member = str(probe.uuid4())
            offsets = []

            def get(route, method="GET", **kwargs):
                if method == "PUT":
                    self.assertEqual(kwargs["data"]["changes"], [{"member_id": member, "use": "excluded"}])
                    raise probe.Reject("reached_publication")
                params = parse_qs(urlsplit(route).query)
                offset = int(params["offset"][0])
                offsets.append(offset)
                rows = [dict(path=name, member_id=member, use="attachment") for name in names[offset:offset+135]]
                return dict(classification_version=1, offset=offset, limit=135, members=rows,
                            member_count=len(names), has_more=offset + 135 < len(names))

            client.get.side_effect = get
            with self.assertRaisesRegex(probe.Reject, "reached_publication"):
                probe.Probe.verify_catalog_recovery(client)
            self.assertEqual(offsets, list(range(0, 15002, 135)))
            names[-1] = names[0]
            with self.assertRaisesRegex(probe.Reject, "duplicate_or_foreign"):
                probe.Probe.verify_catalog_recovery(client)

    def test_compact_only_runs_the_two_dedicated_profiles(self):
        workload = Mock()
        with patch.dict("os.environ", {}, clear=True):
            for tier, operations in ((256, False), (512, True)):
                run_matrix.require_compact_profile(tier, workload, operations)
                with self.assertRaises(Reject):
                    run_matrix.require_compact_profile(tier, None, operations)
                with self.assertRaises(Reject):
                    run_matrix.require_compact_profile(tier, workload, not operations)
                with patch.dict("os.environ", MATRIX_PRELOAD="1"), self.assertRaises(Reject):
                    run_matrix.require_compact_profile(tier, workload, operations)
            for operations in (True, False):
                with self.assertRaises(Reject):
                    run_matrix.require_compact_profile(1024, workload, operations)

    def test_compact_proof_requires_live_web_single_supervisor_and_fresh_heartbeat(self):
        cmd = "python -B -m app.workers.compact_server --web-entry /front/apps/web/server.js"
        self.assertEqual(monitor.role("python", cmd), "api_supervisor")
        roles = {role: {"processes": 1} for role in ("postgres", "nginx", "web", "api_supervisor")}
        run = Mock(compact=True, tier=256)
        run.sample.return_value = {"roles": roles}
        monitor.Run.require_services(run, "service_exit")
        run.tier = 1024
        with self.assertRaises(Reject):
            monitor.Run.require_services(run, "service_exit")
        run.tier = 512
        monitor.Run.require_services(run, "service_exit")
        run.tier = 256
        for name in roles:
            run.sample.return_value = {"roles": {k: v for k, v in roles.items() if k != name}}
            with self.assertRaises(Reject):
                monitor.Run.require_services(run, "service_exit")
        run.sample.return_value = {"roles": roles}
        run.compact = False
        with self.assertRaises(Reject):
            monitor.Run.require_services(run, "service_exit")
        run.compact = True
        roles["api_supervisor"]["processes"] = 2
        with self.assertRaises(Reject):
            monitor.Run.require_services(run, "service_exit")
        run_matrix.require_heartbeat({"heartbeat_age_ms": 45_000})
        for age in (None, False, -1, 45_001):
            with self.assertRaises(Reject):
                run_matrix.require_heartbeat({"heartbeat_age_ms": age})

    def test_idle_pair_counts_probes_without_skipping_heartbeat_or_reset_checks(self):
        for after, age, expected in ((335, 30_000, 235), (99, 30_000, None), (335, 45_001, None)):
            client = Mock()
            client.run.stage.side_effect = lambda name: nullcontext()
            client.sample_database.side_effect = [{"heartbeat_age_ms": 1000}] * 4 + [{"heartbeat_age_ms": age}]
            with (patch("probe.database_client", return_value=(["isolated-psql"], {})) as db,
                  patch("run_matrix.subprocess.check_output", side_effect=[b"100", str(after).encode()]),
                  patch("run_matrix.time.sleep") as sleep):
                if expected is None:
                    with self.assertRaisesRegex(Reject, "idle_counters_reset" if after < 100 else "missing_compact_heartbeat"):
                        run_matrix.measure_idle(client)
                else:
                    self.assertEqual(run_matrix.measure_idle(client), expected)
            db.assert_called_once_with(client.run.work)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [8] + [14] * 5)
            self.assertEqual(client.run.guard.call_count, 5)
            self.assertEqual(client.sample_database.call_count, 5)

    def test_compact_writes_require_the_full_operation_or_five_actor_driver(self):
        import operations
        import peer_operations

        for driver in (operations.exercise, peer_operations.exercise):
            with patch.dict("os.environ", {}, clear=True):
                run_matrix.require_compact_profile(256, driver, True)
                with patch.dict("os.environ", MATRIX_PRELOAD="1"), self.assertRaises(Reject):
                    run_matrix.require_compact_profile(256, driver, True)
        with self.assertRaises(Reject):
            run_matrix.require_compact_profile(256, peer_operations.exercise_cohorts, True)

    def test_compact_burst_is_separate_from_all_existing_profiles(self):
        import simultaneous
        import peer_operations

        args = ["candidate", 256, simultaneous.exercise, True, True, False]
        with patch.dict("os.environ", {"MATRIX_PROFILE": "simultaneous"}, clear=True):
            run_matrix.require_compact_burst(*args)
            with self.assertRaises(Reject):
                run_matrix.require_compact_profile(256, simultaneous.exercise, True)
            for index, value in ((0, "baseline"), (1, 512), (1, 1024), (2, simultaneous.expand),
                                 (2, peer_operations.exercise), (2, None), (3, False), (4, False), (5, True)):
                changed = args.copy()
                changed[index] = value
                with self.subTest(index=index, value=value), self.assertRaises(Reject):
                    run_matrix.require_compact_burst(*changed)
            for key, value in (("MATRIX_PRELOAD", "1"), ("MATRIX_COMPACT_WEB", "1"),
                               ("MATRIX_PROFILE", "expanded")):
                with patch.dict("os.environ", {key: value}), self.assertRaises(Reject):
                    run_matrix.require_compact_burst(*args)
            with patch.dict(simultaneous.TARGETS, {256: 10}), self.assertRaises(Reject):
                run_matrix.require_compact_burst(*args)

    def test_compact_boot_accepts_each_driver_and_rejects_ambiguous_profiles(self):
        script = Path(__file__).with_name("boot.sh").read_text(encoding="utf-8")
        # Run just the actual shell preflight, without touching initdb or services.
        preflight = script[script.index("buffers=12MB"):script.index("gosu postgres postgres -h")]
        for tier in (256, 512, 1024):
            for users, operations in ((0, 0), (1, 0), (0, 1), (1, 1)):
                with self.subTest(tier=tier, users=users, operations=operations):
                    check = subprocess.run(
                        ["bash", "-eu", "-c", preflight + '\ntest "$buffers" = 4MB'],
                        env={"MATRIX_COMPACT_WEB": "1", "GROUP_BYTES": str(tier << 20),
                             "MATRIX_MULTI_USER": str(users), "MATRIX_OPERATIONS": str(operations)},
                        capture_output=True,
                    )
                    allowed = (tier, users, operations) in {(256, 1, 0), (256, 0, 1), (512, 0, 1)}
                    self.assertEqual(check.returncode, 0 if allowed else 2, check.stderr)

    def test_simultaneous_operations_use_the_multi_user_gateway_without_changing_single_runs(self):
        script = Path(__file__).with_name("boot.sh").read_text(encoding="utf-8")
        setup = script[script.index('if [[ "${MATRIX_MULTI_USER:-}"'):script.index('if [[ "${MATRIX_OPERATIONS:-}"')]
        config = Path(__file__).with_name("matrix.nginx.conf").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp, "test.conf")
            shell = setup.replace("/etc/nginx/nginx.conf", '"$SAMPLE"').replace("nginx -t", "test -s \"$SAMPLE\"")
            for key in ("MATRIX_MULTI_USER", "MATRIX_OPERATION_BURST", None):
                target.write_text(config, encoding="utf-8")
                env = {"SAMPLE": str(target)}
                if key:
                    env[key] = "1"
                subprocess.run(["bash", "-eu", "-c", shell], env=env, check=True, capture_output=True)
                actual = target.read_text(encoding="utf-8")
                if key:
                    self.assertIn("worker_connections 4096;", actual)
                    self.assertIn("gateway.sock backlog=2048;", actual)
                else:
                    self.assertEqual(actual, config)

    def test_compact_archive_is_a_separate_candidate_experiment(self):
        script = Path(__file__).with_name("boot.sh").read_text(encoding="utf-8")
        preflight = script[script.index("buffers=12MB"):script.index("gosu postgres postgres -h")]
        with patch.dict("os.environ", {}, clear=True):
            for tier in (256, 512):
                run_matrix.require_compact_archive("candidate", tier, None, False)
                for variant, mib, workload, operations in (
                    ("baseline", tier, None, False), ("candidate", 1024, None, False),
                    ("candidate", tier, Mock(), False), ("candidate", tier, None, True),
                ):
                    with self.assertRaises(Reject):
                        run_matrix.require_compact_archive(variant, mib, workload, operations)
                for flags in ({}, {"MATRIX_OPERATIONS": "1"}, {"MATRIX_MULTI_USER": "1"}):
                    result = subprocess.run(
                        ["bash", "-eu", "-c", preflight + '\ntest "$buffers" = 4MB'],
                        env={"MATRIX_COMPACT_WEB": "1", "MATRIX_ARCHIVE": "1", "MATRIX_SQL": "1",
                             "GROUP_BYTES": str(tier << 20), **flags}, capture_output=True,
                    )
                    self.assertEqual(result.returncode, 2 if flags else 0, result.stderr)

    def test_cpu_ticks_of_reaped_children_are_separate_from_live_work(self):
        def read(path):
            fields = ["S"] + ["0"] * 21
            fields[11:15] = ["3", "7", "13", "17"]
            return {"cgroup.procs": "123 456", "comm": "postgres", "cmdline": "",
                    "stat": "1 (name with ) space) " + " ".join(fields)}[path.name]

        with (patch.object(monitor, "read", read), patch.object(monitor.os, "sysconf", return_value=4096, create=True),
              patch.object(monitor, "anonymous_rss", return_value=None),
              patch.object(monitor, "process_memory", return_value=None)):
            stats = monitor.processes(Path("isolated"))["postgres"]
        self.assertEqual((stats["processes"], stats["cpu_ticks_live"], stats["cpu_ticks_reaped"]), (2, 20, 60))

    def test_open_unlinked_regular_files_are_counted_once_until_last_close(self):
        objects = {}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "allocated"
            with path.open("wb") as handle, os.fdopen(os.dup(handle.fileno()), "wb") as duplicate:
                handle.write(b"b" * 16384)
                handle.flush()
                size = os.fstat(duplicate.fileno())
                key = size.st_dev, size.st_ino
                path.unlink()
                self.assertTrue(monitor.unlinked_files(Path("/proc/self"), objects))
                self.assertEqual(objects[key], size.st_blocks * 512)
                handle.close()
                single = {}
                self.assertTrue(monitor.unlinked_files(Path("/proc/self"), single))
                self.assertEqual(single[key], objects[key])
            closed = {}
            self.assertTrue(monitor.unlinked_files(Path("/proc/self"), closed))
            self.assertNotIn(key, closed)
            self.assertFalse(monitor.unlinked_files(Path(tmp), {}))

    def test_limits(self):
        for tier in (256, 512, 1024):
            args = run_matrix.create_args("sha256:" + "f" * 64, Path("/tmp/isolated"), "a" * 24, tier)
            self.assertEqual(args.count("--network=none"), 1)
            for option in (
                "--cgroupns=private",
                "--cpu-period=100000",
                "--cpu-quota=100000",
                f"--memory={tier}m",
                f"--memory-swap={tier}m",
            ):
                self.assertIn(option, args)
            self.assertFalse(any(a.startswith(("--privileged", "--volumes-from", "--publish")) for a in args))
            self.assertIn("type=volume,dst=/var/lib/postgresql/data", args)
            self.assertNotIn("docker.sock", str(args))

    def test_local_refusal(self):
        with patch.dict("os.environ", {}, clear=True), patch("subprocess.run", side_effect=AssertionError):
            with self.assertRaises(Reject):
                run_matrix.check_host()

    def test_ownership(self):
        owner = run_matrix.Owned("b" * 24, {})
        owner.cid = "d" * 64
        with patch(
            "run_matrix.command",
            return_value=json.dumps([owner.cid, {"reader.matrix.owner": "x"}, {}, "none", []]),
        ) as run:
            with self.assertRaises(Reject):
                owner.remove()
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][0], "inspect")

    def test_mismatched_input(self):
        with self.assertRaises(ValueError):
            check_identity("baseline", "b" * 40, "x")
        with self.assertRaises(ValueError):
            check_identity("candidate", "workspace", "x")
        with self.assertRaises(ValueError):
            check_identity("candidate", "workspace", "x", "y")
        check_identity("baseline", BASELINE, "x")
        check_identity("candidate", "workspace", "x", "x")

    def test_skip_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            for name in (".env", ".env.local", "token.pem", "secret.key", "test.log", "keep.ts"):
                (base / name).touch()
            self.assertEqual(list(walk(base, base)), [base / "keep.ts"])

    def test_storage_source_closure_without_runtime_data(self):
        modules = {f"apps/api/app/services/storage/{name}.py"
                   for name in ("__init__", "disk_admission", "local_storage")}
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            for directory in DIRS:
                (base / directory).mkdir(parents=True, exist_ok=True)
            for path in set(FILES) | modules | {
                "apps/api/storage/imports/raw.zip", "apps/api/app/services/storage/secret.db",
                "apps/api/app/services/storage/imports/raw.zip", "apps/api/app/storage/data.json",
            }:
                (base / path).parent.mkdir(parents=True, exist_ok=True)
                (base / path).touch()
            manifest = fingerprint(base)["manifest"]
            self.assertEqual({p for p in manifest if "/storage/" in p}, modules)
            self.assertIn("apps/web/playwright.config.ts", manifest)
            (base / "apps/api/app/services/storage/local_storage.py").unlink()
            with self.assertRaisesRegex(ValueError, "missing input"):
                fingerprint(base)

    def test_chunk_writer_is_staged_only_for_revisions_that_use_it(self):
        writer = "apps/api/app/services/storage/upload_chunk.py"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            base = root / "source"
            for directory in DIRS:
                (base / directory).mkdir(parents=True, exist_ok=True)
            for path in FILES:
                (base / path).parent.mkdir(parents=True, exist_ok=True)
                (base / path).touch()
            legacy = fingerprint(base)
            self.assertNotIn(writer, legacy["manifest"])
            for consumer in ("extension_transfer.py", "adaptive_import/web_upload.py"):
                endpoint = base / "apps/api/app/services" / consumer
                endpoint.parent.mkdir(parents=True, exist_ok=True)
                endpoint.write_bytes(b"from app.services.storage.upload_chunk import write_verified_chunk\n")
                with self.assertRaisesRegex(ValueError, "missing input.*upload_chunk"):
                    fingerprint(base)
                endpoint.unlink()
            (base / writer).write_bytes(b"def write_verified_chunk(): pass\n")
            (base / writer).with_name("unrelated.py").touch()
            staged = root / "stage"
            manifest = fingerprint(base, staged)["manifest"]
            self.assertEqual(set(manifest) - set(legacy["manifest"]), {writer})
            self.assertEqual((staged / writer).read_bytes(), (base / writer).read_bytes())
            self.assertFalse((staged / writer).with_name("unrelated.py").exists())
            (base / writer).write_bytes(b"def write_verified_chunk(): return 1\n")
            self.assertNotEqual(fingerprint(base)["manifest"][writer], manifest[writer])

    def test_exit_evidence_is_sanitized(self):
        with tempfile.TemporaryDirectory() as folder:
            wire = Path(folder)
            (wire / "step").write_text("service_exit\n")
            (wire / "service-exit").write_text("api 1\n")
            (wire / "stopped").write_text("1\n")
            self.assertEqual(monitor.boot_diagnostics(wire),
                             dict(step="service_exit", service="api", exit_code=1, script_exit=1))
            (wire / "step").write_text("unsafe-value")
            (wire / "service-exit").write_text("unsafe-value 2")
            (wire / "error-line").write_text("37\n")
            self.assertEqual(monitor.boot_diagnostics(wire), dict(step="docker", script_exit=1, script_line=37))
        tail = ("Cookie: unsafe-value\nModuleNotFoundError: No module named 'app.services.storage'\n"
                "ValueError: unsafe-value\nunknown.PrivateError: unsafe-value")
        self.assertEqual(run_matrix.log_diagnostics(tail),
                         dict(exceptions=["ModuleNotFoundError", "ValueError"], signals=["storage_module_missing"]))
        sample = "bounded_import_pressure phase=commit point=final available=99 admitted=54 anon=None pending=8"
        data = run_matrix.log_diagnostics("\n".join((
            tail, "WARNING: " + sample, sample + " unsafe-value", sample.replace("final", "unsafe-value"),
            sample.replace("99", "99999999999999999"), sample.replace("None", "-1"),
        )))
        self.assertEqual(data["pressure_bytes"], [
            dict(phase="commit", point="final", available=99, admitted=54, anon=None, pending=8),
        ])
        self.assertNotIn("unsafe-value", json.dumps(data))

    def test_log_failure_preserves_cleanup_and_original_failure(self):
        result = {"status": "failed", "reason": "service_exited"}
        owner = run_matrix.Owned("b" * 24, result)
        owner.cid = "d" * 64
        inspected = json.dumps([owner.cid, {"reader.matrix.owner": owner.token},
                                {"Error": "unsafe-value"}, "none", []])
        with patch("run_matrix.command", side_effect=[inspected, TimeoutError(), ""]) as cmd:
            owner.remove()
        self.assertEqual([call.args[0][0] for call in cmd.call_args_list], ["inspect", "logs", "rm"])
        self.assertEqual(result["reason"], "service_exited")
        self.assertEqual(result["diagnostics_error"]["reason"], "TimeoutError")
        self.assertNotIn("unsafe-value", json.dumps(result))
        self.assertTrue(owner.removed)

    def test_only_fixed_cycle_labels_and_bounded_numbers_leave_the_container(self):
        login = dict(event="api_request_completed", method="POST", route_template="/api/auth/login",
                     status=503, busy_reason="queue_timeout", verify_ms=0, queue_ms=1500, request_id="unsafe-value")
        plugin_status = dict(event="api_request_completed", method="GET",
                             route_template="/api/extension/v1/imports/{iid}", status=200,
                             duration_ms=12, request_id="unsafe-value", authorization="unsafe-value")
        rows = [login, dict(login, busy_reason="unsafe-value", queue_ms=-5, verify_ms="unsafe-value"),
                dict(login, status=200, committed=True, busy_reason=None, verify_ms=80.1),
                plugin_status, dict(plugin_status, duration_ms=7000),
                dict(plugin_status, status=503, duration_ms=9500),
                dict(plugin_status, route_template="/api/extension/v1/imports/unsafe-value"),
                dict(plugin_status, method=["unsafe-value"]),
                dict(plugin_status, route_template={"unsafe-value": True}),
                dict(plugin_status, status=True, duration_ms=1),
                dict(event="offline_worker_cycle", forked=True, exited_cleanly=True, prepare_ms=9.1, payload="unsafe-value")]
        wire = "".join(json.dumps(row) + "\n" for row in rows).encode() + b"x\n" * 512
        result = run_matrix._scan_log(io.BytesIO(wire))
        self.assertNotIn("unsafe-value", json.dumps(result))
        cycles = result["cycles"]
        self.assertEqual(cycles["login_queue_timeout"]["queue_ms"]["p95"], 1500)
        self.assertEqual(cycles["login_committed"]["verify_ms"]["p50"], 80.1)
        self.assertEqual(cycles["offline_fork_clean_exit"]["prepare_ms"]["max"], 9.1)
        self.assertEqual(cycles["login_other"], {"count": 1})
        self.assertEqual(cycles["extension_status_http_200"], {
            "count": 2, "duration_ms": {"n": 2, "p50": 12, "p95": 7000, "max": 7000},
        })
        self.assertEqual(cycles["extension_status_http_503"], {
            "count": 1, "duration_ms": {"n": 1, "p50": 9500, "p95": 9500, "max": 9500},
        })
        data = run_matrix.CycleMeasurements()
        for category in ("auto_scan", "append", "import", "scan", "analysis", "rebuild",
                         "unsafe-value", ["unsafe-value"]):
            data.observe(json.dumps(dict(event="data_worker_cycle", category=category, forked=False,
                                         exited_cleanly=True, prepare_ms=125, claim_ms=-1, payload="unsafe-value")))
        self.assertEqual(data.summary(), {
            f"{category}_cold_clean_exit": {"count": 1, "prepare_ms": {"n": 1, "p50": 125, "p95": 125, "max": 125}}
            for category in ("auto_scan", "append", "import", "scan", "analysis", "rebuild")})
        worker = run_matrix.CycleMeasurements()
        for pending in (True, False, "unsafe-value"):
            worker.observe(json.dumps(dict(event="offline_worker_cycle", forked=True, exited_cleanly=False,
                                           reconciliation_pending=pending)))
        self.assertEqual(worker.summary(), {
            "offline_fork_failed_exit": {"count": 3}, "offline_fork_reconciliation_pending": {"count": 1}})

    def test_template_diagnostics_keep_only_exact_classifications_across_a_busy_tail(self):
        lines = (b"compact_template_unavailable\nworker_template_ready_timeout\n"
                 b"worker_template_retry_eligible\nworker_template_retry_eligible: not a label\n"
                 b"worker_template_ready_timeout\n" + b"unrelated\n" * 300)
        result = run_matrix._scan_log(io.BytesIO(lines))
        self.assertEqual(result["template_events"], {
            "compact_template_unavailable": 1, "worker_template_ready_timeout": 2,
            "worker_template_retry_eligible": 1,
        })
        self.assertNotIn("not a label", str(result))

    def test_pressure_history_survives_busy_tail_without_persisting_log_content(self):
        row = b"bounded_import_pressure phase=commit point=unit available=1 admitted=2 anon=3 pending=4\n"
        data = run_matrix._scan_log(io.BytesIO(
            b"bounded_import_admission available=None required=5\r\n"
            b"bounded_import_admission available=2 required=3 unsafe-value\n"
            b"bounded_import_admission available=-1 required=3\n"
            b"unsafe-value " + row + b"x" * 8192 + row + b"unsafe-value\n" * 5000
            + b"ValueError: unsafe-value\n"
        ))
        self.assertEqual(data["admission_count"], 1)
        self.assertEqual(data["admission_bytes"], [dict(available=None, required=5)])
        self.assertEqual(data["pressure_count"], 1)
        self.assertEqual(data["pressure_bytes"], [
            dict(phase="commit", point="unit", available=1, admitted=2, anon=3, pending=4),
        ])
        self.assertEqual(data["exceptions"], ["ValueError"])
        self.assertNotIn("unsafe-value", json.dumps(data))
        data = run_matrix._scan_log(io.BytesIO(300 * row + row.replace(b"unit", b"final")))
        self.assertEqual(data["pressure_count"], 301)
        self.assertEqual(len(data["pressure_bytes"]), 256)
        self.assertEqual(data["pressure_bytes"][-1]["point"], "final")
        data = run_matrix._scan_log(io.BytesIO(row[:-1]))
        self.assertNotIn("pressure_bytes", data)
        self.assertNotIn("pressure_count", data)
        self.assertEqual(run_matrix._scan_log(io.BytesIO(b"RuntimeError: partial"))["exceptions"],
                         ["RuntimeError"])

    def test_kernel_events(self):
        m = dict(memory_events={}, swap=0, free={"runner": monitor.FLOOR + 1})
        self.assertIsNone(monitor.stop_reason(m, 900, False))
        self.assertEqual(monitor.stop_reason(m, 9001, False), "observation_timeout")
        self.assertEqual(monitor.stop_reason(m, 1, True), "service_exited")
        self.assertEqual(monitor.stop_reason(dict(m, free={"runner": 1}), 1, False), "disk_protection")
        self.assertEqual(monitor.stop_reason(dict(m, swap=12), 1, False), "swap_contract")
        self.assertEqual(
            monitor.stop_reason(dict(m, memory_events={"oom_kill": 2}), 1, True), "cgroup_oom_kill"
        )
        self.assertNotEqual(monitor.classify("service_exited"), "oom")
        self.assertNotEqual(monitor.classify("IMPORT_RESOURCE_WAIT_EXPIRED"), "observation_stopped")

    def test_stage_log_and_failure_receipts(self):
        def sample(cpu, kills=0):
            return dict(cpu={"usage_usec": cpu}, current=100, peak=120, roles={}, swap=0,
                        free={"runner": monitor.FLOOR + 1}, memory_events={"oom_kill": kills})

        for failure in (None, "login_failed", "cgroup_oom_kill"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                with patch("monitor.os.sysconf", create=True, return_value=100), \
                        patch("monitor.time.monotonic", return_value=100) as clock, \
                        patch("monitor.time.perf_counter_ns", side_effect=[0, 20, 30, 100, 130, 150]), \
                        patch("monitor.time.thread_time_ns", side_effect=[0, 5, 8, 50, 56, 59]), \
                        patch("monitor.snapshot", side_effect=[sample(20), sample(45, int(failure == "cgroup_oom_kill"))]):
                    run = monitor.Run(root, root, 512, {"runner": root}, Mock())
                    run.group = root
                    clock.return_value = 110
                    with (self.assertRaises(Reject) if failure else nullcontext()) as caught:
                        with run.stage("login"):
                            clock.return_value = 112.5
                            if failure == "login_failed":
                                raise Reject(failure)
                    if failure:
                        self.assertEqual(caught.exception.code, failure)
                    result = run.finish()
                    stats = result["stage_stats"]["login"]
                    self.assertEqual(result["collector_including_log"],
                                     dict(samples=2, wall_ns=80, thread_cpu_ns=17))
                events = [json.loads(line) for line in (root / "events.jsonl").read_text().splitlines()]
                self.assertEqual([r["event"] for r in events],
                                 ["start", "sample", "stage_started", "sample", "stage_finished"])
                self.assertEqual(events[-1]["seconds"], 12.5)
                self.assertEqual(events[-1]["stage_seconds"], 2.5)
                self.assertEqual([(r["collection_wall_ns"], r["collection_thread_cpu_ns"])
                                  for r in events if r["event"] == "sample"], [(20, 5), (30, 6)])
                self.assertEqual(stats["seconds"], 2.5)
                for row in (stats, events[-1]):
                    self.assertIs(row["completed"], failure is None)
                    self.assertEqual(row["cpu_usec"], 25)

    def test_roles(self):
        names = {
            monitor.role(*x)
            for x in [
                ("postgres", ""),
                ("nginx", ""),
                ("python", "python -B -m uvicorn app.main:app"),
                ("python", "python -B -m app.workers.import_worker"),
                ("next-server (v", ""),
            ]
        }
        self.assertEqual(names, monitor.ROLES)
        self.assertEqual(monitor.role("python", "python -B -m app.workers.execution_child"), "worker_executor")

    def test_proportional_pages_have_units_and_unavailable_is_not_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(monitor.process_memory(root), {})
            p = root / "smaps_rollup"
            p.write_text("aabb-ccdd ---p 0000 00:00 0 [rollup]\nRss: 40 kB\nPss: 24 kB\n"
                         "Pss_Anon: 16 kB\nPss_File: 8 kB\nPrivate_Dirty: 7 kB\n")
            self.assertEqual(monitor.process_memory(root), {
                "pss": 24576, "pss_anon": 16384, "pss_file": 8192, "private_dirty": 7168,
            })
            p.write_text("Pss: 123 bytes\n")
            self.assertEqual(monitor.process_memory(root), {})

    def test_anon_rss_is_independent_of_smaps_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(monitor.anonymous_rss(root))
            for raw in ("RssAnon: 5 MB", "RssAnon: 1", "RssAnon: -2 kB", "VmRSS: 12 kB"):
                (root / "status").write_text(raw)
                self.assertIsNone(monitor.anonymous_rss(root))
            for value in (0, 7):
                (root / "status").write_text(f"Name: postgres\nRssAnon:\t{value} kB\n")
                self.assertEqual(monitor.anonymous_rss(root), value * 1024)
                self.assertEqual(monitor.process_memory(root), {})

    def test_activity_sample_requires_isolated_socket_and_only_numeric_counters(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Mock(work=Path(directory))
            p = probe.Probe(run, "test-only")
            with patch("probe.subprocess.check_output") as command:
                with self.assertRaises(Reject):
                    p.sample_database()
                command.assert_not_called()
                self.assertIsNone(p.next_db_sample)
                row = dict(clients=4, idle=2, in_transaction=2, idle_in_transaction=0,
                           waiting_lock=0, wal_position=723, heartbeat_age_ms=None)
                with patch.object(Path, "is_socket", return_value=True):
                    for bad in (dict(row, query="unsafe"), dict(row, clients=True),
                                dict(row, wal_position=-1), dict(row, idle=None)):
                        command.return_value = json.dumps(bad).encode()
                        with self.assertRaises(Reject):
                            p.sample_database()
                    run.log.assert_not_called()
                    command.return_value = json.dumps(row).encode()
                    p.sample_database()
                self.assertEqual(run.log.call_args.args, ("pg_activity",))
                self.assertEqual(run.log.call_args.kwargs["idle"], 2)
                self.assertIsNotNone(p.next_db_sample)
                args = command.call_args.args[0]
                self.assertIn("BEGIN READ ONLY", args)
                self.assertEqual(args[args.index("-h") + 1], str(run.work / "wire" / "db"))
                self.assertIn("pid <> pg_backend_pid()", probe.PG_ACTIVITY)
                self.assertNotIn("PGPASSWORD", command.call_args.kwargs["env"])
                run.measure_sql = True
                with patch.object(Path, "is_socket", return_value=True):
                    with self.assertRaises(Reject):
                        p.sample_database()
                    command.return_value = json.dumps(dict(row, statement_calls=10, statement_evictions=0)).encode()
                    self.assertEqual(p.sample_database()["statement_calls"], 10)
                    self.assertIn("pg_stat_statements(false)", " ".join(command.call_args.args[0]))

    def test_pair(self):
        first = {
            "tree_sha256": "1",
            "tier_mib": 512,
            "input_sha256": fixture.SHA,
            "status": "passed",
            "elapsed_s": 8,
            "group_memory_peak": 56,
            "stage_stats": {"upload": {"seconds": 4}},
        }
        second = dict(first, tree_sha256="2", elapsed_s=6)
        self.assertFalse(run_matrix.compare(first, {**second, "status": "oom"})["comparable"])
        self.assertFalse(run_matrix.compare(first, first)["comparable"])
        with self.assertRaises(Reject):
            run_matrix.compare(first, {**second, "tier_mib": 256})
        data = run_matrix.compare(first, second)
        self.assertEqual(data["elapsed"]["percent"], -25)

    def test_script_syntax(self):
        root = Path(__file__).parent
        for f in root.glob("*.py"):
            ast.parse(f.read_text(encoding="utf-8-sig"))
        boot = (root / "boot.sh").read_text(encoding="utf-8-sig")
        ast.parse(boot.split("<<'PY'")[1].split("\nPY\n")[0])
        for name in (
            "app.workers.import_worker",
            "nginx",
            "server.js",
            "uvicorn",
            "postgres -h",
            "20261219_0074",
        ):
            self.assertIn(name, boot)

    def test_http(self):
        run = Mock(work=Path("."), phase="analysis")
        p = probe.Probe(run, "simulated")
        with patch("probe.Local") as local:
            r = local.return_value.getresponse.return_value.__enter__.return_value
            r.getheaders.return_value = [("Set-Cookie", "chat_reader_session=synthetic; HttpOnly; Path=/")]
            r.status = 200
            r.read.return_value = b'{"ok":true}'
            r.length = 0
            self.assertTrue(p.get("/api/health")["ok"])
            self.assertEqual(p.session, "chat_reader_session=synthetic")
            r.status = 413
            r.read.return_value = b'{"detail":{"failure":{"code":"FILE_TOO_LARGE"}}}'
            with self.assertRaises(Reject) as err:
                p.get("/api/adaptive-import/sessions")
            self.assertEqual(err.exception.code, "http_413_FILE_TOO_LARGE")
            r.status = 200
            r.length = 100
            with self.assertRaises(Reject):
                p.get("/api/health")

    def test_queued_and_expired(self):
        run = Mock(work=Path("."))
        p = probe.Probe(run, "synthetic")
        p.get = Mock(
            side_effect=[
                {
                    "state": "ANALYZING",
                    "phase": "waiting_resources",
                    "resource_wait": {"reason": "UPLOAD_MEMORY_PRESSURE", "next_retry_at": "t1"},
                },
                {"state": "ANALYZING", "phase": "checking"},
                {"state": "FAILED", "failure": {"code": "IMPORT_RESOURCE_WAIT_EXPIRED"}},
            ]
        )
        with patch("probe.time.sleep"):
            with self.assertRaises(Reject) as failure:
                p.poll(ident(1), "analysis")
        self.assertEqual(failure.exception.code, "IMPORT_RESOURCE_WAIT_EXPIRED")
        self.assertEqual(p.get.call_count, 3)
        self.assertEqual(run.log.call_args.kwargs["retry_deadlines"], 1)

    def test_stalled_memory_retries_are_incomplete_even_with_changing_attempts(self):
        for mode in ("analysis", "commit"):
            run = Mock(work=Path("."))
            p = probe.Probe(run, "synthetic")
            replies = []
            for index in range(3):
                active = {"state": "ANALYZING", "status": "processing", "phase": "persisting",
                          "processed_messages": 2200 - 10 * index, "progress": 35, "attempt_count": index}
                wait = dict(active, phase="waiting_resources", processed_messages=0, progress=10,
                            resource_wait={"reason": "UPLOAD_MEMORY_PRESSURE", "next_retry_at": f"d{index}"})
                for row in (active, wait, wait):
                    replies.append(row)
                    if mode == "commit":
                        replies.append({})
            p.get = Mock(side_effect=replies)
            with patch("probe.time.sleep"), self.assertRaises(Reject) as error:
                p.poll(ident(1), mode)
            self.assertEqual(error.exception.code, "memory_retry_loop")
            self.assertEqual(monitor.classify(error.exception.code), "resource_blocked")
            run.log.assert_called_with("memory_retry_loop", deadlines=3, max_processed=2200, max_progress=35)
            self.assertEqual(p.get.call_count, 8 if mode == "analysis" else 16)

    def test_advancing_memory_retries_and_ordinary_queues_keep_running(self):
        retries = probe.MemoryRetries()
        for i in range(10):
            self.assertEqual(retries.observe("persisting", None, None, i + 1, 10), 0)
            for _ in range(4):
                self.assertEqual(retries.observe("waiting_resources", "UPLOAD_MEMORY_PRESSURE", str(i), 0, 10), 1)
        self.assertEqual(retries.observe("analyzing", None, None, 0, 11), 0)
        for i in range(12):
            self.assertEqual(retries.observe("waiting_resources", "UPLOAD_QUEUE_FULL", str(i), 0, 0), 0)
        self.assertEqual(retries.observe("waiting_resources", "UPLOAD_MEMORY_PRESSURE", None, 0, 0), 0)

    def test_synthetic_chain(self):
        with tempfile.TemporaryDirectory() as folder:
            r = FakeRun(Path(folder))
            s = Sample(project=False)
            p = Synthetic(r, s)

            def stream(result, hashes):
                hashes.extend(s.spec.hashes)
                result.update(sha256=s.spec.sha)
                yield s.source

            with patch.multiple(
                probe,
                N=3,
                LENGTH=len(s.source),
                EACH=6,
                SHA=s.spec.sha,
                Spec=lambda *args: s.spec,
                replay=stream,
            ):
                p.execute()
            self.assertEqual(
                r.phases,
                [
                    "login",
                    "upload",
                    "analysis",
                    "preview",
                    "confirm",
                    "commit",
                    "canonical",
                    "reader_first",
                    "reader_locate",
                    "search",
                    "position",
                    "attachments",
                    "attachment_content_sample",
                    "markdown",
                    "canjson",
                    "offline_initial_generate",
                    "offline_initial_download",
                    "offline_initial_readback",
                    "offline_unchanged_generate",
                    "offline_unchanged_download",
                    "offline_unchanged_readback",
                ],
            )
            self.assertEqual(p.downloads, 2)
            self.assertEqual(p.object_reads, 3)


class FakeRun:
    def __init__(self, work):
        self.work = work
        self.phases = []
        (self.work / "data" / "offline").mkdir(parents=True)

    @contextmanager
    def stage(self, name):
        self.phases.append(name)
        yield

    def log(self, *args, **kwargs):
        pass

    def guard(self):
        pass


class Synthetic(probe.Probe):
    def __init__(self, r, s):
        super().__init__(r, "test-only")
        self.s = s
        self.downloads = 0
        self.object_reads = 0
        self.truth = s.truth()

    def database(self, t):
        t.bind(self.s.rows, self.s.counts)

    def get(self, route, method="GET", **kw):
        s = self.s
        path = urlsplit(route).path
        query = parse_qs(urlsplit(route).query)
        if path == "/api/auth/session":
            return dict(authenticated=bool(self.session), user_id=ident(50))
        if path == "/api/auth/login":
            self.session = "synthetic"
            return dict(authenticated=True, user_id=ident(50))
        if path == "/api/adaptive-import/sessions":
            sent = b"".join(kw["stream"])
            assert len(sent) == int(kw["headers"]["Content-Length"]) and s.source in sent
            return dict(import_id=s.sid, sources=[dict(artifact_id=s.zipid, byte_size=len(s.source))])
        if path.endswith("/source-preview"):
            return dict(
                import_id=s.sid,
                group_id=ident(90),
                conversation_count=1,
                sources=[dict(archive=dict(artifact_id=s.zipid, sha256=s.spec.sha, path="conversation.md"))],
                preview=dict(message_count=6, title=s.title, messages=[None] * 12),
            )
        if path.endswith("sessions/" + s.sid):
            return dict(
                state="READY",
                group_count=1,
                conversation_count=1,
                message_count=6,
                total_bytes=len(s.source),
                groups=[dict(id=ident(90))],
                updated_at="v1",
            )
        if path.endswith("/commit"):
            return dict(import_id=s.sid)
        if path.endswith("/status"):
            return dict(status="committed", conversation_count=1, message_count=6, conversation_ids=[s.cid])
        if path.startswith("/api/tasks/"):
            return dict(status="committed")
        if path == "/api/conversations/" + s.cid:
            return s.summary
        if path.endswith("/reader-turn"):
            k = self.truth.mid.lookup(query["anchor_message_id"][0], "mock", 0) - 1 if query else 0
            return dict(start_offset=k, end_offset=k + 2, total_messages=6, items=s.messages[k : k + 2])
        if path == "/api/search":
            i = int(query["q"][0].split(" ")[-1][:-1])
            return dict(items=[dict(conversation_id=s.cid, message_id=self.truth.mid[i * 2])])
        if path.endswith("/reading-position"):
            if method == "PUT":
                self.pos = dict(**kw["data"], conversation_id=s.cid, revision=1)
                return self.pos
            return dict(position=self.pos)
        if path == "/api/offline/catalog":
            return dict(revision="rev", conversations=[dict(id=s.cid, revision=s.rev)])
        if path == "/api/offline/packages":
            known = kw["data"]["known_revisions"].get(s.cid)
            self.jid = ident(1000 + self.downloads)
            self.zip = zipped(s.entries(known, self.pos))
            (self.run.work / "data" / "offline" / f"offline-conversation-{self.jid}.crpkg").write_bytes(
                self.zip
            )
            return dict(job_id=self.jid, package_id=ident(3000 + self.downloads))
        if path.startswith("/api/offline/packages/"):
            return dict(
                scope="conversation",
                scope_id=s.cid,
                job_id=self.jid,
                catalog_revision="rev",
                conversation_count=int(not self.downloads),
                **info(self.zip),
            )
        raise AssertionError("unhandled route")

    @contextmanager
    def request(self, route):
        if route.endswith("/attachments"):
            data = js({"items": self.s.api})
        elif route.endswith("/content"):
            data = self.s.data[self.truth.aid.lookup(route.split("/")[-2], "sample", 0)]
            self.object_reads += 1
        elif route.endswith("/markdown"):
            data = self.s.md
        elif route.endswith("compression=gzip"):
            data = gzip.compress(jsonl(self.s.records()))
        elif route.endswith("/download"):
            data = self.zip
            self.downloads += 1
        else:
            raise AssertionError("unknown download")
        yield io.BytesIO(data)
