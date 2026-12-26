import { deleteProtectedOfflineStorage, type OfflineStorageContext } from "./offline-db";
import { clearOfflineShellIdentity } from "./offline-shell";

const PREFIX = "chat-reader:pending-signout-cleanup:";
const COMPLETED_PREFIX = "chat-reader:completed-signout-cleanup:";
export const SIGNOUT_CLEANUP_EVENT = "chat-reader:signout-cleanup";
const CLEANUP_COMPLETED_EVENT = "chat-reader:signout-cleanup-completed";
const CLEANUP_FAILED_EVENT = "chat-reader:signout-cleanup-failed";
const INSPECTION_YIELD_EVERY = 32;
type CleanupContext = OfflineStorageContext & { cleanupId: string; previousCompletion?: string | null };
const memory = new Map<string, CleanupContext>();
type CleanupAttempt =
  | { state: "waiting"; flight: Promise<void> }
  | { state: "denied" | "failed"; cleanupId: string };
const attempts = new Map<string, CleanupAttempt>();

type CleanupStorage = { storage: Storage; shared: boolean };
type CleanupInspection = { pending: CleanupContext[]; unreadable: boolean };

function stores(): CleanupStorage[] {
  const result: { storage: Storage; shared: boolean }[] = [];
  for (const name of ["localStorage", "sessionStorage"] as const) {
    try { result.push({ storage: window[name], shared: name === "localStorage" }); } catch { /* Keep the in-memory recovery. */ }
  }
  return result;
}

function markerUserIdFromKey(key: string): string | null {
  if (!key.startsWith(PREFIX)) return null;
  try {
    const userId = decodeURIComponent(key.slice(PREFIX.length));
    return userId && userId.length <= 256 ? userId : null;
  } catch {
    return null;
  }
}

function scanMarkerUserIdsSync(storage: Storage): string[] {
  const userIds = new Set<string>();
  for (let index = storage.length - 1; index >= 0; index -= 1) {
    const userId = markerUserIdFromKey(storage.key(index) ?? "");
    if (userId) userIds.add(userId);
  }
  return [...userIds];
}

function yieldToMainThread(): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, 0));
}

async function scanMarkerUserIdsAsync(storage: Storage): Promise<string[]> {
  const userIds = new Set<string>();
  let scanned = 0;
  for (let index = storage.length - 1; index >= 0; index -= 1) {
    if (scanned > 0 && scanned % INSPECTION_YIELD_EVERY === 0) await yieldToMainThread();
    const userId = markerUserIdFromKey(storage.key(index) ?? "");
    if (userId) userIds.add(userId);
    scanned += 1;
  }
  return [...userIds];
}

export function rememberSignoutCleanup(context: OfflineStorageContext): void {
  if (!context.userId) return;
  const suffix = encodeURIComponent(context.userId);
  let previousCompletion: string | null | undefined;
  try { previousCompletion = localStorage.getItem(COMPLETED_PREFIX + suffix); } catch { /* Inspection will retry. */ }
  const record = { ...context, cleanupId: crypto.randomUUID(), previousCompletion };
  memory.set(context.userId, record);
  for (const { storage } of stores()) {
    try {
      storage.setItem(PREFIX + suffix, JSON.stringify({ legacy: context.usesLegacyStorage, cleanupId: record.cleanupId, previousCompletion }));
      break;
    } catch { /* The other store or memory can still retain recovery. */ }
  }
}

// A fallback has no authority over data downloaded after a subsequent logout.
// Old tabs can miss both storage events while frozen or in the back/forward cache.
function superseded(receipt: string | null, id: string, previous: unknown): boolean {
  // An older browser or a failed read may not have recorded the prior
  // receipt. In that case a different id alone does not prove completion.
  return receipt !== null && (receipt === id || (previous !== undefined && receipt !== previous));
}

function inspectSignoutCleanupsFromKeys(
  available: CleanupStorage[],
  markerUserIds: Map<Storage, string[]>,
  initiallyUnreadable: boolean,
): CleanupInspection {
  let unreadable = initiallyUnreadable;
  const sharedStorage = available.find(({ shared }) => shared)?.storage;
  // An unreadable receipt is different from a confirmed absence. Recording
  // null on a read failure could make an older receipt look like a new one.
  const readReceipt = (userId: string): string | null | undefined => {
    if (!sharedStorage) {
      unreadable = true;
      return undefined;
    }
    try { return sharedStorage.getItem(COMPLETED_PREFIX + encodeURIComponent(userId)); }
    catch { unreadable = true; return undefined; }
  };
  for (const [userId, context] of memory) {
    const receipt = readReceipt(userId);
    if (receipt === undefined) continue;
    if (superseded(receipt, context.cleanupId, context.previousCompletion)) memory.delete(userId);
    else if (context.previousCompletion === undefined) context.previousCompletion = receipt;
  }
  const pending = new Map(memory);
  // Local storage is shared and takes precedence over a tab's fallback copy.
  for (const { storage, shared } of [...available].reverse()) {
    for (const userId of markerUserIds.get(storage) ?? []) {
      const key = PREFIX + encodeURIComponent(userId);
      let raw: string | null;
      try { raw = storage.getItem(key); } catch { unreadable = true; continue; }
      if (raw === null) continue;
      try {
        const value: unknown = JSON.parse(raw);
        if (!value || typeof value !== "object" || !("legacy" in value) || typeof value.legacy !== "boolean" || !("cleanupId" in value) || typeof value.cleanupId !== "string") continue;
        const receipt = readReceipt(userId);
        if (receipt === undefined) continue;
        const prior = "previousCompletion" in value ? value.previousCompletion : undefined;
        const previous = typeof prior === "string" || prior === null ? prior : undefined;
        let activeCopy = false;
        if (!shared && previous === undefined && receipt !== null && receipt !== value.cleanupId && !memory.has(userId)) {
          try { activeCopy = sharedStorage?.getItem("chat-reader:authenticated-offline-user") === userId; }
          catch { unreadable = true; continue; }
        }
        if (!shared && (superseded(receipt, value.cleanupId, previous) || activeCopy)) {
          // Remove only the exact stale tab-local marker, never a shared
          // pending logout or a replacement written during inspection.
          try {
            if (storage.getItem(key) === raw) {
              storage.removeItem(key);
            }
          } catch { /* Still inert. */ }
          continue;
        }
        if (!shared && previous === undefined) {
          // Pin the first readable receipt for older tab-local records. A
          // later pageshow can then identify a missed completion safely.
          try {
            if (storage.getItem(key) === raw) storage.setItem(key, JSON.stringify({ ...value, previousCompletion: receipt }));
          } catch { /* A read-only tab must still show the recovery action. */ }
        }
        if (shared && receipt === value.cleanupId) {
          if (pending.get(userId)?.cleanupId === value.cleanupId) pending.delete(userId);
          continue;
        }
        const namespace = value.legacy ? "legacy" : `user-${Array.from(new TextEncoder().encode(userId), (b) => b.toString(16).padStart(2, "0")).join("")}`;
        // Reconstruct only our own namespace. Stored values can never supply
        // arbitrary database/cache names to a destructive browser operation.
        pending.set(userId, { userId, namespace, usesLegacyStorage: value.legacy, cleanupId: value.cleanupId,
          databaseName: `chat-reader-offline-library${value.legacy ? "" : `--${namespace}`}`,
          assetCacheName: `chat-reader-offline-assets-v1${value.legacy ? "" : `--${namespace}`}` });
      } catch { /* Ignore malformed unrelated storage. */ }
    }
  }
  return { pending: [...pending.values()], unreadable };
}

function inspectSignoutCleanups(): CleanupInspection {
  const available = stores();
  let unreadable = available.length !== 2;
  const markerUserIds = new Map<Storage, string[]>();
  for (const { storage } of available) {
    try { markerUserIds.set(storage, scanMarkerUserIdsSync(storage)); }
    catch { unreadable = true; markerUserIds.set(storage, []); }
  }
  return inspectSignoutCleanupsFromKeys(available, markerUserIds, unreadable);
}

async function inspectSignoutCleanupsAsync(): Promise<CleanupInspection> {
  const available = stores();
  let unreadable = available.length !== 2;
  const markerUserIds = new Map<Storage, string[]>();
  for (const { storage } of available) {
    try { markerUserIds.set(storage, await scanMarkerUserIdsAsync(storage)); }
    catch { unreadable = true; markerUserIds.set(storage, []); }
  }
  return inspectSignoutCleanupsFromKeys(available, markerUserIds, unreadable);
}

export function pendingSignoutCleanups(): CleanupContext[] {
  return inspectSignoutCleanups().pending;
}

export async function readPendingSignoutCleanups(): Promise<CleanupContext[]> {
  return (await inspectSignoutCleanupsAsync()).pending;
}

function statusFromInspection(inspection: CleanupInspection, userId?: string) {
  if (inspection.unreadable) return { status: "unavailable" } as const;
  // An error describes only the exact request that failed in this document.
  // It never supplies an account or storage name for a retry.
  for (const [name, attempt] of attempts) {
    if (attempt.state !== "waiting" && !inspection.pending.some(row =>
      row.databaseName === name && row.cleanupId === attempt.cleanupId)) attempts.delete(name);
  }
  const pending = userId ? inspection.pending.filter(row => row.userId === userId) : inspection.pending;
  if (!pending.length) return { status: "clear" } as const;
  const states = pending.map(row => attempts.get(row.databaseName)?.state);
  // A tab that observed pending cleanup can later recheck its exact receipts.
  // This callback never starts a delete, even if a new account has signed in.
  const receipts = pending.map(({ userId, cleanupId }) => ({ key: COMPLETED_PREFIX + encodeURIComponent(userId!), cleanupId }));
  return {
    status: "pending",
    activity: states.includes("denied") ? "denied" : states.includes("failed") ? "failed"
      : states.includes("waiting") ? "waiting" : "pending",
    confirmed: () => {
      try { return receipts.every(({ key, cleanupId }) => localStorage.getItem(key) === cleanupId); }
      catch { return false; }
    },
  } as const;
}

export function signoutCleanupStatus(userId?: string) {
  return statusFromInspection(inspectSignoutCleanups(), userId);
}

export async function readSignoutCleanupStatus(userId?: string) {
  return statusFromInspection(await inspectSignoutCleanupsAsync(), userId);
}

export function subscribeSignoutCleanup(recheck: () => void): () => void {
  const storageChanged = ({ key }: StorageEvent) => {
    if (key === null || key.startsWith(PREFIX) || key.startsWith(COMPLETED_PREFIX)) recheck();
  };
  const visible = () => { if (document.visibilityState === "visible") recheck(); };
  window.addEventListener("storage", storageChanged);
  window.addEventListener(SIGNOUT_CLEANUP_EVENT, recheck);
  window.addEventListener(CLEANUP_COMPLETED_EVENT, recheck);
  window.addEventListener(CLEANUP_FAILED_EVENT, recheck);
  window.addEventListener("pageshow", recheck);
  window.addEventListener("focus", recheck);
  document.addEventListener("visibilitychange", visible);
  return () => {
    window.removeEventListener("storage", storageChanged);
    window.removeEventListener(SIGNOUT_CLEANUP_EVENT, recheck);
    window.removeEventListener(CLEANUP_COMPLETED_EVENT, recheck);
    window.removeEventListener(CLEANUP_FAILED_EVENT, recheck);
    window.removeEventListener("pageshow", recheck);
    window.removeEventListener("focus", recheck);
    document.removeEventListener("visibilitychange", visible);
  };
}

export class SignoutCleanupPendingError extends Error {
  constructor() { super("Signout cleanup is incomplete."); this.name = "SignoutCleanupPendingError"; }
}

function accessDenied(cause: unknown) {
  return cause instanceof Error && (cause.name === "SecurityError" || cause.name === "NotAllowedError");
}

async function clearOne(context: CleanupContext): Promise<void> {
  const existing = attempts.get(context.databaseName);
  if (existing?.state === "waiting") return existing.flight;
  const work = async () => {
    const { pending, unreadable } = await inspectSignoutCleanupsAsync();
    // Never act on a stale fallback if another tab's completion cannot be read.
    if (unreadable) throw new SignoutCleanupPendingError();
    if (!pending.some((row) => row.userId === context.userId && row.cleanupId === context.cleanupId)) return;
    if (context.usesLegacyStorage && localStorage.getItem("chat-reader:offline-legacy-owner-v1") !== context.userId) {
      throw new SignoutCleanupPendingError();
    }
    const results = await Promise.allSettled([deleteProtectedOfflineStorage(context), clearOfflineShellIdentity(context)]);
    const denied = results.find(result => result.status === "rejected" && accessDenied(result.reason));
    if (denied?.status === "rejected") throw denied.reason;
    if (results.some((result) => result.status === "rejected")) throw new SignoutCleanupPendingError();
    // Revocation may have happened while localStorage itself was unavailable.
    // Remove that account's old lease once storage recovers; never erase B's.
    if (localStorage.getItem("chat-reader:authenticated-offline-user") === context.userId) {
      localStorage.removeItem("chat-reader:authenticated-offline-until");
      localStorage.removeItem("chat-reader:authenticated-offline-user");
    }
    if (localStorage.getItem("chat-reader:offline-active-user-v1") === context.userId) localStorage.removeItem("chat-reader:offline-active-user-v1");
    // A completion token prevents another tab's older in-memory/sessionStorage
    // fallback from re-deleting data after the account signs in again.
    localStorage.setItem(COMPLETED_PREFIX + encodeURIComponent(context.userId!), context.cleanupId);
    for (const { storage } of stores()) {
      try {
        const key = PREFIX + encodeURIComponent(context.userId!);
        if (JSON.parse(storage.getItem(key) ?? "null")?.cleanupId === context.cleanupId) {
          storage.removeItem(key);
        }
      } catch { /* The shared completion token makes stale copies inert. */ }
    }
    if (memory.get(context.userId!)?.cleanupId === context.cleanupId) memory.delete(context.userId!);
  };
  // The caller's three-second deadline does not cancel this work. Notify this
  // document on either late outcome, after retiring the shared flight.
  const flight = (navigator.locks ? navigator.locks.request(`chat-reader:signout-cleanup:${context.databaseName}`, work) : work())
    .then(() => {
      attempts.delete(context.databaseName);
      window.dispatchEvent(new Event(CLEANUP_COMPLETED_EVENT));
    }, (cause: unknown) => {
      attempts.set(context.databaseName, { state: accessDenied(cause) ? "denied" : "failed", cleanupId: context.cleanupId });
      window.dispatchEvent(new Event(CLEANUP_FAILED_EVENT));
      throw cause;
    });
  attempts.set(context.databaseName, { state: "waiting", flight });
  return flight;
}

export async function retrySignoutCleanup(userId?: string): Promise<boolean> {
  const { pending, unreadable } = await inspectSignoutCleanupsAsync();
  if (unreadable) return false;
  const contexts = pending.filter((context) => !userId || context.userId === userId);
  let timer: number | undefined;
  try {
    // A blocked IDB delete can finish later. Its marker stays until completion;
    // the auth boundary refuses to reopen that account while it is pending.
    return await Promise.race([
      Promise.allSettled(contexts.map(clearOne)).then(async (results) => {
        const { pending, unreadable } = await inspectSignoutCleanupsAsync();
        return !unreadable && results.every((result) => result.status === "fulfilled")
          && !pending.some((row) => !userId || row.userId === userId);
      }),
      new Promise<boolean>((resolve) => { timer = window.setTimeout(() => resolve(false), 3_000); }),
    ]);
  } finally { window.clearTimeout(timer); }
}
