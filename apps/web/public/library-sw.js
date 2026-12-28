/* global self, caches, URL, fetch, Request, Response, AbortController */

const META_CACHE = "chat-reader-library-meta-v1";
const ACTIVE_RECORD_KEY = "/__chat_reader_library_active__";
const ACTIVE_IDENTITY_KEY = "/__chat_reader_library_identity__";
const ACTIVE_RECORD_PREFIX = "/__chat_reader_library_active__/";
const SHELL_CACHE_PREFIX = "chat-reader-library-shell-";
const NAMESPACED_SHELL_CACHE_PREFIX = "chat-reader-user-library-shell-";
const LEGACY_ASSET_CACHE = "chat-reader-offline-assets-v1";
const ASSET_CACHE_PREFIX = `${LEGACY_ASSET_CACHE}--`;
const LEGACY_NAMESPACE = "legacy";
const LEGACY_CACHE_PATTERN = /^(chat-reader-shell-|chat-reader-static-|chat-reader-library-v\d+$)/;
const MAX_ASSETS = 1000;
const FETCH_CONCURRENCY = 6;
const PROTOCOL_VERSION = 2;

self.addEventListener("install", (event) => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("message", (event) => {
  if (event.data?.type === "PURGE_PROTECTED_CONTENT") {
    event.waitUntil(purgeProtectedContent(event.data));
    return;
  }
  if (event.data?.type === "SET_LIBRARY_IDENTITY") {
    const port = event.ports[0];
    event.waitUntil(setLibraryIdentity(event.data, port));
    return;
  }
  const port = event.ports[0];
  if (!port) return;
  if (event.data?.type === "GET_LIBRARY_SHELL_STATUS") {
    event.waitUntil(sendStatus(port));
    return;
  }
  if (event.data?.type === "PREPARE_LIBRARY_SHELL") {
    event.waitUntil(prepareLibraryShell(event.data, port));
    return;
  }
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (request.mode === "navigate" && isLibraryPath(url.pathname)) {
    event.respondWith(libraryNavigation(request));
    return;
  }
  if (isShellAssetPath(url.pathname)) {
    event.respondWith(activeCacheFirst(request));
  }
});

async function sendStatus(port) {
  try {
    port.postMessage({ type: "RESULT", ok: true, protocolVersion: PROTOCOL_VERSION, status: await inspectActiveShell() });
  } catch (error) {
    port.postMessage({ type: "RESULT", ok: false, protocolVersion: PROTOCOL_VERSION, error: errorMessage(error) });
  }
}

async function prepareLibraryShell(data, port) {
  let targetCacheName = null;
  let namespace;
  try {
    namespace = await readActiveNamespace();
    const requestedRevision = typeof data.revision === "string" ? data.revision : "";
    if (!/^[a-z0-9_-]{6,80}$/i.test(requestedRevision)) {
      throw new Error("Invalid offline shell revision.");
    }
    const assets = normalizeAssets(data.assets);
    const criticalAssets = normalizeAssets(data.criticalAssets ?? assets);
    const workerUrl = normalizeAsset(data.workerUrl);
    if (!workerUrl || !assets.includes(workerUrl)) {
      throw new Error("The offline search worker is missing from the shell manifest.");
    }
    if (!criticalAssets.some((asset) => asset.startsWith("/_next/static/") && asset.includes(".js"))) {
      throw new Error("The offline shell has no JavaScript entry.");
    }
    if (!criticalAssets.some((asset) => asset.startsWith("/_next/static/") && asset.includes(".css"))) {
      throw new Error("The offline shell has no stylesheet entry.");
    }

    const active = await readActiveRecord(namespace);
    let repairAssets = null;
    if (active?.revision === requestedRevision) {
      const status = await inspectActiveShell(active);
      if (status.ready && status.missing.length === 0) {
        port.postMessage({ type: "RESULT", ok: true, protocolVersion: PROTOCOL_VERSION, status });
        return;
      }
      // Readiness excludes optional assets. A same-version repair must still
      // fetch missing resources, without overwriting intact active-shell bytes.
      repairAssets = status.missing;
    }

    targetCacheName = repairAssets ? active.cacheName : shellCacheName(namespace, requestedRevision);
    if (targetCacheName !== active?.cacheName) await caches.delete(targetCacheName);
    const targetCache = await caches.open(targetCacheName);
    // A client-side sign-in or route transition can leave the previous page's
    // script tags in the DOM. The HTML we actually serve on a cold start is
    // authoritative. Do not publish it before all its entry points are cached.
    const needDocument = !repairAssets || repairAssets.includes("/library");
    const documentResponse = needDocument
      ? await fetchShellAsset("/library")
      : await targetCache.match("/library");
    if (!documentResponse) throw new Error("The offline library shell is missing.");
    const documentAssets = await shellDocumentAssets(documentResponse.clone());
    const declared = repairAssets ? active.assets : assets;
    const required = ["/library", ...normalizeAssets([...declared, ...documentAssets])];
    const critical = repairAssets ? active.criticalAssets ?? declared.filter((asset) => !asset.startsWith("/skills/")) : criticalAssets;
    const requiredCritical = Array.from(new Set([...critical, ...documentAssets]));
    const pendingAssets = repairAssets
      ? required.filter((asset) => asset !== "/library" && (repairAssets.includes(asset) || !declared.includes(asset)))
      : required.slice(1);
    if (repairAssets?.some((asset) => !required.includes(asset))) {
      throw new Error("The active offline shell does not match the requested manifest.");
    }
    let cursor = 0;
    let completed = 0;
    const total = pendingAssets.length + Number(needDocument);

    async function cacheNext() {
      while (cursor < pendingAssets.length) {
        const index = cursor;
        cursor += 1;
        const asset = pendingAssets[index];
        await targetCache.put(asset, await fetchShellAsset(asset));
        completed += 1;
        port.postMessage({ type: "PROGRESS", completed, total });
      }
    }

    await Promise.all(Array.from(
      { length: Math.min(FETCH_CONCURRENCY, pendingAssets.length) },
      () => cacheNext(),
    ));

    if (namespace !== await readActiveNamespace()) throw new Error("The offline identity changed during preparation.");
    const current = await readActiveRecord(namespace);
    if (current?.cacheName !== active?.cacheName) throw new Error("The active offline shell changed during preparation.");
    if (needDocument) {
      await targetCache.put("/library", documentResponse);
      port.postMessage({ type: "PROGRESS", completed: total, total });
    }
    if (repairAssets && documentAssets.every((asset) => declared.includes(asset) && critical.includes(asset))) {
      port.postMessage({ type: "RESULT", ok: true, protocolVersion: PROTOCOL_VERSION, status: await inspectActiveShell(active) });
      return;
    }

    const record = {
      revision: requestedRevision,
      cacheName: targetCacheName,
      assets: required,
      criticalAssets: requiredCritical,
      documentAssets,
      workerUrl,
      resourceCount: required.length,
      preparedAt: new Date().toISOString(),
    };
    const meta = await caches.open(META_CACHE);
    await meta.put(activeRecordKey(namespace), new Response(JSON.stringify(record), {
      headers: { "Content-Type": "application/json" },
    }));
    await cleanupSupersededCaches(namespace, targetCacheName);
    port.postMessage({ type: "RESULT", ok: true, protocolVersion: PROTOCOL_VERSION, status: await inspectActiveShell(record) });
  } catch (error) {
    const active = await readActiveRecord(namespace).catch(() => null);
    if (targetCacheName && targetCacheName !== active?.cacheName) {
      await caches.delete(targetCacheName).catch(() => false);
    }
    port.postMessage({ type: "RESULT", ok: false, protocolVersion: PROTOCOL_VERSION, error: errorMessage(error) });
  }
}

async function fetchShellAsset(asset) {
  const url = new URL(asset, self.location.origin);
  const request = new Request(url.href, {
    cache: "reload",
    credentials: "same-origin",
  });
  const response = await fetchWithTimeout(request, 15_000);
  if (!response.ok) throw new Error(`Failed to cache ${url.pathname}: HTTP ${response.status}`);
  if (asset === "/library") {
    if (response.redirected || new URL(response.url).pathname !== "/library") throw new Error("Refusing a redirected offline shell.");
    const contentType = response.headers.get("Content-Type") || "";
    if (!contentType.includes("text/html")) throw new Error("The offline library shell is not HTML.");
  }
  return response;
}

async function shellDocumentAssets(response) {
  // Workers have no DOMParser. Read only Next's quoted, same-origin static
  // script and stylesheet URLs. Never follow navigation links or inline data.
  const assets = new Set();
  for (const [tag, element] of (await response.text()).matchAll(/<(script|link)\b[^>]*>/gi)) {
    const isScript = element.toLowerCase() === "script";
    const attribute = isScript ? /\ssrc\s*=\s*(["'])(.*?)\1/i : /\shref\s*=\s*(["'])(.*?)\1/i;
    const value = tag.match(attribute)?.[2];
    if (!value) continue;
    const asset = normalizeAsset(value.replace(/&amp;/gi, "&"));
    if (asset && /^\/(?:library\/)?_next\/static\/[^?]+\.(?:m?js|css)(?:\?|$)/i.test(asset)) assets.add(asset);
  }
  return Array.from(assets);
}

async function inspectActiveShell(record) {
  if (record === undefined) record = await readActiveRecord();
  if (!record) return { ready: false, revision: null, resourceCount: 0, missing: [] };
  const cacheNames = await caches.keys();
  if (!cacheNames.includes(record.cacheName)) {
    return {
      ready: false,
      revision: record.revision,
      resourceCount: record.resourceCount,
      missing: record.assets,
    };
  }
  const cache = await caches.open(record.cacheName);
  // Older shell records did not persist criticalAssets. Treat only known
  // optional resources as non-critical when reading those records so an
  // optional cache miss cannot make an otherwise usable shell unavailable.
  const criticalAssets = Array.isArray(record.criticalAssets)
    ? record.criticalAssets
    : record.assets.filter((asset) => !asset.startsWith("/skills/"));
  const documentResponse = await cache.match("/library");
  const documentAssets = record.documentAssets ?? (documentResponse ? await shellDocumentAssets(documentResponse) : []);
  const critical = new Set(["/library", ...criticalAssets, ...documentAssets]);
  const inventory = Array.from(new Set([...record.assets, ...critical]));
  const matches = await Promise.all(inventory.map((asset) => asset === "/library" ? documentResponse : cache.match(asset)));
  const missing = inventory.filter((_, index) => !matches[index]);
  return {
    ready: !missing.some((asset) => critical.has(asset)),
    revision: record.revision,
    resourceCount: record.resourceCount,
    missing,
  };
}

async function readActiveRecord(namespace) {
  if (namespace === undefined) namespace = await readActiveNamespace();
  const meta = await caches.open(META_CACHE);
  const response = await meta.match(activeRecordKey(namespace));
  if (!response) return null;
  const value = await response.json();
  if (!value || typeof value.cacheName !== "string" || !Array.isArray(value.assets)) return null;
  return value;
}

async function libraryNavigation(request) {
  // A complete local shell is sufficient to start; it never grants private API
  // access. Do not wait through network retries or replace it with login HTML.
  const ready = await inspectActiveShell().catch(() => null);
  if (ready?.ready) {
    const cached = await matchActive("/library");
    if (cached) return cached;
  }
  let lastResponse = null;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const response = await fetchWithTimeout(request, 2_000);
      if (response.status < 500) return response;
      lastResponse = response;
    } catch {
      // Retry once before using the last complete shell revision.
    }
    if (attempt === 0) await delay(350);
  }

  const shellStatus = await inspectActiveShell();
  if (!shellStatus.ready) return offlineShellUnavailableResponse();
  const namespace = await readActiveNamespace();
  const cached = await matchActive("/library") || (namespace === LEGACY_NAMESPACE ? await matchLegacyLibrary() : null);
  if (cached) return cached;
  if (lastResponse) return lastResponse;
  return offlineShellUnavailableResponse();
}

function offlineShellUnavailableResponse() {
  const policy = "default-src 'none'; style-src 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
  const body = `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Offline resources incomplete</title>
  <style>body{margin:0;font-family:system-ui,sans-serif;background:#f7f6f2;color:#252522}main{box-sizing:border-box;min-height:100vh;display:grid;place-content:center;gap:12px;padding:24px;text-align:center}h1,p{margin:0}a{display:inline-flex;justify-self:center;margin-top:8px;padding:10px 14px;border-radius:8px;background:#252522;color:#fff;text-decoration:none}:focus-visible{outline:3px solid #2563eb;outline-offset:3px}</style>
</head>
<body>
  <main>
    <h1>当前离线缓存不完整</h1>
    <p>Offline resources are incomplete. Reconnect to update the offline library.</p>
    <a href="/library">重新联网后重试 / Retry when online</a>
  </main>
</body>
</html>`;
  return new Response(body, {
    status: 503,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Content-Security-Policy": policy,
      "Retry-After": "1",
      "Cache-Control": "no-store",
    },
  });
}

async function activeCacheFirst(request) {
  const cached = await matchActive(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok) {
    const record = await readActiveRecord();
    if (record) {
      const cache = await caches.open(record.cacheName);
      await cache.put(request, response.clone()).catch(() => undefined);
    }
  }
  return response;
}

async function matchActive(request) {
  const record = await readActiveRecord();
  if (!record) return null;
  const cache = await caches.open(record.cacheName);
  return cache.match(request);
}

async function matchLegacyLibrary() {
  const cacheNames = await caches.keys();
  for (const cacheName of cacheNames) {
    if (!/^chat-reader-library-v\d+$/.test(cacheName)) continue;
    const response = await (await caches.open(cacheName)).match("/library");
    if (response) return response;
  }
  return null;
}

async function cleanupSupersededCaches(namespace, activeCacheName) {
  const cacheNames = await caches.keys();
  await Promise.all(cacheNames.map((cacheName) => {
    const supersededShell = cacheName.startsWith(shellCachePrefix(namespace)) && cacheName !== activeCacheName;
    const legacy = namespace === LEGACY_NAMESPACE && LEGACY_CACHE_PATTERN.test(cacheName);
    return supersededShell || legacy ? caches.delete(cacheName) : Promise.resolve(false);
  }));
}

async function setLibraryIdentity(data, port) {
  try {
    const namespace = normalizeNamespace(data.namespace);
    if (!namespace) throw new Error("Invalid offline identity namespace.");
    const meta = await caches.open(META_CACHE);
    await meta.put(ACTIVE_IDENTITY_KEY, new Response(JSON.stringify({ namespace }), {
      headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
    }));
    port?.postMessage({ type: "RESULT", ok: true, protocolVersion: PROTOCOL_VERSION, status: await inspectActiveShell() });
  } catch (error) {
    port?.postMessage({ type: "RESULT", ok: false, protocolVersion: PROTOCOL_VERSION, error: errorMessage(error) });
  }
}

async function purgeProtectedContent(data) {
  const namespace = normalizeNamespace(data.namespace) || await readActiveNamespace();
  const cacheNames = await caches.keys();
  await Promise.all(cacheNames.map((cacheName) => {
    const protectedAssetCache = cacheName === assetCacheName(namespace);
    const protectedShellCache = cacheName.startsWith(shellCachePrefix(namespace));
    const legacyCache = namespace === LEGACY_NAMESPACE && (cacheName === LEGACY_ASSET_CACHE || LEGACY_CACHE_PATTERN.test(cacheName));
    return protectedAssetCache || protectedShellCache || legacyCache
      ? caches.delete(cacheName)
      : Promise.resolve(false);
  }));
  const meta = await caches.open(META_CACHE);
  await meta.delete(activeRecordKey(namespace));
  const activeNamespace = await readActiveNamespace();
  if (activeNamespace === namespace) await meta.delete(ACTIVE_IDENTITY_KEY);
}

async function readActiveNamespace() {
  try {
    const meta = await caches.open(META_CACHE);
    const response = await meta.match(ACTIVE_IDENTITY_KEY);
    if (!response) return LEGACY_NAMESPACE;
    const record = await response.json();
    return normalizeNamespace(record?.namespace) || LEGACY_NAMESPACE;
  } catch {
    return LEGACY_NAMESPACE;
  }
}

function activeRecordKey(namespace) {
  return namespace === LEGACY_NAMESPACE ? ACTIVE_RECORD_KEY : `${ACTIVE_RECORD_PREFIX}${namespace}`;
}

function shellCachePrefix(namespace) {
  return namespace === LEGACY_NAMESPACE ? SHELL_CACHE_PREFIX : `${NAMESPACED_SHELL_CACHE_PREFIX}${namespace}-`;
}

function shellCacheName(namespace, revision) {
  return `${shellCachePrefix(namespace)}${revision}`;
}

function assetCacheName(namespace) {
  return namespace === LEGACY_NAMESPACE ? LEGACY_ASSET_CACHE : `${ASSET_CACHE_PREFIX}${namespace}`;
}

function normalizeNamespace(value) {
  // The client accepts a 256-character legacy principal and hex-encodes its
  // UTF-8 bytes. Four-byte code points therefore need up to 2,053 characters
  // including the `user-` prefix. Current user ids are UUIDs, but retaining
  // the full range keeps the upgrade fallback lossless.
  return typeof value === "string" && /^[a-z0-9_-]{1,2053}$/i.test(value) ? value : null;
}

function normalizeAssets(values) {
  if (!Array.isArray(values)) throw new Error("The offline shell manifest is invalid.");
  const assets = Array.from(new Set(values.map(normalizeAsset).filter(Boolean)));
  if (!assets.length || assets.length > MAX_ASSETS) throw new Error("The offline shell manifest has an invalid size.");
  return assets.sort();
}

function normalizeAsset(value) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value, self.location.origin);
    if (url.origin !== self.location.origin || !isShellAssetPath(url.pathname)) return null;
    return `${url.pathname}${url.search}`;
  } catch {
    return null;
  }
}

function isLibraryPath(pathname) {
  return pathname === "/library" || pathname.startsWith("/library/");
}

function isShellAssetPath(pathname) {
  return pathname.startsWith("/_next/static/")
    || pathname.startsWith("/library/_next/static/")
    || pathname.startsWith("/icons/")
    || pathname.startsWith("/skills/")
    || pathname === "/library/manifest.webmanifest";
}

async function fetchWithTimeout(request, timeout) {
  const controller = new AbortController();
  const timer = self.setTimeout(() => controller.abort(), timeout);
  try {
    return await fetch(new Request(request, { signal: controller.signal }));
  } finally {
    self.clearTimeout(timer);
  }
}

function delay(milliseconds) {
  return new Promise((resolve) => self.setTimeout(resolve, milliseconds));
}

function errorMessage(error) {
  return error instanceof Error ? error.message : "Offline shell preparation failed.";
}
