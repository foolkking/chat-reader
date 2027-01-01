import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";

const appRequire = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = appRequire("typescript");
const source = readFileSync(new URL("../../apps/web/features/conversations/reader-navigation.ts", import.meta.url), "utf8");
const readerSource = readFileSync(new URL("../../apps/web/features/conversations/conversation-reader.tsx", import.meta.url), "utf8");
const readerAst = ts.createSourceFile("conversation-reader.tsx", readerSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const reader = readerAst.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === "ConversationReader");
const readerDeclarations = new Map(reader.body.statements.filter(ts.isVariableStatement)
  .flatMap(node => [...node.declarationList.declarations].map(item => [item.name.getText(readerAst), item])));
const compiled = ts.transpileModule(source, { fileName: "reader-navigation.ts", compilerOptions: {
  target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
} }).outputText;

// Actual navigation module with controlled scroll/Range/animation adapters.
// This is not mounted DOM or browser geometry evidence; CI's Reader/PWA cases
// retain their exact target, fallback, transient pulse and replay assertions.
function fixture({ height = 500, extent = 2000, contentTop = 600, targetHeight = 80,
  rangeInset, paddingTop = 0, windowScroll = false, stuck = false, foldedRange = false } = {}) {
  let now = 0, nextFrame = 0, frameCount = 0, current = true, position = 0;
  const frames = new Map(), observers = [], writes = [], leaseEvents = [], busyAtRelease = [];
  let pins = 0;
  const rootTop = windowScroll ? 0 : 80;
  const rect = (top, size) => ({ top, bottom: top + size, height: size, left: 0, right: 300, width: 300 });
  const root = {
    clientHeight: height, clientTop: 0, scrollHeight: extent,
    contains: node => node === target && target.isConnected,
    get scrollTop() { return position; },
    set scrollTop(value) {
      writes.push(value);
      if (!stuck) position = Math.min(Math.max(0, root.scrollHeight - height), Math.max(0, value));
    },
    getBoundingClientRect: () => rect(rootTop, height),
  };
  const target = {
    id: "synthetic-target", isConnected: true,
    closest: () => null,
    querySelectorAll: () => [],
    getBoundingClientRect: () => rect(rootTop + contentTop - position, targetHeight),
  };
  const rangeRect = () => rect(rootTop + contentTop + (rangeInset ?? 0) - position, 20);
  const outerDisclosure = { open: false, parentElement: null };
  const innerDisclosure = { open: false, parentElement: { closest: () => outerDisclosure } };
  const unrelatedDisclosure = { open: false };
  const range = rangeInset === undefined ? null : {
    getBoundingClientRect: rangeRect,
    ...(foldedRange ? { startContainer: { parentElement: { closest: () => innerDisclosure } },
      endContainer: { parentElement: { closest: () => innerDisclosure } } } : {}),
  };
  const document = {
    scrollingElement: root,
    getElementById: id => id === target.id ? target : null,
  };
  const window = {
    innerHeight: height,
    get scrollY() { return position; },
    scrollTo: ({ top }) => { root.scrollTop = top; },
    performance: { now: () => now },
    requestAnimationFrame: action => { const id = ++nextFrame; frames.set(id, action); return id; },
    cancelAnimationFrame: id => frames.delete(id),
  };
  class ResizeObserver {
    constructor(action) { this.action = action; this.disconnected = false; observers.push(this); }
    observe() {}
    disconnect() { this.disconnected = true; }
  }
  const imports = name => {
    if (name === "./block-virtualization") return {
      acquireReaderBlockLease: async (messageId, blockIndex, isCurrent) => {
        assert.equal(isCurrent(), true);
        assert.equal(module.exports.readerPositionBusy(windowScroll ? null : root), true);
        pins++;
        leaseEvents.push({ action: "pin", messageId, blockIndex });
        await new Promise(resolve => window.requestAnimationFrame(resolve));
        return { targetId: target.id, release: () => {
          assert.equal(isCurrent(), false, "Retire this navigation before releasing its virtual pin.");
          busyAtRelease.push(module.exports.readerPositionBusy(windowScroll ? null : root));
          pins--; leaseEvents.push({ action: "release" });
        } };
      },
    };
    assert.equal(name, "./text-anchor");
    return {
      resolveTextAnchorRange: (_target, anchor) => anchor.startOffset !== undefined || anchor.quote ? range : null,
      firstVisibleRangeRect: value => value?.getBoundingClientRect() ?? null,
    };
  };
  const module = { exports: {} };
  new Function("require", "module", "exports", "document", "window", "ResizeObserver", "getComputedStyle", compiled)(
    imports, module, module.exports, document, window, ResizeObserver,
    () => ({ scrollPaddingTop: `${paddingTop}px` }),
  );
  async function drain(task, onFrame = () => {}) {
    let settled = false;
    task.then(() => { settled = true; }, () => { settled = true; });
    for (let index = 0; index < 100 && !settled; index += 1) {
      await Promise.resolve();
      now += 20;
      onFrame(++frameCount);
      const pending = [...frames.values()];
      frames.clear();
      for (const action of pending) action(now);
    }
    assert.equal(settled, true, "The bounded navigation must resolve.");
    assert.equal(frames.size, 0);
    assert.ok(observers.every(observer => observer.disconnected), "Navigation observers must be released.");
    return task;
  }
  const start = (options = {}) => module.exports.navigateMountedTarget({
    root: windowScroll ? null : root, targetId: target.id,
    offset: 120, timeoutMs: 600, tokenIsCurrent: () => current,
    ...(range ? { characterOffset: 2, endCharacterOffset: 8 } : {}), ...options,
  });
  return {
    root, target, writes, rangeRect, outerDisclosure, innerDisclosure, unrelatedDisclosure, leaseEvents,
    busyAtRelease, start, drain,
    isPinned: () => pins > 0,
    busy: () => module.exports.readerPositionBusy(windowScroll ? null : root),
    cancelPosition: () => module.exports.cancelReaderPosition(windowScroll ? null : root),
    cancel: () => { current = false; },
    moveContent: delta => { contentTop += delta; },
    resizeHeader: pixels => { paddingTop = pixels; },
    queuedFrames: () => frames.size,
    grow: size => { root.scrollHeight = size; for (const observer of observers) observer.action(); },
    restore(options = {}, onFrame = () => {}) {
      const anchor = { targetId: target.id, offset: target.getBoundingClientRect().top - rootTop };
      const { tokenIsCurrent = () => current, ...restoreOptions } = options;
      return drain(module.exports.restoreScrollAnchor({
        root, anchor, tokenIsCurrent, ...restoreOptions,
      }), onFrame);
    },
    async run(options = {}, onFrame = () => {}) {
      return drain(start(options), onFrame);
    },
  };
}

test("navigation ignores a matching ID owned by another pane", async () => {
  const f = fixture();
  f.root.contains = () => false;
  const result = await f.run();
  assert.equal(result.ok, false);
  assert.equal(result.reason, "target-not-mounted");
  assert.deepEqual(f.writes, []);
  assert.equal(f.busy(), false);
});

test("moving a connected target to another pane cancels an in-flight restoration", async () => {
  const f = fixture();
  const result = await f.restore({}, frame => {
    if (frame === 1) {
      f.root.contains = () => false;
      f.moveContent(96);
    }
  });
  assert.equal(result, false);
  assert.deepEqual(f.writes, []);
  assert.equal(f.busy(), false);
});

test("an interior target still reaches the reading line, not a merely visible position", async () => {
  const f = fixture();
  const result = await f.run();
  assert.equal(result.ok, true);
  assert.equal(result.fallback, false);
  assert.equal(f.root.scrollTop, 480);
  assert.equal(f.target.getBoundingClientRect().top - f.root.getBoundingClientRect().top, 120);
});

test("layout navigation pins the real row before committing and releases it after exact alignment", async () => {
  const f = fixture(), virtualBlock = { messageId: "synthetic", blockIndex: 6 };
  let commits = 0;
  const task = f.run({ virtualBlock, alignmentTolerance: 1, commitLayout: () => {
    assert.equal(f.isPinned(), true); assert.equal(f.busy(), true); commits++;
  } });
  assert.equal(commits, 1, "The pin and layout action must start synchronously, before the first await.");
  assert.equal((await task).ok, true);
  assert.equal(f.target.getBoundingClientRect().top - f.root.getBoundingClientRect().top, 120);
  assert.deepEqual(f.leaseEvents, [{ action: "pin", ...virtualBlock }, { action: "release" }]);
  assert.equal(f.isPinned(), false);
  assert.deepEqual(f.busyAtRelease, [false]);
});

test("new intent during virtual acquisition cancels alignment, not the clicked layout change", async () => {
  const f = fixture();
  let commits = 0;
  const result = await f.run({ virtualBlock: { messageId: "synthetic", blockIndex: 6 },
    commitLayout: () => { commits++; } }, frame => {
    if (frame === 1) { f.cancelPosition(); f.root.scrollTop = 180; }
  });
  assert.equal(result.reason, "cancelled");
  assert.equal(commits, 1);
  assert.deepEqual(f.writes, [180], "No delayed alignment may overwrite the newer reading action.");
  assert.equal(f.isPinned(), false); assert.equal(f.busy(), false);
});

test("a failed layout callback retires both navigation ownership and its pending virtual pin", async () => {
  const f = fixture();
  await assert.rejects(f.run({ virtualBlock: { messageId: "synthetic", blockIndex: 6 },
    commitLayout: () => { throw new Error("Synthetic commit failure"); } }), /Synthetic commit failure/);
  assert.equal(f.isPinned(), false); assert.equal(f.busy(), false);
  assert.deepEqual(f.writes, []);
  assert.equal(f.leaseEvents.at(-1).action, "release");
});

test("a superseded virtual navigation releases only its pin, never the new position owner", async () => {
  const f = fixture();
  const old = f.start({ virtualBlock: { messageId: "synthetic", blockIndex: 6 } });
  const newer = f.start({ virtualBlock: { messageId: "synthetic", blockIndex: 7 } });
  const [retired, aligned] = await f.drain(Promise.all([old, newer]));
  assert.equal(retired.reason, "cancelled"); assert.equal(aligned.ok, true);
  assert.deepEqual(f.busyAtRelease, [true, false]);
  assert.equal(f.root.scrollTop, 480);
  assert.equal(f.isPinned(), false); assert.equal(f.busy(), false);
});

test("Compare precision corrects a 23.546875px near miss instead of accepting the legacy tolerance", async () => {
  const legacy = fixture({ contentTop: 47.546875 });
  assert.equal((await legacy.run({ offset: 24 })).ok, true);
  assert.equal(legacy.writes.length, 0, "Other callers retain their existing 24px contract.");
  const exact = fixture({ contentTop: 47.546875 });
  assert.equal((await exact.run({ offset: 24, alignmentTolerance: 1 })).ok, true);
  assert.equal(exact.root.scrollTop, 23.546875);
  assert.equal(exact.target.getBoundingClientRect().top - exact.root.getBoundingClientRect().top, 24);
});

test("strict Compare precision retains the real visible endpoint exception", async () => {
  const f = fixture({ extent: 400, contentTop: 32 });
  assert.equal((await f.run({ offset: 24, alignmentTolerance: 1 })).ok, true);
  assert.equal(f.root.scrollTop, 0);
});

test("strict alignment cannot overwrite input that cancels before its next frame", async () => {
  const f = fixture({ contentTop: 47.546875 });
  let count;
  const result = await f.run({ offset: 24, alignmentTolerance: 1 }, frame => {
    if (frame === 4) { f.cancel(); f.root.scrollTop = 100; count = f.writes.length; }
  });
  assert.equal(result.reason, "cancelled");
  assert.equal(f.root.scrollTop, 100);
  assert.equal(f.writes.length, count);
});

test("exact text navigation reveals nested rich disclosures without expanding unrelated cards", async () => {
  const f = fixture({ rangeInset: 30, foldedRange: true });
  assert.equal((await f.run()).ok, true);
  assert.equal(f.outerDisclosure.open, true);
  assert.equal(f.innerDisclosure.open, true);
  assert.equal(f.unrelatedDisclosure.open, false);
});

for (const windowScroll of [false, true]) {
  test(`${windowScroll ? "window" : "Reader"}: a short first target settles at its visible upper endpoint`, async () => {
    const f = fixture({ windowScroll, extent: 400, contentTop: 32 });
    assert.equal((await f.run()).ok, true);
    assert.equal(f.root.scrollTop, 0);
  });

  test(`${windowScroll ? "window" : "Reader"}: an exact Range settles at its visible lower endpoint`, async () => {
    const f = fixture({ windowScroll, extent: 600, contentTop: 350, rangeInset: 20 });
    const result = await f.run();
    assert.equal(result.ok, true);
    assert.equal(result.fallback, false);
    assert.equal(f.root.scrollTop, 100);
    const top = f.rangeRect().top - f.root.getBoundingClientRect().top;
    assert.equal(top, 270);
    assert.ok(top < f.root.clientHeight);
  });
}

test("a clamped but offscreen virtual target still fails", async () => {
  const f = fixture({ extent: 600, contentTop: 800, rangeInset: 20 });
  assert.deepEqual(await f.run(), { ok: false, targetId: f.target.id, reason: "target-not-aligned" });
});

test("search aligns the actual text below a resizing mobile toolbar, even from a clamped endpoint", async () => {
  const f = fixture({ height: 900, extent: 2300, contentTop: 1358, rangeInset: 300, paddingTop: 622 });
  f.root.scrollTop = 1400;
  const result = await f.run({ keepBelowHeader: true }, frame => {
    if (frame === 4) f.resizeHeader(680);
  });
  assert.equal(result.ok, true);
  assert.equal(result.fallback, false);
  const top = f.rangeRect().top - f.root.getBoundingClientRect().top;
  assert.ok(top >= 680 && top < f.root.clientHeight);
});

test("a mobile header clips only the covered part of the search reading line tolerance", async () => {
  for (const paddingTop of [100, 120, 133.25]) {
    const f = fixture({ height: 900, extent: 2300, contentTop: 720, rangeInset: 20, paddingTop });
    const result = await f.run({ keepBelowHeader: true });
    assert.equal(result.ok, true);
    const top = f.rangeRect().top - f.root.getBoundingClientRect().top;
    assert.ok(top >= paddingTop && top <= Math.max(120, paddingTop) + 1, `unexpected reading line ${top}`);
  }
});

test("a newly covered search hit realigns even when the old position is within tolerance", async () => {
  const f = fixture({ contentTop: 615, rangeInset: 12, paddingTop: 90 });
  const result = await f.run({ keepBelowHeader: true }, frame => {
    if (frame === 4) f.resizeHeader(133);
  });
  assert.equal(result.ok, true);
  const top = f.rangeRect().top - f.root.getBoundingClientRect().top;
  assert.ok(top >= 133 && top <= 134);
});

test("a visible bottom anchor does not keep writing an impossible scroll correction for the full timeout", async () => {
  const f = fixture({ height: 500, extent: 700, contentTop: 520 });
  f.root.scrollTop = 200;
  let frames = 0;
  const restored = await f.restore({ minimumMs: 100, settleMs: 80, timeoutMs: 800 }, frame => {
    frames++;
    if (frame === 1) f.moveContent(37);
  });
  assert.equal(restored, true);
  assert.equal(f.root.scrollTop, 200);
  assert.ok(frames < 20);
  assert.ok(f.writes.length <= 2);
});

test("a target covered by the mobile header cannot pass the endpoint exception", async () => {
  // Stay outside the normal 24px tolerance so both controls must use the
  // physical-endpoint path. Only the selected Range's visibility changes.
  const options = { extent: 400, contentTop: 32, rangeInset: 0 };
  const visible = fixture(options);
  assert.ok(visible.root.scrollHeight <= visible.root.clientHeight);
  assert.ok(Math.abs(visible.rangeRect().top - visible.root.getBoundingClientRect().top - 120) > 24);
  assert.equal((await visible.run()).ok, true);
  assert.equal(visible.root.scrollTop, 0);

  const paddingTop = 56;
  const covered = fixture({ ...options, paddingTop });
  assert.ok(covered.rangeRect().bottom <= covered.root.getBoundingClientRect().top + paddingTop);
  assert.deepEqual(await covered.run(), {
    ok: false, targetId: covered.target.id, reason: "target-not-aligned",
  });
  assert.equal(covered.root.scrollTop, 0);
});

test("a scroll stalled away from its physical endpoint is not accepted", async () => {
  const f = fixture({ stuck: true, contentTop: 200, rangeInset: 20 });
  assert.equal((await f.run()).ok, false);
  assert.equal(f.root.scrollTop, 0);
  assert.ok(f.writes.length > 0);
});

test("zero-height mounted anchors still fail", async () => {
  const f = fixture({ extent: 400, contentTop: 32, targetHeight: 0 });
  assert.equal((await f.run()).ok, false);
});

test("an endpoint stops qualifying when appended content makes exact alignment possible", async () => {
  const f = fixture({ extent: 600, contentTop: 350, rangeInset: 20 });
  const result = await f.run({}, frame => { if (frame === 5) f.grow(2000); });
  assert.equal(result.ok, true);
  assert.equal(f.root.scrollTop, 250);
  assert.equal(f.rangeRect().top - f.root.getBoundingClientRect().top, 120);
});

test("an absent text Range remains a disclosed fallback at the visible endpoint", async () => {
  const f = fixture({ extent: 400, contentTop: 32 });
  assert.deepEqual(await f.run({ characterOffset: 9999 }), {
    ok: true, targetId: f.target.id, fallback: true, reason: "stale-anchor",
  });
});

test("retired navigation cannot become a successful endpoint alignment", async () => {
  const f = fixture({ extent: 400, contentTop: 32 });
  assert.equal((await f.run({}, frame => { if (frame === 5) f.cancel(); })).reason, "cancelled");
});

test("Reader edge restores retire on input and request the shared protected-window reclamation", () => {
  const commit = readerDeclarations.get("commitEdgePage").initializer.arguments[0].getText(readerAst);
  assert.match(commit, /const scrollIntentAtAnchor = scrollIntentSequenceRef\.current/);
  assert.match(commit, /scrollIntentSequenceRef\.current === scrollIntentAtAnchor/);
  assert.match(commit, /tokenIsCurrent: restoreIsCurrent/);
  for (const name of ["loadPreviousWindow", "loadNextWindow"]) {
    const declaration = readerDeclarations.get(name);
    assert.ok(declaration, `${name} must remain a Reader callback`);
    const callback = declaration.initializer.arguments[0].getText(readerAst);
    assert.match(callback, /await commitEdgePage\(root, current, page, transitionIsCurrent\)/);
    assert.match(callback, /finally \{[\s\S]*requestWindowTrimRef\.current\(\)/);
    assert.doesNotMatch(callback, /trimLoadedTurnWindow\(/, "No second head/tail trim may remove protected visible or selected content.");
  }
});

test("discrete restoration claims ownership and reconciles before the first animation frame", async () => {
  const f = fixture({ extent: 5000 });
  const before = f.target.getBoundingClientRect().top;
  const task = f.restore({ minimumMs: 0, settleMs: 0, commitLayout: () => {
    assert.equal(f.busy(), true); f.moveContent(400);
  } }, () => { assert.equal(f.target.getBoundingClientRect().top, before); });
  assert.equal(f.target.getBoundingClientRect().top, before);
  assert.equal(f.writes.at(-1), 400);
  assert.equal(f.busy(), false);
  assert.equal(f.queuedFrames(), 0, "The correction does not wait for any animation callback.");
  assert.equal(await task, true);
});

test("a failed discrete restoration commit rejects and releases ownership", async () => {
  const f = fixture();
  await assert.rejects(f.restore({ commitLayout: () => { throw Error("Synthetic commit failed"); } }),
    /Synthetic commit failed/);
  assert.equal(f.busy(), false); assert.deepEqual(f.writes, []);
});

test("input retirement before a discrete restoration cannot commit stale removal", async () => {
  const f = fixture(); f.cancel();
  let commits = 0;
  assert.equal(await f.restore({ commitLayout: () => { commits++; } }), false);
  assert.equal(commits, 0); assert.equal(f.busy(), false);
});

test("synchronous window removal may clamp scrollTop before the surviving DOM anchor is restored", async () => {
  const f = fixture({ height: 608, extent: 3863, contentTop: 2800 });
  f.root.scrollTop = 2760;
  const before = f.target.getBoundingClientRect().top;
  const result = await f.restore({ scrollOffsetAtCapture: 2760, allowWindowTrimClamp: true, minimumMs: 0, settleMs: 0,
    commitLayout() {
      f.moveContent(-2363); f.root.scrollHeight = 1500;
      // Browsers clamp the existing offset when the content becomes shorter.
      f.root.scrollTop = f.root.scrollTop;
      assert.equal(f.root.scrollTop, 892);
    } });
  assert.equal(result, true);
  assert.equal(f.root.scrollTop, 397); assert.equal(f.target.getBoundingClientRect().top, before);
});

test("an explicitly exact checkpoint must not report success when a short viewport clamps the requested pixel", async () => {
  const f = fixture({ height: 900, extent: 900, contentTop: 118 });
  const anchor = { targetId: f.target.id, offset: 89 };
  assert.equal(await f.restore({ anchor, requireExact: true, timeoutMs: 120 }), false);
  assert.equal(f.root.scrollTop, 0);
  f.grow(1100);
  assert.equal(await f.restore({ anchor, requireExact: true, minimumMs: 0, settleMs: 0 }), true);
  assert.equal(f.root.scrollTop, 29);
});

for (const mode of ["not-trimming", "interior-motion", "retired-token", "revoked-owner"]) {
  test(`a trim does not adopt unrelated physical input or lost ownership: ${mode}`, async () => {
    const f = fixture({ height: 608, extent: 3863, contentTop: 2800 });
    f.root.scrollTop = 2760;
    let writesAtCommit = 0;
    const result = await f.restore({ scrollOffsetAtCapture: 2760, allowWindowTrimClamp: mode !== "not-trimming",
      minimumMs: 0, settleMs: 0, commitLayout() {
        f.moveContent(-2363); f.root.scrollHeight = 1500;
        f.root.scrollTop = mode === "interior-motion" ? 780 : 892;
        if (mode === "retired-token") f.cancel();
        if (mode === "revoked-owner") f.cancelPosition();
        writesAtCommit = f.writes.length;
      } });
    assert.equal(result, false); assert.equal(f.writes.length, writesAtCommit);
  });
}

test("retired Reader edge restoration cannot overwrite a later user scroll", async () => {
  const f = fixture({ extent: 5000 });
  let userScrollWriteCount = 0;
  const task = f.restore({}, frame => {
    if (frame === 2) {
      f.cancel();
      f.root.scrollTop = 120;
      userScrollWriteCount = f.writes.length;
    }
  });
  assert.equal(await task, false);
  assert.equal(f.root.scrollTop, 120);
  assert.deepEqual(
    f.writes.slice(userScrollWriteCount),
    [],
    "A retired anchor must not write over the later scroll.",
  );
});

for (const windowScroll of [false, true]) {
  for (const delta of [-120, 120]) {
    test(`edge offset fence retires before passive input delivery: ${windowScroll ? "window" : "Reader"} ${delta}px`, async () => {
      const f = fixture({ extent: 5000, contentTop: 1100, windowScroll });
      f.root.scrollTop = 960;
      let nativeWriteCount = 0;
      const task = f.restore({ scrollOffsetAtCapture: 960, ...(windowScroll ? { root: null } : {}) }, frame => {
        if (frame === 2) {
          // The compositor has moved, but the passive wheel notification and
          // its intent token have not reached the Reader yet.
          f.root.scrollTop += delta;
          nativeWriteCount = f.writes.length;
        }
      });
      assert.equal(await task, false);
      assert.equal(f.root.scrollTop, 960 + delta);
      assert.deepEqual(f.writes.slice(nativeWriteCount), []);
      assert.equal(f.busy(), false);
    });
  }
}

test("edge offset fence rejects motion during its asynchronous pin/mount gap before claiming ownership", async () => {
  const f = fixture({ extent: 5000 });
  const captured = f.root.scrollTop;
  f.root.scrollTop = 120;
  const before = f.writes.length;
  assert.equal(await f.restore({ scrollOffsetAtCapture: captured }), false);
  assert.deepEqual(f.writes.slice(before), []);
  assert.equal(f.root.scrollTop, 120);
  assert.equal(f.busy(), false);
});

test("edge offset fence is checked again after layout reads, immediately before a write", async () => {
  const f = fixture({ extent: 5000 });
  let nativeWriteCount = 0;
  const task = f.restore({ scrollOffsetAtCapture: 0 }, frame => {
    if (frame === 1) {
      const original = f.target.getBoundingClientRect;
      f.target.getBoundingClientRect = () => {
        f.target.getBoundingClientRect = original;
        f.root.scrollTop = 120;
        nativeWriteCount = f.writes.length;
        return original();
      };
    }
  });
  assert.equal(await task, false);
  assert.equal(f.root.scrollTop, 120);
  assert.deepEqual(f.writes.slice(nativeWriteCount), []);
});

test("edge offset fence advances only by its own actual layout correction, not the requested value", async () => {
  const f = fixture({ extent: 5000 });
  assert.equal(await f.restore({ scrollOffsetAtCapture: 0 }, frame => {
    if (frame === 1) f.moveContent(20);
    if (frame === 2) f.moveContent(40);
  }), true);
  assert.equal(f.root.scrollTop, 60);
  assert.deepEqual(f.writes, [20, 60]);
  assert.equal(f.busy(), false);
});

test("edge offset fence still retires native motion after a real layout correction", async () => {
  const f = fixture({ extent: 5000 });
  let nativeWriteCount = 0;
  assert.equal(await f.restore({ scrollOffsetAtCapture: 0 }, frame => {
    if (frame === 1) f.moveContent(20);
    if (frame === 2) {
      f.root.scrollTop += 120;
      nativeWriteCount = f.writes.length;
    }
  }), false);
  assert.equal(f.root.scrollTop, 140);
  assert.deepEqual(f.writes.slice(nativeWriteCount), []);
});

test("edge offset fence retains the existing bounded restoration when its own write clamps", async () => {
  const f = fixture({ extent: 720 });
  assert.equal(await f.restore({ scrollOffsetAtCapture: 0 }, frame => {
    if (frame === 1) f.moveContent(400);
  }), true);
  assert.equal(f.root.scrollTop, 220);
  assert.equal(f.busy(), false);
});

for (const offset of [NaN, Infinity]) {
  test(`an invalid edge offset ${offset} cannot acquire a restoration owner`, async () => {
    const f = fixture();
    assert.equal(await f.restore({ scrollOffsetAtCapture: offset }), false);
    assert.deepEqual(f.writes, []);
    assert.equal(f.busy(), false);
  });
}

test("both complete-turn edges rebase on a live pinned anchor and synchronously commit before paint", () => {
  const commit = readerDeclarations.get("commitEdgePage").initializer.arguments[0].getText(readerAst);
  assert.match(commit, /await acquireScrollAnchorLease[\s\S]*const anchor = captureScrollAnchor\(root, ACTIVE_READING_OFFSET\)[\s\S]*anchor\.targetId !== first\.targetId[\s\S]*const scrollOffsetAtAnchor = root\.scrollTop/);
  assert.match(commit, /scrollOffsetAtCapture: scrollOffsetAtAnchor,[\s\S]*minimumMs: 0, settleMs: 0, commitLayout:[\s\S]*flushSync\(\(\) => applyLoadedWindow\(next\)\)/);
  assert.match(commit, /finally \{ lease\.release\(\); \}/);
  for (const name of ["loadPreviousWindow", "loadNextWindow"]) {
    const callback = readerDeclarations.get(name).initializer.arguments[0].getText(readerAst);
    assert.match(callback, /await commitEdgePage\(root, current, page, transitionIsCurrent\)/);
    assert.doesNotMatch(callback, /applyLoadedWindow\(|waitForMountedMessage\(/);
  }
});

test("the edge callback avoids post-append geometry only for an unchanged, already overflowing suffix", async () => {
  const code = readerDeclarations.get("commitEdgePage").initializer.arguments[0].getText(readerAst);
  const body = ts.transpileModule(`const callback = ${code}`, {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  async function probe({ direction = "next", prefix = true, height = 2100, lost = false } = {}) {
    const events = [], current = {}, next = {};
    let published = false;
    const root = { isConnected: true, dataset: {}, clientHeight: 720, scrollHeight: height,
      get scrollTop() { events.push(published ? "read-after" : "read-before"); return 520; } };
    const anchor = { targetId: "real-block", offset: 80 };
    const deps = {
      mergeLoadedTurnWindow: () => next, readerPositionBusy: () => false, ACTIVE_READING_OFFSET: 120,
      captureScrollAnchor: () => anchor,
      acquireScrollAnchorLease: async () => { events.push("pin"); if (lost) root.isConnected = false;
        return { release() { events.push("release"); } }; },
      loadedWindowRef: { current }, navigationInProgressRef: { current: false }, pointerDraggingRef: { current: false },
      edgeTransitionRef: { current: direction }, scrollIntentSequenceRef: { current: 1 },
      previousTurnAnchorRef: {}, nextTurnAnchorRef: {}, isUnchangedReaderPrefix: () => prefix,
      flushSync: fn => fn(), applyLoadedWindow: window => { assert.equal(window, next); published = true; events.push("commit"); },
      syncTurnAnchorRefs() {}, restoreScrollAnchor: async opts => {
        events.push("guarded-restore"); assert.ok(opts.tokenIsCurrent()); opts.commitLayout(); void root.scrollTop; return true;
      },
    };
    const callback = new Function(...Object.keys(deps), `${body}\nreturn callback`)(...Object.values(deps));
    assert.equal(await callback(root, current, {}, () => true), !lost);
    return events.filter(e => e !== "read-before");
  }
  assert.deepEqual(await probe(), ["pin", "commit", "release"]);
  for (const opts of [{ direction: "previous" }, { prefix: false }, { height: 720 }]) {
    assert.deepEqual(await probe(opts), ["pin", "guarded-restore", "commit", "read-after", "release"]);
  }
  assert.deepEqual(await probe({ lost: true }), ["pin", "release"]);
});
