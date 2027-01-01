from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from probe import Probe, error_code
from queue_snapshot import drain
from round_metrics import reconcile
from run_matrix import attach_queue_snapshot, attach_round_metrics, verify_compact_web
from run_users import (CONTROL_REVISION, CONTROL_TREE, Participant, Reject, Scenario, TARGETS,
                       collect_packages, distribution, exercise, main, recoverable_error)


class QueueDrainTests(unittest.TestCase):
    def setUp(self):
        self.run = SimpleNamespace(work="private", guard=Mock())
        self.result = {"target_users": 5}
        self.base = [dict(kind=k, tasks=5, state="committed", retried_or_deferred=0) for k in
                     ("append", "offline", "ordinary", "plugin_analysis", "plugin_commit", "rebuild")]

    def sample(self, queued=0, done=0, state="unclaimed"):
        rows = list(self.base)
        for n, status in ((done, "committed"), (queued, state)):
            if n:
                rows.append(dict(kind="automatic_scan", tasks=n, state=status, retried_or_deferred=0))
        return {"groups": rows, "unconfirmed_imports": 0}

    def measure(self, *samples, times=None):
        with (patch("queue_snapshot.snapshot", side_effect=samples),
              patch("queue_snapshot.time.sleep") as sleep,
              patch("queue_snapshot.time.monotonic", side_effect=times or range(len(samples) + 1))):
            drain(self.run, self.result)
        self.assertEqual(sleep.call_count, len(samples) - 1)
        self.assertEqual(self.run.guard.call_count, len(samples))
        return self.result["queue_drain"]

    def test_tail_is_separate_and_keeps_the_actual_initial_and_final_queue(self):
        begin, end = self.sample(2, 13), self.sample(0, 15)
        evidence = self.measure(begin, self.sample(1, 14, "processing"), end, times=[0, 1, 50, 90])
        self.assertEqual(evidence, dict(samples=3, initial=begin, last=end, longest_without_completion_s=49))

    def test_idle_does_not_wait(self):
        self.assertEqual(self.measure(self.sample(0, 15))["samples"], 1)

    def test_compact_web_must_return_before_and_after_draining(self):
        with patch("run_matrix.Probe") as probe:
            run = Mock()
            run.stage.side_effect = lambda _: nullcontext()
            html = b"<!DOCTYPE html><html>login</html>"
            read = probe.return_value.request.return_value.__enter__.return_value.read
            read.return_value = html
            for stage in ("web_return", "post_drain_web_return"):
                verify_compact_web(run, self.result, {"heartbeat_age_ms": 1200}, stage)
                self.assertEqual(self.result[stage + "_bytes"], len(html))
                run.require_services.assert_called_with("service_exit")
                probe.return_value.request.assert_called_with("/login", timeout=15)
            self.assertEqual(read.call_count, 2)
            self.assertEqual(run.require_services.call_count, 2)
            with self.assertRaisesRegex(Reject, "missing_compact_heartbeat"):
                verify_compact_web(run, {}, {"heartbeat_age_ms": 45001}, "post_drain_web_return")
            read.return_value = b"<!DOCTYPE html><html>"
            with self.assertRaisesRegex(Reject, "web.return"):
                verify_compact_web(run, {}, {"heartbeat_age_ms": 0}, "post_drain_web_return")
            read.return_value = html
            run.require_services.side_effect = Reject("service_exit")
            with self.assertRaisesRegex(Reject, "service_exit"):
                verify_compact_web(run, {}, {"heartbeat_age_ms": 0}, "post_drain_web_return")

    def test_a_claim_alone_is_not_a_completion(self):
        with self.assertRaisesRegex(Reject, "drain.stalled"):
            self.measure(self.sample(1), self.sample(1, state="processing"), times=[0, 0, 60])
        self.assertEqual(self.result["queue_drain"]["longest_without_completion_s"], 60)

    def test_loss_failure_or_deferred_work_fails_without_replaying(self):
        bad = self.sample(1)
        bad["groups"][-1]["retried_or_deferred"] = 1
        for reason, samples in [
            ("unconfirmed", [dict(self.sample(), unconfirmed_imports=1)]),
            ("foreground", [dict(self.sample(), groups=self.base[:-1])]),
            ("disappeared", [self.sample(1, 1), self.sample(0, 1)]),
            ("disappeared", [self.sample(1, 1), self.sample(2, 0)]),
            ("failed", [self.sample(1, state="failed")]),
            ("failed", [self.sample(1, state="resource_wait")]),
            ("retried", [bad]),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(Reject, "drain." + reason):
                self.measure(*samples)
            self.assertEqual(self.result["queue_drain"]["last"], samples[-1])


class PairedRunTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.source = self.root / "workspace"
        (self.source / ".burst-control" / ".git").mkdir(parents=True)
        self.env = dict(GITHUB_WORKSPACE=str(self.source), GITHUB_SHA="a" * 40, GITHUB_RUN_ID="123",
                        GITHUB_RUN_ATTEMPT="1", TIER="512", MATRIX_PROFILE="simultaneous",
                        MATRIX_PAIRED="1", MATRIX_COMPACT_WEB="1", MATRIX_PRELOAD="0",
                        MATRIX_COMPACT_BURST="0",
                        GITHUB_EVENT_NAME="push", GITHUB_REF="refs/heads/codex/core-burst-512-pair-test")
        self.control = dict(status="failed", revision=CONTROL_REVISION, tree_sha256=CONTROL_TREE,
                            stage_stats={"round_0": {}}, removed_own_container=True, removed_workspace=True)
        self.measure = Mock(side_effect=[self.control, dict(status="passed")])

    def invoke(self, revision=CONTROL_REVISION):
        limits = SimpleNamespace(RLIMIT_NOFILE=7, getrlimit=lambda _: (4096, 4096))
        with (patch.dict(os.environ, self.env), patch.dict(sys.modules, resource=limits),
              patch("run_users.check_host", return_value=self.root),
              patch("run_users.docker_config", return_value={"DockerRootDir": str(self.root)}),
              patch("run_users.subprocess.check_output", return_value=revision),
              patch("run_users.case", self.measure)):
            return main()

    def test_control_failure_preserves_both_results_and_fails_gate(self):
        self.assertEqual(self.invoke(), 1)
        before, after = self.measure.call_args_list
        self.assertEqual(before.kwargs, after.kwargs)
        self.assertTrue(before.kwargs["operation_burst"])
        self.assertEqual(before.args[1], after.args[1] / "control")
        self.assertEqual(before.args[4:], (self.source / ".burst-control", CONTROL_REVISION, 512, CONTROL_TREE))
        self.assertEqual(after.args[4:], (self.source, self.env["GITHUB_SHA"], 512, None))
        receipt = json.loads((after.args[1] / "run.json").read_text(encoding="utf8"))
        self.assertEqual(receipt["source"], self.env["GITHUB_SHA"])
        self.assertEqual(receipt["candidate_status"], "passed")
        self.assertEqual(receipt["control"]["status"], "failed")
        self.assertEqual(receipt["status"], "failed")

    def test_peers_use_the_original_driver(self):
        from peer_operations import exercise as peers
        self.env["MATRIX_PROFILE"] = "peers"
        self.control["status"] = "passed"
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(self.measure.call_count, 2)
        for call in self.measure.call_args_list:
            self.assertIs(call.kwargs["user_workload"], peers)
            self.assertFalse(call.kwargs["operation_burst"])

    def test_candidate_failure_is_fatal(self):
        self.control["status"] = "passed"
        self.measure.side_effect = [self.control, dict(status="oom")]
        self.assertEqual(self.invoke(), 1)

    def test_unclean_control_stops_before_candidate(self):
        self.control["removed_workspace"] = False
        with self.assertRaisesRegex(Reject, "invalid_control_measurement"):
            self.invoke()
        self.measure.assert_called_once()

    def test_wrong_revision_stops_before_build(self):
        with self.assertRaisesRegex(Reject, "invalid_control_revision"):
            self.invoke("b" * 40)
        self.measure.assert_not_called()

    def test_other_tier_is_not_a_control(self):
        self.env["TIER"] = "256"
        with self.assertRaisesRegex(Reject, "invalid_paired_profile"):
            self.invoke()
        self.measure.assert_not_called()

    def test_compact_burst_cannot_be_combined_with_paired_control(self):
        self.env["MATRIX_COMPACT_BURST"] = "1"
        with self.assertRaisesRegex(Reject, "invalid_paired_profile"):
            self.invoke()
        self.measure.assert_not_called()


class QueueSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.group = dict(kind="plugin_analysis", state="unclaimed", tasks=3, started=0,
                          retried_or_deferred=0, oldest_unclaimed_s=51.5, max_queue_s=None,
                          max_execution_s=None, longest_running_s=None)

    def collect(self, *rows, status="passed", error=None):
        result = dict(status=status)
        if status != "passed":
            result["reason"] = "timeout"
        data = dict(unconfirmed_imports=3, groups=rows)
        with (patch("queue_snapshot.database_client", return_value=(["isolated-psql"], {})) as client,
              patch("queue_snapshot.subprocess.check_output", return_value=json.dumps(data),
                    side_effect=error) as capture):
            attach_queue_snapshot("isolated-work", result)
        client.assert_called_once_with("isolated-work")
        capture.assert_called_once()
        self.assertEqual(capture.call_args.kwargs["timeout"], 8)
        command, = capture.call_args.args
        self.assertEqual(command[:5], ["isolated-psql", "-c", "BEGIN READ ONLY", "-c",
                                       "SET LOCAL statement_timeout='2s'"])
        self.assertEqual(command[-2:], ["-c", "COMMIT"])
        return result

    def test_after_stop_is_separate_from_the_original_outcome(self):
        waiting = dict(self.group, state="resource_wait", retried_or_deferred=3, oldest_unclaimed_s=None)
        result = self.collect(self.group, waiting, status="failed")
        self.assertEqual(result["reason"], "timeout")
        self.assertEqual(result["queue_after_stop"]["groups"], [self.group, waiting])
        self.assertEqual(result["queue_after_stop"]["unconfirmed_imports"], 3)
        self.assertEqual(self.collect()["queue_after_stop"]["groups"], [])

    def test_invalid_or_private_results_are_not_persisted(self):
        for changes in (dict(filename="private"), dict(kind="private"), dict(state="private"),
                        dict(tasks=True), dict(started=4), dict(max_queue_s="private"), dict(max_execution_s=-1)):
            with self.subTest(changes=changes):
                result = self.collect(dict(self.group, **changes))
                self.assertEqual(result["reason"], "queue_evidence")
                self.assertNotIn("queue_after_stop", result)
                self.assertNotIn("private", json.dumps(result))
        self.assertEqual(self.collect(self.group, self.group)["queue_snapshot_error"]["reason"], "queue.count")

    def test_failed_probe_does_not_replace_first_failure_or_leak_messages(self):
        result = self.collect(status="failed", error=TimeoutError("private"))
        self.assertEqual(result["reason"], "timeout")
        self.assertEqual(result["queue_snapshot_error"]["reason"], "TimeoutError")
        self.assertNotIn("private", json.dumps(result))


class RoundEvidenceTests(unittest.TestCase):
    @staticmethod
    def events(number=0, *, fail=False):
        stage = f"round_{number}"
        rows = []

        def emit(event, **data):
            rows.append(dict(event=event, stage=stage, seconds=len(rows) + 1, **data))

        emit("stage_started")
        role = ("plugin", "edit")[number]
        for state, phase, queued in [
            ("analyzing", "queued", None), ("analyzing", "queued", None),
            ("analyzing", "reading", 2), ("committed", "done", 2),
        ]:
            emit("request_sent", participant=0, role=role, outstanding=1)
            emit("http", participant=0, role=role, headers_s=.25, status=200)
            emit("request_closed", participant=0, role=role, outstanding=0, elapsed_s=.4)
            emit("operation_poll", participant=0, role=role, state=state, phase_name=phase, queued_s=queued)
        if fail:
            # The HTTP response says committed but the subsequent data check failed.
            emit("user_error", participant=0, operation=role)
            outcomes = {"failed": 1, "interrupted": 1}
        else:
            emit("user_time", participant=0, operation=role, elapsed_s=16)
            emit("user_time", participant=0, operation="journey", elapsed_s=17)
            other = ("edit", "plugin")[number]
            emit("request_sent", participant=1, role=other, outstanding=1)
            emit("http", participant=1, role=other, headers_s=.5, status=200)
            emit("request_closed", participant=1, role=other, outstanding=0, elapsed_s=.8)
            emit("user_time", participant=1, operation=other, elapsed_s=15)
            emit("user_time", participant=1, operation="journey", elapsed_s=18)
            outcomes = {"completed": 2}
        timings = {} if fail else {role: distribution([16]), other: distribution([15]),
                                   "journey": distribution([17, 18])}
        emit("scenario", target=2, outcomes=outcomes, pending=0, peak_outstanding=1, ramp=False,
             timings=timings, first_error={"reason": "readback"} if fail else None,
             sent_requests=4 if fail else 5, sending_users=1 if fail else 2)
        emit("stage_finished", completed=not fail, stage_seconds=len(rows))
        return rows

    def test_poll_spans_reset_on_phase_change_and_wait_samples_do_not_multiply(self):
        metrics = {}
        reconcile(self.events() + self.events(1), 2, ["plugin", "edit"], metrics)
        self.assertEqual(len(metrics), 2)
        first = metrics["round_0"]["roles"]["plugin"]
        self.assertEqual(first["max_observed_queue_per_user"], distribution([2]))
        self.assertEqual(first["max_observed_execution_per_user"], {"n": 0})
        self.assertEqual(first["longest_unchanged_poll_span_per_user"], distribution([4]))
        self.assertEqual(first["headers"], distribution([.25] * 4))
        self.assertEqual(first["closed"], distribution([.4] * 4))
        self.assertEqual(first["request_time_per_sender"], distribution([1.6]))
        self.assertEqual(first["completed_journeys"], distribution([17]))
        self.assertIsNone(first["completion_spread_s"])
        self.assertEqual(metrics["round_1"]["roles"]["plugin"]["completed_journeys"], distribution([18]))

    def test_interrupted_before_dispatch_and_failed_after_commit_are_not_successes(self):
        metrics = {}
        reconcile(self.events(fail=True), 2, ["plugin", "edit"], metrics)
        result = metrics["round_0"]
        self.assertFalse(result["complete"])
        self.assertEqual(result["completed_per_second"], 0)
        self.assertEqual(result["roles"]["plugin"]["outcomes"], {"failed": 1})
        self.assertEqual(result["roles"]["edit"]["outcomes"], {"interrupted": 1})
        self.assertEqual(result["roles"]["edit"]["sending_users"], 0)
        self.assertEqual(result["roles"]["edit"]["request_time_per_sender"], {"n": 0})
        with self.assertRaises(Reject):
            reconcile(self.events(fail=True) + self.events(1), 2, ["plugin", "edit"], {})

    def test_damaged_rounds_and_wrong_rotation_are_never_certified(self):
        for event, changes in [
            ("scenario", {"sent_requests": 6}), ("scenario", {"outcomes": {"interrupted": 2}}),
            ("request_closed", {"outstanding": 1}), ("request_sent", {"role": "edit"}),
            ("request_sent", {"participant": -1}), ("http", {"headers_s": float("nan")}),
            ("operation_poll", {"seconds": 0}), ("stage_finished", {"completed": 1}),
            ("user_time", {"elapsed_s": 13}), ("scenario", {"ramp": True}),
            ("scenario", {"timings": {}}), ("scenario", {"first_error": {"reason": "failed"}}),
        ]:
            with self.subTest(event=event, changes=changes), self.assertRaises(Reject):
                rows = self.events()
                next(r for r in rows if r["event"] == event).update(changes)
                reconcile(rows, 2, ["plugin", "edit"], {})
        for event in ("user_time", "request_closed", "http", "scenario", "stage_finished"):
            with self.subTest(missing=event), self.assertRaises(Reject):
                rows = self.events()
                rows.remove(next(r for r in rows if r["event"] == event))
                reconcile(rows, 2, ["plugin", "edit"], {})

    def test_failed_final_sample_keeps_business_completions_without_certifying_the_stage(self):
        rows = self.events()
        rows[-1]["completed"] = False
        metrics = {}
        reconcile(rows, 2, ["plugin", "edit"], metrics)
        self.assertFalse(metrics["round_0"]["complete"])
        self.assertTrue(metrics["round_0"]["journeys_complete"])
        self.assertGreater(metrics["round_0"]["completed_per_second"], 0)
        with self.assertRaises(Reject):
            reconcile(rows + self.events(1), 2, ["plugin", "edit"], {})
        rows = self.events(fail=True)
        rows[-1]["completed"] = True
        with self.assertRaises(Reject):
            reconcile(rows, 2, ["plugin", "edit"], {})

    def test_early_response_and_timeout_never_inflate_completion_counts(self):
        for early in (True, False):
            with self.subTest(early=early):
                rows = self.events(fail=True)
                rows[2]["status"] = 413
                rows[-2].update(sent_requests=int(not early), sending_users=int(not early),
                                peak_outstanding=int(not early))
                rows = rows[:1] + (rows[2:3] if early else [rows[1], rows[3]]) + rows[-3:]
                metrics = {}
                reconcile(rows, 2, ["plugin", "edit"], metrics)
                role = metrics["round_0"]["roles"]["plugin"]
                self.assertEqual(role["headers_before_dispatch"]["n"], int(early))
                self.assertEqual(role["missing_headers"], int(not early))
                self.assertEqual(role["headers"]["n"], 0)
                self.assertEqual(role["outcomes"], {"failed": 1})

    def test_invalid_evidence_preserves_the_original_error_and_any_earlier_rounds(self):
        rotation = [SimpleNamespace(__name__=name) for name in ("plugin", "edit")]
        with TemporaryDirectory() as tmp, patch("simultaneous.rotation", return_value=rotation):
            path = Path(tmp) / "events.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in self.events()) + "private bad tail\n")
            for status, reason in (("failed", "operation.stalled"), ("passed", None)):
                result = dict(target_users=2, completed_rounds=1, status=status, reason=reason,
                              rotation=["plugin", "edit"])
                attach_round_metrics(path, result)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["reason"], reason or "round_evidence")
                self.assertEqual(set(result["round_metrics"]), {"round_0"})
                self.assertNotIn("private", json.dumps(result))
            path.write_text("")
            result = dict(target_users=2, completed_rounds=0, status="passed", rotation=["plugin", "edit"])
            attach_round_metrics(path, result)
            self.assertEqual(result["round_metrics_error"]["reason"], "round.missing")
            self.assertEqual(result["status"], "failed")
            for roles in (None, ["edit", "plugin"]):
                result = dict(status="passed", rotation=roles)
                attach_round_metrics(path, result)
                self.assertEqual(result["round_metrics_error"]["reason"], "round.rotation")
                self.assertEqual(result["status"], "failed")
            with patch.dict("sys.modules", {"round_metrics": None}):
                result = dict(status="failed", reason="first_error")
                attach_round_metrics(path, result)
                self.assertEqual(result["reason"], "first_error")
                self.assertEqual(result["round_metrics_error"]["reason"], "ModuleNotFoundError")

    def test_real_monitor_envelopes_reconcile_concurrent_requests_across_every_rotation(self):
        from threading import Barrier, RLock
        import time

        from monitor import Run
        from probe import request_observer
        from simultaneous import _stage

        # The synthetic roles can all finish within one Windows monotonic tick.
        with TemporaryDirectory() as tmp, patch("monitor.time", SimpleNamespace(monotonic=time.perf_counter)):
            run = Run.__new__(Run)
            run.start, run.tier, run.out, run.lock = time.perf_counter(), 256, Path(tmp), RLock()
            run.work = run.out
            run.high, run.steps, run.peak, run.reason = {}, {}, 0, None
            run.last = {"cpu": {"usage_usec": 0}}
            run.sample = lambda: run.last
            users = [Participant(run, i) for i in range(10)]
            together = Barrier(len(users))

            def make_role(role):
                def execute(user, scenario):
                    observer = request_observer.get()
                    observer.sent()
                    together.wait(timeout=5)
                    run.log("http", participant=user.index, role=role, headers_s=.001)
                    observer.closed(.002)
                execute.__name__ = role
                return execute

            names = ["ordinary", "plugin", "append", "edit", "read_and_download"]
            roles = list(map(make_role, names))
            result = dict(scenarios={}, target_users=10, status="passed", completed_rounds=5,
                          rotation=names, stage_stats=run.steps)
            for number in range(5):
                _stage(run, users, result, f"round_{number}", lambda u: roles[(u.index + number) % 5])
            attach_round_metrics(run.out / "events.jsonl", result)
            self.assertNotIn("round_metrics_error", result)
            self.assertEqual(result["status"], "passed")
            self.assertEqual(len(result["round_metrics"]), 5)
            for data in result["round_metrics"].values():
                self.assertEqual(data["peak_outstanding"], 10)
                self.assertEqual(set(data["roles"]), set(names))
                for role in data["roles"].values():
                    self.assertEqual(role["peak_outstanding"], 2)
                    self.assertEqual(role["outcomes"], {"completed": 2})
                    self.assertIsNotNone(role["completion_spread_s"])
            result["stage_stats"]["round_4"]["seconds"] += 1
            attach_round_metrics(run.out / "events.jsonl", result)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["round_metrics_error"]["reason"], "round.stages")


class CohortTests(unittest.TestCase):
    def setUp(self):
        self.run = SimpleNamespace(work=Path("unused"), tier=256, guard=Mock(), log=Mock(),
                                   stage=lambda _: nullcontext())
        self.users = [Participant(self.run, i) for i in range(5)]

    def test_targets_distinct_clients_and_nearest_rank(self):
        self.assertEqual(TARGETS, {256: 5, 512: 100, 1024: 1000})
        self.assertEqual(len({u.client.password for u in self.users}), 5)
        self.assertEqual(len({u.email for u in self.users}), 5)
        self.assertEqual(distribution(range(1, 101)),
                         dict(n=100, max_s=100, p50_s=50, p95_s=95, p99_s=99))

    def test_password_pressure_is_identified_without_recording_private_detail(self):
        detail = "Password verification temporarily unavailable."
        self.assertEqual(error_code({"detail": detail}), "PASSWORD_BUSY")
        self.assertIsNone(error_code({"detail": detail + " user data"}))
        self.assertEqual(error_code({"code": "SERVER_BUSY", "detail": detail}), "SERVER_BUSY")

    def test_admission_waits_without_credentials_then_posts_once_and_checks_identity(self):
        user = self.users[0]
        user.owner = "synthetic"
        place = "x" * 32
        s = Scenario(self.run, "admission", [user])

        def respond(_s, label, path, *args, **kwargs):
            self.assertEqual(kwargs["timeout"], 10)
            if label == "admission_poll":
                self.assertIsNone(user.client.session)
                self.assertNotIn("data", kwargs)
                if not kwargs["headers"]:
                    return dict(ready=False, place=place, wait_ms=400)
                self.assertEqual(kwargs["headers"], {"X-Login-Place": place})
                return {"ready": True}
            if label == "login":
                self.assertNotIn("headers", kwargs)
                self.assertEqual(kwargs["data"], {"email": user.email, "password": user.client.password})
                user.client.session = "synthetic-cookie"
            return {"authenticated": True, "user_id": user.owner}

        with patch.object(user, "call", side_effect=respond) as requests, patch.object(s.stop, "wait", return_value=False):
            result = s.execute(Participant.admission)
        self.assertEqual(result["outcomes"], {"completed": 1})
        self.assertEqual([c.args[1] for c in requests.call_args_list],
                         ["admission_poll", "admission_poll", "login", "login_session"])
        self.assertNotIn(place, json.dumps(result))

    def test_admission_failure_never_falls_through_to_login_or_retries_an_attempt(self):
        for responses in ([TimeoutError()], [{"ready": True}, TimeoutError()],
                          [{"ready": False, "place": "x", "wait_ms": -1}]):
            user = self.users[0]
            with patch.object(user, "call", side_effect=responses) as requests:
                result = Scenario(self.run, "admission", [user]).execute(Participant.admission)
            self.assertEqual(result["outcomes"], {"failed": 1})
            self.assertEqual(requests.call_count, len(responses))

    def test_connect_failure_names_operation_preserves_fatal_status_and_never_replays(self):
        user = self.users[0]
        scenario = Scenario(self.run, "login", [user])
        with patch.object(user.client, "request", side_effect=BlockingIOError("private socket detail")) as request:
            result = scenario.execute(Participant.login)
        request.assert_called_once()
        self.assertEqual(result["first_error"]["operation"], "login")
        self.assertEqual(result["outcomes"], {"failed": 1})
        self.assertEqual(scenario.active, 0)
        self.assertIsInstance(scenario.fatal, BlockingIOError)
        self.assertNotIn("private socket detail", json.dumps(result))
        self.assertNotIn(user.email, json.dumps(result))
        followup = Scenario(self.run, "read", [user])
        user.ids = ["first", "second"]
        failure = followup.execute(lambda u, s: u.verify_messages([]))["first_error"]
        self.assertEqual(failure["reason"], "message.order")
        self.assertNotIn("operation", failure)

    def test_critical_data_failures_are_terminal_and_never_retried(self):
        for code in ("http_200_unclassified", "http_401_", "offline.hash", "message.content",
                     "cgroup_oom_kill", "offline.no_progress"):
            self.assertFalse(recoverable_error(Reject(code)))
        self.assertTrue(recoverable_error(Reject("http_503_unclassified")))
        self.assertTrue(recoverable_error(TimeoutError()))
        scenario = Scenario(self.run, "setup", self.users)
        attempt = Mock(side_effect=Reject("message.content"))
        summary = scenario.execute(attempt, ramp=True)
        self.assertEqual(attempt.call_count, 1)
        self.assertEqual(summary["outcomes"], {"failed": 1, "interrupted": 4})
        self.assertIsInstance(scenario.fatal, Reject)

    def test_independent_scenarios_continue_but_result_remains_failed(self):
        def setup(user, scenario):
            user.cid = user.owner = user.client.session = str(user.index)

        admin = Mock(run=self.run)
        admin.get.side_effect = [{"authenticated": True}, {"registration_mode": "OPEN"},
                                 *[{"authenticated": True, "role": "ADMIN"}] * 2]
        result = {}
        with (patch.object(Participant, "setup", setup),
              patch.object(Participant, "session", side_effect=Reject("http_503_unclassified")),
              patch.object(Participant, "mixed") as mixed,
              patch.object(Participant, "submit", side_effect=TimeoutError()),
              patch.object(Participant, "login") as login,
              patch("run_users.collect_packages") as download):
            with self.assertRaises(Reject) as raised:
                exercise(admin, result)
        self.assertEqual(raised.exception.code, "scenario.failed")
        self.assertEqual((mixed.call_count, login.call_count), (5, 5))
        download.assert_not_called()
        self.assertEqual(result["scenarios"]["session"]["first_error"]["reason"], "http_503_unclassified")
        self.assertNotIn("matrix.invalid", json.dumps(result))

    def test_unhealthy_stack_aborts_before_starting_another_burst(self):
        def setup(user, scenario):
            user.cid = user.owner = user.client.session = str(user.index)

        admin = Mock(run=self.run)
        admin.get.side_effect = [{"authenticated": True}, {"registration_mode": "OPEN"}, TimeoutError()]
        result = {}
        with (patch.object(Participant, "setup", setup),
              patch.object(Participant, "session", side_effect=TimeoutError()),
              patch.object(Participant, "mixed") as mixed):
            with self.assertRaises(TimeoutError):
                exercise(admin, result)
        mixed.assert_not_called()
        admin.get.assert_called_with("/api/auth/session", timeout=4)
        self.assertEqual(result["scenarios"]["session"]["first_error"]["reason"], "TimeoutError")

    def test_no_second_poll_for_failed_or_waiting_offline_job(self):
        user = self.users[0]
        user.job = "synthetic"
        for status, phase in (("failed", "failed"), ("queued", "waiting_resources")):
            with (patch("run_users.database_client", return_value=([], {})),
                  patch("run_users.subprocess.check_output", return_value=f"synthetic|{status}|{phase}|1|1") as query):
                with self.assertRaises(Reject):
                    collect_packages(Scenario(self.run, "submit", [user]))
                self.assertEqual(query.call_count, 1)

    def test_body_or_owner_drift_cannot_count_as_success(self):
        user = self.users[0]
        user.ids = ["first", "second"]
        messages = [dict(id=m, current_version=dict(display_text=b)) for m, b in zip(user.ids, user.bodies)]
        user.verify_messages(messages)
        with self.assertRaises(Reject):
            user.verify_messages(messages[::-1])
        messages[0]["current_version"]["display_text"] = self.users[1].bodies[0]
        with self.assertRaises(Reject):
            user.verify_messages(messages)

    def test_each_peer_performs_each_role_and_no_round_repeats_a_role(self):
        from peer_operations import ROLES, rotate

        names = ["ordinary", "plugin", "append", "edit", "mixed"]
        self.assertEqual([r.__name__ for r in ROLES], names)
        trace = {u.index: [] for u in self.users}
        scenario = Mock()
        roles = []
        for name in names:
            def record(user, _scenario, label=name):
                trace[user.index].append(label)
            record.__name__ = name
            roles.append(record)
        with patch("peer_operations.ROLES", roles):
            for index in range(len(self.users)):
                for user in self.users:
                    rotate(user, scenario, index)
                self.assertCountEqual([row[-1] for row in trace.values()], names)
        for row in trace.values():
            self.assertCountEqual(row, names)
        self.assertEqual(scenario.observe.call_count, 25)

    def test_peer_usage_requires_old_versions_exact_utf8_and_per_owner_bytes(self):
        from peer_operations import CAPACITY, PAYLOAD, verify_usage

        user = SimpleNamespace(original=["a", "b"], bodies=["a", "文"], suffix=["x", "y"],
                               import_text=["你", "好"], plugin_text=["1", "2"])
        # Original (2), edit (3), source (2), appended target (4), imports (6+2).
        messages = 19
        total = messages + len(PAYLOAD)
        usage = dict(used_bytes=total, available_bytes=CAPACITY-total, limit_bytes=CAPACITY,
                     breakdown=dict(messages=messages, attachments=len(PAYLOAD)))
        verify_usage(user, usage)
        for change in (dict(used_bytes=total+1), dict(available_bytes=CAPACITY-total+1),
                       dict(limit_bytes=0), dict(breakdown=dict(messages=messages-1, attachments=len(PAYLOAD))),
                       dict(breakdown=dict(messages=messages, attachments=0))):
            with self.subTest(change=change), self.assertRaises(Reject):
                verify_usage(user, {**usage, **change})

    def test_waves_have_unique_users_all_roles_and_an_early_account_readback(self):
        import peer_operations as peers

        def prepare(u, _s):
            for attr in ("owner", "project", "cid", "source", "target", "imported", "captured", "asset", "route"):
                setattr(u, attr, f"{attr}-{u.index}")
            u.plugin_text = [u.marker]

        def simulate_role(u, s, i):
            s.observe(peers.ROLES[(u.index + i) % 5].__name__, u.index, .01)

        admin = Mock(run=self.run)
        for fail in (False, True):
            result, seen = {}, []

            def provision(u, s):
                seen.append(u.index)
                if fail and u.index == 6:
                    raise Reject("invalid.identity")
                prepare(u, s)

            with (patch.dict(peers.TARGETS, {256: 15}), patch.object(peers, "configure"),
                  patch.object(peers, "prepare", provision), patch.object(peers, "rotate", simulate_role),
                  patch.object(peers, "_reopen") as reopen, patch.object(peers, "verify_usage"),
                  patch.object(peers, "window"), patch.object(peers, "raw", return_value=peers.PAYLOAD) as content,
                  patch.object(Participant, "mixed") as mixed, patch.object(Probe, "get")):
                if fail:
                    with self.assertRaisesRegex(Reject, "invalid.identity"):
                        peers.exercise_cohorts(admin, result)
                    self.assertEqual((seen, result["verified_users"]), (list(range(7)), 5))
                    self.assertNotIn("first_wave_rechecked", result)
                    mixed.assert_not_called()
                    continue
                peers.exercise_cohorts(admin, result)
                self.assertEqual(seen, list(range(15)))
                self.assertEqual(result["role_counts"], {r.__name__: 15 for r in peers.ROLES})
                self.assertEqual((result["completed_waves"], result["verified_users"]), (3, 15))
                self.assertEqual((reopen.call_count, mixed.call_count), (15, 5))
                self.assertEqual(result["first_wave_rechecked"], 5)
                self.assertEqual(sum(c.kwargs.get("status") == 404 for c in content.call_args_list), 10)

    def test_simultaneous_accounts_each_finish_all_roles_and_counters_balance(self):
        import simultaneous as workload
        from probe import request_observer
        from threading import Barrier

        admin = SimpleNamespace(run=self.run, sample_database=Mock())
        seen = {i: [] for i in range(10)}
        together = Barrier(10)

        def request():
            tracker = request_observer.get()
            tracker.sent()
            if tracker.role.startswith("role_"):
                seen[tracker.index].append(tracker.role)
                together.wait(timeout=4)
            tracker.closed(.001)

        def provision(user, scenario):
            user.owner = user.cid = user.project = user.client.session = user.index
            request()

        def make_role(i):
            def role(user, scenario):
                request()
            role.__name__ = f"role_{i}"
            return role

        roles = tuple(make_role(i) for i in range(5))
        with (patch.dict(workload.TARGETS, {256: 10}), patch.object(workload, "configure"),
              patch.object(workload, "prepare", provision), patch.object(workload, "ROLES", roles),
              patch.object(workload, "check_access", provision), patch.object(workload, "reopen", provision)):
            result = {}
            workload.exercise(admin, result)
        self.assertIsNone(request_observer.get())
        self.assertEqual(result["completed_rounds"], 5)
        self.assertEqual(admin.sample_database.call_count, 5)
        for index, calls in seen.items():
            self.assertEqual(calls, [f"role_{(index+i) % 5}" for i in range(5)])
        for name, summary in result["scenarios"].items():
            self.assertEqual(summary["outcomes"], {"completed": 10})
            self.assertEqual((summary["sending_users"], summary["sent_requests"], summary["pending"]), (10, 10, 0))
            if name.startswith("round_"):
                self.assertEqual(summary["peak_outstanding"], 10)

    def test_simultaneous_failure_keeps_every_actor_and_never_claims_unattempted_rounds(self):
        import simultaneous as workload
        from probe import request_observer

        def fail(user, scenario):
            tracker = request_observer.get()
            tracker.sent()
            tracker.closed(.001)
            raise Reject("operation.resource_retry")

        result = {"scenarios": {}}
        with self.assertRaisesRegex(Reject, "operation.resource_retry"):
            workload._stage(self.run, self.users, result, "round_0", lambda _: fail)
        summary = result["scenarios"]["round_0"]
        self.assertEqual(sum(summary["outcomes"].values()), 5)
        self.assertGreater(summary["outcomes"]["failed"], 0)
        self.assertEqual(summary["pending"], 0)
        self.assertEqual(summary["first_error"]["reason"], "operation.resource_retry")
        self.assertIsNone(request_observer.get())

    def test_simultaneous_probe_tracks_real_dispatch_and_timeout_without_exposing_route(self):
        from probe import request_observer
        from simultaneous import Activity

        self.run.phase = "round_0"
        s = Scenario(self.run, "round_0", self.users)
        s.requests = s.outstanding = s.peak_outstanding = 0
        s.senders = set()
        token = request_observer.set(Activity(s, 3, "plugin"))
        try:
            with patch("probe.Local") as conn:
                conn.return_value.getresponse.side_effect = TimeoutError
                with self.assertRaises(TimeoutError):
                    self.users[3].client.get("/api/private-route-for-test", timeout=10)
                self.assertEqual(conn.call_args.args[1], 10)
                conn.return_value.endheaders.side_effect = OSError
                with self.assertRaises(OSError):
                    self.users[3].client.get("/api/private-route-for-test")
                self.assertEqual(conn.call_args.args[1], 60)
        finally:
            request_observer.reset(token)
        self.assertEqual((s.requests, s.peak_outstanding, s.outstanding, s.senders), (1, 1, 0, {3}))
        self.assertNotIn("private-route-for-test", str(self.run.log.call_args_list))
        self.assertEqual([call.args[0] for call in self.run.log.call_args_list], ["request_sent", "request_closed"])

    def test_reopen_replays_each_revoked_cookie_even_if_session_probe_clears_it(self):
        import simultaneous as workload

        user = self.users[0]
        user.client.session = "first"
        user.route, user.headers, user.device = "/api/test", {}, object()
        seen = []

        def call(client, path, *args, **kwargs):
            if client is user.client:
                seen.append((path, client.session, kwargs["status"]))
                client.session = None

        def probe(path):
            call(user.client, path, status=200)
            return {"authenticated": False}

        def login(scenario):
            self.assertIsNone(user.client.session)
            user.client.session = "second"

        with (patch.object(workload, "raw", call), patch.object(workload, "check_access"),
              patch.object(user, "admission", login), patch.object(user.client, "get", probe)):
            workload.reopen(user, None)
        self.assertIsNone(user.client.session)
        self.assertEqual(seen, [(url, session, status) for session in ("first", "second")
                                for url, status in (("/api/auth/logout", 204), ("/api/auth/session", 200),
                                                    (user.route, 401))])


class ContinuousUsersTests(unittest.TestCase):
    def test_previous_cycles_do_not_alias_the_current_conversation_or_keep_credentials(self):
        from continuous_users import Cycle

        actor = SimpleNamespace(cid="main", source="source", target="target", imported="file",
                                captured="plugin", bodies=["one", "edited"], original=["one", "two"],
                                suffix=["three"], import_text=["file"], plugin_text=["asset"],
                                project="project", asset="asset", append_url="append", import_url="import",
                                device=Mock(), headers={"Authorization": "private"})
        saved = Cycle.capture(actor)
        actor.bodies[0] = actor.import_text[0] = actor.plugin_text[0] = "changed"
        self.assertEqual(saved.conversations, dict(main=["one", "edited"], source=["three"],
                                                  target=["one", "two", "three"], file=["file"],
                                                  plugin=["asset"]))
        self.assertNotIn("device", vars(saved))
        self.assertNotIn("headers", vars(saved))
        actor.cid = actor.captured
        with self.assertRaisesRegex(Reject, "continued.duplicate"):
            Cycle.capture(actor)

    def test_refresh_is_device_only_and_wrong_identity_stops_before_mutation(self):
        from continuous_users import refresh

        device = Mock(session=None, refresh_token="previous", refresh_at=100)
        actor = SimpleNamespace(owner="owner", device=device, headers={"Origin": "synthetic"})
        with patch("continuous_users.time.monotonic", return_value=99):
            refresh(actor)
            device.get.assert_not_called()
        with patch("continuous_users.time.monotonic", return_value=100):
            device.get.return_value = dict(user_id="other", access_token="wrong", refresh_token="wrong")
            with self.assertRaisesRegex(Reject, "continued.identity"):
                refresh(actor)
            self.assertEqual(device.refresh_token, "previous")
            self.assertNotIn("Authorization", actor.headers)
            device.get.return_value = dict(user_id="owner", access_token="next", refresh_token="rotated")
            refresh(actor)
            self.assertEqual(device.get.call_args.kwargs["headers"], {"Origin": "synthetic"})
            self.assertEqual(device.get.call_args.kwargs["data"]["refresh"], "previous")
            self.assertEqual(actor.headers["Authorization"], "Bearer next")
            self.assertEqual((device.refresh_at, device.refresh_token), (520, "rotated"))

    def test_failure_restores_request_observer_without_retry_or_false_cycle(self):
        from continuous_users import nonstop
        from probe import request_observer

        actor = SimpleNamespace(index=0, history=[])
        before = request_observer.get()
        scenario = Mock()
        action = Mock(__name__="plugin", side_effect=TimeoutError())
        with (patch("continuous_users.new_content"), patch("continuous_users.refresh"),
              self.assertRaises(TimeoutError)):
            nonstop(actor, scenario, [action], 6)
        self.assertIs(request_observer.get(), before)
        action.assert_called_once_with(actor, scenario)
        self.assertEqual(actor.history, [])
        scenario.run.log.assert_not_called()

    def test_exact_per_account_rotation_preserves_initial_evidence_and_second_drain_failure(self):
        from continuous_users import exercise
        from probe import request_observer

        run = SimpleNamespace(tier=256, stage=lambda name: nullcontext(), log=Mock())
        actors = [SimpleNamespace(index=i, history=[None]) for i in range(5)]
        result = dict(target_users=5, completed_rounds=4, queue_drain={"samples": 2})
        with self.assertRaisesRegex(Reject, "continued.precondition"):
            exercise(run, actors, result)
        self.assertNotIn("continued", result)
        result["completed_rounds"] = 5
        seen = [[] for _ in actors]

        def request(*_):
            observer = request_observer.get()
            observer.sent()
            observer.closed(.001)

        def role(index):
            def act(user, scenario):
                request()
                seen[user.index].append(index)
            act.__name__ = f"role_{index}"
            return act

        def tail(_run, totals):
            self.assertEqual(totals["target_users"], 35)
            totals["queue_drain"] = {"samples": 3}
            raise Reject("drain.stalled")

        with (patch("continuous_users.rotation", return_value=tuple(role(i) for i in range(5))),
              patch("continuous_users.new_content"), patch("continuous_users.refresh"),
              patch("continuous_users.Cycle.capture"), patch("continuous_users.restart", request),
              patch("continuous_users.recheck", request), patch("continuous_users.drain", tail),
              self.assertRaisesRegex(Reject, "drain.stalled")):
            exercise(run, actors, result)
        self.assertEqual(result["target_users"], 5)
        self.assertEqual(result["queue_drain"], {"samples": 2})
        self.assertEqual(result["continued"]["queue_drain"], {"samples": 3})
        for i, order in enumerate(seen):
            self.assertEqual(order, [(i + cycle + j) % 5 for cycle in range(6) for j in range(5)])
        self.assertEqual(result["continued"]["scenarios"]["continuous"]["sent_requests"], 150)
