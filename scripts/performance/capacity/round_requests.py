"""Replay simultaneous events.jsonl offline, splitting dispatches at the first user_error."""
import argparse
from collections import Counter
from itertools import groupby
import json
from pathlib import Path

from round_metrics import Round, seconds
from run_users import distribution
from simultaneous import rotation
from truth import Reject, check


ROLES = tuple(role.__name__ for role in rotation())
TRANSPORT = {"request_sent", "http", "request_closed"}


def _distribution(values):
    return dict(distribution(values), min_s=min(values)) if values else {"n": 0}


class _Requests:
    def __init__(self):
        self.sent_at = []
        self.first_header = self.last_close = None
        self.headers_s = []
        self.closed_s = []
        self.before = None
        self.drained = dict(headers=0, closed=0)
        self.timeouts_without_headers = 0

    def observe(self, kind, row, offset, draining):
        if kind == "request_sent":
            self.sent_at.append(offset)
        elif kind == "http":
            if self.first_header is None:
                self.first_header = offset
            self.headers_s.append(row["headers_s"])
            self.drained["headers"] += int(draining)
        elif kind == "request_closed":
            self.last_close = offset
            self.closed_s.append(row["elapsed_s"])
            self.drained["closed"] += int(draining)
        elif kind == "user_error":
            self.timeouts_without_headers += 1

    def counts(self):
        return dict(sent=len(self.sent_at), headers=len(self.headers_s), closed=len(self.closed_s))

    def summary(self):
        counts = self.counts()
        before = self.before
        return dict(**counts, missing_headers=counts["sent"] - counts["headers"],
                    pending=counts["sent"] - counts["closed"],
                    timeouts_without_headers=self.timeouts_without_headers,
                    before_error=before,
                    after_error={k: n - before[k] for k, n in counts.items()} if before is not None else None,
                    in_flight_at_error=before["sent"] - before["closed"] if before is not None else None,
                    drained_after_error=self.drained if before is not None else None,
                    sent_at_s=_distribution(self.sent_at),
                    first_header_at_s=self.first_header, last_close_at_s=self.last_close,
                    headers_s=_distribution(self.headers_s), closed_s=_distribution(self.closed_s))


def _round(rows, number, target):
    # Whole journals have a setup target. An excerpt may end before its scenario.
    if target is None:
        rows = list(rows)
        target = next((r["target"] for r in rows if r["event"] == "scenario"), None)
    if target is None:
        size = max((r.get("participant", -1) for r in rows), default=-1) + 1
    else:
        check(type(target) is int and target > 0 and target % len(ROLES) == 0, "round.size")
        size = target
    groups = {name: {k: _Requests() for k in ("all", "first", "second")} for name in ROLES}
    failures = {name: Counter() for name in ROLES}
    gaps = {name: [] for name in ROLES}
    first_close = {}
    draining = set()
    state = first_error = complete = None
    for row in rows:
        kind = row["event"]
        if kind == "stage_started":
            check(state is None, "round.duplicate")
            state = Round(size, ROLES, number, row["seconds"])
            continue
        if kind == "stage_finished":
            check(state is not None and complete is None, "round.start")
            if state.checked:
                complete = state.finish(row)["complete"]
            else:  # Runner failure before the scenario could report outcomes.
                check(row["completed"] is False and seconds(row["seconds"]) >= state.last, "round.incomplete")
                complete = False
            continue
        if kind not in TRANSPORT and kind not in ("user_error", "user_time", "operation_poll", "scenario"):
            continue
        if kind == "http" and "participant" not in row and complete is not None:
            continue
        check(state is not None and complete is None, "round.start")
        state.observe(row)
        if kind not in TRANSPORT and kind != "user_error":
            continue
        index = row["participant"]
        actor, name = state.actors[index], state.assignments[index]
        if kind == "http" and not actor.active:  # Response before full dispatch, e.g. 413.
            continue
        offset = round(state.last - state.start, 6)
        if kind == "request_closed" and actor.sent == 1:
            first_close[index] = state.last
        if kind == "request_sent" and actor.sent == 2:
            gaps[name].append(round(state.last - first_close.pop(index), 6))
        if kind == "user_error":
            reason = row.get("reason")
            reason = reason if reason in ("TimeoutError", "operation.stalled") else "other"
            failures[name][reason] += 1
            if first_error is None:
                # Log order breaks ties between events with the same rounded timestamp.
                first_error = dict(at_s=offset, role=name, reason=reason, in_flight=state.active)
                draining = {i for i, a in enumerate(state.actors) if a.active}
                for group in groups.values():
                    for batch in group.values():
                        batch.before = batch.counts()
            # A later connect error cannot be attributed to a previous successful request.
            if not (reason == "TimeoutError" and actor.sent and actor.transport_failure and not actor.headers):
                continue
        buckets = groups[name]
        buckets["all"].observe(kind, row, offset, index in draining)
        if actor.sent in (1, 2):
            buckets["first" if actor.sent == 1 else "second"].observe(kind, row, offset, index in draining)
        if kind == "request_closed":
            draining.discard(index)

    check(state is not None, "round.start")
    roles = {}
    for name, role in state.roles.items():
        outcomes = Counter(a.outcome for a in role.actors)
        stopped = Counter(min(a.sent, 3) for a in role.actors if a.outcome == "interrupted")
        by_dispatch = dict(none=stopped[0], first=stopped[1], second=stopped[2], later=stopped[3])
        roles[name] = dict(assigned=len(role.actors) if target is not None else None,
                           completed=outcomes["completed"], failed=outcomes["failed"],
                           interrupted=outcomes["interrupted"] if state.checked else None,
                           interrupted_by_last_dispatch=by_dispatch if state.checked else None,
                           first_close_to_second_send_s=_distribution(gaps[name]),
                           timeouts=failures[name]["TimeoutError"], stalled=failures[name]["operation.stalled"],
                           headers_before_dispatch=_distribution(role.early_headers),
                           **{key: bucket.summary() for key, bucket in groups[name].items()})
    return dict(complete=complete, first_error=first_error, peak_outstanding=state.peak, roles=roles)


def summarize(events):
    """Consume ordered journal dicts. Offsets use stage start, durations use Probe clocks.

    A missing stage end or unconfirmed interruption is None. A missing latency has
    n=0. Only observed user errors split the counters, including on a partial tail.
    after_error counts every later event. drained_after_error counts headers and
    closes only for requests already in flight at the first recorded error.
    """
    target = None
    rounds = {}
    stopped = False
    for stage, rows in groupby(events, key=lambda row: row["stage"]):
        if stage == "setup":
            target = next((r["target"] for r in rows if r["event"] == "scenario"), None)
        elif stage.startswith("round_"):
            number = len(rounds)
            check(not stopped and number < len(ROLES) and stage == f"round_{number}", "round.sequence")
            rounds[stage] = _round(rows, number, target)
            stopped = rounds[stage]["complete"] is not True
    return rounds


def replay(path):
    """Keep valid observations up to a torn final JSON line. Never write the journal."""
    torn = False

    def events():
        nonlocal torn
        with path.open("rb") as stream:
            for line in stream:
                try:
                    yield json.loads(line)
                except ValueError:
                    check(not line.endswith(b"\n"), "round.json")
                    torn = True

    rounds = summarize(events())
    return dict(rounds=rounds, truncated_line=torn)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("events", type=Path)
    try:
        print(json.dumps(replay(parser.parse_args().events), allow_nan=False))
    except (Reject, OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        parser.exit(1, "Invalid or unreadable round events\n")
