import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = require("typescript"), { zipSync, unzipSync, strToU8, strFromU8 } = require("fflate");
const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const compiled = new Map();
function load(name, deps = {}, globals = {}) {
  if (!compiled.has(name)) compiled.set(name, ts.transpileModule(
    readFileSync(new URL(`../../apps/web/lib/${name}.ts`, import.meta.url), "utf8"),
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, esModuleInterop: true } },
  ).outputText);
  const exports = {};
  new Function("exports", "require", ...Object.keys(globals), compiled.get(name))(
    exports, id => deps[id] ?? require(id), ...Object.values(globals));
  return exports;
}
const sha = load("offline-sha256");
const deadline = load("request-deadline");
const assetDeps = { "./offline-sha256": sha, "./request-deadline": deadline };
const assetStream = load("offline-asset-stream", assetDeps);
const streams = load("offline-export-stream", { "./offline-sha256": sha });
const archive = load("offline-archive", { "./offline-asset-stream": assetStream });
const changes = load("offline-changes", { "./offline-sha256": sha, "./offline-archive": archive });
const synthetic = strToU8("Synthetic attachment 数据 😀".repeat(6000));
const path = "assets/objects/synthetic";
const attachment = id => ({ id, conversation_id: "c", content_path: path, byte_size: synthetic.length,
  sha256: digest(synthetic), detected_mime_type: "text/plain", display_name: "file.txt" });
const access = { captureOfflineAccess: () => 1, assertOfflineAccess: () => {} };

function fixture({ assetsModule = assetStream, accessModule = access } = {}) {
  const assets = new Map(), versions = [], rows = {};
  const storage = { estimate: async () => ({ quota: 1e9, usage: 123 }) };
  const cache = {
    match: async url => assets.has(url) ? new Response(assets.get(url)) : undefined,
    put: async (url, response) => assets.set(url, new Uint8Array(await response.arrayBuffer())),
    delete: async url => assets.delete(url),
  };
  class Dexie {
    static currentTransaction = { on() {} };
    version(v) { versions.push(v); return { stores() {} }; }
    use() {}
    transaction(_mode, _tables, fn) { return fn(); }
  }
  const module = load("offline-db", { dexie: Dexie, "./offline-archive": archive, "./offline-access": accessModule,
    "./offline-asset-stream": assetsModule,
    "./offline-sha256": sha, "./offline-changes": changes,
    "./offline-write-guard": {}, "./offline-download-progress": {}, "./request-deadline": deadline,
    "./reading-position-sync": {}, "./offline-continuation": { readOfflineContinuation: async () => undefined },
    "./image-display": { validatedImageDisplay: () => null, validatedImageGeometry: () => null },
  }, { navigator: { storage }, caches: { open: async () => cache } });
  assert.deepEqual(versions, [1, 2]);
  const db = module.offlineDb;
  for (const name of ["conversations", "messages", "blocks", "headings", "searchDocuments", "attachments", "packages",
    "annotations", "notebooks", "readingPositions", "outbox", "settings"]) {
    rows[name] = [];
    db[name] = {
      where() { return this; }, anyOf() { return this; }, equals() { return this; }, startsWith() { return this; },
      toArray: async () => rows[name], each: async fn => { rows[name].forEach(fn); }, bulkGet: async () => [],
      delete: async () => { rows[name] = []; }, put: async row => { rows[name].push(row); },
      bulkAdd: async items => { rows[name].push(...items); },
      bulkPut: async items => { rows[name].push(...items); }, count: async () => rows[name].length,
    };
  }
  const run = (version, attachments = [], extra = {}, signal) => {
    const conversation = { id: "c", ...(version === 1 ? {} : { messages: [], headings: [], annotations: [], search_documents: [] }), attachments };
    const payload = { format: "chat-reader-offline-package", version, conversations: [conversation] };
    // No Content-Length. The central directory may list an asset before the manifest.
    const packed = zipSync({ ...extra, "package.json": strToU8(JSON.stringify(payload)) });
    return module.importOfflinePackage("p", new Response(packed), { expectedConversationId: "c", signal });
  };
  return { run, assets, db, module, rows, cache, storage };
}

test("a repacked full download with a stale receipt cannot publish any metadata or file", async () => {
  const f = fixture();
  const pack = title => zipSync({ [path]: synthetic, "package.json": strToU8(JSON.stringify({
    format: "chat-reader-offline-package", version: 3,
    conversations: [{ id: "c", title, messages: [], headings: [], annotations: [], search_documents: [],
      attachments: [attachment("file")] }],
  })) });
  const bytes = pack("repacked");
  const install = expectedHash => f.module.importOfflinePackage("p", new Response(bytes), { expectedHash, expectedConversationId: "c" });
  await assert.rejects(install(digest(pack("original"))), { code: "MALFORMED", message: /checksum mismatch/ });
  assert.equal(f.rows.conversations.length, 0);
  assert.equal(f.rows.packages.length, 0);
  assert.equal(f.assets.size, 0);
  await install(digest(bytes));
  assert.equal(f.rows.packages.length, 1);
  assert.equal(f.assets.size, 1);
});

test("large files use independent streaming digests and remain verifiable without the optional chunk", async () => {
  const bytes = new Uint8Array(2 ** 20 + 19).fill(37), other = bytes.slice(3);
  other[other.length - 1]++;
  const wasm = require("hash-wasm");
  let initialized = 0;
  const accelerated = load("offline-asset-stream", { ...assetDeps,
    "hash-wasm": { createSHA256() { initialized++; return wasm.createSHA256(); } } });
  await accelerated.createAssetDigest(8);
  assert.equal(initialized, 0);
  const [a, b] = await Promise.all([bytes, other].map(file => accelerated.createAssetDigest(file.length)));
  assert.equal(initialized, 2);
  a.update(bytes.subarray(0, 17));
  b.update(other);
  a.update(bytes.subarray(17));
  assert.equal(a.digestHex(), digest(bytes));
  assert.equal(b.digestHex(), digest(other));

  let failed = 0;
  const offline = { createSHA256() { failed++; throw new Error("chunk unavailable"); } };
  for (const supported of [false, true]) {
    const fallback = load("offline-asset-stream", { ...assetDeps, "hash-wasm": offline },
      { WebAssembly: supported ? WebAssembly : undefined });
    for (const file of [bytes, other]) {
      const hash = await fallback.createAssetDigest(file.length);
      hash.update(file);
      assert.equal(hash.digestHex(), digest(file));
    }
    assert.equal(failed, Number(supported));
  }
  const interrupted = load("offline-asset-stream", { ...assetDeps,
    "hash-wasm": { createSHA256: () => new Promise(() => {}) } });
  const controller = new AbortController();
  const request = interrupted.createAssetDigest(bytes.length, controller.signal);
  controller.abort();
  await assert.rejects(request, { name: "AbortError" });
  const broken = load("offline-asset-stream", { ...assetDeps,
    "hash-wasm": { createSHA256: async () => ({ update() { throw new Error("digest failed"); } }) } });
  const active = await broken.createAssetDigest(bytes.length);
  assert.throws(() => active.update(bytes), /digest failed/);
});

test("native and fallback ZIP inflation preserve the checksum and limit individual compressed writes", async () => {
  const bytes = new Uint8Array(10 * 1024 * 1024 + 3).fill(98);
  const packed = new Blob([zipSync({ [path]: bytes })]);
  assert.ok(packed.size > 2 * 4096);
  const writes = [];
  class ObservedInflate {
    constructor(format) {
      const input = new TransformStream({ transform(chunk, controller) {
        writes.push(chunk.length);
        controller.enqueue(chunk);
      } });
      this.writable = input.writable;
      this.readable = input.readable.pipeThrough(new DecompressionStream(format));
    }
  }
  for (const decoder of [ObservedInflate, undefined]) {
    const implementation = load("offline-archive", { "./offline-asset-stream": assetStream }, { DecompressionStream: decoder });
    await assert.rejects(implementation.openOfflineArchive(packed, 1, bytes.length, () => {}), { code: "CAPACITY" });
    const zip = await implementation.openOfflineArchive(packed, bytes.length, bytes.length, () => {});
    const read = async hash => new Response(await zip.body(zip.entries.get(path), hash)).arrayBuffer();
    assert.deepEqual(new Uint8Array(await read(digest(bytes))), bytes);
    await assert.rejects(read("0".repeat(64)), { code: "MALFORMED" });
  }
  assert.ok(writes.length > 2 && writes.every(size => size > 0 && size <= 4096));
});

test("an existing large file is checked on every pass, including eviction or same-length corruption", async () => {
  const bytes = new Uint8Array(2 ** 20 + 3).fill(21);
  const record = { ...attachment("a"), byte_size: bytes.length, sha256: digest(bytes) };
  const f = fixture();
  f.db.conversations.get = async () => ({ id: "c", offline_asset_mode: "all" });
  f.rows.attachments.push(record);
  const legacy = "https://offline.chat-reader.local/assets/a", current = `${legacy}/${record.sha256}`;
  const check = async () => (await f.module.inspectOfflineCopyAssets("c", "all", true)).available;
  f.assets.set(current, bytes);
  assert.equal(await check(), 1);
  f.assets.set(legacy, bytes);
  for (const bad of [bytes.slice(1), new Uint8Array(bytes.length), new Uint8Array(bytes.length + 1)]) {
    f.assets.set(current, bad);
    assert.equal(await check(), 0);
  }
  f.assets.delete(current);
  assert.equal(await check(), 1);
  f.assets.clear();
  assert.equal(await check(), 0);
});

test("large buffered reads give control back and cancel the stream on abort or account change", async () => {
  for (const reason of ["abort", "switch"]) {
    const controller = new AbortController();
    let switched = false, cancelled = false, clock = 0, yields = 0;
    const assetsModule = load("offline-asset-stream", assetDeps, {
      performance: { now: () => clock += 10 },
      globalThis: { scheduler: { async yield() {
        yields++;
        if (reason === "abort") controller.abort();
        else switched = true;
      } } },
    });
    const accessModule = { ...access, assertOfflineAccess() { if (switched) throw new Error("account changed"); } };
    const f = fixture({ assetsModule, accessModule });
    f.db.conversations.get = async () => ({ id: "c", offline_asset_mode: "all" });
    f.rows.attachments.push({ ...attachment("file"), byte_size: 2 ** 21 });
    f.cache.match = async () => new Response(new ReadableStream({
      start(out) { out.enqueue(new Uint8Array(2 ** 21)); },
      cancel() { cancelled = true; },
    }));
    await assert.rejects(f.module.prepareOfflineChanges("c", "all", controller.signal),
      reason === "abort" ? { name: "AbortError" } : /account changed/);
    assert.equal(yields, 1);
    assert.equal(cancelled, true);
    assert.equal(f.rows.packages.length, 0);
  }
});

test("space preflight measures the current write, accepts an exact fit and handles unavailable estimates", async () => {
  const f = fixture();
  const install = () => f.run(3, [attachment("f")], { [path]: synthetic });
  f.storage.estimate = async () => ({ quota: 0, usage: 0 });
  let required;
  await assert.rejects(install(), error => {
    assert.equal(error.code, "QUOTA");
    assert.equal(error.space.stage, "write");
    assert.equal(error.space.available, 0);
    required = error.space.required;
    assert.ok(required > synthetic.length);
    return true;
  });
  f.storage.estimate = async () => ({ quota: required + 10, usage: 11 });
  await assert.rejects(install(), error => {
    assert.deepEqual(error.space, { required, available: required - 1, stage: "write" });
    return true;
  });
  assert.equal(f.assets.size, 0);
  assert.equal(f.rows.packages.length, 0);
  f.storage.estimate = async () => ({ quota: required + 11, usage: 11 });
  await install();
  assert.equal(f.assets.size, 1);
  f.storage.estimate = () => { throw new DOMException("unavailable", "SecurityError"); };
  await install();
  delete f.storage.estimate;
  await install();
  f.storage.estimate = async () => ({ quota: 11, usage: 9 });
  await assert.rejects(f.module.importOfflinePackage("p", new Response("zip", { headers: { "Content-Length": "3" } })), error => {
    assert.deepEqual(error.space, { required: 3, available: 2, stage: "transfer" });
    return true;
  });
});

test("quota failure inside a browser bulk write retains the reason and restores cached originals", async () => {
  const f = fixture();
  f.db.attachments.bulkAdd = async () => {
    throw Object.assign(new Error("some operations failed"), { name: "BulkError",
      failures: [new DOMException("device filled during write", "QuotaExceededError")] });
  };
  await assert.rejects(f.run(3, [attachment("a")], { [path]: synthetic }), { code: "QUOTA" });
  assert.equal(f.assets.size, 0);
  assert.equal(f.rows.packages.length, 0);
});

for (const version of [1, 2, 3]) test(`v${version} offline import retains Dexie v2 and accepts an unknown transport length`, async () => {
  const f = fixture();
  const result = await f.run(version);
  assert.deepEqual(result.conversation_ids, ["c"]);
  assert.ok(result.byte_size > 0);
  assert.equal(f.rows.conversations[0].id, "c");
});

test("v3 verifies a shared object and caches it for both attachment records", async () => {
  const f = fixture();
  await f.run(3, [attachment("a"), attachment("b")], { [path]: synthetic });
  assert.equal(f.assets.size, 2);
  for (const value of f.assets.values()) assert.deepEqual(value, synthetic);
  assert.equal(f.rows.attachments.length, 2);
});

test("corrupt second attachment restores an overwritten cached original and prevents publication", async () => {
  const f = fixture(), previous = strToU8("previous"), url = `https://offline.chat-reader.local/assets/a/${digest(synthetic)}`;
  f.assets.set(url, previous);
  await assert.rejects(f.run(3, [attachment("a"), { ...attachment("b"), content_path: "assets/b" }],
    { [path]: synthetic, "assets/b": new Uint8Array(synthetic.length) }), { code: "MALFORMED" });
  assert.equal(f.assets.size, 1);
  assert.deepEqual(f.assets.get(url), previous);
  assert.equal(f.rows.packages.length, 0);
});

test("a failing write or user abort restores the prior cache and cannot publish a new package", async () => {
  for (const reason of ["quota", "abort"]) {
    const f = fixture(), controller = new AbortController(), put = f.cache.put;
    const url = `https://offline.chat-reader.local/assets/a/${digest(synthetic)}`;
    const previous = strToU8("old");
    f.assets.set(url, previous);
    f.cache.put = async (key, value) => {
      if (key.includes("/b/") && reason === "quota") throw new DOMException("quota", "QuotaExceededError");
      await put(key, value);
      if (reason === "abort") controller.abort();
    };
    await assert.rejects(f.run(3, [attachment("a"), attachment("b")], { [path]: synthetic }, controller.signal),
      { code: reason === "quota" ? "QUOTA" : "STORAGE_WRITE" });
    assert.deepEqual(f.assets.get(url), previous);
    assert.equal(f.assets.size, 1);
    assert.equal(f.rows.packages.length, 0);
  }
});

test("preflight rejects forged sizes, expanded totals, bad CRC and truncated directories", async () => {
  const bytes = Buffer.from(zipSync({ "package.json": strToU8("{}"), "assets/a": synthetic }));
  const central = bytes.lastIndexOf(Buffer.from([0x50, 0x4b, 1, 2]));
  const open = (data, max = 1e6, total = 1e6) => archive.openOfflineArchive(new Blob([data]), max, total, () => {});
  await assert.rejects(open(bytes.subarray(0, -1)), { code: "MALFORMED" });
  await assert.rejects(open(bytes, 1e6, synthetic.length + 1), { code: "CAPACITY" });
  const forged = Buffer.from(bytes);
  forged.writeUInt32LE(256 * 1024 * 1024 + 1, central + 24);
  await assert.rejects(open(forged, 256 * 1024 * 1024, 512 * 1024 * 1024), { code: "CAPACITY" });
  for (const offset of [16, 24]) {
    const bad = Buffer.from(bytes);
    bad.writeUInt32LE(1, central + offset);
    const result = await open(bad);
    await assert.rejects(new Response(await result.body(result.entries.get("assets/a"))).blob(), { code: "MALFORMED" });
  }
});

test("space breakdown walks each store and counts the hashed or legacy cache key only once", async () => {
  const f = fixture(), controller = new AbortController();
  const add = (name, value) => f.rows[name].push(value);
  add("conversations", { id: "c" });
  for (const name of ["messages", "headings", "blocks", "searchDocuments", "annotations", "notebooks", "readingPositions", "outbox"]) {
    add(name, { conversation_id: "c", text: "测试" });
  }
  add("settings", { key: "continuation-draft:one" });
  add("settings", { key: "support-draft:one" });
  add("settings", { key: "sync-conflict:one" });
  add("settings", { key: "account-preferences:v1", value: { changes: { font: 4 } } });
  add("settings", { key: "offline-download:one" });
  add("packages", { byte_size: 9999999 });
  add("attachments", attachment("a"));
  const legacy = "https://offline.chat-reader.local/assets/a";
  f.assets.set(legacy, synthetic);
  f.assets.set(`${legacy}/${digest(synthetic)}`, synthetic);
  const { summary, sizes } = await f.module.measureOfflineStorage(controller.signal);
  assert.deepEqual([summary.content, summary.searchIndex, summary.notes, summary.attachments, summary.metadata, summary.pending].map(b => b.records), [4, 1, 3, 1, 2, 5]);
  assert.equal(summary.attachments.bytes, synthetic.length + Buffer.byteLength(JSON.stringify(attachment("a"))));
  assert.equal(summary.browserUsage, 123);
  assert.equal(sizes.get("c").files, synthetic.length);
  assert.ok(summary.metadata.bytes < 1000);
  f.assets.delete(`${legacy}/${digest(synthetic)}`);
  assert.equal((await f.module.measureOfflineCopies(controller.signal)).get("c").files, synthetic.length);
  f.cache.match = async () => { throw new Error("cache unavailable"); };
  assert.equal((await f.module.measureOfflineStorage(controller.signal)).summary.cacheReadFailed, true);
  await assert.rejects(f.module.measureOfflineCopies(controller.signal), /Could not measure/);
  controller.abort();
  await assert.rejects(f.module.measureOfflineStorage(controller.signal), { name: "AbortError" });
});

test("pending export preserves drafts, UTF-8 boundaries and owner checks without mutating the snapshot", async () => {
  const pending = load("offline-pending", { "./offline-export-stream": streams, "./offline-access": access,
    "./offline-db": { getActiveOfflineStorageContext: () => ({ userId: "owner" }) } });
  const text = "x".repeat(65535) + "😀测试";
  const snapshot = { userId: "owner", operations: [{ key: "operation" }], conflicts: [], drafts: [], commentDrafts: [],
    continuationDrafts: [{ value: { member: "current", text } }, { value: { member: "index", text: "{}" } }],
    supportDrafts: [], sourceDrafts: [{ value: { base_version: 1, text } }], resolutionDrafts: [], annotations: [],
    notebooks: [], preferences: null, readingPositions: [], fingerprint: "private", count: 4 };
  const before = structuredClone(snapshot);
  await assert.rejects(pending.exportOfflinePending({ ...snapshot, userId: "other" }), { name: "OfflinePendingChangedError" });
  const data = await pending.exportOfflinePending(snapshot);
  const files = unzipSync(new Uint8Array(await data.arrayBuffer()));
  const json = JSON.parse(strFromU8(files["changes.json"]));
  assert.equal(json.version, 1);
  assert.deepEqual(json.source_drafts, snapshot.sourceDrafts);
  assert.deepEqual(json.operations, snapshot.operations);
  assert.equal(json.fingerprint, undefined);
  assert.ok(strFromU8(files["notes.md"]).includes(text));
  assert.equal(strFromU8(files["continuation-drafts/1/current.md"]), text);
  assert.equal(strFromU8(files["continuation-drafts/2/index.json"]), "{}");
  assert.deepEqual(snapshot, before);
});

test("ZIP64 directory and member offsets work without native raw deflate", async () => {
  const base = Buffer.from(zipSync({ "package.json": synthetic }));
  const footer = base.subarray(-22), start = footer.readUInt32LE(16);
  const directory = base.subarray(start, -22), extra = Buffer.alloc(28);
  extra.writeUInt16LE(1, 0);
  extra.writeUInt16LE(24, 2);
  for (const [i, position] of [24, 20, 42].entries()) {
    extra.writeBigUInt64LE(BigInt(directory.readUInt32LE(position)), 4 + i * 8);
    directory.writeUInt32LE(0xffffffff, position);
  }
  directory.writeUInt16LE(extra.length, 30);
  const zip64 = Buffer.alloc(56), locator = Buffer.alloc(20);
  zip64.writeUInt32LE(0x06064b50);
  zip64.writeBigUInt64LE(44n, 4);
  zip64.writeBigUInt64LE(1n, 24);
  zip64.writeBigUInt64LE(1n, 32);
  zip64.writeBigUInt64LE(BigInt(directory.length + extra.length), 40);
  zip64.writeBigUInt64LE(BigInt(start), 48);
  locator.writeUInt32LE(0x07064b50);
  locator.writeBigUInt64LE(BigInt(start + directory.length + extra.length), 8);
  locator.writeUInt32LE(1, 16);
  footer.fill(0xff, 8, 20);
  const file = new Blob([base.subarray(0, start), directory, extra, zip64, locator, footer]);
  const fallback = load("offline-archive", { "./offline-asset-stream": assetStream }, { DecompressionStream: undefined });
  const indexed = await fallback.openOfflineArchive(file, 1e6, 1e6, () => {});
  const stream = await indexed.body(indexed.entries.get("package.json"));
  assert.deepEqual(new Uint8Array(await new Response(stream).arrayBuffer()), synthetic);
});

test("streamed export deduplicates physical files and rejects a cache change between verification and output", async () => {
  const bytes = new Uint8Array(1024 * 1024 + 101).fill(35), hash = digest(bytes);
  const attachments = ["a", "b"].map(id => ({ ...attachment(id), sha256: hash, byte_size: bytes.length }));
  const db = { transaction: (_mode, _tables, fn) => fn(), conversations: { get: async () => ({ id: "c", title: "Sample" }) },
    messages: { where: () => ({ equals: () => ({ sortBy: async () => [] }) }) },
    attachments: { where: () => ({ equals: () => ({ toArray: async () => attachments }) }) } };
  let reads = 0, change = false;
  const getOfflineAttachmentResponse = async () => {
    const changed = change && ++reads === 3;
    let offset = 0;
    return { body: new ReadableStream({ pull(controller) {
      if (offset >= bytes.length) return controller.close();
      const next = bytes.slice(offset, offset + 65537);
      if (changed) next[0]++;
      controller.enqueue(next);
      offset += next.length;
    } }) };
  };
  const { exportOfflineConversation } = load("offline-export", { "./offline-db": { offlineDb: db, getOfflineAttachmentResponse },
    "./offline-sha256": sha, "./offline-export-stream": streams, "./offline-access": access,
    "./offline-continuation": {}, "./annotation-document": {} });
  const options = { format: "context", includeAttachments: true };
  const { blob } = await exportOfflineConversation("c", options);
  const files = unzipSync(new Uint8Array(await blob.arrayBuffer()));
  const manifest = JSON.parse(strFromU8(files["manifest.json"]));
  assert.equal(manifest.attachments.resolved_attachment_count, 2);
  assert.equal(manifest.attachments.available_object_count, 1);
  assert.equal(manifest.attachments.total_available_bytes, bytes.length);
  assert.deepEqual(files[`assets/objects/${hash.slice(0, 2)}/${hash}`], bytes);
  for (const [name, checksum] of Object.entries(manifest.files)) assert.equal(digest(files[name]), checksum.sha256);
  change = true;
  await assert.rejects(exportOfflineConversation("c", options), /changed during export/);
});

test("offline ZIP budgets apply to uncompressed UTF-8 bytes, including the annotation projection", () => {
  const MiB = 1024 * 1024;
  assert.doesNotThrow(() => streams.assertOfflineExportSize(256 * MiB, 16 * MiB));
  assert.throws(() => streams.assertOfflineExportSize(256 * MiB + 1), /256 MiB/);
  assert.throws(() => streams.assertOfflineExportSize(17 * MiB, 16 * MiB + 1), /16 MiB/);
});

test("a stale ID-only file cannot masquerade as an equal-size replacement, even if cache cleanup failed", async () => {
  const f = fixture(), legacy = "https://offline.chat-reader.local/assets/a";
  f.rows.conversations.push({ id: "c" });
  f.rows.attachments.push({ ...attachment("a"), sha256: digest(new Uint8Array(synthetic.length)) });
  f.db.attachments.get = async () => f.rows.attachments[0];
  f.assets.set(legacy, new Uint8Array(synthetic.length));
  f.cache.delete = async () => { throw new Error("synthetic cache unavailable"); };
  await f.run(3, [{ ...attachment("a"), content_path: null }]);
  assert.equal(await f.module.getOfflineAttachmentBytes("a"), null);
  const { sizes } = await f.module.measureOfflineStorage(new AbortController().signal);
  assert.equal(sizes.get("c").files, 0);
  assert.equal(sizes.get("c").missing, 1);
  assert.ok(f.assets.has(legacy));
  f.assets.set(legacy, synthetic);
  assert.deepEqual(await f.module.getOfflineAttachmentBytes("a"), synthetic);
});

test("retiring a large attachment index does not bulk-load occurrences or issue all deletions at once", async () => {
  const f = fixture();
  const total = 15000;
  const hash = digest(synthetic);
  for (let n = 0; n < total; n++) {
    f.rows.attachments.push({ id: String(n), conversation_id: "c", sha256: hash, byte_size: synthetic.length,
      get occurrences() { throw new Error("do not retain occurrences"); } });
  }
  f.db.attachments.toArray = async () => { throw new Error("do not materialize the table"); };
  let calls = 0, active = 0, peak = 0;
  f.cache.delete = async () => {
    peak = Math.max(peak, ++active);
    await Promise.resolve();
    active--; calls++;
    return true;
  };
  await f.run(3);
  assert.equal(calls, total * 2);
  assert.ok(peak > 0 && peak <= 16);
  assert.equal(active, 0);
});

const { OfflineFileWriter } = load("offline-file-writer", {
  "./offline-sha256": sha, "./offline-export-stream": streams,
});

function selectedFile(afterWrite = () => {}) {
  const state = { writes: 0, aborted: false, committed: null };
  let offset = 0, content = new Uint8Array(), busy = false;
  return { state, async createWritable() {
    return {
      async write(value) {
        assert.equal(busy, false);
        busy = true;
        await Promise.resolve();
        if (value.type === "write") offset = value.position;
        const bytes = value.data ?? value;
        if (offset + bytes.length > content.length) {
          const next = new Uint8Array(offset + bytes.length);
          next.set(content);
          content = next;
        }
        content.set(bytes, offset);
        offset += bytes.length;
        busy = false;
        afterWrite(++state.writes);
      },
      async seek(position) { offset = position; },
      async close() { state.committed = content; },
      async abort() { state.aborted = true; },
    };
  } };
}

test("direct offline ZIP patches flushed headers, compresses text and preserves Unicode and original attachments", async () => {
  const file = selectedFile(), writer = new OfflineFileWriter(file, () => {});
  const name = "attachments/中文 😀.bin", bytes = new Uint8Array(1400017).fill(0xaf);
  await writer.text("标题.md", "页面 😀\n".repeat(2000));
  const checksum = await writer.add(name, async sink => {
    for (let i = 0; i < bytes.length; i += 65539) {
      sink.push(bytes.subarray(i, i + 65539));
      await sink.waitForCapacity();
    }
  }, true);
  assert.deepEqual(checksum, { byte_size: bytes.length, sha256: digest(bytes) });
  assert.ok(file.state.writes > 1);
  assert.equal(file.state.committed, null);
  await writer.text("结束.md", "末尾");
  await writer.finish();
  const result = file.state.committed, entries = unzipSync(result);
  assert.equal(strFromU8(entries["标题.md"]), "页面 😀\n".repeat(2000));
  assert.deepEqual(entries[name], bytes);
  assert.equal(strFromU8(entries["结束.md"]), "末尾");
  const opened = await archive.openOfflineArchive(new Blob([result]), 2e6, 2e6, () => {});
  for (const [key, entry] of opened.entries) {
    const body = await opened.body(entry, digest(entries[key]));
    assert.deepEqual(new Uint8Array(await new Response(body).arrayBuffer()), entries[key]);
  }
});

test("direct export checks real file writes, account changes, cancellation and a changed cache before commit", async () => {
  const bytes = new Uint8Array(620001).fill(55);
  const asset = { ...attachment("file"), byte_size: bytes.length, sha256: digest(bytes) };
  const db = { transaction: (_mode, _tables, fn) => fn(), conversations: { get: async () => ({ id: "c", title: "离线" }) },
    messages: { where: () => ({ equals: () => ({ sortBy: async () => [] }) }) },
    attachments: { where: () => ({ equals: () => ({ toArray: async () => [asset] }) }) } };
  for (const fault of ["switch", "cancel", "quota", "change", "success", "picker"]) {
    let epoch = 1, reads = 0;
    const abort = new AbortController();
    const file = selectedFile(() => {
      if (fault === "switch") epoch++;
      if (fault === "cancel") abort.abort();
      if (fault === "quota") throw new Error("disk full");
    });
    const { exportOfflineConversation } = load("offline-export", {
      "./offline-db": { offlineDb: db, getOfflineAttachmentResponse: async () =>
        new Response(++reads === 2 && fault === "change" ? new Uint8Array(bytes.length) : bytes) },
      "./offline-access": { captureOfflineAccess: () => epoch, assertOfflineAccess: current => {
        if (epoch !== current) throw new Error("account changed");
      } },
      "./offline-sha256": sha, "./offline-export-stream": streams, "./offline-continuation": {}, "./annotation-document": {},
    });
    const pending = exportOfflineConversation("c", { format: "context", includeAttachments: true, signal: abort.signal,
      openFile: async check => {
        if (fault === "picker") epoch++;
        return new OfflineFileWriter(file, check);
      } });
    if (fault === "success") {
      assert.equal((await pending).blob, undefined);
      const files = unzipSync(file.state.committed);
      const manifest = JSON.parse(strFromU8(files["manifest.json"]));
      assert.equal(manifest.attachments.total_available_bytes, bytes.length);
      for (const [key, checksum] of Object.entries(manifest.files)) assert.equal(digest(files[key]), checksum.sha256);
    } else {
      await assert.rejects(pending, /account changed|aborted|disk full|changed during export/i);
      assert.equal(file.state.committed, null);
      assert.equal(file.state.aborted, fault !== "picker");
      if (fault === "picker") assert.equal(reads, 0);
    }
  }
});

test("direct file path can exceed the old annotation boundary and rolls the ZIP directory over at 65535 entries", async () => {
  const file = selectedFile(), writer = new OfflineFileWriter(file, () => {});
  await writer.add("annotations.md", async sink => {
    const block = new Uint8Array(65536).fill(65);
    for (let i = 0; i < 257; i++) {
      sink.push(block);
      await sink.waitForCapacity();
    }
  });
  for (let i = 1; i < 65535; i++) await writer.text(`a/${i}`, "", true);
  await assert.rejects(writer.text("a/1", ""), /Duplicate/);
  await writer.finish();
  const opened = await archive.openOfflineArchive(new Blob([file.state.committed]), 18e6, 18e6, () => {});
  assert.equal(opened.entries.size, 65535);
  assert.equal(opened.entries.get("annotations.md").size, 257 * 65536);
  assert.equal(opened.entries.get("a/65534").size, 0);
});
