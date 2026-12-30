import { ApiRequestError, getConversationAnnotations, getConversationNotebook, getConversationNotebookConflicts, syncConversationAnnotations } from "./api";
import { assertOfflineAccess, captureOfflineAccess } from "./offline-access";
import { clearOfflineAnnotationSearch, offlineDb, getActiveOfflineStorageContext, syncOfflineAnnotationSearch, type OfflineOutboxRecord } from "./offline-db";
import type { AnnotationRead, AnnotationSyncResponse, NotebookRead } from "./types";
import { flushReadingPositionBatch } from "./reading-position-sync";
import { canUseServer } from "./server-session";
import { offlineAuthenticationRequired } from "./offline-access";

export const OFFLINE_SYNC_CHANGED_EVENT = "chat-reader:sync-changed";
export const OFFLINE_SYNC_MAX_ATTEMPTS = 5;
const BATCH_SIZE = 50;
// One bad item can be identified by bisection without letting a queue of
// rejected edits consume all the time available to the other conversations.
const MAX_EXTRA_REQUESTS = 2 * Math.ceil(Math.log2(BATCH_SIZE));
type SyncResult = { synced: number; conflicts: number; retryAt?: number; authenticationStopped?: boolean };
const running = new WeakMap<typeof offlineDb, Map<string, Promise<SyncResult>>>();
const tails = new WeakMap<typeof offlineDb, Promise<unknown>>();

function normalizeConversationIds(conversationIds?: readonly string[]): string[] | undefined {
  if (conversationIds === undefined) return undefined;
  return [...new Set(conversationIds)].sort();
}

export function flushAnnotationOutbox(conversationIds?: readonly string[]): Promise<SyncResult> {
  if (!navigator.onLine) return Promise.resolve({ synced: 0, conflicts: 0 });
  if (offlineAuthenticationRequired() && !canUseServer(getActiveOfflineStorageContext().userId)) return Promise.resolve({ synced: 0, conflicts: 0 });
  const db = offlineDb;
  const scope = normalizeConversationIds(conversationIds);
  const scopeKey = scope?.join(",") ?? "*";
  const scopedRunning = running.get(db) ?? new Map<string, Promise<SyncResult>>();
  running.set(db, scopedRunning);
  const existing = scopedRunning.get(scopeKey);
  if (existing) return existing;
  const access = captureOfflineAccess();
  const work = async () => {
    assertOfflineAccess(access);
    let annotations: SyncResult = { synced: 0, conflicts: 0 }, failed = false;
    try { annotations = await flushBatch(db, access, scope); } catch (error) {
      assertOfflineAccess(access);
      // Authentication is account-wide: do not keep issuing writes for other
      // entities/positions after the session was rejected.
      if (isAccessFailure(error)) return { ...annotations, authenticationStopped: true };
      failed = true;
    }
    if (annotations.authenticationStopped) return annotations;
    const positions = await flushReadingPositionBatch(db, access, scope);
    const nextRetry = Math.min(annotations.retryAt ?? Infinity, positions.retryAt ?? Infinity, failed ? Date.now() + 2_000 : Infinity);
    const retryAt = Number.isFinite(nextRetry) ? nextRetry : undefined;
    return { synced: annotations.synced + positions.synced, conflicts: annotations.conflicts + positions.conflicts, retryAt };
  };
  const previous = tails.get(db) ?? Promise.resolve();
  const promise = previous.catch(() => undefined).then(async () => navigator.locks
    ? await navigator.locks.request(`chat-reader:sync:${db.name}`, work)
    : work());
  tails.set(db, promise);
  scopedRunning.set(scopeKey, promise);
  void promise.finally(() => {
    if (scopedRunning.get(scopeKey) === promise) scopedRunning.delete(scopeKey);
    if (!scopedRunning.size) running.delete(db);
    if (tails.get(db) === promise) tails.delete(db);
  }).catch(() => undefined);
  return promise;
}

async function flushBatch(db: typeof offlineDb, access: number, conversationIds?: readonly string[]): Promise<SyncResult> {
  const seen = new Set<string>();
  const scope = conversationIds ? new Set(conversationIds) : undefined;
  // Only the first operation for each entity may advance. A conflict/failure
  // pauses its descendants instead of creating a new conflict for each edit.
  const operations = await db.outbox.orderBy("queued_at").filter((item) => {
    if (item.entity_type === "reading_position") return false;
    if (scope && !scope.has(item.conversation_id)) return false;
    const key = entityKey(item);
    if (seen.has(key)) return false;
    seen.add(key);
    return (!item.last_error || item.last_error === "NETWORK")
      && item.attempts < OFFLINE_SYNC_MAX_ATTEMPTS;
  }).limit(BATCH_SIZE).toArray();
  if (!operations.length) return { synced: 0, conflicts: 0 };
  const groups = new Map<string, OfflineOutboxRecord[]>();
  for (const operation of operations) {
    const batch = groups.get(operation.conversation_id) ?? [];
    batch.push(operation);
    groups.set(operation.conversation_id, batch);
  }
  const total: SyncResult = { synced: 0, conflicts: 0 };
  const budget = { remaining: MAX_EXTRA_REQUESTS };
  for (const batch of groups.values()) {
    assertOfflineAccess(access);
    try {
      const result = await flushConversationBatch(db, access, batch, budget);
      total.synced += result.synced;
      total.conflicts += result.conflicts;
      if (result.retryAt) total.retryAt = result.retryAt;
    } catch (error) {
      assertOfflineAccess(access);
      if (isAccessFailure(error)) {
        // Preserve receipts already confirmed before the account-wide stop.
        total.authenticationStopped = true;
        return total;
      }
      // Failed operations retain their identity. A different conversation can
      // still confirm its own receipt and authoritative snapshot this pass.
      total.retryAt = Date.now() + 2_000;
    }
  }
  return total;
}

function isAccessFailure(error: unknown) {
  return error instanceof ApiRequestError && (error.status === 401 || error.status === 403);
}

async function recordFailure(db: typeof offlineDb, access: number, operations: OfflineOutboxRecord[], code: string) {
  assertOfflineAccess(access);
  await db.transaction("rw", db.outbox, async () => {
    assertOfflineAccess(access);
    for (const item of operations) await db.outbox.update(item.operation_id, { attempts: item.attempts + 1, last_error: code });
  });
  assertOfflineAccess(access);
  window.dispatchEvent(code === "NETWORK" ? new CustomEvent(OFFLINE_SYNC_CHANGED_EVENT, { detail: "outbox-retry" })
    : new Event(OFFLINE_SYNC_CHANGED_EVENT));
}

function validateReceipt(part: OfflineOutboxRecord[], reply: AnnotationSyncResponse) {
  const unconfirmed = new Map(part.map(item => [item.operation_id, item]));
  if (!Array.isArray(reply.results) || reply.results.length !== part.length) throw new Error("Incomplete synchronization receipt.");
  for (const result of reply.results) {
    const sent = unconfirmed.get(result.operation_id);
    if (!sent || sent.entity_type !== result.entity_type
      || (sent.entity_type === "annotation" && sent.entity_id !== result.entity_id)
      || !["applied", "duplicate", "conflict"].includes(result.status)
      || !Number.isInteger(result.revision) || result.revision < 1) throw new Error("Invalid synchronization receipt.");
    unconfirmed.delete(result.operation_id);
  }
}

async function flushConversationBatch(db: typeof offlineDb, access: number, batch: OfflineOutboxRecord[], budget: { remaining: number }): Promise<SyncResult> {
  const queue = [batch];
  const operations: OfflineOutboxRecord[] = [];
  const response: AnnotationSyncResponse = { results: [] };
  while (queue.length) {
    if (queue[0] !== batch) {
      if (!budget.remaining) break;
      budget.remaining--;
    }
    const part = queue.shift()!;
    assertOfflineAccess(access);
    try {
      const reply = await syncConversationAnnotations(part.map((item) => ({
        operation_id: item.operation_id, entity_type: item.entity_type as "annotation" | "notebook", entity_id: item.entity_id,
        conversation_id: item.conversation_id, action: item.action, base_revision: item.base_revision, payload: item.payload,
      })));
      assertOfflineAccess(access);
      // A response must match this POST, even if other parts will be sent later.
      validateReceipt(part, reply);
      operations.push(...part);
      response.results.push(...reply.results);
    } catch (error) {
      assertOfflineAccess(access);
      const failure = error instanceof ApiRequestError ? error : null;
      const index = failure?.details?.operation_index;
      if (failure?.status === 422 && failure.code === "SYNC_CONTENT_INVALID" && typeof index === "number"
          && Number.isInteger(index) && index >= 0 && index < part.length) {
        await recordFailure(db, access, [part[index]], "CONTENT");
        if (part.length > 1) queue.unshift(part.filter((_, i) => i !== index));
        continue;
      }
      // Partition only a rejected POST. After a lost response or a failed
      // snapshot read the server may already have committed the original IDs.
      const storage = failure?.status === 409 && failure.code === "ACCOUNT_STORAGE_EXCEEDED";
      if (storage || failure?.status === 413 || failure?.status === 422) {
        if (part.length > 1) {
          const mid = Math.ceil(part.length / 2);
          queue.unshift(part.slice(0, mid), part.slice(mid));
        } else {
          await recordFailure(db, access, part, storage ? "STORAGE" : failure?.status === 413 ? "REQUEST_SIZE" : "INVALID");
        }
        continue;
      }
      // A 409 without an applied receipt has no conflict copy to review.
      // Only a verified receipt below can put an edit behind a conflict marker.
      const code = isAccessFailure(error) ? "AUTH"
        : failure?.code === "STORAGE_POLICY_CHANGED" ? "NETWORK"
        : failure && failure.status >= 400 && failure.status < 500 && ![408, 429].includes(failure.status) ? "INVALID" : "NETWORK";
      await recordFailure(db, access, part, code);
      throw error;
    }
  }
  const retryAt = queue.length || !operations.length ? Date.now() + 2_000 : undefined;
  if (!operations.length) return { synced: 0, conflicts: 0, retryAt };
  try {
    assertOfflineAccess(access);
    const byId = new Map(operations.map((item) => [item.operation_id, item]));
    const snapshots: Array<{ conversationId: string; annotations: AnnotationRead[]; notebook: NotebookRead; conflicts: NotebookRead[] }> = [];
    for (const conversationId of new Set(operations.map((item) => item.conversation_id))) {
      const [annotations, notebook, conflicts] = await Promise.all([
        getConversationAnnotations(conversationId), getConversationNotebook(conversationId), getConversationNotebookConflicts(conversationId),
      ]);
      assertOfflineAccess(access);
      snapshots.push({ conversationId, annotations, notebook, conflicts });
    }
    // Fetch before acknowledging: a failed snapshot fetch leaves retryable
    // operation IDs. Receipts make retry safe after the server already committed.
    await db.transaction("rw", [db.outbox, db.annotations, db.notebooks, db.searchDocuments, db.conversations, db.settings], async () => {
      assertOfflineAccess(access);
      await db.outbox.bulkDelete([...byId.keys()]);
      for (const result of response.results) {
        const sent = byId.get(result.operation_id)!;
        if (result.status === "conflict" || result.conflict_copy_id) {
          const key = entityKey(sent);
          await db.settings.put({ key: `sync-conflict:${key}`, value: { ...result, conversation_id: sent.conversation_id, local_entity_id: sent.entity_id, local_action: sent.action, local_payload: sent.payload } });
          await db.outbox.where("conversation_id").equals(sent.conversation_id).filter((item) => entityKey(item) === key).modify({ last_error: "CONFLICT" });
        }
      }
      for (const snapshot of snapshots) {
        const pending = await db.outbox.where("conversation_id").equals(snapshot.conversationId).toArray();
        const pendingAnnotations = new Set(pending.filter((item) => item.entity_type === "annotation").map((item) => item.entity_id));
        const localAnnotations = await db.annotations.where("conversation_id").equals(snapshot.conversationId).toArray();
        const annotations = [
          ...snapshot.annotations.filter((item) => !pendingAnnotations.has(item.id)),
          ...localAnnotations.filter((item) => pendingAnnotations.has(item.id)),
        ];
        await db.annotations.where("conversation_id").equals(snapshot.conversationId).delete();
        await db.annotations.bulkPut(annotations);
        await clearOfflineAnnotationSearch(snapshot.conversationId, db);
        for (const annotation of annotations) await syncOfflineAnnotationSearch(annotation, db);
        // A new edit queued during either fetch remains the current local note.
        if (!pending.some((item) => item.entity_type === "notebook")) {
          await db.notebooks.where("conversation_id").equals(snapshot.conversationId).delete();
          await db.notebooks.put(snapshot.notebook);
        }
        await db.notebooks.bulkPut(snapshot.conflicts);
      }
    });
    assertOfflineAccess(access);
    window.dispatchEvent(new Event(OFFLINE_SYNC_CHANGED_EVENT));
    return { synced: byId.size, conflicts: response.results.filter((item) => item.status === "conflict" || item.conflict_copy_id).length, retryAt };
  } catch (error) {
    await recordFailure(db, access, operations, isAccessFailure(error) ? "AUTH" : "NETWORK");
    throw error;
  }
}

function entityKey(item: OfflineOutboxRecord): string {
  return `${item.entity_type}:${item.entity_type === "notebook" ? item.conversation_id : item.entity_id}`;
}
