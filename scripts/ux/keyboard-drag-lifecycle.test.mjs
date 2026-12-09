import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { test } from "node:test";

const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const dist = dirname(require.resolve("@dnd-kit/core"));

// Exercise the actual installed sensor, including its production distribution.
// The fake DOM only supplies event ownership; no drag implementation is mocked.
for (const variant of ["development", "production.min"]) {
  const { KeyboardSensor } = require(join(dist, `core.cjs.${variant}.js`));
  async function fixture(run) {
    const old = { window: globalThis.window, document: globalThis.document };
    class Document extends EventTarget {
      nodeType = 9;
      keys = new Set();
      addEventListener(type, fn, options) { super.addEventListener(type, fn, options); if (type === "keydown") this.keys.add(fn); }
      removeEventListener(type, fn, options) { super.removeEventListener(type, fn, options); if (type === "keydown") this.keys.delete(fn); }
    }
    class KeyboardEvent extends Event {
      constructor(code) { super("keydown", { cancelable: true }); this.code = code; }
    }
    const document = new Document(), window = new EventTarget();
    Object.assign(window, { Document, KeyboardEvent, HTMLElement: class {}, SVGElement: class {} });
    Object.assign(globalThis, { document, window });
    let starts = 0, cancels = 0, ends = 0, moves = 0;
    const activation = new KeyboardEvent("Space");
    document.dispatchEvent(activation);
    const options = { coordinateGetter: () => { moves++; return undefined; } };
    const sensor = new KeyboardSensor({ event: activation, active: "synthetic", activeNode: { node: { current: null } },
      context: { current: { collisionRect: null } }, options,
      onStart: () => starts++, onCancel: () => cancels++, onEnd: () => ends++, onMove() {} });
    try {
      await run({ document, window, activation, KeyboardEvent, sensor,
        counts: () => ({ starts, cancels, ends, moves }) });
    } finally {
      await new Promise(resolve => setTimeout(resolve, 10));
      window.dispatchEvent(new Event("resize", { cancelable: true }));
      for (const fn of document.keys) document.removeEventListener("keydown", fn);
      for (const [key, value] of Object.entries(old)) {
        if (value === undefined) delete globalThis[key]; else globalThis[key] = value;
      }
    }
  }

  test(`${variant}: Escape cancels before the next timer, without consuming the activation key`, () => fixture(async f => {
    f.document.dispatchEvent(f.activation);
    assert.deepEqual(f.counts(), { starts: 1, cancels: 0, ends: 0, moves: 0 });
    const cancel = new f.KeyboardEvent("Escape");
    f.document.dispatchEvent(cancel);
    assert.equal(f.counts().cancels, 1, "An immediate Escape must reach the active sensor.");
    assert.equal(cancel.defaultPrevented, true);
    await new Promise(resolve => setTimeout(resolve, 10));
    f.document.dispatchEvent(new f.KeyboardEvent("Escape"));
    assert.equal(f.counts().cancels, 1, "A retired sensor cannot handle another cancellation.");
    assert.equal(f.document.keys.size, 0);
  }));

  test(`${variant}: early resize retires the keyboard listener; no delayed registration leaks`, () => fixture(async f => {
    f.window.dispatchEvent(new Event("resize", { cancelable: true }));
    await new Promise(resolve => setTimeout(resolve, 10));
    assert.equal(f.document.keys.size, 0);
    f.document.dispatchEvent(new f.KeyboardEvent("ArrowDown"));
    assert.deepEqual(f.counts(), { starts: 1, cancels: 1, ends: 0, moves: 0 });
  }));

  test(`${variant}: movement and a distinct finishing Space retain the original contract`, () => fixture(async f => {
    await new Promise(resolve => setTimeout(resolve, 10));
    f.document.dispatchEvent(new f.KeyboardEvent("ArrowDown"));
    f.document.dispatchEvent(new f.KeyboardEvent("Space"));
    assert.deepEqual(f.counts(), { starts: 1, cancels: 0, ends: 1, moves: 1 });
    assert.equal(f.document.keys.size, 0);
  }));
}
