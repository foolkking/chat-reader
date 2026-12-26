import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";

export const BASE_SCHEDULE_SHA256 = "34cffe5e0c2057c9eb9ad6f616773996260e7e785b50162a4702dfbd6e761aee";
export const COVERAGE_SHA256 = "27981d0bd158d283efe753dd5764e581f56d04e5772f374370f5d9474b7db0b0";
export const ORIGINAL_SHA256 = "af1523d28f658f4bd3d1b3a6ad2f018250b5b909db0f7b81f4e00eeeb212084c";
export const digest = (data) => crypto.createHash("sha256").update(data).digest("hex");
export const SCHEDULE_SHA256 = digest(`${BASE_SCHEDULE_SHA256}:${COVERAGE_SHA256}`);
const read = (file) => fs.readFileSync(new URL(file, import.meta.url), "utf8").replaceAll("\r\n", "\n");
export function loadSchedule() {
  const raw = read("./quality-schedule-v2.json");
  assert.equal(digest(raw), BASE_SCHEDULE_SHA256, "Reviewed schedule changed");
  assert.equal(digest(read("./quality-scheduling-contract.json")), ORIGINAL_SHA256);
  const plan = JSON.parse(raw);
  assert.equal(plan.schema_version, 2);
  assert.equal(plan.original_contract_sha256, ORIGINAL_SHA256);
  for (const [family, count] of [["api", 4], ["settings", 4], ["web", 3]]) {
    const section = plan[family];
    assert.equal(section.shards, count);
    const assignment = { ...section.pinned };
    const loads = Array(count).fill(0);
    for (const [name, index] of Object.entries(assignment)) loads[index - 1] += section.weights_ms[name];
    for (const name of Object.keys(section.weights_ms).filter((name) => !(name in assignment))
      .sort((a, b) => section.weights_ms[b] - section.weights_ms[a] || (a < b ? -1 : a > b ? 1 : 0))) {
      const index = loads.indexOf(Math.min(...loads));
      assignment[name] = index + 1;
      loads[index] += section.weights_ms[name];
    }
    assert.deepEqual(assignment, section.assignment);
    assert.deepEqual(loads, section.estimated_work_ms);
  }
  const coverage = read("./quality-coverage-extension.json");
  assert.equal(digest(coverage), COVERAGE_SHA256, "Reviewed coverage extension changed");
  return extendCoverage(plan, JSON.parse(coverage));
}
export function extendCoverage(plan, extension) {
  assert.equal(extension.schema_version, 2);
  assert.equal(extension.base_schedule_sha256, BASE_SCHEDULE_SHA256);
  assert.deepEqual(Object.keys(extension).sort(), [
    "api", "api_collection_revisions", "api_fixture_revisions", "api_new_file_nodeids",
    "base_schedule_sha256", "reason", "schema_version", "settings_fixture_revisions",
    "web_assignment_revisions",
  ]);
  const web = plan.web;
  for (const [name, entry] of Object.entries(extension.web_assignment_revisions)) {
    assert.ok(name in web.assignment && name in web.weights_ms, `Unknown Web gate: ${name}`);
    assert.deepEqual(Object.keys(entry).sort(), [
      "duration_ms", "job_id", "previous_shard", "reason", "run_id", "shard",
    ]);
    assert.equal(entry.previous_shard, web.assignment[name], `Unreviewed previous shard: ${name}`);
    assert.ok(Number.isInteger(entry.shard) && entry.shard >= 1 && entry.shard <= web.shards);
    assert.notEqual(entry.shard, entry.previous_shard, `A scheduling revision must move the gate: ${name}`);
    assert.ok(typeof entry.reason === "string" && entry.reason.trim());
    assert.ok(Number.isSafeInteger(entry.run_id) && entry.run_id > 0);
    assert.ok(Number.isSafeInteger(entry.job_id) && entry.job_id > 0);
    assert.ok(Number.isSafeInteger(entry.duration_ms) && entry.duration_ms > 0);
    web.assignment[name] = entry.shard;
    web.weights_ms[name] = entry.duration_ms;
  }
  web.estimated_work_ms = Array(web.shards).fill(0);
  for (const [name, shard] of Object.entries(web.assignment)) {
    web.estimated_work_ms[shard - 1] += web.weights_ms[name];
  }
  assert.ok(Object.keys(extension.api).length);
  const api = plan.api;
  const originalApiAssignment = new Set(Object.keys(api.assignment));
  api.added_file_counts = {};
  for (const [file, entry] of Object.entries(extension.api)) {
    assert.match(file, /^tests\/test_[a-z0-9_]+\.py$/);
    assert.ok(!(file in api.assignment), "Original assignment cannot be replaced");
    assert.deepEqual(Object.keys(entry).sort(), ["count", "shard", "source_lf_sha256"]);
    assert.ok(Number.isSafeInteger(entry.count) && entry.count > 0);
    assert.ok(Number.isInteger(entry.shard) && entry.shard >= 1 && entry.shard <= api.shards);
    assert.match(entry.source_lf_sha256, /^[0-9a-f]{64}$/);
    api.assignment[file] = entry.shard;
    api.source_lf_sha256[file] = entry.source_lf_sha256;
    api.added_file_counts[file] = entry.count;
    api.collected_count += entry.count;
    api.expected_passed += entry.count;
  }
  api.fixture_revised_nodeids = {};
  for (const [file, entry] of Object.entries(extension.api_fixture_revisions)) {
    assert.ok(file in api.weights_ms && !(file in extension.api));
    assert.deepEqual(Object.keys(entry).sort(), ["nodeids", "previous_source_lf_sha256", "reason", "source_lf_sha256"]);
    assert.equal(entry.previous_source_lf_sha256, api.source_lf_sha256[file]);
    assert.match(entry.source_lf_sha256, /^[0-9a-f]{64}$/);
    assert.ok(typeof entry.reason === "string" && entry.reason.trim());
    assert.ok(entry.nodeids.length && new Set(entry.nodeids).size === entry.nodeids.length);
    assert.ok(entry.nodeids.every(node => node.startsWith(`${file}::test_`)));
    assert.ok(!api.allowed_skips.some(node => node.split("::")[0] === file));
    api.source_lf_sha256[file] = entry.source_lf_sha256;
    api.fixture_revised_nodeids[file] = entry.nodeids;
  }
  api.collection_revisions = {};
  let additionalExistingCases = 0;
  for (const [file, entry] of Object.entries(extension.api_collection_revisions)) {
    assert.ok(file in api.assignment && !(file in extension.api_new_file_nodeids));
    const required = [
      "added_nodeids", "nodeids", "previous_nodeids", "previous_source_lf_sha256", "reason", "source_lf_sha256",
    ].sort();
    const keys = Object.keys(entry).sort();
    assert.ok(
      JSON.stringify(keys) === JSON.stringify(required)
        || JSON.stringify(keys) === JSON.stringify([...required, "removed_nodeids"].sort()),
      `Unexpected collection revision fields: ${file}`,
    );
    assert.equal(entry.previous_source_lf_sha256, api.source_lf_sha256[file]);
    assert.match(entry.source_lf_sha256, /^[0-9a-f]{64}$/);
    assert.ok(typeof entry.reason === "string" && entry.reason.trim());
    const { previous_nodeids: previous, nodeids: current, added_nodeids: added } = entry;
    const removed = entry.removed_nodeids ?? [];
    for (const nodes of [previous, current, added, removed]) {
      assert.ok(Array.isArray(nodes) && new Set(nodes).size === nodes.length);
      assert.ok(nodes.every(node => typeof node === "string" && node.startsWith(`${file}::test_`)));
    }
    assert.ok(previous.length && current.length);
    assert.ok(!previous.some(node => added.includes(node)));
    assert.ok(removed.every(node => previous.includes(node)), `Removed nodes must be from the previous collection: ${file}`);
    assert.ok(!removed.some(node => added.includes(node)), `A node cannot be both removed and added: ${file}`);
    const expected = new Set([...previous.filter(node => !removed.includes(node)), ...added]);
    assert.deepEqual(new Set(current), expected);
    assert.deepEqual(current.filter(node => previous.includes(node)), previous.filter(node => !removed.includes(node)));
    api.source_lf_sha256[file] = entry.source_lf_sha256;
    api.fixture_revised_nodeids[file] = current;
    api.collection_revisions[file] = entry;
    if (originalApiAssignment.has(file)) {
      additionalExistingCases += added.length - removed.length;
    } else {
      assert.ok(file in extension.api);
      assert.equal(current.length, api.added_file_counts[file]);
    }
  }
  api.new_file_nodeids = extension.api_new_file_nodeids;
  for (const [file, nodes] of Object.entries(api.new_file_nodeids)) {
    assert.ok(file in extension.api);
    assert.ok(Array.isArray(nodes) && new Set(nodes).size === nodes.length);
    assert.equal(nodes.length, api.added_file_counts[file]);
    assert.ok(nodes.length && nodes.every(node => node.startsWith(`${file}::test_`)));
  }
  api.collected_count += additionalExistingCases;
  api.expected_passed += additionalExistingCases;
  api.additional_existing_cases = additionalExistingCases;
  const originalRaw = read("./quality-scheduling-contract.json");
  assert.equal(digest(originalRaw), ORIGINAL_SHA256);
  const original = JSON.parse(originalRaw);
  plan.settings_source_lf_sha256 = { ...original.settings_test_source_lf_sha256 };
  plan.settings_fixture_revisions = extension.settings_fixture_revisions;
  for (const [file, entry] of Object.entries(extension.settings_fixture_revisions)) {
    assert.ok(file in plan.settings.assignment);
    assert.deepEqual(Object.keys(entry).sort(), ["cases", "previous_source_lf_sha256", "reason", "source_lf_sha256"]);
    assert.equal(entry.previous_source_lf_sha256, original.settings_test_source_lf_sha256[file]);
    assert.match(entry.source_lf_sha256, /^[0-9a-f]{64}$/);
    assert.ok(typeof entry.reason === "string" && entry.reason.trim());
    assert.ok(entry.cases.length && new Set(entry.cases.map(item => item.id)).size === entry.cases.length);
    for (const item of entry.cases) {
      assert.deepEqual(Object.keys(item).sort(), ["column", "file", "id", "line", "project_id", "timeout", "title"]);
      assert.equal(item.file, file);
      assert.ok(typeof item.id === "string" && item.id && typeof item.title === "string" && item.title);
      assert.equal(item.project_id, "");
      assert.ok(Number.isInteger(item.line) && item.line > 0 && Number.isInteger(item.column) && item.column > 0);
      assert.equal(item.timeout, original.settings_runtime_timeout_overrides.find(value =>
        value.file === file && value.line === item.line && value.column === item.column)?.timeout ?? 90_000);
    }
    plan.settings_source_lf_sha256[file] = entry.source_lf_sha256;
  }
  return plan;
}
export function validateSettingsSources() {
  const original = JSON.parse(read("./quality-scheduling-contract.json"));
  const plan = loadSchedule();
  assert.deepEqual(Object.keys(plan.settings.assignment).sort(), Object.keys(original.settings_test_source_lf_sha256).sort());
  for (const [file, sha] of Object.entries(plan.settings_source_lf_sha256)) {
    assert.match(file, /^(?:settings-[a-z0-9-]+|context-admin-bundles)\.spec\.ts$/);
    assert.equal(digest(read(`../../apps/web/e2e/${file}`)), sha, `Unreviewed Settings source changed: ${file}`);
  }
  return plan;
}
