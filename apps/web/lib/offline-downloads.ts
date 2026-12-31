import { offlineFailureCanRetry, offlineGenerationFailureCode, offlineFailureNeedsRebuild, offlineFailureIsIndependent, offlineFailurePausesQueue } from "./offline-download-errors";
export { offlineDownloadFailureMessage } from "./offline-download-errors";
import { ApiRequestError, cancelTask, getOfflineCatalog, getTask, queueOfflinePackage } from "./api";
import { liveQuery } from "dexie";
import { assertOfflineAccess, captureOfflineAccess, notifyAuthenticationFailure, authenticationGeneration, AUTH_GENERATION_CHANGED_EVENT, offlineAuthenticationRequired } from "./offline-access";
import { getActiveOfflineStorageContext, importOfflinePackage, inspectOfflineCopyAssets, offlineDb, OfflinePackageImportError, prepareOfflineChanges } from "./offline-db";
import type { OfflineChangeBase } from "./offline-changes";
import type { OfflineSpaceEstimate } from "./offline-archive";
import { planOfflineConversationDownloads, sameOfflineDownloadTargets } from "./offline-download-plan";
import { canUseServer } from "./server-session";
import { offlineConversationResult, offlineGenerationPollDelay, offlineQueueIsPaused } from "./offline-download-progress";
import { withRequestDeadline } from "./request-deadline";
import type { CopySelection } from "./offline-inventory";

export type OfflineAssetMode = "none" | "small" | "all";
export type OfflineDownload = {
  id: string; scope: "conversation" | "project" | "all"; scopeId?: string; label: string; assetMode: OfflineAssetMode;
  state: "queued" | "generating" | "downloading" | "writing" | "completed" | "failed" | "cancelled";
  progress: number; jobId: string | null; packageId: string | null; idempotencyKey: string;
  knownRevisions: Record<string, number>; cancelRequested: boolean; error: string | null;
  createdAt: string; updatedAt: string;
  admissionStarted?: boolean;
  pendingBase?: OfflineChangeBase;
  space?: OfflineSpaceEstimate;
  expectedCopy?: { revision: number; generation: string } | null;
  expectsChanges?: boolean;
  fullRetryIds?: string[];
  attemptRevision?: number;
  serverCancellation?: "pending" | "failed";
  targetConversationIds?: string[];
  conversationIdempotencyKeys?: Record<string, string>;
  currentConversationId?: string;
  currentConversationLabel?: string;
  conversationCursor?: number;
  conversationResults?: Record<string, { state: "completed" | "failed"; error?: string; label?: string; assetMode?: OfflineAssetMode; jobId?: string }>;
  queuePaused?: boolean;
  enqueueOrder?: number;
};
export const OFFLINE_DOWNLOAD_CHANGED_EVENT = "chat-reader:offline-downloads";
const PREFIX = "offline-download:";
const CANCELLATION_PREFIX = "offline-cancellation:";
type PendingCancellation = { download: OfflineDownload; attempts: number; retryAt: number };
const ACTIVE = new Set(["queued", "generating", "downloading", "writing"]);
const controllers = new Map<string, AbortController>();

function serverMatchesLibrary() {
  if (!offlineAuthenticationRequired()) return true;
  const owner = getActiveOfflineStorageContext().userId;
  return Boolean(owner && canUseServer(owner));
}

function requireLibrarySession(access: number) {
  assertOfflineAccess(access);
  if (!serverMatchesLibrary()) throw new DownloadFailure("AUTH");
}

async function readLibraryCatalog(access: number, signal?: AbortSignal) {
  requireLibrarySession(access);
  const catalog = await withRequestDeadline(() => getOfflineCatalog(), signal);
  requireLibrarySession(access);
  return catalog;
}

export async function listOfflineDownloads(db = offlineDb): Promise<OfflineDownload[]> {
  return (await db.settings.where("key").startsWith(PREFIX).toArray()).map((row) => row.value as OfflineDownload)
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt) || (b.enqueueOrder ?? 0) - (a.enqueueOrder ?? 0));
}

export async function usableOfflineRevisions(mode: OfflineAssetMode, ids?: readonly string[],
  remote?: readonly { id: string; revision: number }[]): Promise<Record<string, number>> {
  const access = captureOfflineAccess(), db = offlineDb;
  const revisions: Record<string, number> = {};
  const latest = new Map(remote?.map(row => [row.id, row.revision]));
  const outdated = new Set<string>();
  function remember(local: { id: string; offline_revision: number; offline_asset_mode?: string }) {
    revisions[local.id] = local.offline_revision;
    if (local.offline_asset_mode && latest.has(local.id) && latest.get(local.id) !== local.offline_revision) {
      outdated.add(local.id);
    }
  }
  // Only keep IDs and revisions across cache reads. Conversation rows can
  // contain large continuation files that are irrelevant to download planning.
  const selected = ids && new Set(ids);
  if (ids?.length === 1) {
    const local = await db.conversations.get(ids[0]);
    if (local) remember(local);
  } else if (!selected || selected.size) {
    await db.conversations.each(local => {
      if (!selected || selected.has(local.id)) remember(local);
    });
  }
  for (const id of Object.keys(revisions)) {
    assertOfflineAccess(access);
    // An outdated copy will be admitted regardless of asset state. Hash its
    // files once when preparing that request, not during selection as well.
    if (outdated.has(id)) continue;
    const assets = await inspectOfflineCopyAssets(id, mode, true);
    if (!assets.metadataKnown || assets.missing) delete revisions[id];
  }
  assertOfflineAccess(access);
  return revisions;
}

/** Only the explicit selection is eligible. A missing local copy must never
 * turn an update into a new download, even while a confirmation is open. */
export async function reviewCopySelection(selection: CopySelection[], mode: OfflineAssetMode) {
  const access = captureOfflineAccess(), db = offlineDb;
  const catalog = await readLibraryCatalog(access);
  assertOfflineAccess(access);
  const online = new Map(catalog.conversations.map(row => [row.id, row]));
  const unique = Array.from(new Map(selection.map(row => [row.id, row])).values());
  const copies = await db.conversations.bulkGet(unique.map(item => item.id));
  const targets = [];
  let unavailable = 0;
  for (const [index, item] of unique.entries()) {
    const local = copies[index], remote = online.get(item.id);
    if ((local?.downloaded_at ?? null) !== item.downloadedAt || (local?.offline_revision ?? null) !== item.revision) {
      throw new Error("OFFLINE_TARGET_SCOPE_CHANGED");
    }
    if (!remote) { unavailable++; continue; }
    if (local && local.offline_revision === remote.revision) {
      const assets = await inspectOfflineCopyAssets(item.id, mode, true);
      if (assets.metadataKnown && !assets.missing) continue;
    }
    targets.push({ item, remote });
  }
  assertOfflineAccess(access);
  return { access, selection: unique, targets, unavailable, mode };
}

export async function enqueueCopySelection(review: Awaited<ReturnType<typeof reviewCopySelection>>) {
  assertOfflineAccess(review.access);
  const db = offlineDb;
  const fresh = await reviewCopySelection(review.selection, review.mode);
  if (!fresh.targets.length || !sameOfflineDownloadTargets(review.targets.map(row => row.item.id), fresh.targets.map(row => row.item.id))
    || fresh.targets.some(({ remote }, i) => remote.revision !== review.targets[i].remote.revision
      || remote.estimated_bytes !== review.targets[i].remote.estimated_bytes)) {
    throw new Error("OFFLINE_TARGET_SCOPE_CHANGED");
  }
  const queued = await db.transaction("rw", [db.settings, db.conversations], async () => {
    assertOfflineAccess(review.access);
    const jobs = await listOfflineDownloads(db);
    const occupied = new Set<string>();
    for (const job of jobs) {
      if (!ACTIVE.has(job.state) && !(job.state === "failed" && (job.queuePaused || ["NETWORK", "DOWNLOAD"].includes(job.error ?? "")))) continue;
      if (!job.targetConversationIds && job.scope !== "conversation") throw new Error("OFFLINE_SELECTION_BUSY");
      for (const id of job.targetConversationIds ?? [job.scopeId!]) occupied.add(id);
    }
    let order = jobs.reduce((max, job) => Math.max(max, job.enqueueOrder ?? 0), 0);
    const now = new Date().toISOString();
    const copies = await db.conversations.bulkGet(fresh.targets.map(row => row.item.id));
    const entries = fresh.targets.map(({ item, remote }, index) => {
      if (occupied.has(item.id)) throw new Error("OFFLINE_SELECTION_BUSY");
      if ((copies[index]?.downloaded_at ?? null) !== item.downloadedAt || (copies[index]?.offline_revision ?? null) !== item.revision) {
        throw new Error("OFFLINE_TARGET_SCOPE_CHANGED");
      }
      // One durable receipt per conversation keeps every retry bounded to
      // that conversation. Commit the complete admission in one transaction.
      const value: OfflineDownload = {
        scope: "conversation", scopeId: item.id, label: remote.display_title, assetMode: review.mode,
        id: crypto.randomUUID(), idempotencyKey: crypto.randomUUID(), enqueueOrder: ++order,
        state: "queued", progress: 0, jobId: null, packageId: null, cancelRequested: false, error: null,
        // A missing file may require a fresh package even at the same revision.
        knownRevisions: {},
        targetConversationIds: [item.id], conversationIdempotencyKeys: { [item.id]: crypto.randomUUID() },
        conversationCursor: 0, createdAt: now, updatedAt: now,
      };
      return { key: PREFIX + value.id, value };
    });
    await db.settings.bulkPut(entries);
    return entries.map(entry => entry.value.id);
  });
  changed();
  return queued;
}

export async function enqueueOfflineDownload(input: { scope: OfflineDownload["scope"]; scopeId?: string; assetMode: OfflineAssetMode }, expectedTargetIds?: readonly string[]): Promise<OfflineDownload> {
  const access = captureOfflineAccess(), db = offlineDb;
  const existingForScope = (item: OfflineDownload) => (ACTIVE.has(item.state)
    || item.state === "failed" && (item.queuePaused || ["NETWORK", "DOWNLOAD"].includes(item.error ?? "")))
    && !item.cancelRequested && item.scope === input.scope && item.scopeId === input.scopeId && item.assetMode === input.assetMode;
  if (!serverMatchesLibrary()) {
    // A paused receipt remains readable during reauthentication. Never load a
    // different account's catalog or take this click as consent to resume.
    const existing = (await listOfflineDownloads(db)).find(existingForScope);
    assertOfflineAccess(access);
    if (existing) return existing;
    throw new DownloadFailure("AUTH");
  }
  const catalog = await readLibraryCatalog(access);
  assertOfflineAccess(access);
  const knownRevisions = await usableOfflineRevisions(input.assetMode, catalogScopeConversationIds(catalog, input.scope, input.scopeId), catalog.conversations);
  assertOfflineAccess(access);
  const targetConversationIds = planOfflineConversationDownloads(catalog, input.scope, input.scopeId, knownRevisions);
  if (expectedTargetIds && !sameOfflineDownloadTargets(expectedTargetIds, targetConversationIds)) {
    throw new Error("OFFLINE_TARGET_SCOPE_CHANGED");
  }
  const label = input.scope === "conversation" ? catalog.conversations.find((item) => item.id === input.scopeId)?.display_title
    : input.scope === "project" ? catalog.projects.find((item) => item.id === input.scopeId)?.name : "";
  const result = await db.transaction("rw", db.settings, async () => {
    const records = await listOfflineDownloads(db);
    const existing = records.find(existingForScope);
    if (existing) {
      if (existing.state === "failed") {
        if (existing.targetConversationIds === undefined) {
          return partitionLegacyDownload(db, existing, targetConversationIds, knownRevisions);
        }
        // Enqueue is not consent to resume a paused queue (including auto-refresh).
        return existing;
      }
      return existing;
    }
    const now = new Date().toISOString();
    const record: OfflineDownload = { ...input, label: label ?? "", id: crypto.randomUUID(), idempotencyKey: crypto.randomUUID(),
      enqueueOrder: records.reduce((max, item) => Math.max(max, item.enqueueOrder ?? 0), 0) + 1,
      state: "queued", progress: 0, jobId: null, packageId: null, knownRevisions, cancelRequested: false, error: null,
      targetConversationIds, conversationIdempotencyKeys: Object.fromEntries(targetConversationIds.map(id => [id, crypto.randomUUID()])),
      conversationCursor: 0, createdAt: now, updatedAt: now };
    await db.settings.put({ key: PREFIX + record.id, value: record });
    return record;
  });
  changed();
  return result;
}

export async function inspectOfflineDownloadRetryScope(id: string): Promise<{
  targetConversationIds: string[];
  previousTargetCount: number;
  currentScopeCount: number;
  unavailableCount: number;
  newlyIncludedCount: number;
}> {
  const access = captureOfflineAccess(), db = offlineDb;
  const record = (await db.settings.get(PREFIX + id))?.value as OfflineDownload | undefined;
  if (!record || record.error !== "UNAVAILABLE_TARGET" || record.targetConversationIds === undefined) {
    throw new Error("OFFLINE_RETRY_REVIEW_UNAVAILABLE");
  }
  const catalog = await readLibraryCatalog(access);
  assertOfflineAccess(access);
  const currentScopeIds = catalogScopeConversationIds(catalog, record.scope, record.scopeId);
  const knownRevisions = await usableOfflineRevisions(record.assetMode, currentScopeIds, catalog.conversations);
  assertOfflineAccess(access);
  const originalIds = new Set(record.targetConversationIds);
  const targetConversationIds = planOfflineConversationDownloads(catalog, record.scope, record.scopeId, knownRevisions);
  return {
    targetConversationIds,
    previousTargetCount: record.targetConversationIds.length,
    currentScopeCount: currentScopeIds.length,
    unavailableCount: record.targetConversationIds.filter(conversationId => !currentScopeIds.includes(conversationId)).length,
    newlyIncludedCount: currentScopeIds.filter(conversationId => !originalIds.has(conversationId)).length,
  };
}

export async function retryOfflineDownloadWithReview(
  id: string,
  confirmScope: (review: Awaited<ReturnType<typeof inspectOfflineDownloadRetryScope>>) => Promise<boolean>,
): Promise<void> {
  const access = captureOfflineAccess();
  const record = (await offlineDb.settings.get(PREFIX + id))?.value as OfflineDownload | undefined;
  assertOfflineAccess(access);
  if (record?.error !== "UNAVAILABLE_TARGET") {
    await retryOfflineDownload(id);
    return;
  }
  const review = await inspectOfflineDownloadRetryScope(id);
  assertOfflineAccess(access);
  // There is nothing to authorize: do not ask for a confirmation that can
  // only fail, and do not reset the previous batch or its usable copies.
  if (!review.targetConversationIds.length) throw new Error("OFFLINE_TARGET_SCOPE_EMPTY");
  if (!await confirmScope(review)) return;
  assertOfflineAccess(access);
  await retryOfflineDownload(id, { confirmedTargetIds: review.targetConversationIds });
}

export async function cancelOfflineDownload(id: string, expectedAttemptRevision?: number): Promise<void> {
  const access = captureOfflineAccess(), db = offlineDb;
  await db.transaction("rw", db.settings, async () => {
    assertOfflineAccess(access);
    const record = (await db.settings.get(PREFIX + id))?.value as OfflineDownload | undefined;
    if (expectedAttemptRevision !== undefined && (!record || (record.attemptRevision ?? 0) !== expectedAttemptRevision
      || record.state !== "failed" || !record.queuePaused)) throw new Error("OFFLINE_RETRY_STATE_CHANGED");
    if (record && ACTIVE.has(record.state)) await patch(db, id, { cancelRequested: true });
    else if (record?.state === "failed" && record.queuePaused) {
      const remote = Boolean(record.jobId || record.admissionStarted);
      if (remote) await db.settings.put({ key: CANCELLATION_PREFIX + record.idempotencyKey,
        value: { download: record, attempts: 0, retryAt: 0 } satisfies PendingCancellation });
      await patch(db, id, { state: "cancelled", cancelRequested: true, queuePaused: false, pendingBase: undefined,
        serverCancellation: record.serverCancellation === "failed" ? "failed" : remote ? "pending" : record.serverCancellation });
    }
  });
  controllers.get(id)?.abort();
  changed();
}

export async function retryOfflineDownload(
  id: string,
  options: { confirmedTargetIds?: string[]; assetMode?: OfflineAssetMode; expectedAttemptRevision?: number } = {},
): Promise<void> {
  const access = captureOfflineAccess(), db = offlineDb, record = (await db.settings.get(PREFIX + id))?.value as OfflineDownload | undefined;
  const needsTargetReview = record?.error === "UNAVAILABLE_TARGET";
  if (options.expectedAttemptRevision !== undefined && (record?.attemptRevision ?? 0) !== options.expectedAttemptRevision) {
    throw new Error("OFFLINE_RETRY_STATE_CHANGED");
  }
  if (options.expectedAttemptRevision !== undefined && (!record || !["failed", "cancelled"].includes(record.state))) {
    throw new Error("OFFLINE_RETRY_STATE_CHANGED");
  }
  const reducedAssets = record && options.assetMode !== undefined
    && ["none", "small", "all"].includes(options.assetMode)
    && ["none", "small", "all"].indexOf(options.assetMode) < ["none", "small", "all"].indexOf(record.assetMode);
  if (!record || !["failed", "cancelled"].includes(record.state)
    || record.targetConversationIds !== undefined && !offlineFailureCanRetry(record.error) && !needsTargetReview && !reducedAssets) return;
  if (options.assetMode !== undefined && !reducedAssets) throw new Error("OFFLINE_ASSET_POLICY_UNCHANGED");
  const legacy = record.targetConversationIds === undefined;
  if (needsTargetReview && !options.confirmedTargetIds) return;
  const catalog = legacy || needsTargetReview ? await readLibraryCatalog(access) : undefined;
  const rebuild = legacy || needsTargetReview || record.state === "cancelled" || offlineFailureNeedsRebuild(record.error) || reducedAssets;
  const assetMode = options.assetMode ?? record.assetMode;
  assertOfflineAccess(access);
  const members = catalog ? catalogScopeConversationIds(catalog, record.scope, record.scopeId) : record.targetConversationIds;
  const knownRevisions = rebuild ? await usableOfflineRevisions(assetMode, members, catalog?.conversations) : record.knownRevisions;
  assertOfflineAccess(access);
  const targetConversationIds = needsTargetReview && catalog
    ? planOfflineConversationDownloads(catalog, record.scope, record.scopeId, knownRevisions)
    : record.targetConversationIds ?? [];
  if (needsTargetReview && targetConversationIds.length === 0) {
    throw new Error("OFFLINE_TARGET_SCOPE_EMPTY");
  }
  const conversationIdempotencyKeys = rebuild
    ? Object.fromEntries(targetConversationIds.map(conversationId => [conversationId, crypto.randomUUID()]))
    : record.conversationIdempotencyKeys;
  const conversationResults: NonNullable<OfflineDownload["conversationResults"]> = rebuild ? {} : { ...record.conversationResults };
  const fullRetryIds = new Set(record.fullRetryIds ?? []);
  if (rebuild && !needsTargetReview) (record.targetConversationIds ?? []).forEach((conversationId, index) => {
    const result = offlineConversationResult(record, conversationId, index);
    if (result?.error === "OFFLINE_BASE_CHANGED") {
      fullRetryIds.add(conversationId);
      delete knownRevisions[conversationId];
    }
    if (result?.state === "completed") conversationResults[conversationId] = result;
    // An unchanged capacity retry would be futile. Other failed children can
    // retry while this one remains visibly unresolved.
    else if (result?.error === "CAPACITY" && !reducedAssets) conversationResults[conversationId] = result;
  });
  await db.transaction("rw", db.settings, async () => {
    assertOfflineAccess(access);
    const current = (await db.settings.get(PREFIX + id))?.value as OfflineDownload | undefined;
    if (!current || !["failed", "cancelled"].includes(current.state) || current.idempotencyKey !== record.idempotencyKey || (current.attemptRevision ?? 0) !== (record.attemptRevision ?? 0)) {
      if (options.expectedAttemptRevision !== undefined) throw new Error("OFFLINE_RETRY_STATE_CHANGED");
      return;
    }
    if (catalog && current.targetConversationIds === undefined) {
      await partitionLegacyDownload(db, current,
        planOfflineConversationDownloads(catalog, current.scope, current.scopeId, knownRevisions), knownRevisions);
      return;
    }
    if (needsTargetReview) {
      const latestPlan = planOfflineConversationDownloads(
        catalog!,
        current.scope,
        current.scopeId,
        knownRevisions,
      );
      if (JSON.stringify(latestPlan) !== JSON.stringify(options.confirmedTargetIds)) {
        throw new Error("OFFLINE_TARGET_SCOPE_CHANGED");
      }
    }
    if (reducedAssets && (current.jobId || current.admissionStarted)) {
      // A policy change must not orphan a possibly admitted old request.
      await db.settings.put({ key: CANCELLATION_PREFIX + current.idempotencyKey,
        value: { download: current, attempts: 0, retryAt: 0 } satisfies PendingCancellation });
    }
    await patch(db, id, { state: "queued", progress: 0, error: null, space: undefined, cancelRequested: false, queuePaused: false,
      assetMode, conversationResults, attemptRevision: (current.attemptRevision ?? 0) + 1,
      ...(reducedAssets && (current.jobId || current.admissionStarted) ? { serverCancellation: "pending" as const } : {}),
      ...(rebuild ? { jobId: null, packageId: null, admissionStarted: false, currentConversationId: undefined, currentConversationLabel: undefined,
        pendingBase: undefined, expectedCopy: undefined, expectsChanges: false, fullRetryIds: [...fullRetryIds],
        idempotencyKey: crypto.randomUUID(), conversationIdempotencyKeys, knownRevisions,
        targetConversationIds, conversationCursor: 0 } : {}) });
  });
  changed();
}

/** One browser writer per account. The API uses the existing single worker. */
export async function resumeOfflineDownloads(signal: AbortSignal): Promise<void> {
  const access = captureOfflineAccess(), db = offlineDb;
  const work = async () => {
    assertOfflineAccess(access);
    signal.throwIfAborted();
    const records = await listOfflineDownloads(db);
    // Cancellation must not wait for a connection or another queued download.
    const record = records.find((item) => ACTIVE.has(item.state) && item.cancelRequested)
      ?? (!offlineQueueIsPaused(records) && navigator.onLine && serverMatchesLibrary() ? records.reverse().find((item) => ACTIVE.has(item.state)) : undefined);
    if (record) await runDownload(db, record, access, signal);
  };
  if (navigator.locks) await navigator.locks.request(`chat-reader:downloads:${db.name}`, { ifAvailable: true }, async (lock) => { if (lock) await work(); });
  else await work();
}

/** Remote acknowledgements cannot delay local cancellation or cleanup. */
export async function resumeOfflineServerCancellations(signal: AbortSignal): Promise<void> {
  if (!navigator.onLine || signal.aborted || !serverMatchesLibrary()) return;
  const access = captureOfflineAccess(), db = offlineDb;
  const cancel = () => resumeServerCancellation(db, access, signal);
  if (navigator.locks) await navigator.locks.request(`chat-reader:download-cancellations:${db.name}`, { ifAvailable: true }, async lock => { if (lock) await cancel(); });
  else await cancel();
}

export async function retryOfflineCancellation(id: string): Promise<void> {
  const db = offlineDb;
  await db.transaction("rw", db.settings, async () => {
    const record = (await db.settings.get(PREFIX + id))?.value as OfflineDownload | undefined;
    if (!record) return;
    const rows = await db.settings.where("key").startsWith(CANCELLATION_PREFIX).filter(row => (row.value as PendingCancellation).download.id === id).toArray();
    if (!rows.length) return;
    await db.settings.bulkPut(rows.map(row => ({ key: row.key, value: { ...(row.value as PendingCancellation), attempts: 0, retryAt: 0 } })));
    await patch(db, id, { serverCancellation: "pending" });
  });
}

async function runDownload(db: typeof offlineDb, initial: OfflineDownload, access: number, parentSignal: AbortSignal) {
  const controller = new AbortController();
  const signal = AbortSignal.any([controller.signal, parentSignal]);
  const retire = () => controller.abort();
  window.addEventListener(AUTH_GENERATION_CHANGED_EVENT, retire);
  controllers.set(initial.id, controller);
  const cancellation = liveQuery(() => db.settings.get(PREFIX + initial.id)).subscribe({ next: (row) => {
    if ((row?.value as OfflineDownload | undefined)?.cancelRequested) controller.abort();
  }, error: () => controller.abort() });
  let record = initial;
  const check = async () => {
    assertOfflineAccess(access);
    record = (await db.settings.get(PREFIX + record.id))?.value as OfflineDownload;
    if (record.cancelRequested) controller.abort();
    signal.throwIfAborted();
  };
  try {
    await check();
    if (record.targetConversationIds === undefined) {
      if (record.packageId && await db.packages.get(record.packageId)) {
        await patch(db, record.id, { state: "completed", progress: 100 });
        return;
      }
      const catalog = await readLibraryCatalog(access, signal);
      assertOfflineAccess(access);
      const knownRevisions = await usableOfflineRevisions(record.assetMode, catalogScopeConversationIds(catalog, record.scope, record.scopeId), catalog.conversations);
      await check();
      record = await db.transaction("rw", db.settings, async () => {
        const current = (await db.settings.get(PREFIX + record.id))?.value as OfflineDownload;
        if (current.cancelRequested) throw new DOMException("Cancelled", "AbortError");
        return partitionLegacyDownload(db, current,
          planOfflineConversationDownloads(catalog, current.scope, current.scopeId, knownRevisions), knownRevisions);
      });
    }
    if (record.targetConversationIds) {
      const targetConversationIds = record.targetConversationIds;
      const catalog = await readLibraryCatalog(access, signal);
      await check();
      const catalogById = new Map(catalog.conversations.map(conversation => [conversation.id, conversation]));
      const total = targetConversationIds.length;
      const savedCursor = record.conversationCursor ?? 0;
      let cursor = Number.isSafeInteger(savedCursor) ? Math.max(0, Math.min(savedCursor, total)) : 0;
      while (cursor < total) {
        await check();
        const conversationId = targetConversationIds[cursor];
        const catalogConversation = catalogById.get(conversationId);
        if (record.conversationResults?.[conversationId]) {
          cursor += 1;
          record = await patch(db, record.id, { conversationCursor: cursor, progress: Math.floor(cursor / Math.max(total, 1) * 100) });
          continue;
        }
        try {
          if (!catalogConversation) throw new DownloadFailure("UNAVAILABLE_TARGET");
          // Chromium may have committed Dexie just before the queue's cursor
          // write was interrupted. Only the currently installed receipt counts.
          const installed = record.currentConversationId === conversationId && record.packageId
            ? await db.conversations.get(conversationId) : undefined;
          const received = Boolean(installed && record.packageId === installed.offline_package_id);
          if (received || (!record.currentConversationId && record.knownRevisions[conversationId] === catalogConversation.revision)) {
            cursor += 1;
            record = await patch(db, record.id, {
              conversationResults: { ...record.conversationResults, [conversationId]: {
                state: "completed", label: catalogConversation.display_title, assetMode: record.assetMode,
              } },
              conversationCursor: cursor,
              progress: Math.floor(cursor / Math.max(total, 1) * 100),
              ...(record.currentConversationId === conversationId
              ? { jobId: null, packageId: null, currentConversationId: undefined, currentConversationLabel: undefined, admissionStarted: false,
                pendingBase: undefined, expectedCopy: undefined, expectsChanges: false }
                : {}),
            });
            continue;
          }

          if (record.currentConversationId && record.currentConversationId !== conversationId) {
            throw new OfflinePackageImportError("STORAGE_WRITE", "Offline download continuation did not match its pending conversation.");
          }
          const childIdempotencyKey = record.conversationIdempotencyKeys?.[conversationId];
          if (!childIdempotencyKey) {
            throw new OfflinePackageImportError("STORAGE_WRITE", "Offline download continuation is missing its retry receipt.");
          }
          if (!record.currentConversationId) {
            const local = await db.conversations.get(conversationId);
            const pendingBase = local?.offline_asset_mode && !record.fullRetryIds?.includes(conversationId)
              ? await prepareOfflineChanges(conversationId, record.assetMode, signal) : undefined;
            await check();
            record = await patch(db, record.id, { currentConversationId: conversationId, currentConversationLabel: catalogConversation.display_title,
              expectedCopy: local ? { revision: local.offline_revision, generation: local.offline_generation ?? local.downloaded_at } : null,
              admissionStarted: true, pendingBase, expectsChanges: Boolean(pendingBase) });
          }
          if (!record.jobId) {
            let queued: Awaited<ReturnType<typeof queueOfflinePackage>>;
            try {
              queued = await queueOfflinePackage({
                scope: "conversation",
                conversation_id: conversationId,
                include_assets: record.assetMode,
                ...(record.pendingBase ? { change_base: record.pendingBase } : {}),
                known_revisions: record.knownRevisions[conversationId] === undefined
                  ? {}
                  : { [conversationId]: record.knownRevisions[conversationId] },
              }, childIdempotencyKey, requestSignal(signal, access));
            } catch (error) {
              if (record.pendingBase && error instanceof ApiRequestError && [409, 413, 422].includes(error.status)) {
                throw new DownloadFailure("OFFLINE_BASE_CHANGED");
              }
              if (error instanceof ApiRequestError && [403, 404].includes(error.status)) {
                throw new DownloadFailure("UNAVAILABLE_TARGET");
              }
              throw error;
            }
            assertOfflineAccess(access);
            record = await patch(db, record.id, {
              jobId: queued.job_id,
              packageId: queued.package_id,
              pendingBase: undefined,
              state: "generating",
            });
          }

          let processingStartedAt: number | undefined;
          while (true) {
            await check();
            const task = await getTask(record.jobId!, requestSignal(signal, access));
            await check();
            if (task.status === "processing" && processingStartedAt === undefined) {
              processingStartedAt = performance.now();
            }
            if (task.status === "cancelled") {
              await patch(db, record.id, { state: "cancelled" });
              return;
            }
            if (task.status === "failed") throw new DownloadFailure(offlineGenerationFailureCode(task.error_message));
            const partProgress = task.status === "committed" ? 0.95 : Math.min(0.9, Math.max(0, task.progress / 100 * 0.9));
            const overallProgress = Math.min(99, Math.floor((cursor + partProgress) / Math.max(total, 1) * 100));
            if (task.status === "committed") {
              const packageId = String(task.result.package_id ?? record.packageId);
              record = await patch(db, record.id, { packageId, state: "downloading", progress: overallProgress });
              requireLibrarySession(access);
              const generation = authenticationGeneration();
              const response = await withRequestDeadline(headerSignal => fetch(`/api/offline/packages/${encodeURIComponent(packageId)}/download`, {
                credentials: "same-origin", cache: "no-store", signal: AbortSignal.any([signal, headerSignal]),
              }), signal, 30_000);
              try {
                if (response.status === 401) notifyAuthenticationFailure(generation);
                if (!response.ok) throw new DownloadFailure(artifactHttpFailure(response.status));
                await check();
                requireLibrarySession(access);
                await importOfflinePackage(packageId, response, {
                  signal,
                  expectedConversationId: conversationId,
                  minimumRevision: catalogConversation.revision,
                  expectedHash: typeof task.result.sha256 === "string" ? task.result.sha256 : undefined,
                  expectedCopy: record.expectedCopy,
                  expectedChange: record.expectsChanges
                    ? { sha256: String(task.result.sha256 ?? ""), assetMode: record.assetMode } : undefined,
                  onWriting: async () => {
                    const writingProgress = Math.min(99, Math.floor((cursor + 0.98) / Math.max(total, 1) * 100));
                    record = await patch(db, record.id, { state: "writing", progress: writingProgress });
                  },
                });
              } finally {
                // Header/quota rejection must stop the body before yielding to a
                // sibling. Never retain a large unread response in the background.
                if (!response.body?.locked) void response.body?.cancel().catch(() => undefined);
              }
              const importedConversation = await db.conversations.get(conversationId);
              if (!importedConversation) throw new OfflinePackageImportError("STORAGE_WRITE", "Committed offline conversation is unavailable.");
              const knownRevisions = { ...record.knownRevisions, [conversationId]: importedConversation.offline_revision };
              cursor += 1;
              record = await patch(db, record.id, {
                knownRevisions,
                conversationResults: { ...record.conversationResults, [conversationId]: {
                  state: "completed", label: catalogConversation.display_title, assetMode: record.assetMode, jobId: record.jobId ?? undefined,
                } },
                conversationCursor: cursor,
                jobId: null,
                packageId: null,
                currentConversationId: undefined,
                currentConversationLabel: undefined,
                pendingBase: undefined, expectedCopy: undefined, expectsChanges: false,
                admissionStarted: false,
                state: "downloading",
                progress: Math.floor(cursor / Math.max(total, 1) * 100),
              });
              break;
            }
            if (record.state !== "generating" || record.progress !== overallProgress) {
              record = await patch(db, record.id, { state: "generating", progress: overallProgress });
            }
            await pause(signal, offlineGenerationPollDelay(task.status,
              processingStartedAt === undefined ? undefined : performance.now() - processingStartedAt));
          }
        } catch (error) {
          // No incomplete package is published. Only a bounded, independently
          // failed child may yield to its siblings; retain the reason and keep
          // the final batch unresolved until explicit recovery succeeds.
          await check();
          const code = downloadFailureCode(error);
          if (!offlineFailureIsIndependent(code)) throw error;
          cursor += 1;
          record = await patch(db, record.id, {
            conversationResults: { ...record.conversationResults, [conversationId]: {
              state: "failed", error: code, label: catalogConversation?.display_title, assetMode: record.assetMode, jobId: record.jobId ?? undefined,
            } },
            conversationCursor: cursor, jobId: null, packageId: null, currentConversationId: undefined, currentConversationLabel: undefined,
            pendingBase: undefined, expectedCopy: undefined, expectsChanges: false,
            admissionStarted: false, state: "downloading", progress: Math.floor(cursor / Math.max(total, 1) * 100),
          });
        }
      }
      await finishDownload(db, record);
      return;
    }
  } catch (error) {
    assertOfflineAccess(access);
    record = (await db.settings.get(PREFIX + record.id))?.value as OfflineDownload;
    const partitionedComplete = record.targetConversationIds !== undefined
      && (record.conversationCursor ?? 0) >= record.targetConversationIds.length;
    if (partitionedComplete || record.targetConversationIds === undefined && record.packageId && await db.packages.get(record.packageId)) {
      await finishDownload(db, record);
    }
    else if (record.cancelRequested) {
      // We still hold the browser writer lock: no import can publish after
      // this terminal state. Keep remote intent separate so a user retry cannot
      // erase an older job's cancellation, including a lost admission receipt.
      await db.transaction("rw", db.settings, async () => {
        const remote = Boolean(record.jobId || record.admissionStarted);
        if (remote) await db.settings.put({ key: CANCELLATION_PREFIX + record.idempotencyKey, value: { download: record, attempts: 0, retryAt: 0 } satisfies PendingCancellation });
        await patch(db, record.id, { state: "cancelled", error: null, pendingBase: undefined,
          serverCancellation: record.serverCancellation === "failed" ? "failed" : remote ? "pending" : record.serverCancellation });
      });
    } else if (parentSignal.aborted) {
      return; // Navigation/network loss retains resumable state.
    } else {
      const code = downloadFailureCode(error);
      await patch(db, record.id, { state: "failed", error: code, queuePaused: offlineFailurePausesQueue(code),
        space: error instanceof OfflinePackageImportError && code === "QUOTA" ? error.space : undefined });
    }
  } finally {
    window.removeEventListener(AUTH_GENERATION_CHANGED_EVENT, retire);
    cancellation.unsubscribe();
    controllers.delete(initial.id);
    changed();
  }
}

async function finishDownload(db: typeof offlineDb, record: OfflineDownload) {
  const failures = Object.values(record.conversationResults ?? {}).filter(result => result.state === "failed");
  const codes = new Set(failures.map(result => result.error ?? "GENERATION"));
  await patch(db, record.id, { state: failures.length ? "failed" : "completed", progress: 100,
    error: codes.size > 1 ? "PARTIAL" : codes.values().next().value ?? null, queuePaused: false });
}

function artifactHttpFailure(status: number): string {
  if (status === 401) return "AUTH";
  if (status === 403) return "UNAVAILABLE_TARGET";
  if (status === 404 || status === 410) return "EXPIRED_ARTIFACT";
  if (status === 429 || status === 503) return "SERVER_BUSY";
  return "NETWORK";
}

function downloadFailureCode(error: unknown): string {
  if (error instanceof DownloadFailure || error instanceof OfflinePackageImportError) return error.code;
  if (error instanceof ApiRequestError) return artifactHttpFailure(error.status);
  return "NETWORK";
}

async function partitionLegacyDownload(
  db: typeof offlineDb,
  record: OfflineDownload,
  targetConversationIds: string[],
  knownRevisions: Record<string, number>,
): Promise<OfflineDownload> {
  const remote = Boolean(record.jobId || record.admissionStarted);
  if (remote) {
    await db.settings.put({
      key: CANCELLATION_PREFIX + record.idempotencyKey,
      value: { download: record, attempts: 0, retryAt: 0 } satisfies PendingCancellation,
    });
  }
  return patch(db, record.id, {
    state: "queued", progress: 0, error: null, cancelRequested: false, queuePaused: false, conversationResults: undefined,
    attemptRevision: (record.attemptRevision ?? 0) + 1,
    idempotencyKey: crypto.randomUUID(), knownRevisions, targetConversationIds,
    conversationIdempotencyKeys: Object.fromEntries(targetConversationIds.map(id => [id, crypto.randomUUID()])),
    conversationCursor: 0, currentConversationId: undefined, currentConversationLabel: undefined,
    jobId: null, packageId: null, admissionStarted: false,
    serverCancellation: record.serverCancellation === "failed" ? "failed" : remote ? "pending" : record.serverCancellation,
  });
}

function catalogScopeConversationIds(
  catalog: Awaited<ReturnType<typeof getOfflineCatalog>>,
  scope: OfflineDownload["scope"],
  scopeId: string | undefined,
): string[] {
  if (scope === "conversation") {
    return scopeId && catalog.conversations.some(conversation => conversation.id === scopeId) ? [scopeId] : [];
  }
  if (scope === "project") {
    const selected = new Set(catalog.projects.find(project => project.id === scopeId)?.conversation_ids ?? []);
    return catalog.conversations.filter(conversation => selected.has(conversation.id)).map(conversation => conversation.id);
  }
  return catalog.conversations.map(conversation => conversation.id);
}

function packageInput(record: OfflineDownload) {
  return { scope: record.scope, conversation_id: record.scope === "conversation" ? record.scopeId : undefined,
    project_id: record.scope === "project" ? record.scopeId : undefined, include_assets: record.assetMode, known_revisions: record.knownRevisions };
}

function activePackageAdmission(record: OfflineDownload): { input: Parameters<typeof queueOfflinePackage>[0]; idempotencyKey: string } {
  const conversationId = record.currentConversationId;
  const childKey = conversationId ? record.conversationIdempotencyKeys?.[conversationId] : undefined;
  if (!conversationId || !childKey) return { input: packageInput(record), idempotencyKey: record.idempotencyKey };
  return {
    input: {
      scope: "conversation",
      conversation_id: conversationId,
      project_id: undefined,
      include_assets: record.assetMode,
      ...(record.pendingBase ? { change_base: record.pendingBase } : {}),
      known_revisions: record.knownRevisions[conversationId] === undefined
        ? {}
        : { [conversationId]: record.knownRevisions[conversationId] },
    },
    idempotencyKey: childKey,
  };
}

function requestSignal(signal: AbortSignal, access: number) {
  requireLibrarySession(access);
  return AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
}

async function resumeServerCancellation(db: typeof offlineDb, access: number, signal: AbortSignal) {
  const row = await db.settings.where("key").startsWith(CANCELLATION_PREFIX)
    .filter((item) => { const value = item.value as PendingCancellation; return value.attempts < 5 && value.retryAt <= Date.now(); }).first();
  if (!row) return;
  const pending = row.value as PendingCancellation;
  try {
    assertOfflineAccess(access);
    // Reuse the original admission key, never the key of a later retry.
    if (!pending.download.jobId) {
      const admission = activePackageAdmission(pending.download);
      const queued = await queueOfflinePackage(admission.input, admission.idempotencyKey, requestSignal(signal, access));
      assertOfflineAccess(access);
      pending.download.jobId = queued.job_id;
      pending.download.pendingBase = undefined;
      await db.settings.put({ key: row.key, value: pending });
    }
    await cancelTask(pending.download.jobId, requestSignal(signal, access));
    assertOfflineAccess(access);
    await acknowledge();
  } catch (error) {
    assertOfflineAccess(access);
    if (signal.aborted || !serverMatchesLibrary()) return;
    if (error instanceof ApiRequestError && error.status === 404) { await acknowledge(); return; }
    if (error instanceof ApiRequestError && error.status === 409 && pending.download.jobId) {
      // A job may have finished before the cancellation arrived. Only a fresh
      // terminal read confirms there is no server work left to stop; a generic
      // conflict or failed lookup must retain the cancellation intent.
      try {
        const task = await getTask(pending.download.jobId, requestSignal(signal, access));
        assertOfflineAccess(access);
        if (["committed", "failed", "cancelled"].includes(task.status)) { await acknowledge(); return; }
      } catch {
        assertOfflineAccess(access);
        if (signal.aborted) return;
      }
    }
    pending.attempts += 1;
    pending.retryAt = Date.now() + Math.min(60_000, 2_000 * 2 ** (pending.attempts - 1));
    await db.transaction("rw", db.settings, async () => {
      await db.settings.put({ key: row.key, value: pending });
      await updateDownload();
    });
  }
  async function updateDownload() {
    const latest = (await db.settings.get(PREFIX + pending.download.id))?.value as OfflineDownload | undefined;
    if (!latest) return;
    // A retry keeps the same local row but has a new admission key. Reflect
    // remaining old cancellation intents without altering the new attempt.
    const remaining = await db.settings.where("key").startsWith(CANCELLATION_PREFIX)
      .filter(row => (row.value as PendingCancellation).download.id === latest.id).toArray();
    const serverCancellation = remaining.some(row => (row.value as PendingCancellation).attempts >= 5) ? "failed" : remaining.length ? "pending" : undefined;
    await patch(db, latest.id, { serverCancellation });
  }
  async function acknowledge() {
    await db.transaction("rw", db.settings, async () => { await db.settings.delete(row!.key); await updateDownload(); });
  }
}


async function patch(db: typeof offlineDb, id: string, changes: Partial<OfflineDownload>): Promise<OfflineDownload> {
  return db.transaction("rw", db.settings, async () => {
    const old = (await db.settings.get(PREFIX + id))?.value as OfflineDownload;
    if (!old) throw new Error("Download record unavailable.");
    const record = { ...old, ...changes, updatedAt: new Date().toISOString() };
    await db.settings.put({ key: PREFIX + id, value: record });
    changed();
    return record;
  });
}
function changed() { window.dispatchEvent(new Event(OFFLINE_DOWNLOAD_CHANGED_EVENT)); }

// The negative-matrix browser suite drives the same persistent queue and
// admission path as the UI; this seam is absent from normal production builds.
if (typeof window !== "undefined" && process.env.NEXT_PUBLIC_PWA_NEGATIVE_TESTS === "1") {
  if (window.__chatReaderPwaNegativeTest) {
    Object.assign(window.__chatReaderPwaNegativeTest, {
      enqueueOfflineDownload,
      retryOfflineDownload,
      resumeOfflineDownloads,
    });
  }
}

function pause(signal: AbortSignal, delayMs = 1_000): Promise<void> {
  return new Promise((resolve, reject) => {
    const abort = () => { clearTimeout(timer); reject(new DOMException("Paused", "AbortError")); };
    const timer = setTimeout(() => { signal.removeEventListener("abort", abort); resolve(); }, delayMs);
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) abort();
  });
}
class DownloadFailure extends Error { constructor(readonly code: string) { super(code); } }
