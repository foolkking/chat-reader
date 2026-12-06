import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = require("typescript");
const source = readFileSync(new URL("../../apps/web/components/preferences-provider.tsx", import.meta.url), "utf8");
const ast = ts.createSourceFile("provider.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const component = ast.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === "PreferencesProvider");
const effects = component.body.statements.filter(node => ts.isExpressionStatement(node) && ts.isCallExpression(node.expression)
  && node.expression.expression.getText(ast) === "useEffect" && node.getText(ast).includes("const subscription = liveQuery("));
assert.equal(effects.length, 1);
const compiled = ts.transpileModule(`return (${effects[0].expression.arguments[0].getText(ast)})();`, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;
const settle = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); };
const snapshot = (locale, revision, changes = {}) => ({
  server: { locale_mode: locale, field_revisions: { locale_mode: revision } }, changes,
});

// Execute the actual provider effect. Observer delivery and committed IDB
// reads are separate on purpose: this is a deterministic contract test, not
// a claim to have reproduced the CI browser's Dexie notification internals.
async function fixture() {
  let observer, unsubscribed = 0;
  const reads = [], applied = [], states = [], errors = [];
  const db = { settings: {}, transaction(mode, table, read) {
    assert.equal(mode, "r"); assert.equal(table, db.settings);
    return new Promise((resolve, reject) => reads.push({ resolve, reject, read }));
  } };
  let committed;
  const inputs = {
    privatePage: true, offlineDb: db, initialPreferences: {},
    liveQuery: () => ({ subscribe(value) { observer = value; return { unsubscribe() { unsubscribed++; } }; } }),
    readPreferenceState: async handle => { assert.equal(handle, db); return committed; },
    initializePreferenceState: async () => {}, flushPreferenceSync: async () => {},
    setPreferenceSync: state => states.push(state), applyPreferences: value => applied.push(value),
    effectivePreferences: state => ({ ...state.server, ...Object.fromEntries(Object.entries(state.changes).map(([key, value]) => [key, value.value])) }),
    setPreferenceStorageError: value => errors.push(value),
  };
  const cleanup = new Function(...Object.keys(inputs), compiled)(...Object.values(inputs));
  await settle(); errors.length = 0;
  return { reads, applied, states, errors, cleanup, get unsubscribed() { return unsubscribed; },
    emit: value => observer.next(value),
    commit: value => { committed = value; },
    finish: async index => { reads[index].resolve(await reads[index].read()); await settle(); },
  };
}

test("a late bootstrap notification cannot revert a committed account language", async () => {
  const f = await fixture(), fresh = snapshot("zh-CN", 17), old = snapshot("auto", 1);
  try {
    f.commit(fresh); f.emit(fresh);
    if (f.reads.length) await f.finish(0);
    assert.equal(f.applied.at(-1).locale_mode, "zh-CN");
    f.emit(old);
    if (f.reads.length > 1) await f.finish(1);
    assert.equal(f.applied.at(-1).locale_mode, "zh-CN", "Notification payload must not replace the committed receipt");
    assert.equal(f.states.at(-1).server.field_revisions.locale_mode, 17);
  } finally { f.cleanup(); }
});

test("out-of-order read completions cannot replace a newer read", async () => {
  const f = await fixture();
  try {
    f.emit(snapshot("auto", 1)); f.emit(snapshot("zh-CN", 17));
    assert.equal(f.reads.length, 2);
    f.reads[1].resolve(snapshot("zh-CN", 17)); await settle();
    f.reads[0].resolve(snapshot("auto", 1)); await settle();
    assert.deepEqual(f.applied.map(value => value.locale_mode), ["zh-CN"]);
  } finally { f.cleanup(); }
});

test("unmount retires both a successful and a failing pending account read", async () => {
  for (const fail of [false, true]) {
    const f = await fixture(); f.emit(snapshot("zh-CN", 17)); f.cleanup();
    if (fail) f.reads[0].reject(new Error("Retired account")); else f.reads[0].resolve(snapshot("zh-CN", 17));
    await settle(); assert.deepEqual(f.applied, []); assert.deepEqual(f.errors, []); assert.equal(f.unsubscribed, 1);
  }
});

test("an obsolete read error cannot overwrite a newer successful receipt", async () => {
  const f = await fixture();
  try {
    f.emit(snapshot("auto", 1)); f.emit(snapshot("zh-CN", 17));
    f.reads[1].resolve(snapshot("zh-CN", 17)); await settle();
    f.reads[0].reject(new Error("Old read")); await settle();
    assert.deepEqual(f.errors, []); assert.equal(f.applied.at(-1).locale_mode, "zh-CN");
  } finally { f.cleanup(); }
});

test("a real read failure remains recoverable and local pending choices remain effective", async () => {
  const f = await fixture();
  try {
    f.emit(snapshot("auto", 1)); f.reads[0].reject(new Error("Unavailable storage")); await settle();
    assert.deepEqual(f.errors, [true]); assert.deepEqual(f.applied, []);
    const local = snapshot("zh-CN", 17, { locale_mode: { value: "en-US", sequence: 3 } });
    f.commit(local); f.emit(local); await f.finish(1);
    assert.equal(f.applied.at(-1).locale_mode, "en-US");
    f.commit(snapshot("zh-CN", 17)); f.emit(local); await f.finish(2);
    assert.equal(f.applied.at(-1).locale_mode, "zh-CN");
  } finally { f.cleanup(); }
});
