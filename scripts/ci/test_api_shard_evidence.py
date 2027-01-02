import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import xml.etree.ElementTree as ET

from api_shard_evidence import operation_index, validate, validate_operation_cases
from quality_schedule import (
    ROOT, SCHEDULE_SHA256, balanced, extend_coverage, load_schedule,
    validate_api_collection, validate_api_sources,
)

SOURCE = "a" * 40


def fixture():
    files = {f"tests/test_{i}.py": i for i in range(1, 5)}
    nodes = [f"{file}::test_first" for file in files] + ["tests/test_4.py::test_skip"]
    plan = {"api": {"assignment": files, "collected_count": 5,
                    "allowed_skips": [nodes[-1]], "expected_passed": 4}}
    shards = []
    for index in range(1, 5):
        selected = [node for node in nodes if files[node.split("::")[0]] == index]
        reports = []
        suite = ET.Element("testsuite", tests=str(len(selected)), failures="0", errors="0",
                           skipped=str(int(index == 4)))
        for node in selected:
            skipped = node.endswith("test_skip")
            for when, outcome in ([("setup", "skipped"), ("teardown", "passed")] if skipped else
                                  [("setup", "passed"), ("call", "passed"), ("teardown", "passed")]):
                reports.append({"nodeid": node, "when": when, "outcome": outcome,
                                "duration": 0.01, "wasxfail": False})
            case = ET.SubElement(suite, "testcase", time="0.03")
            ET.SubElement(ET.SubElement(case, "properties"), "property", name="ci_nodeid", value=node)
            if skipped:
                ET.SubElement(case, "skipped")
        shards.append(({
            "schema_version": 1, "schedule_sha256": SCHEDULE_SHA256, "source_sha": SOURCE,
            "run_id": "1", "run_attempt": "1", "shard": index, "collection": nodes.copy(),
            "selected": selected, "reports": reports, "exitstatus": 0,
        }, ET.tostring(suite)))
    return plan, shards


class ApiShardTests(unittest.TestCase):
    def test_operation_index_keeps_empty_routes_and_distinct_case_positions_across_shards(self):
        plan, shards = fixture()
        executions = [s[0] for s in shards]
        skips = plan["api"]["allowed_skips"]
        docs = []
        for shard, execution in enumerate(executions, 1):
            identity = {k: execution[k] for k in ("source_sha", "run_id", "run_attempt", "shard")}
            node = execution["selected"][0] + "[private-value]"
            execution["selected"][0] = node
            empty = dict(method="GET", path="/objects/{id}", module="objects", handler="get",
                         documented=False, suites=[], statuses={}, success_us=[], case_statuses=[],
                         incomplete=0, discarded=0)
            codes = {"200": 1, "404": 1} if shard == 1 else {"403": 2}
            used = dict(empty, method="POST", handler="update", documented=True,
                        statuses=codes, suites=[node.split("::")[0]], case_statuses=[[0, codes]],
                        success_us=[10] if shard == 1 else [], incomplete=int(shard == 2))
            docs.append(dict(identity, operations=[empty, used] if shard % 2 else [used, empty]))
        index = operation_index(docs, executions, skips)
        self.assertNotIn("private-value", json.dumps(index))
        unused, posted = index
        self.assertEqual((unused["method"], unused["cases"], unused["statuses"]), ("GET", [], {}))
        self.assertEqual(posted["statuses"], {"200": 1, "403": 6, "404": 1})
        self.assertEqual(posted["incomplete"], 1)
        self.assertEqual(posted["cases"], [[1, 0, {"200": 1, "404": 1}],
                                           [2, 0, {"403": 2}], [3, 0, {"403": 2}], [4, 0, {"403": 2}]])
        for change in ({"path": "/wrong"}, {"handler": "other"}, {"module": "other"}, {"documented": False},
                       {"incomplete": -1}, {"discarded": False}, {"case_statuses": [[1, {"403": 2}]]}):
            tampered = copy.deepcopy(docs)
            tampered[-1]["operations"][0].update(change)
            with self.subTest(change=change), self.assertRaises(AssertionError):
                operation_index(tampered, executions, skips)
        with self.assertRaises(AssertionError):
            operation_index(docs[:3], executions[:3], skips)

    def test_route_counts_are_bound_to_the_actual_passing_cases(self):
        plan, shards = fixture()
        execution, _ = shards[-1]
        skipped = plan["api"]["allowed_skips"]
        identity = {k: execution[k] for k in ("source_sha", "run_id", "run_attempt", "shard")}
        row = dict(method="POST", path="/example", suites=["tests/test_4.py"],
                   statuses={"200": 2, "409": 1}, success_us=[1, 2],
                   case_statuses=[[0, {"200": 2, "409": 1}]])
        doc = dict(**identity, operations=[row])
        self.assertEqual(validate_operation_cases(doc, execution, skipped), {("POST", "/example")})
        for change in ({"run_attempt": "2"}, {"shard": 1}, {"operations": []}, {"operations": [row, row]}):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                validate_operation_cases({**doc, **change}, execution, skipped)
        for cases in ([], [[0, {"200": 2}]], [[0, {"200": 2}], [0, {"409": 1}]],
                      *([[i, row["statuses"]]] for i in (-1, 1, 2, False))):
            with self.subTest(cases=cases), self.assertRaises(AssertionError):
                validate_operation_cases({**doc, "operations": [{**row, "case_statuses": cases}]}, execution, skipped)
        for change in ({"suites": ["tests/test_1.py"]}, {"success_us": [1]}):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                validate_operation_cases({**doc, "operations": [{**row, **change}]}, execution, skipped)

    def test_shard_drops_only_classification_references_before_collecting(self):
        from functools import lru_cache
        from api_shard_plugin import ExecutionRecorder

        caches = {name: lru_cache()(lambda override: True) for name in (
            "_is_gen_callable_cached", "_is_async_gen_callable_cached",
            "_is_coroutine_callable_cached", "unrelated",
        )}
        for classify in caches.values():
            classify(object())
        recorder = ExecutionRecorder(None)
        observed = []
        with patch.dict(sys.modules, {"fastapi.dependencies.models": SimpleNamespace(**caches)}), \
                patch("api_shard_plugin.gc.collect", side_effect=lambda: observed.append(
                    [cache.cache_info().currsize for cache in caches.values()])):
            for name in ("a.py", "a.py", "b.py"):
                recorder.pytest_runtest_setup(SimpleNamespace(path=Path(name)))
        self.assertEqual(observed, [[0, 0, 0, 1]])

    def test_shard_collects_previous_module_cycles_once_at_the_boundary(self):
        from api_shard_plugin import ExecutionRecorder

        recorder = ExecutionRecorder(None)
        with patch("api_shard_plugin.gc.collect") as collect:
            for name, calls in (("a.py", 0), ("a.py", 0), ("b.py", 1), ("b.py", 1), ("c.py", 2)):
                recorder.pytest_runtest_setup(SimpleNamespace(path=Path(name)))
                self.assertEqual(collect.call_count, calls)

    def test_reviewed_sources_and_deterministic_complete_partitions(self):
        plan = load_schedule()
        validate_api_sources(plan)
        original = json.loads((ROOT / "scripts/ci/quality-schedule-v2.json").read_text("utf8"))
        self.assertEqual(original["api"]["collected_count"], 7010)
        self.assertEqual(original["api"]["expected_passed"], 7007)
        self.assertEqual(plan["api"]["collected_count"], 8704)
        self.assertEqual(plan["api"]["expected_passed"], 8701)
        self.assertEqual(sum(plan["api"]["added_file_counts"].values()), 1423)
        self.assertEqual(plan["api"]["additional_existing_cases"], 271)
        self.assertEqual(len(plan["api"]["collection_revisions"]), 78)
        self.assertEqual(plan["api"]["collection_revisions"]["tests/test_message_markdown_copy.py"]["added_nodeids"], [
            "tests/test_message_markdown_copy.py::test_copy_utf8_budget_precedes_materialization_and_keeps_selected_export",
            "tests/test_message_markdown_copy.py::test_copy_counts_distinct_attachments_across_inline_and_linked_sources",
            "tests/test_message_markdown_copy.py::test_copy_image_publication_limit_is_atomic",
        ])
        self.assertEqual(plan["api"]["collection_revisions"]["tests/test_projects_api.py"]["added_nodeids"], [
            "tests/test_projects_api.py::test_placement_uses_unclassified_rank_and_rolls_back_stale_anchors",
            "tests/test_projects_api.py::test_placement_checks_project_neighbors_and_preserves_manual_order",
        ])
        self.assertEqual(len(plan["api"]["collection_revisions"]["tests/test_cleanup_scan_lifecycle_postgres.py"]["added_nodeids"]), 8)
        self.assertEqual(len(plan["api"]["collection_revisions"]["tests/test_prepared_worker_execution.py"]["added_nodeids"]), 5)
        self.assertEqual(len(plan["api"]["new_file_nodeids"]), 40)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_exporter_draft_admission.py"], 9)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_project_export_scope.py"], 6)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_selective_append.py"], 6)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_reader_extension.py"], 21)
        for file, count in {
            "test_extension_local_edits.py": 16, "test_extension_local_edits_postgres.py": 5, "test_extension_source_updates.py": 5, "test_extension_rebind.py": 4, "test_extension_release_postgres.py": 20, "test_extension_retry.py": 18,
            "test_extension_transfer.py": 4, "test_extension_transfer_postgres.py": 2,
            "test_memory_probe_windows.py": 5, "test_reader_index_metadata.py": 19,
            "test_reader_long_message_storage.py": 83,
            "test_extension_diagnostics.py": 40, "test_append_selection_ranges.py": 24,
            "test_selective_append_postgres.py": 8, "test_append_ranges_postgres.py": 6,
            "test_append_recovery.py": 7, "test_derived_rebuild_delete_postgres.py": 6,
            "test_extension_batch_recovery.py": 6, "test_extension_parallel.py": 5,
            "test_merge_search_publication_postgres.py": 5, "test_fixed_append_and_organize.py": 6, "test_scoped_quotas_and_grants.py": 11,
        }.items():
            self.assertEqual(plan["api"]["added_file_counts"]["tests/" + file], count)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_program_update_confirmation.py"], 1)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_reader_find.py"], 6)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_admin_updates.py"], 18)
        for file, count, shard in (
            ("test_attachment_recovery_integrity.py", 11, 3),
            ("test_edit_copy_integrity.py", 8, 2),
            ("test_write_receipts_postgres.py", 12, 2),
            ("test_attachment_detach_offline.py", 4, 4),
            ("test_import_reentry.py", 21, 1),
            ("test_small_stack_processing.py", 47, 1),
            ("test_manual_creation_postgres.py", 3, 2),
            ("test_compact_server.py", 19, 4),
            ("test_login_admission.py", 7, 3),
            ("test_bundle_progress_postgres.py", 6, 2),
            ("test_account_resources.py", 3, 4),
            ("test_login_transactions.py", 12, 3),
            ("test_login_transactions_postgres.py", 8, 4),
            ("test_append_write_batches.py", 11, 1),
            ("test_import_source_spool.py", 9, 4),
            ("test_extension_attachment_quotas.py", 20, 4),
            ("test_append_create.py", 5, 2),
            ("test_auth_web_origins.py", 27, 1),
            ("test_extension_distribution.py", 2, 3),
            ("test_extension_release_feed.py", 146, 4),
            ("test_extension_release_cache.py", 30, 4),
            ("test_account_storage.py", 9, 2),
            ("test_exporter_pair_stream.py", 7, 4),
            ("test_json_disk_index.py", 9, 1),
            ("test_updater_backup_config.py", 4, 1),
            ("test_web_import_chunks.py", 15, 3),
            ("test_export_selection_requests.py", 8, 2),
            ("test_append_capacity_quotas.py", 5, 2),
            ("test_archive_capacity_recovery.py", 24, 3),
            ("test_background_parallel.py", 15, 2),
            ("test_background_parallel_postgres.py", 14, 3),
            ("test_core_input_regressions.py", 19, 4),
            ("test_performance_benchmark_fixture.py", 12, 1),
            ("test_rehydrated_attachments.py", 13, 1),
            ("test_source_lifecycle_regressions.py", 7, 2),
            ("test_storage_merge_regressions.py", 7, 4),
            ("test_support_limit_regressions.py", 7, 3),
            ("test_batch_import_boundaries.py", 26, 2),
        ):
            self.assertEqual(plan["api"]["added_file_counts"]["tests/" + file], count)
            self.assertEqual(plan["api"]["assignment"]["tests/" + file], shard)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_search_consistency.py"], 3)
        self.assertEqual(plan["api"]["assignment"]["tests/test_search_consistency.py"], 2)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_upload_disk_recovery.py"], 21)
        self.assertEqual(plan["api"]["assignment"]["tests/test_upload_disk_recovery.py"], 1)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_attachment_audit_batches.py"], 24)
        self.assertEqual(plan["api"]["assignment"]["tests/test_attachment_audit_batches.py"], 2)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_archive_entry_roundtrip.py"], 14)
        self.assertEqual(plan["api"]["assignment"]["tests/test_archive_entry_roundtrip.py"], 1)
        self.assertEqual(plan["api"]["added_file_counts"]["tests/test_offline_change_set.py"], 12)
        self.assertEqual(plan["api"]["assignment"]["tests/test_offline_change_set.py"], 3)
        self.assertEqual(len(plan["api"]["assignment"]), 398)
        for file, prior_count, added, count, shard in (
            ("test_bounded_zip_streaming.py", 51, 9, 60, 3),
            ("test_import_analysis_postgres.py", 23, 10, 33, 2),
            ("test_offline_asset_integrity.py", 5, 4, 9, 4),
            ("test_offline_snapshot_postgres.py", 4, 2, 6, 1),
            ("test_adaptive_import_api.py", 72, 2, 74, 3),
            ("test_archive_export_limits.py", 16, 2, 18, 3),
            ("test_admin_upload_quotas.py", 25, 9, 34, 4),
            ("test_merge_admission_postgres.py", 2, 5, 7, 4),
            ("test_annotation_sync_postgres.py", 6, 8, 14, 4),
            ("test_my_shares_postgres.py", 2, 3, 5, 2),
            ("test_navigation_search_postgres.py", 4, 2, 6, 2),
            ("test_context_archives.py", 5, 2, 7, 3),
            ("test_direct_export_snapshot_postgres.py", 5, 4, 9, 2),
            ("test_context_export_integrity.py", 26, 9, 35, 4),
            ("test_conversation_batch_export.py", 17, 7, 24, 2),
            ("test_export_retention.py", 21, 3, 24, 2),
            ("test_system_archive_integrity.py", 27, 2, 29, 3),
            ("test_offline_revision_postgres.py", 5, 2, 7, 2),
            ("test_reader_locator_api.py", 2, 1, 3, 3),
            ("test_attachment_bundle.py", 21, 5, 26, 2),
            ("test_attachment_directory_api.py", 1, 3, 4, 4),
            ("test_background_parallel.py", 10, 5, 15, 2),
            ("test_background_parallel_postgres.py", 3, 11, 14, 3),
            ("test_worker_maintenance_postgres.py", 5, 2, 7, 1),
            ("test_supervised_execution_postgres.py", 13, 2, 15, 2),
            ("test_diagnostics_safety.py", 25, 10, 35, 3),
            ("test_export_memory_bounds.py", 23, 7, 30, 3),
            ("test_web_feature_completion.py", 11, 1, 12, 1),
            ("test_plain_export_recovery.py", 17, 3, 20, 1),
            ("test_system_archive_tasks.py", 6, 5, 10, 3),
            ("test_recovery_consistency_postgres.py", 2, 6, 8, 1),
            ("test_import_unit_admission.py", 5, 1, 6, 3),
            ("test_prepared_export_response.py", 7, 6, 13, 4),
            ("test_tasks_api.py", 49, 14, 60, 1),
            ("test_worker_supervisor.py", 17, 52, 69, 3),
            ("test_import_draft_streaming.py", 14, 6, 20, 2),
            ("test_worker_model_registration.py", 17, 5, 22, 3),
            ("test_worker_optional_dependency_imports.py", 29, 4, 33, 4),
            ("test_offline_progress_publication_postgres.py", 12, 1, 13, 3),
            ("test_prepared_worker_processes.py", 12, 5, 17, 4),
        ):
            path = "tests/" + file
            revision = plan["api"]["collection_revisions"][path]
            self.assertEqual(plan["api"]["assignment"][path], shard)
            self.assertEqual(len(revision["nodeids"]), count)
            self.assertEqual(len(revision["previous_nodeids"]), prior_count)
            self.assertEqual(len(revision["added_nodeids"]), added)
        self.assertEqual(plan["settings"], original["settings"])
        expected_web = copy.deepcopy(original["web"])
        formula_gate = "Formula reading, focus tools and timed return regression"
        expected_web["assignment"][formula_gate] = 2
        expected_web["weights_ms"][formula_gate] = 450_000
        for gate, destination, duration in (
            ("Image size commit, recovery and responsive controls", 3, 21_000),
            ("Cross-device reading handoff and conflict recovery", 3, 14_000),
            ("Export option continuity and unknown-result recovery", 3, 25_000),
            ("Source save snapshots, receipts and real editor transactions", 1, 64_000),
        ):
            self.assertEqual(expected_web["assignment"][gate], 2)
            expected_web["assignment"][gate] = destination
            expected_web["weights_ms"][gate] = duration
        expected_web["estimated_work_ms"] = [664_000, 1_191_000, 912_000]
        self.assertEqual(plan["web"], expected_web)
        for file, index in original["api"]["assignment"].items():
            self.assertEqual(plan["api"]["assignment"][file], index)
        self.assertEqual(plan["api"]["allowed_skips"], original["api"]["allowed_skips"])
        self.assertEqual(len(plan["api"]["allowed_skips"]), 3)
        a, loads = balanced({"b": 10, "a": 10, "c": 1}, 2)
        self.assertEqual(a, {"a": 1, "b": 2, "c": 1})
        self.assertEqual(loads, [11, 10])

    def test_additive_coverage_cannot_replace_original_or_change_skips(self):
        original = json.loads((ROOT / "scripts/ci/quality-schedule-v2.json").read_text("utf8"))
        extension = json.loads((ROOT / "scripts/ci/quality-coverage-extension.json").read_text("utf8"))
        file = next(iter(extension["api"]))
        changes = [
            lambda e: e.update(base_schedule_sha256="0" * 64),
            lambda e: e.update(allowed_skips=["new skip"]),
            lambda e: e["api"].update({next(iter(original["api"]["assignment"])): e["api"][file]}),
            lambda e: e["api"][file].update(shard=5),
            lambda e: e["api"][file].update(count=0),
            lambda e: e["api"][file].update(source_lf_sha256="unknown"),
            lambda e: e["api"][file].update(allowed_skips=["new skip"]),
            lambda e: e["api"].update({"tests/../escape.py": e["api"][file]}),
            lambda e: next(iter(e["api_fixture_revisions"].values())).update(previous_source_lf_sha256="0" * 64),
            lambda e: next(iter(e["api_fixture_revisions"].values())).update(source_lf_sha256="unverified"),
            lambda e: next(iter(e["api_fixture_revisions"].values())).update(nodeids=[]),
            lambda e: next(iter(e["api_fixture_revisions"].values())).update(nodeids=["tests/test_foreign.py::test_other"]),
            lambda e: next(iter(e["api_fixture_revisions"].values())).update(shard=2),
            lambda e: next(iter(e["settings_fixture_revisions"].values())).update(previous_source_lf_sha256="0" * 64),
            lambda e: next(iter(e["settings_fixture_revisions"].values())).update(source_lf_sha256="unverified"),
            lambda e: next(iter(e["settings_fixture_revisions"].values())).update(cases=[]),
            lambda e: next(iter(e["settings_fixture_revisions"].values()))["cases"][0].update(timeout=90_001),
            lambda e: next(iter(e["settings_fixture_revisions"].values()))["cases"][0].update(file="foreign.spec.ts"),
            lambda e: next(iter(e["settings_fixture_revisions"].values())).update(shard=2),
            lambda e: next(iter(e["api_collection_revisions"].values())).update(previous_source_lf_sha256="0" * 64),
            lambda e: next(iter(e["api_collection_revisions"].values())).update(source_lf_sha256="unverified"),
            lambda e: next(iter(e["api_collection_revisions"].values())).update(previous_nodeids=[]),
            lambda e: next(iter(e["api_collection_revisions"].values())).update(added_nodeids=[]),
            lambda e: next(iter(e["api_collection_revisions"].values())).update(reason=" "),
            lambda e: next(iter(e["api_collection_revisions"].values()))["nodeids"].reverse(),
            lambda e: next(iter(e["api_new_file_nodeids"].values())).append(
                next(iter(e["api_new_file_nodeids"].values()))[0]
            ),
        ]
        for mutate in changes:
            value = copy.deepcopy(extension)
            mutate(value)
            with self.assertRaises(AssertionError):
                extend_coverage(copy.deepcopy(original), value)

    def test_api_collection_revisions_require_exact_current_ids_and_keep_old_order(self):
        api = {
            "collection_revisions": {
                "tests/test_example.py": {
                    "previous_nodeids": [
                        "tests/test_example.py::test_old_a",
                        "tests/test_example.py::test_old_b",
                    ],
                    "nodeids": [
                        "tests/test_example.py::test_old_a",
                        "tests/test_example.py::test_new",
                        "tests/test_example.py::test_old_b",
                    ],
                    "added_nodeids": ["tests/test_example.py::test_new"],
                },
            },
            "new_file_nodeids": {},
        }
        current = [
            "tests/test_example.py::test_old_a",
            "tests/test_example.py::test_new",
            "tests/test_example.py::test_old_b",
        ]
        validate_api_collection(api, current)
        for changed in (
            current[1:],
            [current[2], current[1], current[0]],
            [current[0], "tests/test_example.py::test_substitute", current[2]],
        ):
            with self.subTest(collection=changed), self.assertRaises(AssertionError):
                validate_api_collection(api, changed)

    def test_additional_per_file_counts_are_not_only_a_total(self):
        plan, shards = fixture()
        plan["api"]["added_file_counts"] = {"tests/test_1.py": 2}
        with self.assertRaises(AssertionError):
            validate(shards, SOURCE, "1", "1", plan)
        plan, shards = fixture()
        plan["api"]["fixture_revised_nodeids"] = {"tests/test_1.py": ["tests/test_1.py::test_removed"]}
        with self.assertRaises(AssertionError):
            validate(shards, SOURCE, "1", "1", plan)

    def test_lifecycle_and_native_junit_must_agree(self):
        plan, shards = fixture()
        result = validate(shards, SOURCE, "1", "1", plan)
        self.assertEqual((result["collected"], result["passed"]), (5, 4))
        self.assertEqual(result["shard_counts"], [1, 1, 1, 2])

    def test_forged_counts_and_source_and_execution_fail_closed(self):
        mutations = {
            "wrong source": lambda s: s[0][0].update(source_sha="b" * 40),
            "wrong attempt": lambda s: s[0][0].update(run_attempt="2"),
            "wrong run": lambda s: s[0][0].update(run_id="2"),
            "wrong shard": lambda s: s[0][0].update(shard=2),
            "wrong schedule": lambda s: s[0][0].update(schedule_sha256="0" * 64),
            "failed command": lambda s: s[0][0].update(exitstatus=1),
            "collection only": lambda s: s[0][0].update(reports=[]),
            "missing shard": lambda s: s.pop(),
            "duplicate shard": lambda s: s.__setitem__(1, copy.deepcopy(s[0])),
            "parameter drift": lambda s: s[0][0]["collection"].__setitem__(0, "tests/test_1.py::gzip-changing"),
            "order drift": lambda s: s[0][0]["collection"].reverse(),
            "duplicate collection": lambda s: s[0][0]["collection"].append(s[0][0]["collection"][0]),
            "missing case": lambda s: s[0][0]["selected"].pop(),
            "new skip": lambda s: s[0][0]["reports"][1].update(outcome="skipped"),
            "xfail": lambda s: s[0][0]["reports"][1].update(wasxfail=True),
            "failed case": lambda s: s[0][0]["reports"][1].update(outcome="failed"),
            "retry": lambda s: s[0][0]["reports"].extend(copy.deepcopy(s[0][0]["reports"])),
            "missing teardown": lambda s: s[0][0]["reports"].pop(),
            "invented native": lambda s: s.__setitem__(0, (s[0][0], b'<testsuite tests="1" failures="0" errors="0" skipped="0"/>')),
            "native wrong id": lambda s: s.__setitem__(0, (s[0][0], s[0][1].replace(b"test_first", b"test_other"))),
            "native failed": lambda s: s.__setitem__(0, (s[0][0], s[0][1].replace(b"</testcase>", b"<failure/></testcase>"))),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                plan, shards = fixture()
                mutate(shards)
                with self.assertRaises((AssertionError, KeyError)):
                    validate(shards, SOURCE, "1", "1", plan)

    def test_real_pytest_lifecycle_junit_and_independent_collection(self):
        # Small actual executions validate the reporter mechanics, not the7010 release gate.
        # Hosted Linux exposes RUNNER_TEMP, while local Windows uses the explicit
        # task TEMP directory. Never fall back to the system temporary directory.
        temp_root = os.environ.get("RUNNER_TEMP") or os.environ.get("TEMP")
        self.assertTrue(temp_root, "An explicit task temporary directory is required")
        self.assertTrue(Path(temp_root).is_dir())
        root = Path(tempfile.mkdtemp(prefix="api-native-control-", dir=temp_root))
        root.joinpath("pytest.ini").write_text("[pytest]\n", encoding="utf8")
        for index in range(1, 5):
            folder = root / "tests"
            folder.mkdir(exist_ok=True)
            (folder / f"test_{index}.py").write_text(
                "import pytest\n"
                "def test_first():\n    assert 1 + 1 == 2\n"
                + ("@pytest.mark.skip(reason='original synthetic skip')\ndef test_skip():\n    assert False\n" if index == 4 else ""),
                encoding="utf8",
            )
        plan, _ = fixture()
        hook = root / "native_control.py"
        hook.write_text(
            "import api_shard_plugin as original\n"
            + f"original.load_schedule = lambda: {plan!r}\n"
            + "original.validate_api_sources = lambda _: None\n"
            + "pytest_addoption = original.pytest_addoption\npytest_configure = original.pytest_configure\n"
            + "pytest_collection_modifyitems = original.pytest_collection_modifyitems\n",
            encoding="utf8",
        )
        env = {**os.environ, "GITHUB_SHA": SOURCE, "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
               "PYTHONPATH": str(Path(__file__).parent.resolve()) + os.pathsep + str(root),
               "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
        shards = []
        for index in range(1, 5):
            report, junit = root / f"report-{index}.json", root / f"junit-{index}.xml"
            result = subprocess.run([
                sys.executable, "-m", "pytest", "-p", "native_control", "-q", f"--ci-shard={index}",
                f"--ci-evidence={report}", f"--junitxml={junit}", f"--basetemp={root / ('tmp-' + str(index))}",
            ], cwd=root, env=env, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout.decode("utf8", errors="replace") + result.stderr.decode("utf8", errors="replace"))
            shards.append((json.loads(report.read_text()), junit.read_bytes()))
        self.assertEqual(validate(shards, SOURCE, "1", "1", plan)["passed"], 4)


if __name__ == "__main__":
    unittest.main()
