"""Observe matched Reader operations in passing tests. Never record request URLs or bodies."""
from collections import Counter, defaultdict
from contextvars import ContextVar
import argparse
import json
import math
from pathlib import Path
import re
from time import perf_counter_ns

import pytest


def inventory():
    from app.api.route_groups import GROUPS, load_router

    operations = {}
    for module, export, _ in GROUPS:
        for route in load_router(module, export).routes:
            for method in sorted(route.methods):
                key = method, route.path
                if key in operations:
                    raise ValueError(f"Duplicate operation {key}")
                operations[key] = {
                    "module": module, "handler": route.name, "documented": route.include_in_schema,
                }
    return operations


class OperationRecorder:
    """Measure through the last ASGI body frame, including streaming responses."""

    def __init__(self, app, operations):
        self.app = app
        self.operations = operations
        self.current = ContextVar("reader_test", default=None)
        self.outcomes = defaultdict(list)
        self.observations = defaultdict(list)

    def wrap(self, original):
        async def observed(app, scope, receive, send):
            test = self.current.get()
            if app is not self.app or scope["type"] != "http" or test is None:
                return await original(app, scope, receive, send)
            status = None
            complete = False
            started = perf_counter_ns()

            async def response(frame):
                nonlocal status, complete
                await send(frame)
                if frame["type"] == "http.response.start":
                    status = frame["status"]
                elif frame["type"] == "http.response.body" and not frame.get("more_body"):
                    complete = True

            try:
                await original(app, scope, receive, response)
            except BaseException:
                complete = False
                raise
            finally:
                # The application may reject a request before routing. Never use
                # scope['path'] as a fallback, even for synthetic test inputs.
                route = scope.get("route")
                key = scope["method"], getattr(route, "path", None)
                if key in self.operations:
                    elapsed = (perf_counter_ns() - started) // 1000
                    self.observations[test].append((key, status if complete else None, elapsed))

        return observed

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item):
        token = self.current.set(item.nodeid)
        try:
            yield
        finally:
            self.current.reset(token)

    def pytest_runtest_logreport(self, report):
        self.outcomes[report.nodeid].append((report.when, report.outcome, hasattr(report, "wasxfail")))

    def report(self, selected=None):
        passed = [(phase, "passed", False) for phase in ("setup", "call", "teardown")]
        # Link to the existing execution ledger by position only. Parameterized
        # test IDs may carry private values and do not belong in this report.
        positions = {node: i for i, node in enumerate(selected if selected is not None else self.observations)}
        cases = defaultdict(lambda: defaultdict(Counter))
        codes = defaultdict(Counter)
        durations = defaultdict(list)
        incomplete = Counter()
        discarded = Counter()
        tests = defaultdict(set)
        for test, events in self.observations.items():
            for key, status, us in events:
                if self.outcomes[test] != passed:
                    discarded[key] += 1
                elif status is None:
                    incomplete[key] += 1
                else:
                    codes[key][str(status)] += 1
                    cases[key][positions[test]][str(status)] += 1
                    tests[key].add(test.split("::", 1)[0])
                    if 200 <= status < 300:
                        durations[key].append(us)
        return [
            dict(method=key[0], path=key[1], **info, statuses=dict(codes[key]),
                 success_us=durations[key], incomplete=incomplete[key], discarded=discarded[key],
                 suites=sorted(tests[key]), case_statuses=sorted(cases[key].items()))
            for key, info in sorted(self.operations.items())
        ]


def pytest_addoption(parser):
    parser.addoption("--api-operations", type=Path)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtestloop(session):
    output = session.config.getoption("--api-operations")
    if not output or session.config.option.collectonly:
        yield
        return
    from app.main import app

    recorder = OperationRecorder(app, inventory())
    session.config.pluginmanager.register(recorder)
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(type(app), "__call__", recorder.wrap(type(app).__call__))
            yield
    finally:
        session.config.pluginmanager.unregister(recorder)
        evidence = getattr(session.config, "_ci_evidence", {})
        identity = {k: evidence.get(k) for k in ("source_sha", "run_id", "run_attempt", "shard")}
        selected = evidence.get("selected") or [item.nodeid for item in session.items]
        with output.open("x", encoding="utf8") as handle:
            json.dump(dict(**identity, operations=recorder.report(selected)), handle, indent=2)
            handle.write("\n")


def merge(reports, source, run, attempt):
    """Summarize reachability, not business correctness or production latency."""
    if (not re.fullmatch("[0-9a-f]{40}", source) or not run.isdecimal() or not attempt.isdecimal()
            or len(reports) != 4):
        raise ValueError("Need four shards at an exact revision, run and attempt")
    inventory_keys = None
    observations = defaultdict(list)
    for shard, doc in enumerate(reports, 1):
        if (doc["source_sha"], doc["run_id"], doc["run_attempt"], doc["shard"]) != (source, run, attempt, shard):
            raise ValueError("Wrong operation evidence identity")
        keys = {}
        for row in doc["operations"]:
            key = row["method"], row["path"]
            if key in keys:
                raise ValueError("Duplicate operation")
            keys[key] = row["module"], row["handler"], row["documented"]
            counts = row["statuses"]
            if (not all(re.fullmatch("[1-5][0-9]{2}", s) and type(n) is int and n > 0
                        for s, n in counts.items())
                    or not all(type(n) is int and n >= 0 for n in
                               (row["incomplete"], row["discarded"], *row["success_us"]))
                    or sum(n for s, n in counts.items() if s.startswith("2")) != len(row["success_us"])):
                raise ValueError("Invalid operation counts or timings")
            observations[key].append(row)
        if not keys or (inventory_keys is not None and keys != inventory_keys):
            raise ValueError("Operation inventory drift")
        inventory_keys = keys
    result = []
    for key, rows in sorted(observations.items()):
        counts = sum((Counter(r["statuses"]) for r in rows), start=Counter())
        times = sorted(t for r in rows for t in r["success_us"])
        outcome = "success_observed" if times else ("other_status_only" if counts else "unobserved")
        result.append(dict(
            method=key[0], path=key[1], module=rows[0]["module"], handler=rows[0]["handler"],
            documented=rows[0]["documented"], outcome=outcome, statuses=dict(counts),
            success_count=len(times), incomplete=sum(r["incomplete"] for r in rows),
            discarded=sum(r["discarded"] for r in rows),
            suites=sorted({s for row in rows for s in row["suites"]}),
            **{f"p{p}_us": times[math.ceil(len(times) * p / 100) - 1] if times else None for p in (50, 95)},
        ))
    return dict(source_sha=source, run_id=run, run_attempt=attempt,
                counts=dict(Counter(row["outcome"] for row in result)), operations=result)


if __name__ == "__main__":
    from api_shard_evidence import one, operation_index, validate

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("source")
    parser.add_argument("run")
    parser.add_argument("attempt")
    args = parser.parse_args()
    folders = [args.root / f"shard-{index}" for index in range(1, 5)]
    native = [(json.loads(one(d, "api-execution.json").read_text("utf8")),
               one(d, "api-junit.xml").read_bytes()) for d in folders]
    verified = validate(native, args.source, args.run, args.attempt)
    inputs = [json.loads(one(d, "api-operations.json").read_text("utf8")) for d in folders]
    linked = operation_index(inputs, [report for report, _ in native], verified["skips"])
    summary = merge(inputs, args.source, args.run, args.attempt)
    for row, link in zip(summary["operations"], linked, strict=True):
        assert (row["method"], row["path"], row["statuses"]) == (link["method"], link["path"], link["statuses"])
        row["cases"] = link["cases"]
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(summary, stream, indent=2)
        stream.write("\n")
    print(summary["counts"])
