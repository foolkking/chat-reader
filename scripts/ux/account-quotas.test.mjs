import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = require("typescript");
const compile = source => ts.transpileModule(source, { compilerOptions: {
  target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
} }).outputText;

test("real quota hook isolates accounts, honors zero and never forbids offline drafts", () => {
  const code = compile(readFileSync(new URL("../../apps/web/lib/use-account-quotas.ts", import.meta.url), "utf8"));
  const module = { exports: {} }, queries = [], effects = [], invalidated = [];
  const events = new EventTarget();
  let userId = "synthetic-a", online = true;
  const values = { "synthetic-a": { maximum_notebook_blocks: 7000 }, "synthetic-b": { maximum_notebook_blocks: 0 } };
  const reader = () => {};
  const mocks = {
    react: { useEffect: fn => effects.push(fn) },
    "@tanstack/react-query": { useQueryClient: () => ({ invalidateQueries: value => invalidated.push(value) }),
      useQuery: options => { queries.push(options); return { data: values[options.queryKey[1]] }; } },
    "./auth-client": { readAccountCapabilities: reader, ACCOUNT_CAPABILITIES_CHANGED_EVENT: "synthetic-policy" },
    "./server-session": { useServerSession: () => ({ userId }), canUseServer: id => online && id === userId },
  };
  new Function("require", "module", "exports", "window", code)(name => {
    assert.ok(Object.hasOwn(mocks, name), `Unexpected module ${name}`); return mocks[name];
  }, module, module.exports, events);
  const quota = (...args) => module.exports.useAccountQuotas(...args)("maximum_notebook_blocks");
  assert.equal(quota(), 7000);
  const cleanup = effects.pop()();
  events.dispatchEvent(new Event("synthetic-policy"));
  assert.deepEqual(invalidated, [{ queryKey: ["account-capabilities", "synthetic-a"] }]);
  cleanup(); events.dispatchEvent(new Event("synthetic-policy")); assert.equal(invalidated.length, 1);
  assert.deepEqual(queries.at(-1).queryKey, ["account-capabilities", "synthetic-a"]);
  assert.equal(quota(false), Infinity); assert.equal(queries.at(-1).enabled, false);
  userId = "synthetic-b";
  assert.equal(quota(), Infinity);
  userId = "synthetic-missing";
  assert.equal(quota(), Infinity);
  online = false; quota(); assert.equal(queries.at(-1).enabled, false);
});

const source = ts.createSourceFile("offline-db.ts", readFileSync(new URL("../../apps/web/lib/offline-db.ts", import.meta.url), "utf8"), ts.ScriptTarget.Latest, true);
const fn = name => source.statements.find(n => ts.isFunctionDeclaration(n) && n.name?.text === name).getText(source);
const budget = new Function("MAX_OFFLINE_ARCHIVE_COMPRESSED_BYTES", "MAX_OFFLINE_ARCHIVE_ENTRY_BYTES", "MAX_OFFLINE_ARCHIVE_EXPANDED_BYTES",
  compile(fn("offlineArchiveBudget")) + "\nreturn offlineArchiveBudget;")(512, 256, 512);
test("offline package reads use authenticated response budgets and preserve old-server fallback", () => {
  const response = value => new Response(null, { headers: value === null ? {} : { "X-Reader-Offline-Budget-MiB": value } });
  assert.deepEqual(budget(response("1024,512,2048")), [1024, 512, 2048].map(n => n * 1024 ** 2));
  for (const value of [null, "", "0,1,1", "1,2", "1,2,NaN", "1,2,2147483648"])
    assert.deepEqual(budget(response(value)), [512, 256, 512]);
});
test("offline streaming applies the selected budget to real received bytes", async () => {
  class ImportError extends Error { constructor(code, message) { super(message); this.code = code; } }
  const read = new Function("MAX_OFFLINE_ARCHIVE_COMPRESSED_BYTES", "OfflinePackageImportError", "withRequestDeadline",
    compile(fn("readOfflineArchiveBounded")) + "\nreturn readOfflineArchiveBounded;")(16, ImportError, fn => fn());
  await assert.rejects(read(new Response(new Uint8Array(17))), /exceeds/);
  assert.equal((await read(new Response(new Uint8Array(17)), undefined, 32)).length, 17);
  await assert.rejects(read(new Response(new Uint8Array(9)), undefined, 8), /exceeds/);
});

test("append payload uses server encoding budgets rather than a second hidden ceiling", () => {
  const code = compile(readFileSync(new URL("../../apps/web/lib/append-selection.ts", import.meta.url), "utf8"));
  const exports = {};
  new Function("exports", code)(exports);
  const ranges = Array.from({ length: 4097 }, (_, i) => [i * 2, i * 2 + 1]);
  assert.throws(() => exports.appendSelectionPayload(ranges, true), /encoding limit/);
  const result = exports.appendSelectionPayload(ranges, true, { max_ranges: 5000, legacy_max_indexes: 300 });
  assert.equal(result.ranges.length, 4097); assert.equal(result.selected_count, 4097);
  assert.equal(exports.appendSelectionPayload([[0, 251]], false, { max_ranges: 1, legacy_max_indexes: 300 }).indexes.length, 251);
  assert.deepEqual(exports.appendSelectionPayload([[0, 100]], true, { max_ranges: 1, legacy_max_indexes: 50 }).ranges, [[0, 100]]);
});
