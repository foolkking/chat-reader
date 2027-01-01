"""Synthetic simultaneous journals only. No requests, accounts or services."""
from io import BytesIO
import json
import unittest
from unittest.mock import Mock

from round_requests import replay, summarize
from run_users import distribution
from truth import Reject


ROLES = ("ordinary", "plugin", "append", "edit", "read_and_download")


class Journal:
    def __init__(self, number=0):
        self.number = number
        self.rows = []
        self.sent = self.active = self.peak = 0
        self.senders = set()
        self.emit("stage_started")

    def emit(self, event, actor=None, at=0, **values):
        if actor is not None:
            values["participant"] = actor
            if event in ("request_sent", "http", "request_closed"):
                values["role"] = ROLES[(actor + self.number) % 5]
        if event == "request_sent":
            self.senders.add(actor)
            self.sent += 1
            self.active += 1
            self.peak = max(self.active, self.peak)
        if event == "request_closed":
            self.active -= 1
        if event in ("request_sent", "request_closed"):
            values["outstanding"] = self.active
        self.rows.append(dict(stage=f"round_{self.number}", event=event, seconds=10 + at, **values))

    def request(self, actor, elapsed=0):
        self.emit("request_sent", actor)
        self.emit("http", actor, headers_s=elapsed)
        self.emit("request_closed", actor, elapsed_s=elapsed)

    def finish(self, failures=0):
        if failures:
            outcomes, timings = {"failed": failures, "interrupted": 5 - failures}, {}
        else:
            outcomes = {"completed": 5}
            timings = dict.fromkeys(ROLES, distribution([0]))
            timings["journey"] = distribution([0] * 5)
        self.emit("scenario", at=20, target=5, ramp=False, outcomes=outcomes, timings=timings,
                  peak_outstanding=self.peak, pending=self.active, sent_requests=self.sent,
                  sending_users=len(self.senders), first_error={"reason": "private"} if failures else None)
        self.emit("stage_finished", at=21, stage_seconds=21, completed=not failures)
        return self.rows


class RoundRequestTests(unittest.TestCase):
    def test_first_error_splits_all_roles_in_log_order_even_at_the_same_timestamp(self):
        j = Journal()
        j.emit("request_sent", 0)
        j.request(1)
        j.emit("request_sent", 3)
        j.emit("http", 3, headers_s=0)
        j.emit("request_sent", 1, at=.5)
        j.emit("request_closed", 1, at=10.5, elapsed_s=10)
        j.emit("user_error", 1, at=10.5, reason="TimeoutError", at_private="private")
        j.emit("http", 0, at=10.5, headers_s=10.4)
        j.emit("request_closed", 0, at=11, elapsed_s=11)
        j.emit("request_closed", 3, at=12, elapsed_s=12)
        report = summarize(iter(j.finish(1)))["round_0"]
        self.assertEqual(report["first_error"], dict(at_s=10.5, role="plugin", reason="TimeoutError", in_flight=2))
        roles = report["roles"]
        self.assertEqual(roles["ordinary"]["first"]["after_error"], dict(sent=0, headers=1, closed=1))
        self.assertEqual(roles["edit"]["first"]["before_error"], dict(sent=1, headers=1, closed=0))
        self.assertEqual(roles["edit"]["first"]["in_flight_at_error"], 1)
        self.assertEqual(roles["edit"]["first"]["drained_after_error"], dict(headers=0, closed=1))
        self.assertEqual(roles["ordinary"]["first"]["drained_after_error"], dict(headers=1, closed=1))
        self.assertEqual(roles["edit"]["interrupted_by_last_dispatch"]["first"], 1)
        self.assertEqual(roles["append"]["interrupted_by_last_dispatch"]["none"], 1)
        self.assertEqual(roles["plugin"]["first_close_to_second_send_s"]["p50_s"], .5)
        second = roles["plugin"]["second"]
        self.assertEqual(second["before_error"], dict(sent=1, headers=0, closed=1))
        self.assertEqual(second["headers_s"], {"n": 0})
        self.assertEqual(second["closed_s"]["min_s"], 10)
        self.assertEqual(second["timeouts_without_headers"], 1)
        self.assertEqual(second["missing_headers"], 1)
        self.assertEqual(second["pending"], 0)
        self.assertIsNone(second["first_header_at_s"])
        self.assertNotIn("private", json.dumps(report))

    def test_drain_excludes_late_sends_and_keeps_later_timeouts_in_the_same_role(self):
        j = Journal()
        for actor in (1, 6, 0):
            j.request(actor)
            if actor != 0:
                j.emit("request_sent", actor)
        j.emit("request_closed", 1, elapsed_s=10)
        j.emit("user_error", 1, reason="TimeoutError")
        j.request(0)
        j.emit("request_closed", 6, elapsed_s=10.1)
        j.emit("user_error", 6, reason="TimeoutError")
        rows = j.finish(2)
        rows[-2].update(target=10, outcomes={"failed": 2, "interrupted": 8})
        roles = summarize(rows)["round_0"]["roles"]
        ordinary = roles["ordinary"]["second"]
        self.assertEqual(ordinary["after_error"], dict(sent=1, headers=1, closed=1))
        self.assertEqual(ordinary["drained_after_error"], dict(headers=0, closed=0))
        self.assertEqual(roles["ordinary"]["interrupted_by_last_dispatch"]["second"], 1)
        plugin = roles["plugin"]["second"]
        self.assertEqual(plugin["drained_after_error"], dict(headers=0, closed=1))
        self.assertEqual(plugin["timeouts_without_headers"], 2)
        self.assertEqual(plugin["closed_s"]["p50_s"], 10)
        self.assertEqual(plugin["closed_s"]["p95_s"], 10.1)

    def test_successful_rotation_resets_ordinals_and_preserves_zero(self):
        rows = [dict(stage="setup", event="scenario", target=5)]
        for number in range(5):
            j = Journal(number)
            for actor in range(5):
                j.request(actor, actor)
                j.request(actor)
                j.emit("user_time", actor, operation=ROLES[(actor + number) % 5], elapsed_s=0)
                j.emit("user_time", actor, operation="journey", elapsed_s=0)
            rows.extend(j.finish())
            rows.append(dict(stage=f"round_{number}", event="http", headers_s=99))
        report = summarize(iter(rows))
        self.assertEqual(len(report), 5)
        for number, stage in enumerate(report.values()):
            self.assertTrue(stage["complete"])
            self.assertIsNone(stage["first_error"])
            ordinary = stage["roles"]["ordinary"]
            self.assertEqual(ordinary["first"]["headers_s"]["p50_s"], (-number) % 5)
            self.assertEqual(ordinary["second"]["headers_s"]["p95_s"], 0)
            self.assertEqual(ordinary["second"]["first_header_at_s"], 0)
            self.assertIsNone(ordinary["first"]["before_error"])
            self.assertIsNone(ordinary["first"]["after_error"])
            self.assertEqual(ordinary["interrupted"], 0)

    def test_later_responses_and_early_headers_are_separate(self):
        j = Journal()
        for elapsed in (1, 3, 2, 4):
            j.request(1, elapsed)
        j.emit("user_error", 1, reason="operation.stalled")
        j.emit("http", 0, status=413, headers_s=.1)
        j.emit("user_error", 0, reason="private")
        report = summarize(j.finish(2))["round_0"]
        self.assertEqual(report["first_error"]["at_s"], 0)
        plugin = report["roles"]["plugin"]
        self.assertEqual(plugin["all"]["headers_s"], dict(distribution([1, 3, 2, 4]), min_s=1))
        self.assertEqual(plugin["second"]["headers_s"]["max_s"], 3)
        self.assertEqual(plugin["stalled"], 1)
        self.assertEqual(plugin["timeouts"], 0)
        ordinary = report["roles"]["ordinary"]
        self.assertEqual(ordinary["headers_before_dispatch"]["n"], 1)
        self.assertEqual(ordinary["first"]["sent"], 0)
        self.assertNotIn("private", json.dumps(report))

    def test_torn_tail_keeps_open_requests_without_guessing_outcome_or_duration(self):
        j = Journal()
        j.emit("request_sent", 1)
        j.emit("request_sent", 0)
        j.emit("http", 0, headers_s=0)
        path = Mock()
        path.open.return_value = BytesIO(b"".join(json.dumps(r).encode() + b"\n" for r in j.rows) + b'{"private')
        data = replay(path)
        self.assertTrue(data["truncated_line"])
        stage = data["rounds"]["round_0"]
        self.assertIsNone(stage["complete"])
        plugin = stage["roles"]["plugin"]
        self.assertIsNone(plugin["assigned"])
        self.assertIsNone(plugin["interrupted"])
        self.assertEqual(plugin["first"]["pending"], 1)
        self.assertEqual(plugin["first"]["missing_headers"], 1)
        self.assertEqual(plugin["first"]["timeouts_without_headers"], 0)
        self.assertEqual(stage["roles"]["ordinary"]["first"]["closed_s"], {"n": 0})
        self.assertNotIn("private", json.dumps(data))

    def test_connect_timeout_does_not_attach_to_a_successful_request(self):
        j = Journal()
        j.request(0)
        j.emit("user_error", 0, reason="TimeoutError")
        j.emit("stage_finished", at=1, completed=False)
        stage = summarize(j.rows)["round_0"]
        self.assertFalse(stage["complete"])
        ordinary = stage["roles"]["ordinary"]
        self.assertEqual(ordinary["timeouts"], 1)
        self.assertEqual(ordinary["first"]["timeouts_without_headers"], 0)
        self.assertEqual(ordinary["second"]["sent"], 0)
        self.assertIsNone(ordinary["interrupted"])

    def test_unknown_error_and_raw_details_never_enter_the_summary(self):
        j = Journal()
        j.emit("user_error", 1, reason="private", operation="private", trace="private")
        stage = summarize(j.finish(1))["round_0"]
        self.assertEqual(stage["first_error"]["reason"], "other")
        self.assertEqual(stage["first_error"]["role"], "plugin")
        self.assertNotIn("private", json.dumps(stage))
        self.assertNotIn("participant", json.dumps(stage))

    def test_rejects_inconsistent_counters_rotation_or_times(self):
        for key, value in (("outstanding", 2), ("role", "private"), ("seconds", float("nan"))):
            with self.subTest(key=key), self.assertRaises(Reject):
                j = Journal()
                j.emit("request_sent", 0)
                j.rows[-1][key] = value
                summarize(j.rows)


if __name__ == "__main__":
    unittest.main()
