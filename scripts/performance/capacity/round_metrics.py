"""Reconcile the simultaneous client journal after the measured services stop."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import math

from run_users import distribution
from truth import check


def seconds(value):
    check(type(value) in (float, int) and math.isfinite(value) and value >= 0, "round.time")
    return value


@dataclass
class Actor:
    sent: int = 0
    active: bool = False
    headers: bool = False
    transport_failure: bool = False
    closed_s: float = 0
    outcome: str = "interrupted"
    role_done: bool = False
    observed: tuple | None = None
    since: float = 0
    unchanged: float | None = None
    queue: float | None = None
    execution: float | None = None

    def poll(self, at, row):
        marker = (row.get("state"), row.get("phase_name"))
        if self.observed != marker:
            self.since = at
            self.observed = marker
        else:
            self.unchanged = max(self.unchanged or 0, round(at - self.since, 6))
        # A task can appear in many polls. Record one maximum per actor,
        # never a sum, and never infer a queue delay from a phase label.
        if row.get("queued_s") is not None:
            self.queue = max(self.queue or 0, seconds(row["queued_s"]))
        if row.get("execution_s") is not None:
            self.execution = max(self.execution or 0, seconds(row["execution_s"]))


class Role:
    def __init__(self):
        self.actors = []
        self.headers = []
        self.closed = []
        self.early_headers = []
        self.journeys = []
        self.finished = []
        self.active = self.peak = 0

    def summary(self):
        def observed(field):
            return distribution(x for actor in self.actors if (x := getattr(actor, field)) is not None)

        sent = sum(actor.sent for actor in self.actors)
        senders = [a for a in self.actors if a.sent]
        return dict(
            assigned=len(self.actors), sending_users=len(senders), sent=sent,
            missing_headers=sent - len(self.headers), peak_outstanding=self.peak,
            outcomes=dict(Counter(a.outcome for a in self.actors)),
            headers=distribution(self.headers), closed=distribution(self.closed),
            headers_before_dispatch=distribution(self.early_headers),
            request_time_per_sender=distribution(a.closed_s for a in senders),
            completed_journeys=distribution(self.journeys),
            first_completion_s=min(self.finished, default=None),
            last_completion_s=max(self.finished, default=None),
            completion_spread_s=round(max(self.finished) - min(self.finished), 6) if len(self.finished) > 1 else None,
            max_observed_queue_per_user=observed("queue"),
            max_observed_execution_per_user=observed("execution"),
            longest_unchanged_poll_span_per_user=observed("unchanged"),
        )


class Round:
    def __init__(self, size, roles, number, start):
        self.roles = {name: Role() for name in roles}
        self.assignments = [roles[(index + number) % len(roles)] for index in range(size)]
        self.actors = [Actor() for _ in self.assignments]
        for name, actor in zip(self.assignments, self.actors):
            self.roles[name].actors.append(actor)
        self.start = self.last = seconds(start)
        self.active = self.peak = 0
        self.timings = defaultdict(list)
        self.checked = False

    def observe(self, row):
        kind = row["event"]
        at = seconds(row["seconds"])
        check(at >= self.last and not self.checked, "round.order")
        self.last = at
        if kind == "scenario":
            outcome = dict(Counter(a.outcome for a in self.actors))
            check(row["outcomes"] == outcome and len(self.actors) == row["target"], "round.outcomes")
            check(self.active == row["pending"] == 0 and self.peak == row["peak_outstanding"]
                  and sum(a.sent for a in self.actors) == row["sent_requests"]
                  and sum(a.sent > 0 for a in self.actors) == row["sending_users"], "round.counts")
            check(row["timings"] == {key: distribution(values) for key, values in self.timings.items()},
                  "round.timings")
            check(row["ramp"] is False and bool(row["first_error"]) == ("failed" in outcome), "round.scenario")
            self.checked = True
            return
        index = row["participant"]
        check(type(index) is int and 0 <= index < len(self.actors), "round.participant")
        name = self.assignments[index]
        actor, role = self.actors[index], self.roles[name]
        check(actor.outcome == "interrupted", "round.terminal")
        check(not actor.transport_failure or kind == "user_error", "round.transport")
        if kind in ("user_error", "user_time"):
            if kind == "user_error":
                check(not actor.active and not actor.role_done, "round.error")
                actor.outcome = "failed"
                return
            operation = row["operation"]
            elapsed = seconds(row["elapsed_s"])
            self.timings[operation].append(elapsed)
            check(actor.sent and not actor.active, "round.role")
            if operation == "journey":
                check(actor.role_done, "round.journey")
                actor.outcome = "completed"
                role.journeys.append(elapsed)
                role.finished.append(round(at - self.start, 6))
            elif operation == name:
                check(not actor.role_done, "round.role")
                actor.role_done = True
            else:
                check(operation not in self.roles and not actor.role_done, "round.step")
                if operation in ("queue", "execution"):
                    setattr(actor, operation, max(getattr(actor, operation) or 0, elapsed))
            return
        check(row["role"] == name and not actor.role_done, "round.rotation")
        if kind == "operation_poll":
            check(actor.sent and not actor.active, "round.poll")
            actor.poll(at, row)
        elif kind == "http":
            if not actor.active:
                # A 413 can reach Probe before the body has been fully sent.
                # Such a request never entered the outstanding count.
                actor.transport_failure = True
                role.early_headers.append(seconds(row["headers_s"]))
                return
            check(not actor.headers, "round.headers")
            actor.headers = True
            role.headers.append(seconds(row["headers_s"]))
        else:
            opening = kind == "request_sent"
            check(actor.active != opening, "round.request")
            actor.active = opening
            if opening:
                actor.sent += 1
                actor.headers = False
                self.active += 1
                role.active += 1
                self.peak = max(self.peak, self.active)
                role.peak = max(role.peak, role.active)
            else:
                self.active -= 1
                role.active -= 1
                actor.transport_failure = not actor.headers
                duration = seconds(row["elapsed_s"])
                role.closed.append(duration)
                actor.closed_s += duration
            check(self.active == row["outstanding"], "round.outstanding")

    def finish(self, row):
        check(self.checked and seconds(row["seconds"]) >= self.last, "round.incomplete")
        outcomes = Counter(a.outcome for a in self.actors)
        journeys_complete = outcomes["completed"] == len(self.actors)
        complete = row["completed"]
        check(type(complete) is bool and (not complete or journeys_complete), "round.result")
        check(all(a.role_done == (a.outcome == "completed") for a in self.actors), "round.terminal")
        check(all(not a.transport_failure or a.outcome == "failed" for a in self.actors), "round.transport")
        elapsed = seconds(row["stage_seconds"])
        check(elapsed > 0, "round.duration")
        return dict(complete=complete, journeys_complete=journeys_complete, seconds=elapsed, peak_outstanding=self.peak,
                    completed_per_second=round(outcomes["completed"] / elapsed, 6),
                    roles={name: role.summary() for name, role in self.roles.items()})


def reconcile(events, size, roles, rounds):
    """Append only independently reconciled rounds. Keep earlier ones on a damaged tail."""
    check(roles and len(set(roles)) == len(roles) and type(size) is int and size >= len(roles)
          and size % len(roles) == 0, "round.size")
    active = None
    stopped = False
    for row in events:
        name = row["stage"]
        if not name.startswith("round_"):
            continue
        kind = row["event"]
        if kind not in {"stage_started", "stage_finished", "scenario", "operation_poll", "user_time",
                        "user_error", "request_sent", "request_closed", "http"}:
            continue
        # Database probes after a stage have no participant.
        if kind == "http" and "participant" not in row and active is None:
            continue
        check(not stopped and len(rounds) < len(roles) and name == f"round_{len(rounds)}", "round.sequence")
        if kind == "stage_started":
            check(active is None, "round.duplicate")
            active = Round(size, roles, len(rounds), row["seconds"])
        elif kind == "stage_finished":
            check(active is not None, "round.start")
            rounds[name] = active.finish(row)
            stopped = not rounds[name]["complete"]
            active = None
        else:
            check(active is not None, "round.start")
            active.observe(row)
    check(active is None, "round.truncated")


def attach(path, result):
    from simultaneous import rotation

    roles = result.get("rotation")
    check(roles == [role.__name__ for role in rotation()], "round.rotation")
    rounds = result["round_metrics"] = {}
    with path.open(encoding="utf8") as events:
        reconcile((json.loads(line) for line in events), result["target_users"], roles, rounds)
    check(sum(r["complete"] for r in rounds.values()) == result["completed_rounds"], "round.total")
    if result["status"] == "passed":
        check(result["completed_rounds"] == len(roles), "round.missing")
    stages = {name: stats for name, stats in result["stage_stats"].items() if name.startswith("round_")}
    check(stages.keys() == rounds.keys() and all(
        stages[name]["completed"] is summary["complete"] and stages[name]["seconds"] == summary["seconds"]
        for name, summary in rounds.items()
    ), "round.stages")
