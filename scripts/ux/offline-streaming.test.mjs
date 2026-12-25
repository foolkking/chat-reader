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
const streams = load("offline-export-stream", { "./offline-sha256": sha });
const archive = load("offline-archive", { "./offline-sha256": sha });
const deadline = load("request-deadline");
const synthetic = strToU8("Synthetic attachment 数据 😀".repeat(6000));
const path = "assets/objects/synthetic";
const attachment = id => ({ id, conversation_id: "c", content_path: path, byte_size: synthetic.length,
  sha256: digest(synthetic), detected_mime_type: "text/plain", display_name: "file.txt" });
const access = { captureOfflineAccess: () => 1, assertOfflineAccess: () => {} };

function fixture() {
  const assets = new Map(), versions = [], rows = {};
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
  const module = load("offline-db", { dexie: Dexie, "./offline-archive": archive, "./offline-access": access,
    "./offline-write-guard": {}, "./offline-download-progress": {}, "./request-deadline": deadline,
    "./reading-position-sync": {}, "./offline-continuation": { readOfflineContinuation: async () => undefined },
    "./image-display": { validatedImageDisplay: () => null, validatedImageGeometry: () => null },
  }, { navigator: { storage: { estimate: async () => ({ quota: 1e9, usage: 123 }) } }, caches: { open: async () => cache } });
  assert.deepEqual(versions, [1, 2]);
  const db = module.offlineDb;
  for (const name of ["conversations", "messages", "blocks", "headings", "searchDocuments", "attachments", "packages",
    "annotations", "notebooks", "readingPositions", "outbox", "settings"]) {
    rows[name] = [];
    db[name] = {
      where() { return this; }, anyOf() { return this; }, equals() { return this; }, startsWith() { return this; },
      toArray: async () => rows[name], each: async fn => { rows[name].forEach(fn); }, bulkGet: async () => [],
      delete: async () => { rows[name] = []; }, put: async row => { rows[name].push(row); },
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
  return { run, assets, db, module, rows, cache };
}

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
  const fallback = load("offline-archive", { "./offline-sha256": sha }, { DecompressionStream: undefined });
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
