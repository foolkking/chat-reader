import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = require("typescript");
const source = readFileSync(new URL("../../apps/web/features/annotations/annotation-workspace.tsx", import.meta.url), "utf8");
const start = source.indexOf("    const captureKeyboardSelection = () => {");
const end = source.indexOf("\n  }, [annotations, isCurrent, messages", start);
assert.ok(start > 0 && end > start);
const body = ts.transpile(source.slice(start, end), { target: ts.ScriptTarget.ES2022 });

// Run the actual subscription body. DOM/layout and React scheduling are
// explicit doubles; the browser matrix separately exercises native selection.
function fixture() {
  const listeners = new Map(), timers = new Map(), selected = [];
  const pendingNativeSelectionRef = { current: false };
  let id = 0, reads = 0, current = true;
  const window = {
    clearTimeout: id => timers.delete(id),
    setTimeout: fn => { timers.set(++id, fn); return id; },
    getSelection: () => { reads++; return { isCollapsed: false }; },
  };
  const document = {
    addEventListener: (name, fn) => listeners.set(name, fn),
    removeEventListener: (name, fn) => { if (listeners.get(name) === fn) listeners.delete(name); },
  };
  const subscribe = new Function("window", "document", "pendingNativeSelectionRef", "isCurrent", "captureSelection", "messages", "setSelection", body);
  return {
    mount: () => subscribe(window, document, pendingNativeSelectionRef, () => current, () => "actual-selection", [], value => selected.push(value)),
    change: () => listeners.get("selectionchange")(),
    flush: () => { for (const [id, fn] of [...timers]) { timers.delete(id); fn(); } },
    retire: () => { current = false; },
    reads: () => reads, selected, timers,
  };
}

test("ordinary annotation/virtual-turn renders do not synchronously read the native selection", () => {
  const f = fixture();
  for (let i = 0; i < 4; i++) { const cleanup = f.mount(); cleanup(); }
  assert.equal(f.reads(), 0, "Native selection reads can synchronously force layout of newly mounted math");
  assert.equal(f.timers.size, 0);
  assert.deepEqual(f.selected, []);
});

test("an actual pending native selection survives subscription replacement exactly once", () => {
  const f = fixture(); let cleanup = f.mount();
  f.change(); cleanup(); cleanup = f.mount();
  assert.equal(f.timers.size, 1); f.flush();
  assert.deepEqual(f.selected, ["actual-selection"]);
  cleanup(); cleanup = f.mount();
  assert.equal(f.timers.size, 0); cleanup();
  assert.equal(f.reads(), 0);
});

test("a retired source cannot publish its pending selection", () => {
  const f = fixture(), cleanup = f.mount();
  f.change(); f.retire(); f.flush(); cleanup();
  assert.deepEqual(f.selected, []);
});
