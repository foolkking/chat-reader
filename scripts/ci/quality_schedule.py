"""Versioned, source-bound full-CI partitions; never a changed-tests selector."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
ORIGINAL_SHA256 = "af1523d28f658f4bd3d1b3a6ad2f018250b5b909db0f7b81f4e00eeeb212084c"
BASE_SCHEDULE_SHA256 = "34cffe5e0c2057c9eb9ad6f616773996260e7e785b50162a4702dfbd6e761aee"
COVERAGE_SHA256 = "0d389633cfd9085282a3177ff190503c316879388a46b9b45a0c702784774860"
SCHEDULE_SHA256 = hashlib.sha256(f"{BASE_SCHEDULE_SHA256}:{COVERAGE_SHA256}".encode()).hexdigest()


def lf_sha(path):
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def balanced(weights, count, pinned=None):
    """Longest processing time first; stable path/index tie breaks."""
    pinned = pinned or {}
    assigned = dict(pinned)
    loads = [0] * count
    for name, index in pinned.items():
        assert type(index) is int and 1 <= index <= count and name in weights
        loads[index - 1] += weights[name]
    for name in sorted(set(weights) - set(pinned), key=lambda name: (-weights[name], name)):
        index = min(range(count), key=lambda index: (loads[index], index))
        assigned[name] = index + 1
        loads[index] += weights[name]
    return dict(sorted(assigned.items())), loads


def load_schedule():
    original = ROOT / "scripts/ci/quality-scheduling-contract.json"
    path = ROOT / "scripts/ci/quality-schedule-v2.json"
    assert lf_sha(original) == ORIGINAL_SHA256, "Original gate contract changed"
    assert lf_sha(path) == BASE_SCHEDULE_SHA256, "Reviewed partition changed"
    value = json.loads(path.read_text("utf8"))
    assert value["schema_version"] == 2 and value["original_contract_sha256"] == ORIGINAL_SHA256
    for family, count in (("api", 4), ("settings", 4), ("web", 3)):
        plan = value[family]
        assert plan["shards"] == count
        assert all(type(weight) is int and weight >= 0 for weight in plan["weights_ms"].values())
        assigned, loads = balanced(plan["weights_ms"], count, plan.get("pinned", {}))
        assert assigned == plan["assignment"] and loads == plan["estimated_work_ms"]
        assert set(assigned.values()) == set(range(1, count + 1))
    extension_path = ROOT / "scripts/ci/quality-coverage-extension.json"
    assert lf_sha(extension_path) == COVERAGE_SHA256, "Reviewed coverage extension changed"
    return extend_coverage(value, json.loads(extension_path.read_text("utf8")))


def extend_coverage(value, extension):
    """Append coverage and bind reviewed fixture adaptations without moving gates."""
    assert extension["schema_version"] == 2
    assert extension["base_schedule_sha256"] == BASE_SCHEDULE_SHA256
    assert set(extension) == {
        "schema_version", "base_schedule_sha256", "reason", "api", "api_fixture_revisions",
        "api_collection_revisions", "api_new_file_nodeids", "settings_fixture_revisions",
        "web_assignment_revisions",
    }
    web = value["web"]
    for name, entry in extension["web_assignment_revisions"].items():
        assert name in web["assignment"] and name in web["weights_ms"]
        assert set(entry) == {
            "previous_shard", "shard", "reason", "run_id", "job_id", "duration_ms",
        }
        assert type(entry["previous_shard"]) is int
        assert entry["previous_shard"] == web["assignment"][name]
        assert type(entry["shard"]) is int and 1 <= entry["shard"] <= web["shards"]
        assert entry["shard"] != entry["previous_shard"]
        assert isinstance(entry["reason"], str) and entry["reason"].strip()
        for key in ("run_id", "job_id", "duration_ms"):
            assert type(entry[key]) is int and entry[key] > 0
        web["assignment"][name] = entry["shard"]
        web["weights_ms"][name] = entry["duration_ms"]
    web["estimated_work_ms"] = [0] * web["shards"]
    for name, shard in web["assignment"].items():
        web["estimated_work_ms"][shard - 1] += web["weights_ms"][name]
    api = value["api"]
    original_api_assignment = set(api["assignment"])
    assert extension["api"] and not (set(extension["api"]) & set(api["assignment"]))
    api["added_file_counts"] = {}
    for file, entry in extension["api"].items():
        assert re.fullmatch(r"tests/test_[a-z0-9_]+\.py", file)
        assert set(entry) == {"count", "shard", "source_lf_sha256"}
        assert type(entry["count"]) is int and entry["count"] > 0
        assert type(entry["shard"]) is int and 1 <= entry["shard"] <= api["shards"]
        assert re.fullmatch(r"[0-9a-f]{64}", entry["source_lf_sha256"])
        api["assignment"][file] = entry["shard"]
        api["source_lf_sha256"][file] = entry["source_lf_sha256"]
        api["added_file_counts"][file] = entry["count"]
        api["collected_count"] += entry["count"]
        api["expected_passed"] += entry["count"]
    api["fixture_revised_nodeids"] = {}
    for file, entry in extension["api_fixture_revisions"].items():
        assert file in value["api"]["weights_ms"] and file not in extension["api"]
        assert set(entry) == {"previous_source_lf_sha256", "source_lf_sha256", "nodeids", "reason"}
        assert entry["previous_source_lf_sha256"] == api["source_lf_sha256"][file]
        assert re.fullmatch(r"[0-9a-f]{64}", entry["source_lf_sha256"])
        assert isinstance(entry["reason"], str) and entry["reason"].strip()
        nodes = entry["nodeids"]
        assert nodes and len(nodes) == len(set(nodes))
        assert all(node.startswith(file + "::test_") for node in nodes)
        assert not any(node.split("::")[0] == file for node in api["allowed_skips"])
        api["source_lf_sha256"][file] = entry["source_lf_sha256"]
        api["fixture_revised_nodeids"][file] = nodes
    api["collection_revisions"] = {}
    additional_existing_cases = 0
    for file, entry in extension["api_collection_revisions"].items():
        assert file in api["assignment"] and file not in extension["api_new_file_nodeids"]
        required = {
            "previous_source_lf_sha256", "source_lf_sha256", "previous_nodeids",
            "nodeids", "added_nodeids", "reason",
        }
        keys = set(entry)
        assert keys in {frozenset(required), frozenset(required | {"removed_nodeids"})}
        assert entry["previous_source_lf_sha256"] == api["source_lf_sha256"][file]
        assert re.fullmatch(r"[0-9a-f]{64}", entry["source_lf_sha256"])
        assert isinstance(entry["reason"], str) and entry["reason"].strip()
        previous_nodes, current_nodes, added_nodes = (
            entry["previous_nodeids"], entry["nodeids"], entry["added_nodeids"],
        )
        for nodes in (previous_nodes, current_nodes, added_nodes):
            assert isinstance(nodes, list) and len(nodes) == len(set(nodes))
            assert all(node.startswith(file + "::test_") for node in nodes)
        assert previous_nodes and current_nodes
        previous_set = set(previous_nodes)
        removed_nodes = entry.get("removed_nodeids", [])
        assert isinstance(removed_nodes, list) and len(removed_nodes) == len(set(removed_nodes))
        assert set(removed_nodes) <= previous_set
        assert not previous_set.intersection(added_nodes)
        assert not set(removed_nodes).intersection(added_nodes)
        expected_nodes = (previous_set - set(removed_nodes)) | set(added_nodes)
        assert set(current_nodes) == expected_nodes
        assert [node for node in current_nodes if node in previous_set] == [
            node for node in previous_nodes if node not in set(removed_nodes)
        ]
        api["source_lf_sha256"][file] = entry["source_lf_sha256"]
        api["fixture_revised_nodeids"][file] = current_nodes
        api["collection_revisions"][file] = entry
        if file in original_api_assignment:
            additional_existing_cases += len(added_nodes) - len(removed_nodes)
        else:
            assert file in extension["api"]
            assert len(current_nodes) == api["added_file_counts"][file]
    api["new_file_nodeids"] = extension["api_new_file_nodeids"]
    for file, nodes in api["new_file_nodeids"].items():
        assert file in extension["api"]
        assert isinstance(nodes, list) and len(nodes) == len(set(nodes))
        assert len(nodes) == api["added_file_counts"][file]
        assert nodes and all(node.startswith(file + "::test_") for node in nodes)
    api["collected_count"] += additional_existing_cases
    api["expected_passed"] += additional_existing_cases
    api["additional_existing_cases"] = additional_existing_cases
    original_path = ROOT / "scripts/ci/quality-scheduling-contract.json"
    assert lf_sha(original_path) == ORIGINAL_SHA256
    original = json.loads(original_path.read_text("utf8"))
    sources = value["settings_source_lf_sha256"] = dict(original["settings_test_source_lf_sha256"])
    value["settings_fixture_revisions"] = extension["settings_fixture_revisions"]
    for file, entry in extension["settings_fixture_revisions"].items():
        assert file in value["settings"]["assignment"]
        assert set(entry) == {"previous_source_lf_sha256", "source_lf_sha256", "cases", "reason"}
        assert entry["previous_source_lf_sha256"] == sources[file]
        assert re.fullmatch(r"[0-9a-f]{64}", entry["source_lf_sha256"])
        assert isinstance(entry["reason"], str) and entry["reason"].strip()
        cases = entry["cases"]
        assert cases and len({item["id"] for item in cases}) == len(cases)
        for item in cases:
            assert set(item) == {"id", "file", "title", "line", "column", "timeout", "project_id"}
            assert item["file"] == file and item["project_id"] == ""
            assert isinstance(item["id"], str) and item["id"] and isinstance(item["title"], str) and item["title"]
            assert type(item["line"]) is int and item["line"] > 0 and type(item["column"]) is int and item["column"] > 0
            override = next((row for row in original["settings_runtime_timeout_overrides"]
                if all(row[key] == item[key] for key in ("file", "line", "column"))), None)
            assert item["timeout"] == (override["timeout"] if override else 90_000)
        sources[file] = entry["source_lf_sha256"]
    return value


def validate_api_collection(api, collection):
    """Bind current module inventories and prove approved test changes exactly."""
    for file, revision in api.get("collection_revisions", {}).items():
        actual = [node for node in collection if node.split("::")[0] == file]
        expected = revision["nodeids"]
        if actual != expected:
            mismatch = next(
                (index for index, (found, planned) in enumerate(zip(actual, expected)) if found != planned),
                min(len(actual), len(expected)),
            )
            found = actual[mismatch] if mismatch < len(actual) else "<missing>"
            planned = expected[mismatch] if mismatch < len(expected) else "<missing>"
            raise AssertionError(
                f"Revised API collection changed: {file} "
                f"(expected {len(expected)} nodes, collected {len(actual)}; "
                f"first difference at {mismatch}: expected {planned!r}, collected {found!r})"
            )
        previous = revision["previous_nodeids"]
        previous_set = set(previous)
        removed = set(revision.get("removed_nodeids", []))
        assert [node for node in actual if node in previous_set] == [
            node for node in previous if node not in removed
        ], "Unreviewed API node removal or order change: " + file
        assert set(actual) == (previous_set - removed).union(revision["added_nodeids"]), \
            "API additions/removals changed: " + file
    for file, expected in api.get("new_file_nodeids", {}).items():
        actual = [node for node in collection if node.split("::")[0] == file]
        assert actual == expected, "New API file collection changed: " + file


def active_web_contract():
    contract = json.loads((ROOT / "scripts/ci/quality-scheduling-contract.json").read_text("utf8"))
    schedule = load_schedule()
    return {**contract, "web_assignment": schedule["web"]["assignment"],
            "web_gate_groups": schedule["web"]["gate_groups"]}


def validate_api_sources(schedule):
    for relative, expected in schedule["api"]["source_lf_sha256"].items():
        assert relative.startswith("tests/") and ".." not in Path(relative).parts
        assert lf_sha(ROOT / "apps/api" / relative) == expected, "Original API test changed: " + relative
