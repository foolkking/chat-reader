from contextlib import nullcontext
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from probe import Probe, error_code
from run_users import (Participant, Reject, Scenario, TARGETS, collect_packages, distribution,
                       exercise, recoverable_error)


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
