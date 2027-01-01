import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = require("typescript");
const { renderToStaticMarkup } = require("react-dom/server");
const read = path => readFileSync(new URL("../../apps/web/" + path, import.meta.url), "utf8");
const source = read("features/conversations/conversation-reader.tsx");
const ast = ts.createSourceFile("reader.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const reader = ast.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === "ConversationReader");
const parts = reader.body.statements.filter(node => {
  if (ts.isFunctionDeclaration(node)) return node.name?.text === "ownsReaderReadRecovery";
  if (ts.isVariableStatement(node)) return node.declarationList.declarations.some(item =>
    ["beginEdgeLoad", "loadPreviousWindow", "loadNextWindow", "commitEdgePage"].includes(item.name.getText(ast)));
  return ts.isExpressionStatement(node) && node.getText(ast).startsWith("useLayoutEffect(")
    && node.getText(ast).includes("setEdgeLoading(null)") && node.getText(ast).includes("loadedWindow.generation");
});
const sentinels = [];
function visit(node) {
  if (ts.isJsxElement(node) && /ref=\{load(?:Previous|More)SentinelRef\}/.test(node.openingElement.getText(ast))) {
    sentinels.push(node.getText(ast));
  }
  ts.forEachChild(node, visit);
}
visit(reader);
assert.equal(sentinels.length, 2);
function compile(text, bindings = {}, imports = require) {
  const code = ts.transpileModule(text, { fileName: "probe.tsx", compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const output = {};
  new Function("require", "exports", ...Object.keys(bindings), code)(imports, output, ...Object.values(bindings));
  return output;
}
const turns = compile(read("features/conversations/reader-window.ts"));
const navigation = compile(read("features/conversations/reader-navigation-state.ts"), {}, name => {
  assert.equal(name, "./reader-window"); return turns;
});
const { translate } = compile(read("lib/i18n.ts"));
const { markup } = compile(`exports.markup = (edgeLoading, edgeError, t) => {
  const hasMore = true, hasPrevious = true, loadPreviousSentinelRef = null, loadMoreSentinelRef = null;
  const Spinner = () => null;
  return <>${sentinels.join("\n")}</>;
}`);

// Real Reader callbacks, turn expansion, merge, and sentinel JSX. The lifecycle,
// geometry, transport and layout scheduling are controlled, with no browser.
function fixture(direction) {
  const previous = direction === "previous";
  const root = { dataset: {}, isConnected: true, scrollTop: 170, scrollHeight: 2000, clientHeight: 720 };
  const state = { loading: null, error: null, trims: 0, notifications: 0, reads: [], epoch: 1 };
  const ref = current => ({ current });
  const controls = { edgeTransitionRef: ref(null), loadingPreviousRef: ref(null), loadingNextRef: ref(null),
    loadedWindowRef: ref(null), previousTurnAnchorRef: ref(null), nextTurnAnchorRef: ref(null),
    scrollContainerRef: ref(root), navigationInProgressRef: ref(false), pointerDraggingRef: ref(false),
    scrollIntentSequenceRef: ref(1), scrollDirectionRef: ref(previous ? "up" : "down"), recentOwnerRef: ref(null),
    requestWindowTrimRef: ref(() => state.trims++), authenticationGeneration: () => state.epoch,
    setEdgeLoading: value => { state.loading = typeof value === "function" ? value(state.loading) : value; },
    setEdgeError: value => { state.error = value; }, applyLoadedWindow: value => { controls.loadedWindowRef.current = value; },
    notifyReaderWindowLayoutChanged: () => state.notifications++, useCallback: fn => fn, useLayoutEffect: fn => fn(),
    flushSync: fn => fn(), readerPositionBusy: () => false, ACTIVE_READING_OFFSET: 120,
    captureScrollAnchor: () => ({ targetId: "synthetic-block", offset: 120 }),
    acquireScrollAnchorLease: async () => ({ release() {} }),
    restoreScrollAnchor: async opts => { assert.ok(opts.tokenIsCurrent()); opts.commitLayout(); return true; },
  };
  const { bind } = compile(`exports.bind = (conversationId, dataSource, recentOwner, loadedWindow) => {
    const readerSurfaceAvailable = true;
    ${parts.map(node => node.getText(ast)).join("\n")}
    return { previous: loadPreviousWindow, next: loadNextWindow };
  }`, { ...turns, ...navigation, ...controls });
  const pending = [];
  function turn(id, index) {
    return { turn_key: `${id}-${index}`, start_offset: index, total_messages: 9,
      items: [{ id: `${id}-${index}`, order_key: String(index), current_version: { id: state.version ?? "v1" },
        render_blocks: [{ id: `block-${index}`, data: { attachment: state.attachment ?? "available" } }] }],
      previous_anchor_message_id: `${id}-${index - 1}`, next_anchor_message_id: `${id}-${index + 1}` };
  }
  const dataSource = { mode: "remote", getReaderTurn(id, anchor) {
    state.reads.push(anchor);
    const index = Number(anchor.at(-1));
    if (index !== 3 && index !== 5) return Promise.resolve(turn(id, index));
    return new Promise((resolve, reject) => pending.push(fail => fail ? reject(Error("Synthetic turn failure")) : resolve(turn(id, index))));
  } };
  function open(id, generation) {
    const owner = controls.recentOwnerRef;
    if (owner.current?.conversationId !== id) {
      if (owner.current) owner.current.active = false;
      owner.current = { active: true, epoch: state.epoch, conversationId: id, dataSource };
      // A conversation reset clears the existing loading flags before the next input.
      controls.loadingPreviousRef.current = controls.loadingNextRef.current = null;
      controls.edgeTransitionRef.current = state.loading = state.error = null;
    }
    const center = turn(id, 4);
    const loaded = { ...turns.emptyLoadedWindow(generation), items: center.items, turns: [center], total: 9,
      hasPrevious: true, hasMore: true, startOffset: 4, endOffset: 5 };
    controls.loadedWindowRef.current = loaded;
    navigation.syncTurnAnchorRefs(loaded, controls.previousTurnAnchorRef, controls.nextTurnAnchorRef);
    return bind(id, dataSource, owner.current, loaded)[direction];
  }
  const html = locale => renderToStaticMarkup(markup(state.loading, state.error, key => translate(locale, key)));
  return { controls, root, state, open, pending, html };
}

for (const direction of ["previous", "next"]) {
  for (const fail of [false, true]) test(`${direction}: a late ${fail ? "failure" : "success"} cannot release another visit's same-direction request`, async () => {
    const f = fixture(direction);
    const first = f.open("old", 1)();
    const load = f.open("new", 2);
    const second = load();
    assert.equal(f.pending.length, 2);
    f.pending[0](fail);
    await first;
    assert.equal(f.controls.edgeTransitionRef.current, direction);
    assert.equal(f.state.loading, direction);
    assert.equal(f.root.dataset.readerEdgeStage, direction + ":loading");
    assert.equal(f.state.trims, 0);
    assert.equal(f.state.reads.length, 2);
    await load();
    assert.equal(f.pending.length, 2);
    f.pending[1](false);
    await second;
    assert.equal(f.state.notifications, 1);
    assert.equal(f.state.trims, 1);
    assert.equal(f.controls.loadedWindowRef.current.items.length, 3);
    assert.ok(f.controls.loadedWindowRef.current.items.every(item => item.id.startsWith("new-")));
  });

  test(`${direction}: a new navigation window can page while its predecessor is unresolved`, async () => {
    const f = fixture(direction);
    const first = f.open("same", 1)();
    const second = f.open("same", 2)();
    assert.equal(f.pending.length, 2);
    f.pending[1](false); await second;
    f.pending[0](true); await first;
    assert.equal(f.root.dataset.readerEdgeStage, direction + ":settled");
    assert.equal(f.state.error, null);
    assert.equal(f.state.trims, 1);
  });

  test(`${direction}: a captured callback and pending read stop on account retirement`, async () => {
    const f = fixture(direction);
    const load = f.open("retired", 1);
    const first = load();
    f.state.epoch++;
    f.pending[0](false); await first;
    void load();
    assert.equal(f.state.reads.length, 1);
    assert.equal(f.state.notifications, 0);
    assert.equal(f.controls.loadedWindowRef.current.items.length, 1);
  });

  test(`${direction}: reversing direction retires a failure without a stale retry`, async () => {
    const f = fixture(direction);
    const first = f.open("same", 1)();
    f.controls.scrollDirectionRef.current = direction === "previous" ? "down" : "up";
    f.pending[0](true); await first;
    assert.equal(f.state.error, null);
    assert.equal(f.state.loading, null);
    assert.equal(f.controls.edgeTransitionRef.current, null);
    assert.equal(f.root.dataset.readerEdgeStage, direction + ":cancelled:direction");
  });

  test(`${direction}: overlapping turns are fetched again even when the message id is unchanged`, async () => {
    const f = fixture(direction);
    const load = f.open("same", 1);
    const original = f.controls.loadedWindowRef.current.items[0];
    const request = load();
    f.state.attachment = "unavailable";
    if (direction === "previous") f.state.version = "v2";
    f.pending[0](false);
    await request;
    assert.equal(f.state.reads.length, 3);
    assert.ok(f.state.reads.includes(original.id));
    const refreshed = f.controls.loadedWindowRef.current.items.find(item => item.id === original.id);
    assert.notEqual(refreshed, original);
    assert.equal(refreshed.current_version.id, direction === "previous" ? "v2" : "v1");
    assert.equal(refreshed.render_blocks[0].data.attachment, "unavailable");
  });

  test(`${direction}: current failures keep the body and localized retry, recovery loads complete turns`, async () => {
    const f = fixture(direction);
    const load = f.open("same", 1);
    const first = load();
    assert.match(f.html("en-US"), direction === "previous" ? /Loading earlier messages/ : /Loading later messages/);
    f.pending[0](true); await first;
    assert.equal(f.controls.loadedWindowRef.current.items.length, 1);
    assert.match(f.html("zh-CN"), direction === "previous" ? /<button[^>]+>重新加载上文<\/button>/ : /<button[^>]+>重新加载下文<\/button>/);
    assert.match(f.html("en-US"), direction === "previous" ? /Retry earlier messages/ : /Retry later messages/);
    const second = load();
    f.pending[1](false); await second;
    assert.equal(f.root.dataset.readerEdgeStage, direction + ":settled");
    assert.equal(f.state.error, null);
    assert.doesNotMatch(f.html("en-US"), /Retry|Loading/);
    assert.equal(f.controls.loadedWindowRef.current.turns.length, 3);
  });
}
