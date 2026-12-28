import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { clearTimeout, setTimeout } from "node:timers";
import { URL } from "node:url";
import { TextEncoder } from "node:util";
import vm from "node:vm";

const { Request, Response, AbortController } = globalThis;
const origin = "https://synthetic.chat-reader.test";
const optional = "/skills/context-acquisition.zip";
const script = "/_next/static/chunks/synthetic.js";
const stylesheet = "/_next/static/css/synthetic.css";
const searchWorker = "/library/_next/static/chunks/search.js";
const assets = [script, stylesheet, searchWorker, optional];
const record = {
  revision: "synthetic-revision-001",
  cacheName: "chat-reader-library-shell-synthetic-revision-001",
  assets: ["/library", ...assets],
  criticalAssets: [script, stylesheet, searchWorker],
  workerUrl: searchWorker,
  resourceCount: assets.length + 1,
  preparedAt: "2026-10-08T00:00:00.000Z",
};

// Execute the shipped worker with an in-memory Cache Storage double. These
// checks are not browser acceptance; the negative Playwright gate owns that.
async function workerFixture(documentHtml = "synthetic:/library") {
  const stores = new Map();
  const fetched = [];
  const failures = new Set();
  const redirected = new Set();
  const key = (value) => new URL(typeof value === "string" ? value : value.url, origin).href;
  const caches = {
    keys: async () => [...stores.keys()],
    delete: async (name) => stores.delete(name),
    open: async (name) => {
      if (!stores.has(name)) stores.set(name, new Map());
      const entries = stores.get(name);
      return {
        match: async (request) => entries.get(key(request))?.clone(),
        put: async (request, response) => { entries.set(key(request), response.clone()); },
        delete: async (request) => entries.delete(key(request)),
      };
    },
  };
  const context = vm.createContext({
    self: { location: new URL(origin), addEventListener() {}, setTimeout, clearTimeout },
    caches, URL, Request, Response, AbortController,
    fetch: async (request) => {
      const pathname = new URL(request.url).pathname;
      fetched.push(pathname);
      const response = new Response(pathname === "/library" ? documentHtml : `synthetic:${pathname}`, {
        status: failures.has(pathname) ? 503 : 200,
        headers: { "Content-Type": pathname === "/library" ? "text/html" : "application/octet-stream" },
      });
      Object.defineProperties(response, {
        url: { value: redirected.has(pathname) ? `${origin}/login` : request.url },
        redirected: { value: redirected.has(pathname) },
      });
      return response;
    },
  });
  vm.runInContext(readFileSync(new URL("../../apps/web/public/library-sw.js", import.meta.url), "utf8"), context);
  const shell = await caches.open(record.cacheName);
  for (const asset of record.assets) await shell.put(asset, new Response(`original:${asset}`));
  const metadata = await caches.open("chat-reader-library-meta-v1");
  await metadata.put("/__chat_reader_library_active__", Response.json(record));
  const untouched = await caches.open("chat-reader-offline-assets-v1--other-account");
  await untouched.put("/untouched", new Response("other-account"));
  return {
    shell, metadata, untouched, fetched, failures, redirected,
    navigate: () => context.libraryNavigation(new Request(`${origin}/library`)),
    status: () => context.inspectActiveShell(),
    prepare: async (overrides = {}) => {
      const messages = [];
      await context.prepareLibraryShell({ ...record, assets, ...overrides }, { postMessage: (value) => messages.push(value) });
      return messages.at(-1);
    },
    active: async () => (await metadata.match("/__chat_reader_library_active__")).json(),
    cache: (name) => caches.open(name),
  };
}

test("complete same-revision shells do not fetch or replace existing bytes", async () => {
  const fixture = await workerFixture();
  assert.equal((await fixture.prepare()).status.ready, true);
  assert.deepEqual(fixture.fetched, []);
  assert.equal(await (await fixture.shell.match(script)).text(), `original:${script}`);
});

test("a complete cached Library starts without waiting for the server", async () => {
  const fixture = await workerFixture();
  fixture.failures.add("/library");
  assert.equal(await (await fixture.navigate()).text(), "original:/library");
  assert.deepEqual(fixture.fetched, []);
});

test("a redirected login response cannot replace the Library shell", async () => {
  const fixture = await workerFixture();
  await fixture.shell.delete("/library");
  fixture.redirected.add("/library");
  assert.equal((await fixture.prepare()).ok, false);
  assert.equal(await fixture.shell.match("/library"), undefined);
});

const libraryEntry = "/_next/static/chunks/app/library/page.js?build=1&lang=zh";
const libraryCss = "/_next/static/css/library.css";
const libraryHtml = `<link rel="stylesheet" href='${libraryCss}'>
  <script async src="${libraryEntry.replace("&", "&amp;")}"></script>
  <link rel="preload" as="script" href="${libraryEntry}">
  <script src="https://external.example/_next/static/external.js"></script>
  <script src="/api/private.js"></script><link href="/api/account">
  <script>self.__next_f = ["/_next/static/inline.js"]</script>`;

test("after a client transition the cached Library HTML supplies the missing entry scripts and styles", async () => {
  const fixture = await workerFixture(libraryHtml);
  const result = await fixture.prepare({ revision: "client-transition" });
  assert.equal(result.status.ready, true);
  const active = await fixture.active();
  const cache = await fixture.cache(active.cacheName);
  assert.equal(await (await cache.match("/library")).text(), libraryHtml);
  for (const path of [libraryEntry, libraryCss]) {
    assert.ok(active.assets.includes(path));
    assert.ok(active.criticalAssets.includes(path));
    assert.ok(await cache.match(path));
  }
  assert.deepEqual(fixture.fetched.sort(), ["/library", ...assets, libraryEntry.split("?")[0], libraryCss].sort());
  await cache.delete(libraryEntry);
  assert.equal((await fixture.status()).ready, false);
  assert.equal((await fixture.prepare({ revision: active.revision })).status.ready, true);
  assert.ok(await cache.match(libraryEntry));
  await cache.delete("/library");
  assert.equal((await fixture.status()).ready, false);
});

test("a failed HTML dependency cannot replace the previous readable revision", async () => {
  const fixture = await workerFixture(libraryHtml);
  fixture.failures.add(libraryCss);
  assert.equal((await fixture.prepare({ revision: "incomplete-transition" })).ok, false);
  assert.deepEqual(await fixture.active(), record);
  assert.equal(await (await fixture.navigate()).text(), "original:/library");
  assert.equal(await (await fixture.untouched.match("/untouched")).text(), "other-account");
});

test("legacy DOM-only manifests discover missing entries and repair them without replacing intact bytes", async () => {
  const fixture = await workerFixture();
  await fixture.shell.put("/library", new Response(libraryHtml));
  const status = await fixture.status();
  assert.equal(status.ready, false);
  assert.deepEqual(Array.from(status.missing).sort(), [libraryCss, libraryEntry].sort());
  assert.equal((await fixture.prepare()).status.ready, true);
  assert.deepEqual(fixture.fetched.sort(), [libraryCss, libraryEntry.split("?")[0]].sort());
  assert.equal(await (await fixture.shell.match(script)).text(), `original:${script}`);
  assert.equal(await (await fixture.shell.match("/library")).text(), libraryHtml);
});

test("same-revision optional misses are repaired without refetching the complete shell", async () => {
  const fixture = await workerFixture();
  await fixture.shell.delete(optional);
  const before = await fixture.status();
  assert.equal(before.ready, true, "an optional miss must not block offline reading");
  assert.deepEqual(Array.from(before.missing), [optional]);
  const result = await fixture.prepare();
  assert.equal(result.ok, true);
  assert.equal(result.status.ready, true);
  assert.deepEqual(Array.from(result.status.missing), []);
  assert.deepEqual(fixture.fetched, [optional]);
  assert.equal(await (await fixture.shell.match(script)).text(), `original:${script}`);
  assert.deepEqual(await (await fixture.metadata.match("/__chat_reader_library_active__")).json(), record);
});

test("failed same-revision repair preserves the active shell, other account and explicit retry", async () => {
  const fixture = await workerFixture();
  await fixture.shell.delete(optional);
  fixture.failures.add(optional);
  assert.equal((await fixture.prepare()).ok, false);
  assert.equal((await fixture.status()).ready, true);
  assert.equal(await (await fixture.shell.match(script)).text(), `original:${script}`);
  assert.equal(await (await fixture.untouched.match("/untouched")).text(), "other-account");
  assert.deepEqual(await (await fixture.metadata.match("/__chat_reader_library_active__")).json(), record);
  fixture.failures.clear();
  const retried = await fixture.prepare();
  assert.equal(retried.ok, true);
  assert.deepEqual(Array.from(retried.status.missing), []);
  assert.deepEqual(fixture.fetched, [optional, optional]);
});

test("same-revision critical and navigation misses are repaired without discarding the old record", async () => {
  const fixture = await workerFixture();
  for (const asset of [script, "/library"]) await fixture.shell.delete(asset);
  assert.equal((await fixture.status()).ready, false);
  const result = await fixture.prepare();
  assert.equal(result.status.ready, true);
  assert.deepEqual(Array.from(result.status.missing), []);
  assert.deepEqual([...fixture.fetched].sort(), [script, "/library"].sort());
  assert.deepEqual(await (await fixture.metadata.match("/__chat_reader_library_active__")).json(), record);
});

function clientFixture({ lazyScript } = {}) {
  const webRequire = createRequire(new URL("../../apps/web/package.json", import.meta.url));
  const ts = webRequire("typescript");
  const source = ts.transpileModule(readFileSync(new URL("../../apps/web/lib/offline-shell.ts", import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const sent = [];
  const resourceEntries = [];
  const pdfWorker = "/_next/static/media/synthetic-pdf-worker.mjs";
  class ScriptElement { constructor(src = `${origin}${script}`) { this.src = src; } }
  let observing = false;
  class ScriptObserver {
    observe() { observing = true; }
    takeRecords() { return lazyScript ? [{ addedNodes: [new ScriptElement(lazyScript)] }] : []; }
    disconnect() { observing = false; }
  }
  class Channel {
    port1 = { close() {}, onmessage: null };
    port2 = { postMessage: (data) => this.port1.onmessage?.({ data }) };
  }
  const exports = {};
  const context = vm.createContext({
    exports, URL, TextEncoder, crypto: webcrypto, MessageChannel: Channel, HTMLScriptElement: ScriptElement, MutationObserver: ScriptObserver,
    window: { location: { origin, pathname: "/library" }, setTimeout, clearTimeout },
    document: { querySelectorAll: () => [new ScriptElement(), { href: `${origin}${stylesheet}` }], styleSheets: [] },
    performance: { getEntriesByType: () => resourceEntries.map((name) => ({ name })) },
    require: (name) => {
      if (name === "./offline-search") return { getOfflineSearchRuntime: async () => ({ workerUrl: searchWorker, assets: [searchWorker] }) };
      if (name === "../features/attachments/pdfjs-runtime") return { loadPdfJs: async () => {}, getPdfJsWorkerUrl: () => pdfWorker };
      if (["./offline-db", "./offline-access", "react-zoom-pan-pinch"].includes(name)) return {};
      throw new Error(`Unexpected synthetic dependency: ${name}`);
    },
  });
  vm.runInContext(`${source}\nexports.probe = { collectLibraryShellAssets, createRevision, reconcileOfflineShell };`, context);
  return {
    sent,
    resourceEntries,
    observing: () => observing,
    inventory: async (extra = []) => {
      const assets = exports.probe.collectLibraryShellAssets([pdfWorker, searchWorker, ...extra]);
      return { assets: Array.from(assets), revision: await exports.probe.createRevision(assets) };
    },
    reconcile: async (missing) => {
      const revision = await exports.probe.createRevision(exports.probe.collectLibraryShellAssets([pdfWorker, searchWorker]));
      const status = { ready: true, revision, resourceCount: 10, missing };
      const worker = { postMessage: (message, ports) => {
        sent.push(message);
        ports[0].postMessage({ type: "RESULT", ok: true, status: { ...status, missing: [] } });
      } };
      return exports.probe.reconcileOfflineShell(worker, { type: "RESULT", ok: true, status });
    },
  };
}

test("lazy viewer scripts survive tag removal when Resource Timing is empty", async () => {
  const lazyScript = "/_next/static/chunks/synthetic-viewer.js";
  const fixture = clientFixture({ lazyScript });
  await fixture.reconcile([]);
  assert.equal(fixture.sent.length, 1);
  assert.ok(fixture.sent[0].criticalAssets.includes(lazyScript));
  assert.equal(fixture.observing(), false);
});

test("client reconciliation requests same-revision optional repair while keeping reading available", async () => {
  const fixture = clientFixture();
  const expected = await fixture.inventory();
  fixture.resourceEntries.push(`${origin}${script}`, `${origin}${stylesheet}`);
  const result = await fixture.reconcile([optional]);
  assert.equal(result.availability, "ready");
  assert.equal(fixture.sent.length, 1);
  assert.equal(fixture.sent[0].type, "PREPARE_LIBRARY_SHELL");
  assert.equal(fixture.sent[0].revision, expected.revision);
  assert.deepEqual(Array.from(result.missing), []);
});

test("client reconciliation retains the no-request fast path for a complete same revision", async () => {
  const fixture = clientFixture();
  assert.equal((await fixture.reconcile([])).availability, "ready");
  assert.deepEqual(fixture.sent, []);
});

test("equivalent absolute, relative and fragment URLs produce one stable shell revision", async () => {
  const fixture = clientFixture();
  const original = await fixture.inventory();
  const rediscovered = await fixture.inventory([script, `${origin}${script}`, `${script}#ignored`, stylesheet]);
  assert.deepEqual(rediscovered.assets, original.assets);
  assert.equal(rediscovered.revision, original.revision);
  assert.equal(new Set(rediscovered.assets).size, rediscovered.assets.length);
});

test("shell canonicalization preserves distinct queries and excludes disallowed origins and paths", async () => {
  const fixture = clientFixture();
  const inventory = await fixture.inventory([`${script}?variant=2`, `https://other.example${script}`, "/api/private"]);
  assert.ok(inventory.assets.includes(script));
  assert.ok(inventory.assets.includes(`${script}?variant=2`));
  assert.equal(inventory.assets.filter((asset) => asset.includes("variant=2")).length, 1);
  assert.equal(inventory.assets.some((asset) => asset.includes("other.example") || asset.startsWith("/api/")), false);
});

test("runtime rediscovery of DOM resources does not rebuild a complete shell", async () => {
  const fixture = clientFixture();
  fixture.resourceEntries.push(`${origin}${script}`, `${origin}${stylesheet}`);
  assert.equal((await fixture.reconcile([])).availability, "ready");
  assert.deepEqual(fixture.sent, []);
});
