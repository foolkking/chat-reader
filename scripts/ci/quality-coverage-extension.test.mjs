import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { BASE_SCHEDULE_SHA256, COVERAGE_SHA256, SCHEDULE_SHA256, digest, extendCoverage, loadSchedule, validateSettingsSources } from "./quality-schedule.mjs";
import { validateReviewedSettingsCases } from "./quality-shard-evidence.mjs";

const read = name => JSON.parse(readFileSync(new URL(name, import.meta.url), "utf8"));
test("product coverage is additive; frozen scheduling and original skips remain identical", () => {
  const base = read("./quality-schedule-v2.json"), active = loadSchedule();
  assert.equal(SCHEDULE_SHA256, digest(`${BASE_SCHEDULE_SHA256}:${COVERAGE_SHA256}`));
  assert.deepEqual(active.settings, base.settings);
  const expectedWeb = structuredClone(base.web);
  expectedWeb.assignment["Formula reading, focus tools and timed return regression"] = 2;
  expectedWeb.weights_ms["Formula reading, focus tools and timed return regression"] = 450_000;
  for (const [name, shard, weight] of [
    ["Image size commit, recovery and responsive controls", 3, 21_000],
    ["Cross-device reading handoff and conflict recovery", 3, 14_000],
    ["Export option continuity and unknown-result recovery", 3, 25_000],
    ["Source save snapshots, receipts and real editor transactions", 1, 64_000],
  ]) {
    assert.equal(expectedWeb.assignment[name], 2);
    expectedWeb.assignment[name] = shard;
    expectedWeb.weights_ms[name] = weight;
  }
  expectedWeb.estimated_work_ms = [664_000, 1_191_000, 912_000];
  assert.deepEqual(active.web, expectedWeb);
  assert.deepEqual(active.api.allowed_skips, base.api.allowed_skips);
  assert.equal(base.api.collected_count, 7010);
  assert.equal(base.api.expected_passed, 7007);
  assert.equal(active.api.collected_count, base.api.collected_count + 1685);
  assert.equal(active.api.expected_passed, base.api.expected_passed + 1685);
  assert.equal(active.api.collected_count, 8695);
  assert.equal(active.api.expected_passed, 8692);
  assert.equal(active.api.additional_existing_cases, 264);
  assert.equal(Object.keys(active.api.collection_revisions).length, 78);
  assert.equal(active.api.collection_revisions["tests/test_message_markdown_copy.py"].added_nodeids.length, 3);
  assert.equal(active.api.collection_revisions["tests/test_cleanup_scan_lifecycle_postgres.py"].added_nodeids.length, 8);
  assert.equal(active.api.collection_revisions["tests/test_prepared_worker_execution.py"].added_nodeids.length, 5);
  assert.equal(Object.keys(active.api.new_file_nodeids).length, 40);
  assert.equal(Object.values(active.api.added_file_counts).reduce((sum, count) => sum + count, 0), 1421);
  assert.equal(active.api.added_file_counts["tests/test_cr_archive_description.py"], 2);
  assert.equal(active.api.added_file_counts["tests/test_exporter_draft_admission.py"], 9);
  for (const [file, count] of Object.entries({
    "test_extension_local_edits.py": 16, "test_extension_local_edits_postgres.py": 5, "test_extension_source_updates.py": 5, "test_extension_rebind.py": 4, "test_reading_presets.py": 7, "test_extension_diagnostics.py": 40, "test_append_selection_ranges.py": 24,
    "test_selective_append_postgres.py": 8, "test_append_ranges_postgres.py": 6,
    "test_append_recovery.py": 7, "test_derived_rebuild_delete_postgres.py": 6,
    "test_extension_batch_recovery.py": 6, "test_extension_parallel.py": 5,
    "test_merge_search_publication_postgres.py": 5, "test_fixed_append_and_organize.py": 6, "test_scoped_quotas_and_grants.py": 11,
  })) assert.equal(active.api.added_file_counts[`tests/${file}`], count);
  assert.equal(active.api.added_file_counts["tests/test_project_export_scope.py"], 6);
  assert.equal(active.api.added_file_counts["tests/test_selective_append.py"], 6);
  assert.equal(active.api.added_file_counts["tests/test_reader_extension.py"], 19);
  assert.equal(active.api.added_file_counts["tests/test_extension_release_postgres.py"], 20);
  assert.equal(active.api.added_file_counts["tests/test_extension_retry.py"], 18);
  assert.equal(active.api.added_file_counts["tests/test_extension_transfer.py"], 4);
  assert.equal(active.api.added_file_counts["tests/test_extension_transfer_postgres.py"], 2);
  assert.equal(active.api.added_file_counts["tests/test_memory_probe_windows.py"], 5);
  assert.equal(active.api.added_file_counts["tests/test_reader_index_metadata.py"], 19);
  assert.equal(active.api.added_file_counts["tests/test_reader_long_message_storage.py"], 83);
  assert.equal(active.api.added_file_counts["tests/test_import_message_units.py"], 39);
  assert.equal(active.api.added_file_counts["tests/test_program_update_confirmation.py"], 1);
  assert.equal(active.api.added_file_counts["tests/test_admin_updates.py"], 18);
  assert.equal(active.api.added_file_counts["tests/test_reader_find.py"], 6);
  for (const [file, count, shard] of [
    ["test_attachment_recovery_integrity.py", 11, 3],
    ["test_edit_copy_integrity.py", 8, 2],
    ["test_write_receipts_postgres.py", 12, 2],
    ["test_attachment_detach_offline.py", 4, 4],
    ["test_import_reentry.py", 21, 1],
    ["test_small_stack_processing.py", 47, 1],
    ["test_manual_creation_postgres.py", 3, 2],
    ["test_compact_server.py", 19, 4],
    ["test_login_admission.py", 7, 3],
    ["test_bundle_progress_postgres.py", 6, 2],
    ["test_account_resources.py", 3, 4],
    ["test_login_transactions.py", 12, 3],
    ["test_login_transactions_postgres.py", 8, 4],
    ["test_append_write_batches.py", 11, 1],
    ["test_import_source_spool.py", 9, 4],
    ["test_extension_attachment_quotas.py", 20, 4],
    ["test_append_create.py", 5, 2],
    ["test_auth_web_origins.py", 27, 1],
    ["test_extension_distribution.py", 2, 3],
    ["test_extension_release_feed.py", 146, 4],
    ["test_extension_release_cache.py", 30, 4],
    ["test_account_storage.py", 9, 2],
    ["test_account_operations.py", 6, 1],
    ["test_exporter_pair_stream.py", 7, 4],
    ["test_json_disk_index.py", 9, 1],
    ["test_updater_backup_config.py", 4, 1],
    ["test_web_import_chunks.py", 15, 3],
    ["test_export_selection_requests.py", 8, 2],
    ["test_append_capacity_quotas.py", 5, 2],
    ["test_archive_capacity_recovery.py", 24, 3],
    ["test_background_parallel.py", 15, 2],
    ["test_background_parallel_postgres.py", 14, 3],
    ["test_core_input_regressions.py", 19, 4],
    ["test_performance_benchmark_fixture.py", 12, 1],
    ["test_rehydrated_attachments.py", 13, 1],
    ["test_source_lifecycle_regressions.py", 7, 2],
    ["test_storage_merge_regressions.py", 7, 4],
    ["test_support_limit_regressions.py", 7, 3],
    ["test_batch_import_boundaries.py", 26, 2],
    ["test_search_consistency.py", 3, 2],
    ["test_upload_disk_recovery.py", 21, 1],
    ["test_attachment_audit_batches.py", 24, 2],
    ["test_archive_entry_roundtrip.py", 14, 1],
    ["test_offline_change_set.py", 12, 3],
  ]) {
    assert.equal(active.api.added_file_counts[`tests/${file}`], count);
    assert.equal(active.api.assignment[`tests/${file}`], shard);
  }
  assert.equal(Object.keys(active.api.assignment).length, 398);
  for (const [file, priorCount, added, count, shard] of [
    ["test_projects_api.py", 10, 2, 12, 3],
    ["test_bounded_zip_streaming.py", 51, 9, 60, 3],
    ["test_import_analysis_postgres.py", 23, 10, 33, 2],
    ["test_offline_asset_integrity.py", 5, 4, 9, 4],
    ["test_offline_snapshot_postgres.py", 4, 2, 6, 1],
    ["test_adaptive_import_api.py", 72, 2, 74, 3],
    ["test_archive_export_limits.py", 16, 2, 18, 3],
    ["test_admin_upload_quotas.py", 25, 9, 34, 4],
    ["test_merge_admission_postgres.py", 2, 5, 7, 4],
    ["test_annotation_sync_postgres.py", 6, 8, 14, 4],
    ["test_my_shares_postgres.py", 2, 3, 5, 2],
    ["test_navigation_search_postgres.py", 4, 2, 6, 2],
    ["test_context_archives.py", 5, 2, 7, 3],
    ["test_direct_export_snapshot_postgres.py", 5, 4, 9, 2],
    ["test_context_export_integrity.py", 26, 9, 35, 4],
    ["test_conversation_batch_export.py", 17, 7, 24, 2],
    ["test_export_retention.py", 21, 3, 24, 2],
    ["test_system_archive_integrity.py", 27, 2, 29, 3],
    ["test_offline_revision_postgres.py", 5, 2, 7, 2],
    ["test_reader_locator_api.py", 2, 1, 3, 3],
    ["test_attachment_bundle.py", 21, 5, 26, 2],
    ["test_attachment_directory_api.py", 1, 3, 4, 4],
    ["test_background_parallel.py", 10, 5, 15, 2],
    ["test_background_parallel_postgres.py", 3, 11, 14, 3],
    ["test_worker_maintenance_postgres.py", 5, 2, 7, 1],
    ["test_supervised_execution_postgres.py", 13, 2, 15, 2],
    ["test_diagnostics_safety.py", 25, 10, 35, 3],
    ["test_export_memory_bounds.py", 23, 7, 30, 3],
    ["test_web_feature_completion.py", 11, 1, 12, 1],
    ["test_plain_export_recovery.py", 17, 3, 20, 1],
    ["test_system_archive_tasks.py", 6, 5, 10, 3],
    ["test_recovery_consistency_postgres.py", 2, 6, 8, 1],
    ["test_import_unit_admission.py", 5, 1, 6, 3],
    ["test_prepared_export_response.py", 7, 6, 13, 4],
    ["test_tasks_api.py", 49, 14, 60, 1],
    ["test_worker_supervisor.py", 17, 45, 62, 3],
    ["test_import_draft_streaming.py", 14, 6, 20, 2],
    ["test_worker_model_registration.py", 17, 5, 22, 3],
    ["test_worker_optional_dependency_imports.py", 29, 4, 33, 4],
    ["test_offline_progress_publication_postgres.py", 12, 1, 13, 3],
    ["test_prepared_worker_processes.py", 12, 5, 17, 4],
  ]) {
    const path = `tests/${file}`, revision = active.api.collection_revisions[path];
    assert.equal(active.api.assignment[path], shard);
    assert.equal(revision.nodeids.length, count);
    assert.equal(revision.previous_nodeids.length, priorCount);
    assert.equal(revision.added_nodeids.length, added);
  }
  for (const [file, shard] of Object.entries(base.api.assignment)) assert.equal(active.api.assignment[file], shard);
  for (const [file, expected] of Object.entries(active.api.source_lf_sha256)) {
    const source = readFileSync(new URL(`../../apps/api/${file}`, import.meta.url), "utf8").replaceAll("\r\n", "\n");
    assert.equal(digest(source), expected, file);
  }
});

test("reviewed Web sources and the original Settings inventory stay pinned", () => {
  const sources = {
    "auth-gate.spec.ts": "c9e6cea16bef05a785e812db1da948d11c014b8f6ca0a1cd88d7f57cf0325974",
    "auth-recovery.spec.ts": "219538bdbc8c9c6967ad0ad9b8555537d3a4ce76175584efc57ffd6f8b833fc1",
    "library-offline.spec.ts": "bc24aabc53da5c98028a46e7ee2c2acdeb85aea23a85201643821e9ed41b588f",
  };
  for (const [file, expected] of Object.entries(sources)) {
    const source = readFileSync(new URL(`../../apps/web/e2e/${file}`, import.meta.url), "utf8").replaceAll("\r\n", "\n");
    assert.equal(digest(source), expected, file);
  }
  const schedule = validateSettingsSources();
  assert.equal(Object.keys(schedule.settings_source_lf_sha256).length, 60);
  assert.equal(schedule.settings.collected_count, 470);
});

test("coverage extensions reject unreviewed old files, shard bounds, counts, hashes and skip policy", () => {
  const base = read("./quality-schedule-v2.json"), original = read("./quality-coverage-extension.json");
  const file = Object.keys(original.api)[0];
  for (const mutate of [
    value => { value.base_schedule_sha256 = "0".repeat(64); },
    value => { value.allowed_skips = ["new skip"]; },
    value => { value.api[Object.keys(base.api.assignment)[0]] = value.api[file]; },
    value => { value.api[file].shard = 5; },
    value => { value.api[file].count = 0; },
    value => { value.api[file].count = 1.5; },
    value => { value.api[file].source_lf_sha256 = "unverified"; },
    value => { value.api[file].allowed_skips = ["new skip"]; },
    value => { value.api["tests/../escape.py"] = value.api[file]; },
    value => { Object.values(value.api_fixture_revisions)[0].previous_source_lf_sha256 = "0".repeat(64); },
    value => { Object.values(value.api_fixture_revisions)[0].source_lf_sha256 = "unverified"; },
    value => { Object.values(value.api_fixture_revisions)[0].nodeids = []; },
    value => { const nodes = Object.values(value.api_fixture_revisions)[0].nodeids; nodes.push(nodes[0]); },
    value => { Object.values(value.api_fixture_revisions)[0].nodeids = ["tests/test_foreign.py::test_other"]; },
    value => { Object.values(value.api_fixture_revisions)[0].shard = 2; },
    value => { Object.values(value.settings_fixture_revisions)[0].previous_source_lf_sha256 = "0".repeat(64); },
    value => { Object.values(value.settings_fixture_revisions)[0].source_lf_sha256 = "unknown"; },
    value => { Object.values(value.settings_fixture_revisions)[0].cases = []; },
    value => { Object.values(value.settings_fixture_revisions)[0].cases[0].timeout++; },
    value => { Object.values(value.settings_fixture_revisions)[0].cases[0].file = "foreign.spec.ts"; },
    value => { const cases = Object.values(value.settings_fixture_revisions)[0].cases; cases.push(cases[0]); },
    value => { Object.values(value.settings_fixture_revisions)[0].shard = 2; },
    value => { Object.values(value.web_assignment_revisions)[0].previous_shard = 3; },
    value => { Object.values(value.web_assignment_revisions)[0].shard = 4; },
    value => { Object.values(value.web_assignment_revisions)[0].duration_ms = 0; },
    value => { Object.values(value.web_assignment_revisions)[0].reason = " "; },
    value => { Object.values(value.web_assignment_revisions)[0].unreviewed = true; },
    value => { delete value.web_assignment_revisions; },
    value => { Object.values(value.api_collection_revisions)[0].previous_source_lf_sha256 = "0".repeat(64); },
    value => { Object.values(value.api_collection_revisions)[0].source_lf_sha256 = "unverified"; },
    value => { Object.values(value.api_collection_revisions)[0].previous_nodeids = []; },
    value => { Object.values(value.api_collection_revisions)[0].added_nodeids = []; },
    value => { Object.values(value.api_collection_revisions)[0].reason = " "; },
    value => { Object.values(value.api_collection_revisions)[0].nodeids.reverse(); },
    value => { const nodes = Object.values(value.api_new_file_nodeids)[0]; nodes.push(nodes[0]); },
  ]) {
    const value = structuredClone(original);
    mutate(value);
    assert.throws(() => extendCoverage(structuredClone(base), value));
  }
});

test("collection removals require an exact reviewed allowlist and preserve net case totals", () => {
  const base = read("./quality-schedule-v2.json"), original = read("./quality-coverage-extension.json");
  const normal = loadSchedule();
  const [file, source] = Object.entries(original.api_collection_revisions)[0];
  const removed = source.previous_nodeids.at(-1);
  const undeclared = structuredClone(original);
  undeclared.api_collection_revisions[file].nodeids =
    undeclared.api_collection_revisions[file].nodeids.filter(node => node !== removed);
  assert.throws(() => extendCoverage(structuredClone(base), undeclared));

  const reviewed = structuredClone(original);
  const revision = reviewed.api_collection_revisions[file];
  revision.nodeids = revision.nodeids.filter(node => node !== removed);
  revision.removed_nodeids = [removed];
  const active = extendCoverage(structuredClone(base), reviewed);
  const delta = file in base.api.assignment ? 1 : 0;
  assert.equal(active.api.additional_existing_cases, normal.api.additional_existing_cases - delta);
  assert.equal(active.api.collected_count, normal.api.collected_count - delta);
  assert.equal(active.api.expected_passed, normal.api.expected_passed - delta);

  const unknownRemoval = structuredClone(reviewed);
  unknownRemoval.api_collection_revisions[file].removed_nodeids = [`${file}::test_not_in_previous_collection`];
  assert.throws(() => extendCoverage(structuredClone(base), unknownRemoval));

  const duplicateRemoval = structuredClone(reviewed);
  duplicateRemoval.api_collection_revisions[file].removed_nodeids.push(removed);
  assert.throws(() => extendCoverage(structuredClone(base), duplicateRemoval));
});

test("reviewed Settings navigation adaptation preserves all original native cases and deadlines", () => {
  const schedule = validateSettingsSources();
  const format = schedule.settings_fixture_revisions["settings-format-health.spec.ts"];
  const help = schedule.settings_fixture_revisions["settings-help-runtime.spec.ts"];
  const presentation = schedule.settings_fixture_revisions["settings-presentation.spec.ts"];
  const systemBackup = schedule.settings_fixture_revisions["settings-system-backup.spec.ts"];
  assert.equal(format.cases.length, 6);
  assert.equal(help.cases.length, 6);
  assert.equal(help.cases.filter(item => item.timeout === 180_000).length, 4);
  assert.equal(presentation.cases.filter(item => item.timeout === 180_000).length, 6);
  assert.equal(systemBackup.cases.length, 4);
  assert.ok(systemBackup.cases.every(item => item.timeout === 90_000));
  const bulk = schedule.settings_fixture_revisions["settings-batch-export.spec.ts"];
  assert.equal(bulk.cases.length, 7);
  const direct = schedule.settings_fixture_revisions["settings-direct-export.spec.ts"];
  assert.equal(direct.cases.length, 10);
  assert.ok([...bulk.cases, ...direct.cases].every(item => item.timeout === 90_000));
  const signout = schedule.settings_fixture_revisions["settings-pending-signout.spec.ts"];
  assert.deepEqual(signout.cases.map(item => item.title).sort(), [
    "pending signout: discard failure", "pending signout: export", "pending signout: password", "pending signout: sync",
  ]);
  assert.ok(signout.cases.every(item => item.timeout === 140_000));
  const cases = () => new Map(Object.values(schedule.settings_fixture_revisions).flatMap(entry => entry.cases).map(identity => [identity.id, { identity: structuredClone(identity) }]));
  validateReviewedSettingsCases(cases(), schedule);
  for (const mutate of [
    value => { value.delete(format.cases[0].id); },
    value => { value.delete(presentation.cases[0].id); },
    value => { value.delete(signout.cases.find(item => item.title === "pending signout: export").id); },
    value => { value.get(help.cases.find(item => item.timeout === 180_000).id).identity.timeout = 90_000; },
    value => { const first = value.values().next().value; value.set("extra", structuredClone(first)); },
    value => { value.values().next().value.identity.id = "substitute"; },
    value => { value.values().next().value.identity.title = "different test"; },
    value => { value.values().next().value.identity.line++; },
    value => { value.values().next().value.identity.timeout++; },
    value => { value.values().next().value.identity.project_id = "other"; },
  ]) {
    const value = cases(); mutate(value);
    assert.throws(() => validateReviewedSettingsCases(value, schedule));
  }
});
