import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = require("typescript");
const source = readFileSync(new URL("../../apps/web/app/conversations/[conversationId]/print/print-messages.ts", import.meta.url), "utf8");
const exports = {};
new Function("exports", ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText)(exports);
const { loadPrintMessages, PrintSnapshotChanged } = exports;
const detail = { id: "conversation", message_count: 30_000, offline_revision: 7, content_hash: "initial" };
const page = (offset, limit) => Array.from({ length: limit }, (_, index) => ({
  id: String(offset + index), conversation_id: detail.id, current_version: { id: `v${offset + index}` },
  block_count: 1, render_blocks: [{ block_index: 0 }],
}));

test("printing reads every requested message in order across the old 2,000 boundary", async () => {
  for (const [first, last] of [[1, 30_000], [1_999, 2_001], [29_797, 30_000], [30_000, 30_000]]) {
    const { signal } = new AbortController();
    let cursor = first - 1, read = 0;
    const result = await loadPrintMessages(detail, { first, last }, signal, async (offset, limit, received) => {
      assert.equal(received, signal);
      assert.equal(offset, cursor);
      assert.equal(limit, Math.min(200, last - offset));
      cursor += limit;
      return page(offset, limit);
    }, async () => detail, n => { assert.equal(n, cursor - first + 1); read = n; });
    assert.equal(read, last - first + 1);
    assert.deepEqual(result.map(m => m.id), Array.from({ length: read }, (_, i) => String(first - 1 + i)));
    assert.deepEqual(result.map(m => m.ordinal), Array.from({ length: read }, (_, i) => first + i));
  }
});

test("printing refuses partial, repeated, foreign, truncated and changed pages", async () => {
  const { signal } = new AbortController();
  const read = (get, current = detail) => loadPrintMessages(detail, { first: 1, last: 201 }, signal, get, async () => current, () => {});
  for (const patch of [{ id: "0" }, { conversation_id: "other" }, { current_version: null },
    { content_truncated: true }, { render_blocks: [] }]) {
    await assert.rejects(read(async (offset, limit) => {
      const items = page(offset, limit);
      if (offset) Object.assign(items[0], patch);
      return items;
    }), PrintSnapshotChanged);
  }
  await assert.rejects(read(async () => []), PrintSnapshotChanged);
  for (const patch of [{ message_count: 30_001 }, { offline_revision: 8 }, { content_hash: "updated" }, { id: "other" }]) {
    await assert.rejects(read(page, { ...detail, ...patch }), PrintSnapshotChanged);
  }
});

test("a cancelled request cannot publish progress or a stale print draft", async () => {
  const controller = new AbortController();
  const range = { first: 5, last: 205 };
  await assert.rejects(loadPrintMessages(detail, range, controller.signal, async (...args) => {
    controller.abort();
    return page(...args);
  }, assert.fail, assert.fail), { name: "AbortError" });
  for (const [first, last] of [[0, 15], [1, 30_001], [10, 4], [1.5, 2]]) {
    await assert.rejects(loadPrintMessages(detail, { first, last }, new AbortController().signal,
      assert.fail, assert.fail, assert.fail), RangeError);
  }
});
