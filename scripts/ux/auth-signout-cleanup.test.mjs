import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";

const web = new URL("../../apps/web/", import.meta.url);
const ts = createRequire(new URL("package.json", web))("typescript");
const load = name => new Function("exports", "require", "window", "document", "localStorage", "navigator", "crypto", "fetch",
  ts.transpileModule(readFileSync(new URL(`lib/${name}.ts`, web), "utf8"), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText);
const loadCleanup = load("signout-cleanup"), loadAuth = load("auth-client");
const pending = "chat-reader:pending-signout-cleanup:A";
const receipt = "chat-reader:completed-signout-cleanup:A";
const lease = "chat-reader:authenticated-offline-user";
const locks = "chat-reader:offline-locked-users-v1";
const marker = (cleanupId, extra = {}) => JSON.stringify({ cleanupId, legacy: false, ...extra });

function storage() {
  const values = new Map();
  return {
    get length() { return values.size; },
    key: index => [...values.keys()][index] ?? null,
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  };
}

function fixture() {
  const shared = storage(), tab = storage(), deleted = [], requests = [];
  const window = Object.assign(new EventTarget(), { localStorage: shared, sessionStorage: tab, setTimeout, clearTimeout });
  const document = Object.assign(new EventTarget(), { visibilityState: "visible" });
  const cleanup = {}, auth = {};
  const session = { authenticated: true, principal_id: "A", inactivity_expires_at: "2099-01-01T00:00:00Z" };
  const io = {
    remove: async context => { deleted.push(context.databaseName); },
    respond: () => Response.json(session),
  };
  const mocks = {
    "./offline-db": { deleteProtectedOfflineStorage: context => io.remove(context) },
    "./offline-shell": { clearOfflineShellIdentity: async () => {} },
    "./offline-access": { authenticationGeneration: () => 0 },
    "./server-session": { serverSession: () => ({ userId: null }), observeSessionResponse() {} },
    "./signout-cleanup": cleanup,
  };
  const fetch = async (url, init) => { requests.push([url, init.method]); return io.respond(); };
  for (const [loadModule, exports] of [[loadCleanup, cleanup], [loadAuth, auth]]) {
    loadModule(exports, name => mocks[name] ?? {}, window, document, shared, {}, { randomUUID }, fetch);
  }
  return { shared, tab, cleanup, auth, deleted, requests, window, io, session };
}

test("a long storage scan yields and checks all markers, including the oldest one", async () => {
  const { shared, cleanup, window } = fixture();
  shared.setItem(pending, marker("first"));
  for (let i = 0; i < 100; i++) shared.setItem(`other-${i}`, "value");
  let yields = 0;
  window.setTimeout = callback => { yields++; queueMicrotask(callback); };
  const status = await cleanup.readSignoutCleanupStatus();
  assert.ok(yields > 0);
  assert.equal(status.status, "pending");
  assert.equal((await cleanup.readSignoutCleanupStatus("B")).status, "clear");
  assert.equal(status.confirmed(), false);
  shared.setItem(receipt, "first");
  assert.equal(status.confirmed(), true);
});

test("an unreadable receipt must not make an older completion supersede a new tab fallback", async () => {
  const { shared, tab, cleanup, deleted, auth, session } = fixture();
  shared.setItem(receipt, "older");
  tab.setItem(pending, marker("new"));
  const read = shared.getItem;
  shared.getItem = key => { if (key === receipt) throw new Error("denied"); return read(key); };
  assert.equal((await cleanup.readSignoutCleanupStatus()).status, "unavailable");
  await assert.rejects(auth.bindAuthenticatedOfflineContext(session), cleanup.SignoutCleanupPendingError);
  assert.equal(await cleanup.retrySignoutCleanup(), false);
  assert.deepEqual(deleted, []);
  shared.getItem = read;
  assert.equal((await cleanup.readSignoutCleanupStatus()).status, "pending");
  assert.equal(await cleanup.retrySignoutCleanup(), true);
  assert.equal(shared.getItem(receipt), "new");
  assert.deepEqual(deleted, ["chat-reader-offline-library--user-41"]);
});

test("a resumed tab cannot delete a fresh download after missing two completions", async () => {
  const { shared, tab, cleanup, deleted } = fixture();
  tab.setItem(pending, marker("first"));
  const status = await cleanup.readSignoutCleanupStatus();
  shared.setItem(receipt, "second");
  shared.setItem(lease, "A");
  assert.equal(status.confirmed(), false);
  assert.equal(await cleanup.retrySignoutCleanup(), true);
  assert.equal(tab.getItem(pending), null);
  assert.equal(shared.getItem(lease), "A");
  assert.deepEqual(deleted, []);
});

test("a legacy cleanup cannot delete another owner's library or clear their lease", async () => {
  const { shared, cleanup, deleted } = fixture();
  shared.setItem(pending, marker("legacy", { legacy: true }));
  shared.setItem("chat-reader:offline-legacy-owner-v1", "B");
  shared.setItem(lease, "B");
  assert.equal(await cleanup.retrySignoutCleanup(), false);
  assert.equal(shared.getItem(lease), "B");
  assert.equal(shared.getItem(receipt), null);
  assert.deepEqual(deleted, []);
});

test("completion only acknowledges the marker it started with and preserves the other account's lease", async () => {
  const { shared, cleanup, io } = fixture();
  shared.setItem(pending, marker("first"));
  shared.setItem(lease, "B");
  io.remove = async () => { shared.setItem(pending, marker("replacement")); };
  assert.equal(await cleanup.retrySignoutCleanup("A"), false);
  assert.equal(shared.getItem(pending), marker("replacement"));
  assert.equal(shared.getItem(lease), "B");
  assert.equal((await cleanup.readSignoutCleanupStatus()).status, "pending");
});

test("a blocked deletion can finish after the deadline and notify this tab exactly once", async () => {
  const { shared, cleanup, window, io } = fixture();
  shared.setItem(pending, marker("blocked"));
  const { promise, resolve } = deferred();
  let removals = 0;
  io.remove = () => { removals++; return promise; };
  window.setTimeout = (callback, delay) => setTimeout(callback, delay === 3_000 ? 0 : delay);
  const completed = deferred();
  let changes = 0;
  const unsubscribe = cleanup.subscribeSignoutCleanup(() => { changes++; completed.resolve(); });
  assert.equal(await cleanup.retrySignoutCleanup(), false);
  assert.equal(shared.getItem(receipt), null);
  assert.equal((await cleanup.readSignoutCleanupStatus()).activity, "waiting");
  assert.equal(await cleanup.retrySignoutCleanup(), false);
  assert.equal(removals, 1);
  assert.equal(changes, 0);
  resolve();
  await completed.promise;
  unsubscribe();
  window.dispatchEvent(new Event("pageshow"));
  assert.equal(changes, 1);
  assert.equal(shared.getItem(receipt), "blocked");
  assert.equal((await cleanup.readSignoutCleanupStatus()).status, "clear");
});

for (const [name, activity] of [["SecurityError", "denied"], ["NotAllowedError", "denied"], ["UnknownError", "failed"]]) {
  test(`a late ${name} retains the marker and allows a fresh manual retry`, async () => {
    const { shared, cleanup, window, io } = fixture();
    shared.setItem(pending, marker("attempt"));
    const gate = deferred(), notified = deferred();
    let calls = 0;
    io.remove = async () => {
      if (++calls === 1) {
        await gate.promise;
        throw new DOMException("Synthetic storage failure", name);
      }
    };
    window.setTimeout = (callback, delay) => setTimeout(callback, delay === 3_000 ? 0 : delay);
    const unsubscribe = cleanup.subscribeSignoutCleanup(notified.resolve);
    assert.equal(await cleanup.retrySignoutCleanup(), false);
    assert.equal((await cleanup.readSignoutCleanupStatus()).activity, "waiting");
    gate.resolve();
    await notified.promise;
    unsubscribe();
    assert.equal((await cleanup.readSignoutCleanupStatus()).activity, activity);
    assert.equal(shared.getItem(pending), marker("attempt"));
    assert.equal(shared.getItem(receipt), null);
    assert.equal(calls, 1);
    assert.equal(await cleanup.retrySignoutCleanup(), true);
    assert.equal(calls, 2);
    assert.equal(shared.getItem(receipt), "attempt");
    assert.equal((await cleanup.readSignoutCleanupStatus()).status, "clear");
  });
}

test("a failed request does not label its replacement or another account as failed", async () => {
  const { shared, cleanup, io } = fixture();
  shared.setItem(pending, marker("first"));
  shared.setItem("chat-reader:pending-signout-cleanup:B", marker("other"));
  io.remove = async () => { throw new Error("Synthetic deletion failed"); };
  assert.equal(await cleanup.retrySignoutCleanup("A"), false);
  assert.equal((await cleanup.readSignoutCleanupStatus("A")).activity, "failed");
  assert.equal((await cleanup.readSignoutCleanupStatus("B")).activity, "pending");
  shared.setItem(pending, marker("replacement"));
  assert.equal((await cleanup.readSignoutCleanupStatus()).activity, "pending");
  assert.equal(shared.getItem(receipt), null);
});

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

test("a late login response cannot grant a lease during pending cleanup", async () => {
  const { auth, shared, io, session } = fixture();
  shared.setItem(locks, '["A","B"]');
  const response = deferred();
  io.respond = () => response.promise;
  const login = auth.loginWithPassword("reader@example.test", "synthetic");
  shared.setItem(pending, marker("late"));
  response.resolve(Response.json(session));
  await login;
  assert.equal(shared.getItem(lease), null);
  assert.equal(shared.getItem(locks), '["A","B"]');
});

test("logout while a post-login storage scan yields supersedes the accepted response", async () => {
  const { auth, shared, window } = fixture();
  for (let i = 0; i < 64; i++) shared.setItem(`other-${i}`, "value");
  shared.setItem(locks, '["A"]');
  window.setTimeout = (callback, delay) => {
    if (delay !== 0) return setTimeout(callback, delay);
    auth.forgetAuthSession();
    queueMicrotask(callback);
  };
  await auth.loginWithPassword("reader@example.test", "synthetic");
  assert.equal(shared.getItem(lease), null);
  assert.equal(shared.getItem(locks), '["A"]');
});

test("a cancelled private check cannot activate storage after the scan yields", async () => {
  const { auth, shared, window, session } = fixture();
  const controller = new AbortController();
  for (let i = 0; i < 64; i++) shared.setItem(`other-${i}`, "value");
  window.setTimeout = callback => { controller.abort(); queueMicrotask(callback); };
  await assert.rejects(auth.bindAuthenticatedOfflineContext(session, controller.signal), { name: "AbortError" });
  assert.equal(shared.getItem(lease), null);
});

for (const status of [401, 429, 503]) test(`login ${status} leaves the account locked until an explicit retry`, async () => {
  const { shared, io, auth, session, requests } = fixture();
  shared.setItem(locks, '["A","B"]');
  io.respond = () => Response.json({}, { status });
  const login = () => auth.loginWithPassword("reader@example.test", "synthetic");
  await assert.rejects(login(), error => error instanceof auth.AuthRequestError && error.status === status);
  assert.deepEqual(requests, [["/api/auth/login", "POST"]]);
  assert.equal(shared.getItem(lease), null);
  assert.equal(shared.getItem(locks), '["A","B"]');
  io.respond = () => Response.json(session);
  await login();
  assert.equal(requests.length, 2);
  assert.equal(shared.getItem(lease), "A");
  assert.equal(shared.getItem(locks), '["B"]');
});
