import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = require("typescript");
const code = ts.transpileModule(readFileSync(new URL("../../apps/web/lib/annotation-sync.ts", import.meta.url), "utf8"),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
class ApiRequestError extends Error {
  constructor(status, code, details) { super("Synthetic failure"); Object.assign(this, { status, code, details }); }
}
const operation = (id, conversation, entity = id) => ({
  operation_id: id, conversation_id: conversation, entity_id: entity, entity_type: "annotation",
  action: "upsert", base_revision: 1, payload: {}, attempts: 0, queued_at: id,
});
function table(rows = []) {
  const data = new Map(rows.map(row => [row.operation_id ?? row.id ?? row.key, row]));
  const query = (predicate = () => true, limit = Infinity) => ({
    equals: value => query(row => row.conversation_id === value),
    filter: next => query(row => predicate(row) && next(row), limit),
    limit: value => query(predicate, value),
    toArray: async () => [...data.values()].filter(predicate).slice(0, limit),
    delete: async () => { for (const [key, row] of data) if (predicate(row)) data.delete(key); },
    modify: async patch => { for (const row of data.values()) if (predicate(row)) Object.assign(row, patch); },
  });
  return { data, orderBy: () => query(), where: () => query(), bulkDelete: async ids => ids.forEach(id => data.delete(id)),
    put: async row => data.set(row.operation_id ?? row.id ?? row.key, row),
    bulkPut: async rows => rows.forEach(row => data.set(row.id, row)),
    update: async (id, patch) => { if (data.has(id)) Object.assign(data.get(id), patch); },
  };
}
function fixture({ failure, snapshotFailure, retire = false, reject, rows, receipt } = {}) {
  const db = { name: "synthetic", outbox: table([operation("1", "A"), operation("2", "B"), operation("3", "B", "2")]),
    annotations: table(), notebooks: table(), searchDocuments: table(), conversations: table(), settings: table(),
    transaction: async (...args) => args.at(-1)() };
  if (rows) db.outbox = table(structuredClone(rows));
  const requests = [], positions = [], snapshots = [];
  let generation = 1;
  const exports = {};
  const mocks = {
    "./api": { ApiRequestError, syncConversationAnnotations: async items => {
      requests.push(items);
      if (retire) { generation++; throw Error("Account retired"); }
      reject?.(items);
      if (items[0].conversation_id === "A" && failure) throw new ApiRequestError(failure);
      const results = items.map(item => ({ ...item, revision: 2, status: "applied" }));
      return { results: receipt ? receipt(results) : results };
    }, getConversationAnnotations: async id => {
      snapshots.push(id);
      if (id === "A" && snapshotFailure) throw new ApiRequestError(snapshotFailure === true ? 503 : snapshotFailure);
      return [];
    }, getConversationNotebook: async id => ({ id: `note-${id}`, conversation_id: id }), getConversationNotebookConflicts: async () => [] },
    "./offline-db": { offlineDb: db, getActiveOfflineStorageContext: () => ({ userId: "synthetic" }),
      clearOfflineAnnotationSearch: async () => {}, syncOfflineAnnotationSearch: async () => {} },
    "./offline-access": { captureOfflineAccess: () => generation, assertOfflineAccess: captured => {
      if (captured !== generation) throw Error("Account retired");
    }, offlineAuthenticationRequired: () => true },
    "./server-session": { canUseServer: () => true },
    "./reading-position-sync": { flushReadingPositionBatch: async () => { positions.push(true); return { synced: 0, conflicts: 0 }; } },
  };
  new Function("exports", "require", "navigator", "window", code)(exports, name => {
    assert.ok(mocks[name], name); return mocks[name];
  }, { onLine: true, locks: { request: async (_key, run) => run() } }, { dispatchEvent() {} });
  return { ...exports, db, requests, positions, snapshots };
}
for (const failure of [404, 503]) test(`${failure}: a rejected conversation cannot reject B or advance its second entity edit`, async () => {
  const f = fixture({ failure });
  const result = await f.flushAnnotationOutbox();
  assert.equal(result.synced, 1);
  assert.deepEqual(f.requests.map(items => items.map(item => item.conversation_id)), [["A"], ["B"]]);
  assert.equal(f.db.outbox.data.get("1").last_error, failure === 404 ? "INVALID" : "NETWORK");
  assert.equal(f.db.outbox.data.has("2"), false);
  assert.equal(f.db.outbox.data.get("3").attempts, 0);
});
test("post-commit snapshot failure retains A's same operation ID while B confirms", async () => {
  const f = fixture({ snapshotFailure: true });
  assert.equal((await f.flushAnnotationOutbox()).synced, 1);
  assert.equal(f.db.outbox.data.get("1").last_error, "NETWORK");
  await f.flushAnnotationOutbox();
  assert.deepEqual(f.requests.filter(items => items[0].conversation_id === "A").map(items => items[0].operation_id), ["1", "1"]);
});
test("authentication failure stops the entire pass, including reading-position writes", async () => {
  const f = fixture({ failure: 401 });
  await f.flushAnnotationOutbox();
  assert.equal(f.requests.length, 1);
  assert.equal(f.positions.length, 0);
  assert.equal(f.db.outbox.data.get("2").attempts, 0);
});
test("account retirement does not write old failures or continue in another namespace", async () => {
  const f = fixture({ retire: true });
  await assert.rejects(f.flushAnnotationOutbox(), /retired/);
  assert.equal(f.db.outbox.data.get("1").attempts, 0);
  assert.equal(f.requests.length, 1);
});
const rows = Array.from({length: 50}, (_, i) => operation(String(i + 1), "A"));
test("one invalid annotation does not strand 49 unrelated edits or submit a descendant", async () => {
  let raised = false;
  const f = fixture({rows: [...rows, operation("51", "A", "38")], reject(items) {
    const index = items.findIndex(item => item.operation_id === "38");
    if (!raised && index >= 0) throw new ApiRequestError(422, "SYNC_CONTENT_INVALID", {operation_index:index});
  }});
  assert.equal((await f.flushAnnotationOutbox()).synced, 49);
  assert.deepEqual(f.requests.map(group => group.length), [50,49]);
  assert.deepEqual(f.snapshots, ["A"]);
  assert.deepEqual([...f.db.outbox.data.keys()], ["38","51"]);
  const blocked = f.db.outbox.data.get("38");
  assert.equal(blocked.last_error, "CONTENT");
  assert.equal(blocked.attempts, 1);
  assert.equal((await f.flushAnnotationOutbox()).synced, 0);
  assert.equal(f.requests.length, 2);
  raised = true;
  await f.db.outbox.update("38",{attempts:0,last_error:null});
  assert.equal((await f.flushAnnotationOutbox()).synced, 1);
  assert.deepEqual(f.requests.at(-1), [f.requests[0][37]]);
  assert.equal(f.db.outbox.data.get("51").attempts, 0);
});
test("an oversized request can be split without refetching the whole conversation per chunk", async () => {
  const f=fixture({rows, reject(items) {
    if (items.length > 13) throw new ApiRequestError(413, "CONTENT_REQUEST_TOO_LARGE");
  }});
  assert.equal((await f.flushAnnotationOutbox()).synced, 50);
  assert.equal(f.requests.length,7);
  assert.deepEqual(f.snapshots,["A"]);
  assert.equal(f.db.outbox.data.size, 0);
});
test("storage pressure is retryable, including after a tail operation releases space", async () => {
  const f=fixture({rows:rows.slice(0,4),reject(items) {
    if (items.some(op=>op.operation_id==="3")) throw new ApiRequestError(409,"ACCOUNT_STORAGE_EXCEEDED");
  }});
  assert.equal((await f.flushAnnotationOutbox()).synced, 3);
  assert.equal(f.db.outbox.data.get("3").last_error,"STORAGE");
  assert.equal(f.db.outbox.data.get("3").attempts,1);
  const sent=f.requests.length;
  assert.equal((await f.flushAnnotationOutbox()).synced,0);
  assert.equal(f.requests.length,sent);
});
test("a denied session stops additional writes and a failed post-commit read never partitions a submission", async () => {
  const denied=fixture({failure:403});
  await denied.flushAnnotationOutbox();
  assert.equal(denied.requests.length,1);
  assert.equal(denied.positions.length,0);
  const snapshot=fixture({rows, snapshotFailure:422});
  await snapshot.flushAnnotationOutbox();
  assert.deepEqual(snapshot.requests.map(call=>call.length),[50]);
  assert.equal(snapshot.db.outbox.data.size,50);
  assert.equal(snapshot.db.outbox.data.get("29").last_error,"NETWORK");
});
test("a widespread rejection has bounded work and cannot exclude later conversations",async()=>{
  const f=fixture({rows:[...rows.slice(0,49),operation("50","B")],reject(items){
    if(items[0].conversation_id==="A") throw new ApiRequestError(422,"SYNC_CONTENT_INVALID",{operation_index:0});
  }});
  assert.equal((await f.flushAnnotationOutbox()).synced,1);
  assert.ok(f.requests.length<=14);
  assert.equal(f.db.outbox.data.size,49);
  assert.equal(f.db.outbox.data.get("49").attempts,0);
});
test("receipts from another split must not acknowledge an unsent edit", async () => {
  const f = fixture({ rows: rows.slice(0, 2), reject(items) {
    if (items.length > 1) throw new ApiRequestError(413, "CONTENT_REQUEST_TOO_LARGE");
  }, receipt([result]) {
    const other = result.operation_id === "1" ? "2" : "1";
    return [{ ...result, operation_id: other, entity_id: other }];
  } });
  assert.equal((await f.flushAnnotationOutbox()).synced, 0);
  assert.deepEqual(f.requests.map(part => part.length), [2, 1]);
  assert.deepEqual(f.snapshots, []);
  assert.equal(f.db.outbox.data.get("1").last_error, "NETWORK");
  assert.equal(f.db.outbox.data.get("2").attempts, 0);
});
test("a later access denial retains the confirmed count but stops the rest of this account", async () => {
  const f = fixture({ rows: [operation("1","A"), operation("2","B"), operation("3","C")], reject(items) {
    if (items[0].conversation_id === "B") throw new ApiRequestError(403);
  } });
  const result = await f.flushAnnotationOutbox();
  assert.equal(result.synced, 1);
  assert.equal(result.authenticationStopped, true);
  assert.deepEqual(f.requests.map(part => part[0].conversation_id), ["A", "B"]);
  assert.equal(f.positions.length, 0);
  assert.equal(f.db.outbox.data.get("2").last_error, "AUTH");
  assert.equal(f.db.outbox.data.get("3").attempts, 0);
});
