import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";

const appRequire = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = appRequire("typescript");
const eventName = "chat-reader:markdown-fragment-navigation";

// Execute each real Reader effect, with event/scroll/React state adapters.
// These are lifecycle tests, not viewport or service acceptance.
function fixture(share = false) {
  const source = ts.createSourceFile("reader.tsx", readFileSync(new URL(share
    ? "../../apps/web/features/sharing/share-readonly-reader.tsx"
    : "../../apps/web/features/conversations/conversation-reader.tsx", import.meta.url), "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  let effect;
  const visit = node => {
    if (ts.isCallExpression(node) && node.expression.getText(source) === "useEffect"
      && node.arguments[0]?.getText(source).includes("const onFragmentNavigation =")) effect = node.getText(source);
    ts.forEachChild(node, visit);
  };
  visit(source); assert.ok(effect);
  let handler, cleanup, position = { targetId: "block-synthetic-0", messageId: "synthetic", blockIndex: 0, offset: -63 };
  let owned = true, visible = null, cue = 0;
  class Element { closest() { return true; } }
  const root = new Element();
  const ref = current => ({ current });
  const scope = {
    useEffect: fn => { cleanup = fn(); },
    document: { addEventListener: (name, fn) => { assert.equal(name, eventName); handler = fn; },
      removeEventListener: (name, fn) => { assert.equal(name, eventName); assert.equal(fn, handler); handler = null; } },
    Element, MARKDOWN_FRAGMENT_NAVIGATION_EVENT: eventName,
    ACTIVE_READING_OFFSET: 120, conversationId: "synthetic-conversation", dataSource: {},
    recentOwner: {}, ownsReaderReadRecovery: () => owned, navigationVisit: { active: true },
    authenticationGeneration: () => 1,
    captureScrollAnchor: () => position,
    setTocReturnPoint: value => { visible = value; }, setTocReturnError: () => {},
    setReturnCueStartedAt: value => { cue = value; },
    setPositionReady: () => {}, scrollDirectionRef: ref(null),
    setNavigationStatus: () => {}, setNavigationFailureReason: () => {},
    scrollContainerRef: ref(root), pendingFragmentReturnRef: ref(new Map()), tocReturnPointRef: ref(null),
    navigationTokenRef: ref(0), tocReturnIdentityRef: ref({}),
    cancelPreferenceTransitionRef: ref(() => {}), focusTransitionRef: ref(0), focusAnchorRef: ref(null),
    restoreAttemptedRef: ref(false), readingRestoreTokenRef: ref(0), restoreInProgressRef: ref(false),
    scrollIntentSequenceRef: ref(0), userScrollIntentRef: ref(false), navigationInProgressRef: ref(false),
  };
  const compiled = ts.transpileModule(effect, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
  new Function(...Object.keys(scope), compiled)(...Object.values(scope));
  return { scope, root, emit(phase, id = 1, target = root) { const detail = { phase, navigationId: id }; handler({ target, detail }); return detail; },
    visible: () => visible, cue: () => cue, setPosition: value => { position = value; },
    retire: () => { owned = false; scope.navigationVisit.active = false; }, dispose: () => cleanup() };
}

for (const share of [false, true]) {
  const name = share ? "Share" : "Reader/offline";
  test(`${name}: ordinary fragment records pre-jump checkpoint only on success`, () => {
    const f = fixture(share);
    const detail = f.emit("start");
    assert.equal(f.visible(), null);
    assert.equal(detail.isCurrent(), true);
    if (share) assert.equal(detail.alignmentOffset, f.scope.ACTIVE_READING_OFFSET);
    f.setPosition({ targetId: "block-synthetic-39", messageId: "synthetic", offset: 12 });
    f.emit("complete");
    assert.equal(f.visible().targetId, "block-synthetic-0");
    assert.equal(f.visible().offset, -63);
    if (!share) assert.ok(f.cue() > 0);
    f.dispose();
  });
  test(`${name}: a second link retains an existing TOC/fragment reading checkpoint`, () => {
    const f = fixture(share), original = { targetId: "original-toc-place", messageId: "synthetic", offset: 97 };
    f.scope.tocReturnPointRef.current = original;
    f.emit("start"); f.emit("complete");
    assert.equal(f.scope.tocReturnPointRef.current, original);
    f.dispose();
  });
  test(`${name}: failed, cancelled and stale completions never add a return point`, () => {
    const f = fixture(share);
    f.emit("start"); f.emit("cancel"); assert.equal(f.visible(), null);
    const first = f.emit("start", 2);
    f.emit("start", 3); assert.equal(first.isCurrent(), false);
    f.emit("complete", 2); assert.equal(f.visible(), null);
    f.scope.navigationTokenRef.current++;
    f.emit("complete", 3); assert.equal(f.visible(), null);
    f.emit("start", 4); f.retire(); f.emit("complete", 4); assert.equal(f.visible(), null);
    f.dispose(); assert.equal(f.scope.pendingFragmentReturnRef.current.size, 0);
  });
}

test("Reader attaches before data/root mount and ignores another reader's events", () => {
  const f = fixture();
  f.scope.scrollContainerRef.current = null;
  f.emit("start"); assert.equal(f.scope.pendingFragmentReturnRef.current.size, 0);
  f.scope.scrollContainerRef.current = f.root;
  f.emit("start", 2, {}); assert.equal(f.scope.pendingFragmentReturnRef.current.size, 0);
  f.emit("start", 3); f.emit("complete", 3); assert.ok(f.visible());
  f.dispose();
});
