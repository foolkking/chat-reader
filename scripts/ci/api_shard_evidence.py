"""Reject missing/duplicate/changed collection or execution, including native JUnit."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from quality_schedule import SCHEDULE_SHA256, load_schedule, validate_api_collection, validate_api_sources


def validate(shards, source, run, attempt, plan=None):
    plan = plan or load_schedule()
    assert re.fullmatch(r"[0-9a-f]{40}", source)
    assert re.fullmatch(r"[1-9][0-9]*", run) and re.fullmatch(r"[1-9][0-9]*", attempt)
    assert len(shards) == 4, "Four independent shards required"
    api = plan["api"]
    expected = None
    union, skipped = set(), set()
    counts = []
    for index, (report, junit) in enumerate(shards, 1):
        assert report["schema_version"] == 1 and report["schedule_sha256"] == SCHEDULE_SHA256
        assert (report["source_sha"], report["run_id"], report["run_attempt"], report["shard"]) == (
            source, run, attempt, index), "Foreign shard source"
        assert report["exitstatus"] == 0, "Pytest did not complete successfully"
        collection = report["collection"]
        assert len(collection) == len(set(collection)) == api["collected_count"]
        assert {nodeid.split("::")[0] for nodeid in collection} == set(api["assignment"])
        file_counts = Counter(nodeid.split("::")[0] for nodeid in collection)
        assert all(file_counts[file] == count for file, count in api.get("added_file_counts", {}).items()), "Additional coverage changed"
        validate_api_collection(api, collection)
        for file, nodes in api.get("fixture_revised_nodeids", {}).items():
            assert [node for node in collection if node.split("::")[0] == file] == nodes, "Adapted fixture collection changed"
        if expected is None:
            expected = collection
        assert collection == expected, "Full cross-process collection changed, including order"
        selected = [nodeid for nodeid in collection if api["assignment"][nodeid.split("::")[0]] == index]
        assert report["selected"] == selected and selected
        assert not union.intersection(selected), "Duplicate execution"
        union.update(selected)
        counts.append(len(selected))
        phases = {nodeid: [] for nodeid in selected}
        for entry in report["reports"]:
            assert entry["nodeid"] in phases and entry["wasxfail"] is False
            assert type(entry["duration"]) in (int, float) and math.isfinite(entry["duration"]) and entry["duration"] >= 0
            phases[entry["nodeid"]].append((entry["when"], entry["outcome"]))
        for nodeid, actual in phases.items():
            passed = [("setup", "passed"), ("call", "passed"), ("teardown", "passed")]
            if nodeid in api["allowed_skips"]:
                assert actual in (
                    [("setup", "skipped"), ("teardown", "passed")],
                    [("setup", "passed"), ("call", "skipped"), ("teardown", "passed")],
                ), "Original skip changed"
                skipped.add(nodeid)
            else:
                assert actual == passed, "Failed, skipped, retried, incomplete or collection-only execution"
        assert isinstance(junit, bytes) and b"<!DOCTYPE" not in junit and b"<!ENTITY" not in junit
        tree = ET.fromstring(junit)
        suites = list(tree.iter("testsuite"))
        assert len(suites) == 1, "Exactly one native pytest suite required"
        suite = suites[0]
        assert int(suite.attrib["tests"]) == len(selected)
        assert int(suite.attrib["failures"]) == int(suite.attrib["errors"]) == 0
        assert int(suite.attrib["skipped"]) == len(set(selected) & set(api["allowed_skips"]))
        native = {}
        for case in suite.findall("testcase"):
            props = [p.attrib["value"] for p in case.findall("./properties/property")
                     if p.attrib["name"] == "ci_nodeid"]
            assert len(props) == 1 and props[0] not in native and props[0] in phases
            native[props[0]] = case
            assert case.find("failure") is None and case.find("error") is None
            assert (case.find("skipped") is not None) == (props[0] in skipped)
            duration = float(case.attrib["time"])
            assert math.isfinite(duration) and duration >= 0
        assert set(native) == set(selected), "Native JUnit lacks actual executions"
    assert union == set(expected) and skipped == set(api["allowed_skips"])
    assert len(union) - len(skipped) == api["expected_passed"]
    return {
        "schema_version": 1, "source_sha": source, "run_id": run, "run_attempt": attempt,
        "schedule_sha256": SCHEDULE_SHA256, "collected": len(union),
        "passed": len(union) - len(skipped), "skips": sorted(skipped), "shard_counts": counts,
        "case_ids": sorted(union), "native_junit_and_lifecycle_match": True,
    }


def one(root, name):
    assert root.is_dir() and not root.is_symlink()
    for path in root.rglob("*"):
        assert not path.is_symlink(), "Linked artifact rejected"
    paths = list(root.rglob(name))
    assert len(paths) == 1 and paths[0].is_file() and paths[0].stat().st_size <= 64 * 1024 * 1024
    return paths[0]


def validate_operation_cases(doc, execution, skips):
    """Check route evidence against a shard already verified with native JUnit."""
    for key in ("source_sha", "run_id", "run_attempt", "shard"):
        assert doc[key] == execution[key], "Foreign operation evidence"
    selected = execution["selected"]
    routes = set()
    for row in doc["operations"]:
        route = (row["method"], row["path"])
        assert route not in routes, "Duplicate operation"
        routes.add(route)
        counts, suites, positions = Counter(), set(), set()
        for position, statuses in row["case_statuses"]:
            assert type(position) is int and 0 <= position < len(selected) and position not in positions
            positions.add(position)
            node = selected[position]
            assert node not in skips and statuses, "Skipped or empty operation observation"
            suites.add(node.split("::", 1)[0])
            assert all(re.fullmatch(r"[1-5][0-9]{2}", code) and type(count) is int and count > 0
                       for code, count in statuses.items())
            counts.update(statuses)
        assert dict(counts) == row["statuses"] and sorted(suites) == row["suites"], "Operation case mismatch"
        assert sum(n for code, n in counts.items() if code.startswith("2")) == len(row["success_us"])
        assert all(type(value) is int and value >= 0 for value in row["success_us"])
    assert routes, "Empty operation inventory"
    return routes


def operation_index(documents, executions, skips):
    """Join observations to verified shard positions without copying parametrized test IDs."""
    assert len(documents) == len(executions) == 4
    inventory = None
    index = {}
    for shard, (doc, execution) in enumerate(zip(documents, executions), 1):
        assert execution["shard"] == shard
        routes = validate_operation_cases(doc, execution, skips)
        assert inventory is None or inventory == routes, "Operation inventory drift"
        inventory = routes
        for row in doc["operations"]:
            key = row["method"], row["path"]
            entry = index.setdefault(key, {
                "method": key[0], "path": key[1], "handler": row["handler"],
                "module": row["module"], "documented": row["documented"],
                "statuses": Counter(), "cases": [], "incomplete": 0, "discarded": 0,
            })
            assert all(entry[k] == row[k] for k in ("module", "handler", "documented")), "Handler drift"
            for field in ("incomplete", "discarded"):
                assert type(row[field]) is int and row[field] >= 0
                entry[field] += row[field]
            entry["statuses"].update(row["statuses"])
            entry["cases"].extend([shard, pos, codes] for pos, codes in sorted(row["case_statuses"]))
    # Preserve empty routes and distinguish 404 from an explicit authentication
    # or permission refusal. Only the linked test can establish the business reason.
    return [index[key] for key in sorted(index)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("source")
    parser.add_argument("run")
    parser.add_argument("attempt")
    args = parser.parse_args()
    plan = load_schedule()
    validate_api_sources(plan)
    inputs, hashes = [], []
    for index in range(1, 5):
        folder = args.root / f"shard-{index}"
        report, junit = one(folder, "api-execution.json"), one(folder, "api-junit.xml")
        inputs.append((json.loads(report.read_text("utf8")), junit.read_bytes()))
        hashes.append({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (report, junit)})
    result = validate(inputs, args.source, args.run, args.attempt, plan)
    documents = []
    for index in range(1, 5):
        operations = one(args.root / f"shard-{index}", "api-operations.json")
        raw = operations.read_bytes()
        documents.append(json.loads(raw))
        hashes[index - 1][operations.name] = hashlib.sha256(raw).hexdigest()
    result["operation_index"] = operation_index(documents, [report for report, _ in inputs], result["skips"])
    result["native_input_sha256"] = hashes
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print("All original API cases executed exactly once; native JUnit and lifecycle agree.")


if __name__ == "__main__":
    main()
