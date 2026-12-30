"use client";

import { liveQuery } from "dexie";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, RefreshCw } from "lucide-react";
import { getOfflineCatalog } from "../lib/api";
import { offlineLeaseExpiresAt } from "../lib/auth-client";
import { clearOfflineAttachmentCache, inspectOfflineCopyAssets, offlineDb, OfflinePendingChangesError, OfflineDownloadInProgressError, removeOfflineConversations, type OfflineConversationRecord, type OfflineOutboxRecord } from "../lib/offline-db";
import { cancelOfflineDownload, enqueueOfflineDownload, listOfflineDownloads, offlineDownloadFailureMessage, retryOfflineCancellation, retryOfflineDownloadWithReview, type OfflineAssetMode, type OfflineDownload } from "../lib/offline-downloads";
import { offlineDownloadBlocksCleanup, offlineDownloadSummary, offlineQueueIsPaused } from "../lib/offline-download-progress";
import { OfflineDownloadRecovery } from "./offline-download-recovery";
import { assertOfflineAccess, captureOfflineAccess } from "../lib/offline-access";
import { usePreferences } from "./preferences-provider";
import { useInteractionDialog } from "./interaction-dialog-provider";
import { OfflineConflictReview } from "./offline-conflict-review";
import { exportOfflinePending, readOfflinePending, type OfflinePendingSnapshot } from "../lib/offline-pending";
import type { NotebookDraft } from "../lib/notebook-drafts";
import type { SavedContinuationDraft } from "../lib/continuation-drafts";
import { PendingChangesPanel } from "./pending-changes-panel";
import { PreferenceSyncStatus } from "./preference-sync-status";
import { ReadingPositionSyncStatus } from "./reading-position-sync-status";
import type { OfflineDownloadTarget } from "../lib/types";
import { useOfflineDownloadRequest } from "./use-offline-download-request";
import { OfflineChecklistsPanel } from "../features/offline/offline-checklists-panel";

type Copy = { conversation: OfflineConversationRecord; assets: Awaited<ReturnType<typeof inspectOfflineCopyAssets>> };
type Conflict = { key: string; conversationId: string };
type LocalReadSection = "copies" | "downloads" | "pending" | "drafts" | "conflicts" | "failures";
type LocalReadResult<T> = { section: LocalReadSection; ok: true; value: T } | { section: LocalReadSection; ok: false; error: unknown };
type LocalReadState = { scope: string; failed: LocalReadSection[]; error: "assets" | null };

async function readLocalSection<T>(section: LocalReadSection, read: () => Promise<T> | T): Promise<LocalReadResult<T>> {
  try { return { section, ok: true, value: await read() }; }
  catch (error) { return { section, ok: false, error }; }
}

function successfulLocalRead<T>(section: LocalReadSection, value: T): LocalReadResult<T> {
  return { section, ok: true, value };
}

function downloadNeedsAttention(item: OfflineDownload): boolean {
  return item.state === "failed" || item.state === "cancelled" || item.state === "completed" && item.serverCancellation === "failed";
}

function matchesTarget(item: OfflineDownload, target: OfflineDownloadTarget | null | undefined): boolean {
  if (!target) return false;
  // A child server task can belong to an all/project local batch, including
  // after that child's old receipt was replaced by an explicit retry. This
  // resolves navigation only; it never changes scope or starts another job.
  if (target.scope === "conversation" && target.conversation_id && item.targetConversationIds?.includes(target.conversation_id)) return true;
  if (item.scope !== target.scope || item.assetMode !== target.include_assets) return false;
  return target.scope === "all" || item.scopeId === (target.scope === "conversation" ? target.conversation_id : target.project_id);
}

function outboxConflictKey(item: OfflineOutboxRecord) {
  const id = item.entity_type === "annotation" ? item.entity_id : item.conversation_id;
  return `sync-conflict:${item.entity_type}:${id}`;
}

function offlineOutboxFailureMessage(code: string | null, zh: boolean): string {
  if (code === "CONFLICT") return zh ? "上次同步未确认，修改仍保存在本机。请重试同步。" : "The previous sync was not confirmed. Your edit is saved locally. Retry sync.";
  if (code === "STORAGE") return zh ? "账户空间不足，修改已留在本机。释放空间或提高容量后重试同步。" : "Account storage is full. Your edit is saved locally. Free space or raise the quota, then retry sync.";
  if (code === "CONTENT") return zh ? "这项修改未通过检查，仍保存在本机。请核对批注或笔记内容及当前上限，再重试同步。" : "This edit was rejected and is still on this device. Check the annotation or note and its current limits, then retry sync.";
  if (code === "REQUEST_SIZE") return zh ? "单项修改超过请求大小上限，仍保存在本机。请联系管理员核对上限后重试同步。" : "This edit exceeds the request size limit. It remains on this device. Ask the administrator to check the limit, then retry sync.";
  if (code === "AUTH") return zh ? "账户授权未确认；本机修改仍保留，请重新确认账户后重试。" : "Account authorization was not confirmed. Local changes are retained; confirm the account and retry.";
  if (code === "INVALID") return zh ? "服务器拒绝了这项修改；请打开对应内容核对后再重试。" : "The server rejected this change. Open the related content, review it, and retry.";
  if (code === "NETWORK") return zh ? "暂时无法连接服务器；本机修改仍保留，联网后可以重试。" : "The server is temporarily unreachable. Local changes are retained and can be retried when online.";
  return zh ? "同步未完成；本机修改仍保留，请打开对应内容核对后重试。" : "Sync did not finish. Local changes are retained; open the related content, review it, and retry.";
}

// Intent: a reader prepares reliable copies and resolves a specific failed
// operation. Quiet ledger rows retain the reading-workbench hierarchy. Existing
// paper/graphite/sea-green tokens, bordered sections, application font, 4px grid.
export function OfflineSyncCenter({ onDirtyChange, initialConflictKey, initialJobId, initialTarget }: { onDirtyChange?: (dirty: boolean) => void; initialConflictKey?: string; initialJobId?: string; initialTarget?: OfflineDownloadTarget | null }) {
  const { resolvedLocale, preferenceSync } = usePreferences(), { confirm } = useInteractionDialog();
  const preferenceCount = Object.keys(preferenceSync?.changes ?? {}).length;
  const zh = resolvedLocale === "zh-CN";
  const [tab, setTab] = useState<"copies" | "pending" | "failures">(initialConflictKey ? "failures" : "copies");
  const [online, setOnline] = useState(navigator.onLine);
  const [mode, setMode] = useState<OfflineAssetMode>(initialTarget?.include_assets ?? "none");
  const rootRef = useRef<HTMLElement>(null);
  const entryNavigation = useRef(Boolean(initialJobId));
  const entryFocus = useRef<{ id: string; owner: Element | null } | null>(null);
  const actionFocus = useRef<{ id: string; owner: HTMLElement } | null>(null);
  const [entryResolved, setEntryResolved] = useState(!initialJobId);
  const [entryDownloadId, setEntryDownloadId] = useState<string | null>(null);
  const [copies, setCopies] = useState<Copy[]>([]);
  const [downloads, setDownloads] = useState<OfflineDownload[]>([]);
  const [retainedCopies, setRetainedCopies] = useState<Record<string, boolean>>({});
  const [pending, setPending] = useState<OfflineOutboxRecord[]>([]);
  const [pendingCount, setPendingCount] = useState(0);
  const [drafts, setDrafts] = useState<Array<{ key: string; value: NotebookDraft }>>([]), [draftCount, setDraftCount] = useState(0);
  const [contextDrafts, setContextDrafts] = useState<SavedContinuationDraft[]>([]), [contextDraftCount, setContextDraftCount] = useState(0);
  const [conflicts, setConflicts] = useState<Conflict[]>([]);
  const [syncFailures, setSyncFailures] = useState<OfflineOutboxRecord[]>([]), [syncFailureCount, setSyncFailureCount] = useState(0);
  const [page, setPage] = useState(0), [total, setTotal] = useState(0);
  const [busy, setBusy] = useState(false), [loading, setLoading] = useState(true), [error, setError] = useState("");
  const readScope = `${tab}:${page}:${mode}`;
  const [localRead, setLocalRead] = useState<LocalReadState | null>(null);
  const localScopeMatches = localRead?.scope === readScope;
  const readSectionReady = (section: LocalReadSection) => localScopeMatches && !localRead?.failed.includes(section);
  const localReadError = localScopeMatches ? localRead?.error ?? (localRead?.failed.length ? "storage" : null) : null;
  const localLoading = loading || localRead?.scope !== readScope;
  const [refresh, setRefresh] = useState(0);
  const [selectedConflict, setSelectedConflict] = useState<string | null>(initialConflictKey ?? null);
  const [cleanup, setCleanup] = useState<{ conversationId: string; attachmentsOnly: boolean; snapshot: OfflinePendingSnapshot } | null>(null);
  const catalog = useQuery({ queryKey: ["offline-catalog"], queryFn: getOfflineCatalog, enabled: online, retry: 1 });
  const [project, setProject] = useState("");
  const activeDownload = offlineDownloadBlocksCleanup(downloads);
  const queuePaused = offlineQueueIsPaused(downloads);

  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    window.addEventListener("online", update); window.addEventListener("offline", update);
    return () => { window.removeEventListener("online", update); window.removeEventListener("offline", update); };
  }, []);
  useEffect(() => {
    // Conflict/cleanup subviews own their reads. Resume the parent ledger on
    // return; global download and sync managers are independent of this view.
    if (selectedConflict || cleanup) return;
    let active = true, inspection = 0;
    let inspectionRunning = false;
    let pendingInspection: (() => Promise<void>) | null = null;
    const drainInspections = async () => {
      if (inspectionRunning) return;
      inspectionRunning = true;
      try {
        while (active && pendingInspection) {
          const work: () => Promise<void> = pendingInspection;
          pendingInspection = null;
          await work();
        }
      } finally { inspectionRunning = false; }
    };
    const focusBeforeLookup = document.activeElement;
    setLoading(true);
    // Shared ledger fields will be republished below. A prior scope's marker
    // cannot survive that read and later make those fields look like its own.
    setLocalRead((previous) => previous?.scope === readScope ? previous : null);
    const subscription = liveQuery(async () => {
      const db = offlineDb;
      const markers = tab !== "copies"
        ? readLocalSection("conflicts", () => db.settings.where("key").startsWith("sync-conflict:").toArray())
        : Promise.resolve(successfulLocalRead("conflicts", []));
      // Do not let hidden ledgers block this tab or subscribe it to unrelated
      // writes. An initial-job entry still owns its task card on every tab.
      const [copyRead, downloadRead, pendingRead, conflictRead, failureRead, draftRead] = await Promise.all([
        tab === "copies"
          ? readLocalSection("copies", async () => ({
            count: await db.conversations.count(),
            rows: await db.conversations.orderBy("downloaded_at").reverse().offset(page * 20).limit(20).toArray(),
          }))
          : Promise.resolve(successfulLocalRead("copies", { count: 0, rows: [] })),
        tab !== "pending" || initialJobId
          ? readLocalSection("downloads", async () => {
            const tasks = await listOfflineDownloads(db);
            // Inspect only the displayed failure page through existing indexes. A copy
            // from an unrelated conversation must not imply this download is readable.
            const failurePage = tab === "failures" ? tasks.filter(downloadNeedsAttention).slice(page * 20, page * 20 + 20) : [];
            const anyCopy = failurePage.some((item) => item.scope === "all") ? await db.conversations.toCollection().limit(1).count() > 0 : false;
            const retained = await Promise.all(failurePage
              .map(async item => [item.id, item.scope === "all" ? anyCopy : Boolean(item.scopeId)
                && await db.conversations.where(item.scope === "project" ? "project_id" : "id").equals(item.scopeId!).limit(1).count() > 0] as const));
            return { tasks, retained: Object.fromEntries(retained) };
          })
          : Promise.resolve(successfulLocalRead("downloads", { tasks: [], retained: {} })),
        tab === "pending"
          ? readLocalSection("pending", async () => ({
            operations: await db.outbox.orderBy("queued_at").offset(page * 20).limit(20).toArray(),
            operationCount: await db.outbox.count(),
          }))
          : Promise.resolve(successfulLocalRead("pending", { operations: [], operationCount: 0 })),
        markers,
        tab === "failures"
          ? readLocalSection("failures", async () => {
            const read = await markers;
            const keys = read.ok ? new Set(read.value.map(row => row.key)) : null;
            const failed = () => db.outbox.filter(item => Boolean(item.last_error) &&
              (item.last_error !== "CONFLICT" || (keys !== null && !keys.has(outboxConflictKey(item)))));
            return { failedRows: await failed().offset(page * 20).limit(20).toArray(), failedCount: await failed().count() };
          })
          : Promise.resolve(successfulLocalRead("failures", { failedRows: [], failedCount: 0 })),
        tab === "pending"
          ? readLocalSection("drafts", async () => ({
            draftRows: await db.settings.where("key").startsWith("notebook-draft:").offset(page * 20).limit(20).toArray(),
            draftsTotal: await db.settings.where("key").startsWith("notebook-draft:").count(),
            contextRows: await db.settings.where("key").startsWith("continuation-draft:").offset(page * 20).limit(20).toArray(),
            contextTotal: await db.settings.where("key").startsWith("continuation-draft:").count(),
          }))
          : Promise.resolve(successfulLocalRead("drafts", { draftRows: [], draftsTotal: 0, contextRows: [], contextTotal: 0 })),
      ]);
      return { copyRead, downloadRead, pendingRead, conflictRead, failureRead, draftRead };
    }).subscribe({ next: (data) => {
      if (!active) return;
      const currentInspection = ++inspection;
      // Retire a queued page even when this newer emission exits for task
      // navigation, page clamping or a failed copy read.
      pendingInspection = null;
      const failedSections = [data.copyRead, data.downloadRead, data.pendingRead, data.conflictRead, data.failureRead, data.draftRead]
        .filter((result): result is Extract<typeof result, { ok: false }> => !result.ok)
        .map((result) => result.section);
      const copyData = data.copyRead.ok ? data.copyRead.value : { count: 0, rows: [] };
      const downloadData = data.downloadRead.ok ? data.downloadRead.value : { tasks: [], retained: {} };
      const pendingData = data.pendingRead.ok ? data.pendingRead.value : { operations: [], operationCount: 0 };
      const conflictData = data.conflictRead.ok ? data.conflictRead.value : [];
      const failureData = data.failureRead.ok ? data.failureRead.value : { failedRows: [], failedCount: 0 };
      const draftData = data.draftRead.ok ? data.draftRead.value : { draftRows: [], draftsTotal: 0, contextRows: [], contextTotal: 0 };
      const attention = downloadData.tasks.filter(downloadNeedsAttention);
      if (data.downloadRead.ok && !entryResolved && initialJobId) {
        // An older task can lead to the latest local retry of the same scope.
        // This association only navigates; it never resumes work automatically.
        const selected = downloadData.tasks.find(item => item.jobId === initialJobId
          || Object.values(item.conversationResults ?? {}).some(result => result.jobId === initialJobId))
          ?? downloadData.tasks.find(item => matchesTarget(item, initialTarget));
        setEntryResolved(true);
        setEntryDownloadId(selected?.id ?? null);
        if (entryNavigation.current && selected) {
          entryNavigation.current = false;
          const targetTab = downloadNeedsAttention(selected) ? "failures" : "copies";
          const targetPage = targetTab === "failures" ? Math.floor(attention.indexOf(selected) / 20) : 0;
          entryFocus.current = { id: selected.id, owner: focusBeforeLookup };
          if (tab !== targetTab || page !== targetPage) { setTab(targetTab); setPage(targetPage); return; }
        }
      }
      const failures = attention.length;
      const count = tab === "copies" ? copyData.count : tab === "pending" ? Math.max(pendingData.operationCount, draftData.draftsTotal, draftData.contextTotal) : Math.max(failures, conflictData.length, failureData.failedCount);
      const lastPage = Math.max(0, Math.ceil(count / 20) - 1);
      const pageReadReady = tab === "copies" ? data.copyRead.ok : tab === "pending" ? data.pendingRead.ok && data.draftRead.ok : data.downloadRead.ok && data.conflictRead.ok && data.failureRead.ok;
      if (pageReadReady && page > lastPage) { setPage(lastPage); return; }
      if (data.copyRead.ok) setTotal(copyData.count);
      if (data.downloadRead.ok) { setDownloads(downloadData.tasks); setRetainedCopies(downloadData.retained); }
      if (data.pendingRead.ok) { setPending(pendingData.operations); setPendingCount(pendingData.operationCount); }
      if (data.draftRead.ok) {
        setDrafts(draftData.draftRows as Array<{ key: string; value: NotebookDraft }>); setDraftCount(draftData.draftsTotal);
        setContextDrafts(draftData.contextRows as SavedContinuationDraft[]); setContextDraftCount(draftData.contextTotal);
      }
      if (data.failureRead.ok) { setSyncFailures(failureData.failedRows); setSyncFailureCount(failureData.failedCount); }
      if (data.conflictRead.ok) setConflicts(conflictData.map((row) => ({ key: row.key, conversationId: (row.value as { conversation_id: string }).conversation_id })));
      // Only Copies displays verified asset counts. Do not materialize cached
      // attachment Blobs while reviewing unrelated pending edits or failures.
      if (tab !== "copies" || !data.copyRead.ok) { setLocalRead({ scope: readScope, failed: failedSections, error: null }); setLoading(false); return; }
      pendingInspection = async () => {
        try {
          // A rejected sibling must not release the page slot while other
          // started verifiers are still materializing cached responses.
          const results = await Promise.allSettled(copyData.rows.map(async (conversation) => ({ conversation, assets: await inspectOfflineCopyAssets(conversation.id, mode) })));
          for (const result of results) if (result.status === "rejected") throw result.reason;
          const value = results.flatMap(result => result.status === "fulfilled" ? [result.value] : []);
          if (active && inspection === currentInspection) { setCopies(value); setLocalRead({ scope: readScope, failed: failedSections, error: null }); setLoading(false); }
        } catch {
          if (active && inspection === currentInspection) { setLoading(false); setLocalRead({ scope: readScope, failed: [...failedSections, "copies"], error: "assets" }); }
        }
      };
      void drainInspections();
    }, error: () => { if (active) {
      // A prior asset check must not publish after its owning ledger has failed.
      inspection += 1;
      pendingInspection = null;
      const failed: LocalReadSection[] = tab === "copies" ? ["copies", "downloads"] : tab === "pending" ? ["pending", "drafts", "conflicts", ...(initialJobId ? ["downloads" as const] : [])] : ["downloads", "conflicts", "failures"];
      setLoading(false); setLocalRead({ scope: readScope, failed, error: null });
    } } });
    return () => { active = false; pendingInspection = null; subscription.unsubscribe(); };
  }, [page, tab, mode, refresh, zh, entryResolved, initialJobId, initialTarget, selectedConflict, cleanup, readScope]);

  useLayoutEffect(() => {
    const pending = entryFocus.current;
    if (!pending) return;
    const row = rootRef.current?.querySelector<HTMLElement>(`[data-offline-download-id="${CSS.escape(pending.id)}"]`);
    if (!row) return;
    entryFocus.current = null;
    if (document.activeElement === pending.owner || !pending.owner?.isConnected && document.activeElement === document.body) {
      row.scrollIntoView({ block: "nearest" });
      row.focus({ preventScroll: true });
    }
  }, [downloads, page, tab, loading, entryDownloadId]);

  useLayoutEffect(() => {
    // Completion may remove a row after the action promise has returned.
    // Retain its actual focus owner, without stealing focus from another tool.
    const previous = actionFocus.current;
    if (!previous || previous.owner.isConnected) return;
    actionFocus.current = null;
    if (document.activeElement !== document.body) return;
    const next = rootRef.current?.querySelector<HTMLElement>(`[data-offline-download-id="${CSS.escape(previous.id)}"]`)
      ?? rootRef.current?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
    next?.focus({ preventScroll: true });
  }, [downloads, page, tab, loading]);

  const action = useCallback(async (work: () => Promise<unknown>) => {
    const owner = document.activeElement as HTMLElement | null;
    const downloadId = owner?.closest<HTMLElement>("[data-offline-download-id]")?.dataset.offlineDownloadId;
    setBusy(true); setError("");
    try { await work(); setRefresh((value) => value + 1); }
    catch (cause) {
      const message = cause instanceof OfflineDownloadInProgressError
        ? (zh ? "下载进行中，请先取消或等待完成再清理。" : "A download is running. Cancel it or wait before clearing data.")
        : cause instanceof OfflinePendingChangesError
          ? (zh ? `还有 ${cause.count} 项未同步修改，请先同步。副本已保留。` : `${cause.count} unsynced changes remain. Sync first; the copy is retained.`)
          : cause instanceof Error && cause.message === "OFFLINE_TARGET_SCOPE_EMPTY"
            ? (zh ? "当前可用范围没有需要更新的对话；现有离线副本已保留，未将不可用项目视为成功。" : "No available conversations in this scope need updating. Existing offline copies are retained; unavailable items are not marked complete.")
            : cause instanceof Error && cause.message === "OFFLINE_TARGET_SCOPE_CHANGED"
              ? (zh ? "确认期间下载范围发生变化，请重新核对后再试。" : "The download scope changed during confirmation. Review it again before retrying.")
              : cause instanceof Error && cause.message === "OFFLINE_RETRY_STATE_CHANGED"
                ? (zh ? "任务在确认期间发生变化，请查看当前状态后再选择。" : "The task changed during confirmation. Review its current state before choosing again.")
                : (zh ? "操作未完成，请检查连接或本地存储后重试。" : "The operation did not finish. Check the connection or local storage and retry.");
      setError(message);
    }
    finally {
      setBusy(false);
      requestAnimationFrame(() => {
        if (owner?.isConnected || document.activeElement !== document.body) return;
        const row = downloadId ? rootRef.current?.querySelector<HTMLElement>(`[data-offline-download-id="${CSS.escape(downloadId)}"]`) : null;
        (row ?? rootRef.current?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]'))?.focus({ preventScroll: true });
      });
    }
  }, [zh]);
  const requestDownload = useOfflineDownloadRequest(zh);
  const download = (scope: OfflineDownload["scope"], scopeId?: string) => action(() => requestDownload(scope, scopeId, mode));
  const runChecklist = (value: import("../lib/types").OfflineChecklistValue) => action(async () => {
    // Freeze the selected IDs before queueing. A catalog refresh during the
    // loop must not expand or shrink the user's explicit checklist.
    const targets = value.targets.map((target) => ({ ...target }));
    for (const target of targets) {
      await enqueueOfflineDownload({ scope: target.scope, scopeId: target.id, assetMode: value.include_assets });
    }
  });
  const remove = (copy: Copy, attachmentsOnly: boolean) => action(async () => {
    const snapshot = await readOfflinePending([copy.conversation.id]);
    if (snapshot.count) { setCleanup({ conversationId: copy.conversation.id, attachmentsOnly, snapshot }); return; }
    if (!await confirm({ title: zh ? (attachmentsOnly ? "清除此副本的附件缓存？" : "删除此离线副本？") : (attachmentsOnly ? "Clear attachment cache?" : "Delete this offline copy?"),
      description: zh ? "服务器资料不受影响；再次离线使用需要重新下载。含未同步修改时不会清除。" : "Server content remains. Download again before offline use. Unsynced changes prevent removal.", confirmLabel: zh ? "清除" : "Clear", danger: true })) return;
    await (attachmentsOnly ? clearOfflineAttachmentCache([copy.conversation.id], snapshot.fingerprint) : removeOfflineConversations([copy.conversation.id], snapshot.fingerprint));
  });
  const retrySync = () => action(async () => {
    const db = offlineDb, access = captureOfflineAccess();
    await db.transaction("rw", db.settings, db.outbox, async () => {
      // Older clients marked every HTTP 409 as a conflict, including a full
      // account. Keep genuine conflict chains paused until the user resolves them.
      const conflicts = new Set(await db.settings.where("key").startsWith("sync-conflict:").primaryKeys());
      assertOfflineAccess(access);
      await db.outbox.filter(item => {
        if (!item.last_error && !item.attempts) return false;
        return !conflicts.has(outboxConflictKey(item));
      }).modify({ attempts: 0, last_error: null, retry_after: 0 });
    });
    assertOfflineAccess(access);
    window.dispatchEvent(new Event("chat-reader:outbox"));
  });
  const exportChanges = () => action(async () => {
    const blob = await exportOfflinePending(await readOfflinePending()), url = URL.createObjectURL(blob);
    const link = document.createElement("a"); link.href = url; link.download = "chat-reader-unsynced-changes.zip"; document.body.appendChild(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30_000);
  });
  const expiry = offlineLeaseExpiresAt();
  const failures = downloads.filter(downloadNeedsAttention);
  const entryDownload = downloads.find(item => item.id === entryDownloadId);
  const targetConversation = initialTarget?.scope === "conversation" ? catalog.data?.conversations.find(item => item.id === initialTarget.conversation_id) : undefined;
  const targetProject = initialTarget?.scope === "project" ? catalog.data?.projects.find(item => item.id === initialTarget.project_id) : undefined;
  const targetAvailable = initialTarget?.scope === "all" ? Boolean(catalog.data?.conversations.length)
    : initialTarget?.scope === "project" ? Boolean(targetProject?.conversation_ids.length) : Boolean(targetConversation);
  const targetLabel = targetConversation?.display_title ?? targetProject?.name ?? (initialTarget?.scope === "all" ? (zh ? "全部对话" : "All conversations") : (zh ? "这项离线下载" : "This offline download"));
  const downloadTarget = () => action(async () => {
    if (!initialTarget) return;
    const owner = document.activeElement;
    const record = await requestDownload(initialTarget.scope,
      initialTarget.scope === "conversation" ? initialTarget.conversation_id! : initialTarget.scope === "project" ? initialTarget.project_id! : undefined, mode);
    if (!record) return;
    setEntryDownloadId(record.id);
    setTab(downloadNeedsAttention(record) ? "failures" : "copies");
    setPage(0);
    entryFocus.current = { id: record.id, owner };
  });
  const pages = Math.ceil((tab === "copies" ? total : tab === "pending" ? Math.max(pendingCount, draftCount, contextDraftCount) : Math.max(failures.length, conflicts.length, syncFailureCount)) / 20);
  const copiesReady = readSectionReady("copies");
  const downloadsReady = readSectionReady("downloads");
  const pendingReady = readSectionReady("pending");
  const draftsReady = readSectionReady("drafts");
  const conflictsReady = readSectionReady("conflicts");
  const failuresReady = readSectionReady("failures");
  const pendingSectionsReady = pendingReady && draftsReady && conflictsReady;
  const failureSectionsReady = downloadsReady && conflictsReady && failuresReady;
  const pageReady = tab === "copies" ? copiesReady : tab === "pending" ? pendingReady && draftsReady : failureSectionsReady;
  const sectionLabels: Record<LocalReadSection, string> = zh
    ? { copies: "离线副本", downloads: "下载状态", pending: "待同步修改", drafts: "本机草稿", conflicts: "冲突记录", failures: "同步失败记录" }
    : { copies: "offline copies", downloads: "download status", pending: "pending edits", drafts: "local drafts", conflicts: "conflict records", failures: "sync failure records" };
  const unavailableSections = localScopeMatches ? localRead?.failed.map(section => sectionLabels[section]).join(zh ? "、" : ", ") : "";
  const stateLabel = (state: OfflineDownload["state"]) => (zh ? { queued: "排队中", generating: "生成中", downloading: "下载中", writing: "写入中", completed: "已完成", failed: "失败", cancelled: "已取消" } : { queued: "Queued", generating: "Generating", downloading: "Downloading", writing: "Writing", completed: "Completed", failed: "Failed", cancelled: "Cancelled" })[state];

  if (selectedConflict?.startsWith("sync-conflict:reading_position:")) return <section className="space-y-3"><button className="btn-secondary min-h-9 px-3 text-sm" onClick={() => setSelectedConflict(null)}>{zh ? "返回同步中心" : "Back to sync center"}</button><ReadingPositionSyncStatus conversationId={selectedConflict.slice("sync-conflict:reading_position:".length)} showIdle /></section>;
  if (selectedConflict) return <OfflineConflictReview conflictKey={selectedConflict} onDirtyChange={onDirtyChange} onBack={() => { setSelectedConflict(null); setRefresh((value) => value + 1); requestAnimationFrame(() => document.getElementById("offline-tab-failures")?.focus()); }} />;
  if (cleanup) return <PendingChangesPanel initial={cleanup.snapshot} purpose={cleanup.attachmentsOnly ? "clear-files" : "delete-copy"} conversationIds={[cleanup.conversationId]} onCancel={() => setCleanup(null)} onProceed={async (fingerprint) => {
    if (cleanup.attachmentsOnly) await clearOfflineAttachmentCache([cleanup.conversationId], fingerprint);
    else await removeOfflineConversations([cleanup.conversationId], fingerprint);
    setCleanup(null); setRefresh((value) => value + 1);
  }} />;
  return <section ref={rootRef} className="space-y-4" aria-label={zh ? "离线与同步中心" : "Offline and sync center"}
    onPointerDownCapture={() => { entryNavigation.current = false; entryFocus.current = null; }}
    onKeyDownCapture={() => { entryNavigation.current = false; entryFocus.current = null; }}
    onFocusCapture={(event) => {
      const owner = event.target as HTMLElement;
      const id = owner.closest<HTMLElement>("[data-offline-download-id]")?.dataset.offlineDownloadId;
      actionFocus.current = id ? { id, owner } : null;
    }}>
    <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-secondary">
      <p>{online ? (zh ? "已联网" : "Online") : (zh ? "离线" : "Offline")}{Number.isFinite(expiry) ? ` · ${zh ? "离线授权至" : "Offline access until"} ${new Date(expiry).toLocaleString(resolvedLocale)}` : ""}</p>
      <button className="btn-secondary inline-flex min-h-9 items-center gap-2 px-3" disabled={busy} onClick={() => { setError(""); setRefresh((value) => value + 1); if (online) void catalog.refetch(); }}><RefreshCw className="h-3.5 w-3.5" />{zh ? "刷新" : "Refresh"}</button>
    </div>
    <div className="flex border-b border-ui" role="tablist" aria-label={zh ? "同步中心内容" : "Sync center views"}>
      {(["copies", "pending", "failures"] as const).map((value, index) => <button key={value} type="button" role="tab" aria-selected={tab === value} aria-controls={`offline-${value}`} id={`offline-tab-${value}`} tabIndex={tab === value ? 0 : -1}
        onKeyDown={(event) => { if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) { event.preventDefault(); const next = event.key === "Home" ? 0 : event.key === "End" ? 2 : (index + (event.key === "ArrowRight" ? 1 : 2)) % 3; const selected = (["copies", "pending", "failures"] as const)[next]; setTab(selected); setPage(0); document.getElementById(`offline-tab-${selected}`)?.focus(); } }}
        onClick={() => { setTab(value); setPage(0); }} className={`min-h-11 flex-1 border-b-2 px-2 text-sm font-medium ${tab === value ? "border-[var(--accent)] text-accent" : "border-transparent text-secondary hover:bg-subtle"}`}>
        {value === "copies" ? (zh ? "离线副本" : "Offline copies") : value === "pending" ? (zh ? "待同步修改" : "Pending edits") : (zh ? "失败与冲突" : "Failures & conflicts")}
      </button>)}
    </div>
    {error ? <p role="alert" className="border-l-2 border-[var(--danger)] pl-3 text-sm text-[var(--danger)]">{error}</p> : null}
    {initialJobId && !entryResolved && !localReadError ? <p role="status" className="text-sm text-secondary">{zh ? "正在查找本机下载…" : "Finding this device's download…"}</p> : null}
    {initialJobId && entryResolved && entryDownloadId === null ? <div className="space-y-2 border-b border-ui pb-4" data-testid="offline-task-target">
      <p className="break-words text-sm font-medium">{targetLabel}</p>
      <p className="text-xs text-secondary">{initialTarget ? (zh ? "此设备尚无对应下载记录。" : "This device has no matching download record.") : (zh ? "这项旧任务缺少下载范围，请从资料库重新选择。" : "This older task has no download scope. Choose it again in the library.")}</p>
      {initialTarget ? <button type="button" className="btn-primary min-h-11 px-3 text-sm" disabled={!online || busy || !targetAvailable} onClick={() => void downloadTarget()}>{zh ? "下载到此设备" : "Download to this device"}</button> : <a className="inline-flex min-h-11 items-center text-sm text-accent underline" href="/library">{zh ? "打开资料库" : "Open library"}</a>}
      {initialTarget && online && catalog.data && !targetAvailable ? <p role="status" className="text-xs text-secondary">{zh ? "没有可下载的对话，请从资料库重新选择。" : "No conversations are available for this download. Choose another source in the library."}</p> : null}
    </div> : null}
    {initialJobId && downloadsReady && entryDownload?.state === "completed" && !downloadNeedsAttention(entryDownload) ? <div tabIndex={-1} data-offline-download-id={entryDownload.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-ui pb-4 text-sm outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--focus)]">
      <span className="min-w-0 break-words">{entryDownload.label || targetLabel} · {zh ? "下载已完成" : "Download completed"}</span>
      <a className="inline-flex min-h-11 items-center text-accent underline" href={entryDownload.scope === "conversation" && entryDownload.scopeId ? `/library?conversationId=${encodeURIComponent(entryDownload.scopeId)}` : "/library"}>{zh ? "打开资料库" : "Open library"}</a>
    </div> : null}
    <div role="tabpanel" id={`offline-${tab}`} aria-labelledby={`offline-tab-${tab}`} aria-busy={localLoading} className="space-y-4">
      {localLoading ? <p role="status" className="text-sm text-secondary">{zh ? "正在读取本机资料…" : "Reading local data…"}</p> : null}
      {localReadError ? <div role="alert" className="space-y-2 border-l-2 border-[var(--danger)] pl-3 text-sm">
        <p>{localReadError === "assets" ? (zh ? "无法检查离线资源，请重试。" : "Unable to check offline resources. Retry.") : (zh ? "无法读取本地存储，请重试。" : "Unable to read local storage. Retry.")}</p>
        {unavailableSections ? <p className="text-xs text-secondary">{zh ? `暂不可用：${unavailableSections}。其他已读取区块仍可使用。` : `Temporarily unavailable: ${unavailableSections}. Other loaded sections remain available.`}</p> : null}
        <button type="button" className="btn-secondary min-h-9 px-3 text-sm" disabled={busy || localLoading} onClick={() => { if (!busy && !localLoading) setRefresh((value) => value + 1); }}>{zh ? "重试读取" : "Retry local read"}</button>
      </div> : null}
      {tab === "copies" ? <>

        <div className="flex flex-wrap items-end gap-3">
          <label className="min-w-40 flex-1 text-xs text-secondary">{zh ? "下载附件" : "Download attachments"}<select className="mt-1 min-h-11 w-full rounded-md border border-ui bg-surface px-3 text-sm text-primary" value={mode} onChange={(event) => setMode(event.target.value as OfflineAssetMode)}><option value="none">{zh ? "正文及附件信息（不下载原件）" : "Text + file information (no originals)"}</option><option value="small">{zh ? "小附件（≤10 MiB）" : "Small files (≤10 MiB)"}</option><option value="all">{zh ? "全部附件" : "All attachments"}</option></select></label>
          <button className="btn-secondary inline-flex min-h-11 items-center gap-2 px-3 text-sm" disabled={!online || busy || !catalog.data?.conversations.length} onClick={() => void download("all")}><Download className="h-4 w-4" />{zh ? "下载／更新全部" : "Download / update all"}</button>
        </div>
        {online && catalog.data?.projects.length ? <div className="flex flex-wrap gap-2"><select aria-label={zh ? "选择项目" : "Choose project"} className="min-h-11 min-w-0 flex-1 rounded-md border border-ui bg-surface px-3 text-sm" value={project} onChange={(event) => setProject(event.target.value)}><option value="">{zh ? "选择项目" : "Choose project"}</option>{catalog.data.projects.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select><button className="btn-secondary min-h-11 px-3 text-sm" disabled={!project || busy} onClick={() => void download("project", project)}>{zh ? "下载项目" : "Download project"}</button></div> : null}
        <OfflineChecklistsPanel catalog={catalog.data} online={online} busy={busy} onRun={runChecklist} />
        {catalog.isError && online ? <p className="text-xs text-secondary">{zh ? "服务器目录暂不可用；本地副本仍可访问。" : "Server catalog is unavailable; local copies remain accessible."}</p> : null}
        {downloadsReady && failures.length ? <button type="button" className="min-h-11 text-sm text-accent underline" onClick={() => { setTab("failures"); setPage(0); document.getElementById("offline-tab-failures")?.focus(); }}>{zh ? `${failures.length} 项下载需要处理${queuePaused ? "，队列已暂停" : ""}` : `${failures.length} downloads need attention${queuePaused ? "; queue paused" : ""}`}</button> : null}
        {downloadsReady ? downloads.filter((item) => ["queued", "generating", "downloading", "writing"].includes(item.state)).map((item) => <div key={item.id} data-offline-download-id={item.id} tabIndex={-1} className="space-y-2 border-y border-ui py-3 outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--focus)]" role="status">
          <div className="flex items-center gap-3"><span className="min-w-0 flex-1 break-words text-sm">{item.label || (zh ? "全部对话" : "All conversations")} · {item.cancelRequested ? (zh ? "正在取消" : "Cancelling") : queuePaused ? (zh ? "等待处理暂停项" : "Waiting for paused item") : !online ? (zh ? "已暂停，联网后继续" : "Paused; resumes when online") : stateLabel(item.state)}</span><button className="btn-secondary min-h-11 px-3 text-xs" disabled={busy || item.cancelRequested} onClick={() => void action(() => cancelOfflineDownload(item.id))}>{item.cancelRequested ? (zh ? "正在取消" : "Cancelling") : (zh ? "取消" : "Cancel")}</button></div>
          <p className="text-xs text-secondary">{offlineDownloadSummary(item, zh)}</p>
          <progress className="h-1.5 w-full accent-[var(--accent)]" max={100} value={item.progress} aria-label={zh ? "处理进度（不代表全部成功）" : "Processing progress (not a success count)"} />
        </div>) : null}
        <ul className="divide-y divide-[var(--border)]">{copiesReady ? copies.map((copy) => <li key={copy.conversation.id} className="space-y-2 py-4">
          <a className="break-words text-sm font-semibold text-primary hover:text-accent" href={`/library?conversationId=${copy.conversation.id}`}>{copy.conversation.display_title}</a>
          <p className="text-xs text-secondary">{copy.conversation.message_count} {zh ? "条消息" : "messages"} · {zh ? "已缓存附件" : "Cached files"} {copy.assets.available}/{copy.assets.total} · {copy.assets.missing ? (zh ? `需补充 ${copy.assets.missing} 个附件` : `${copy.assets.missing} files missing`) : catalog.data?.conversations.some((row) => row.id === copy.conversation.id && row.revision !== copy.conversation.offline_revision) ? (zh ? "正文有更新" : "Content update available") : (zh ? "当前副本可用" : "Current copy available")}</p>
          <div className="flex flex-wrap gap-2"><button className="btn-secondary min-h-9 px-3 text-xs" disabled={!online || busy} onClick={() => void download("conversation", copy.conversation.id)}>{zh ? "检查并更新" : "Check and update"}</button><button className="btn-secondary min-h-9 px-3 text-xs" disabled={busy || !downloadsReady || activeDownload || !copy.assets.available} onClick={() => void remove(copy, true)}>{zh ? "仅清附件缓存" : "Clear cached files"}</button><button className="min-h-9 rounded-md px-3 text-xs text-[var(--danger)] hover:bg-[var(--danger-soft)] disabled:opacity-50" disabled={busy || !downloadsReady || activeDownload} onClick={() => void remove(copy, false)}>{zh ? "删除副本" : "Delete copy"}</button></div>
        </li>) : null}</ul>
        {copiesReady && !localLoading && !total ? <p className="py-6 text-center text-sm text-secondary">{zh ? "还没有离线副本。联网后选择项目，或从资料库下载所需对话。" : "No offline copies yet. Connect to choose a project or download the conversations you need from the library."}</p> : null}
      </> : tab === "pending" ? <>
        <PreferenceSyncStatus />
        {pendingReady || draftsReady || conflictsReady ? <>
        {pendingReady ? <div className="flex items-center justify-between gap-3"><p className="text-sm text-secondary">{pendingCount} {zh ? "项待同步修改" : "pending edits"}</p><button className="btn-primary min-h-11 px-3 text-sm" disabled={!online || busy || !pendingCount} onClick={() => void retrySync()}>{zh ? "同步／重试" : "Sync / retry"}</button></div> : null}
        <button className="btn-secondary min-h-9 px-3 text-sm" disabled={busy || !pendingSectionsReady || !(pendingCount || draftCount || contextDraftCount || conflicts.length || preferenceCount)} onClick={() => void exportChanges()}>{zh ? "导出本机修改与草稿" : "Export local edits and drafts"}</button>
        {draftsReady && contextDraftCount ? <section className="space-y-2 border-y border-ui py-3"><h3 className="text-sm font-semibold">Current / Index · {contextDraftCount}</h3>{contextDrafts.map(row => <a key={row.key} className="block min-h-11 py-3 text-sm text-accent hover:underline" aria-disabled={!online} onClick={event => { if (!online) event.preventDefault(); }} href={`/conversations/${encodeURIComponent(row.value.conversation_id)}?continuation=${row.value.member}`}>{row.value.member === "current" ? "Current" : "Index"} · {new Date(row.value.updated_at).toLocaleString(resolvedLocale)} · {online ? (zh ? "继续编辑" : "Resume draft") : (zh ? "联网后继续" : "Connect to resume")}</a>)}</section> : null}
        {draftsReady && draftCount ? <section className="space-y-2 border-y border-ui py-3"><h3 className="text-sm font-semibold">{zh ? "本机笔记草稿" : "Local notebook drafts"} · {draftCount}</h3>{drafts.map((row) => <a key={row.key} className="block min-h-9 break-words py-2 text-sm text-accent hover:underline" href={`${row.value.mode === "offline" ? `/library?conversationId=${row.value.conversation_id}&` : `/conversations/${row.value.conversation_id}?`}annotations=open&notebookDraft=${encodeURIComponent(row.key)}`}>{row.value.title || (zh ? "恢复无标题草稿" : "Restore untitled draft")}</a>)}</section> : null}
        {pendingReady ? <ul className="divide-y divide-[var(--border)]">{pending.map((item) => <li key={item.operation_id} className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm"><a href={item.entity_type === "reading_position" && online ? `/conversations/${item.conversation_id}` : `/library?conversationId=${item.conversation_id}${item.entity_type === "reading_position" ? "" : "&annotations=open"}`} className="font-medium hover:text-accent">{item.entity_type === "reading_position" ? (zh ? "阅读进度" : "Reading progress") : item.entity_type === "notebook" ? (zh ? "笔记修改" : "Notebook edit") : (zh ? "批注修改" : "Annotation edit")}</a><span className="text-xs text-secondary">{item.last_error === "CONFLICT" && (!conflictsReady || conflicts.some(marker => marker.key === outboxConflictKey(item))) ? (zh ? "冲突，等待处理" : "Conflict, awaiting review") : item.last_error ? `${offlineOutboxFailureMessage(item.last_error, zh)} · ${zh ? `已尝试 ${item.attempts} 次` : `${item.attempts} ${item.attempts === 1 ? "attempt" : "attempts"}`}` : (zh ? "等待同步" : "Waiting to sync")}</span></li>)}</ul> : null}
        {pendingSectionsReady && !localLoading && !pendingCount && !draftCount && !contextDraftCount && !preferenceCount ? <p className="py-6 text-center text-sm text-secondary">{zh ? "没有待同步修改。" : "No pending edits."}</p> : null}
        </> : null}
      </> : <>
        {downloadsReady || conflictsReady || failuresReady ? <>
        <ul className="divide-y divide-[var(--border)]">{downloadsReady ? failures.slice(page * 20, page * 20 + 20).map((item) => <li key={item.id} data-offline-download-id={item.id} tabIndex={-1} className="space-y-2 py-3 outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--focus)]">
          <p className="break-words text-sm font-medium">{item.label || (zh ? "全部对话" : "All conversations")} · {item.queuePaused ? (zh ? "已暂停" : "Paused") : item.state === "failed" && (item.conversationCursor ?? 0) > 0 ? (zh ? "有未完成项" : "Unfinished items") : stateLabel(item.state)}</p>
          <p className="text-xs text-secondary">{item.state === "cancelled" ? (zh ? `本机下载已取消。${retainedCopies[item.id] ? "现有副本已保留。" : ""}` : `The local download was cancelled.${retainedCopies[item.id] ? " Existing copies are retained." : ""}`) : item.state === "completed" ? (zh ? "离线副本已完成；之前的服务器取消请求仍需处理。" : "The offline copy is ready; an earlier server cancellation still needs attention.") : offlineDownloadFailureMessage(item.error, zh, retainedCopies[item.id] === true)}</p>
          {item.serverCancellation ? <p className="text-xs text-secondary">{item.serverCancellation === "pending" ? (zh ? "服务器取消请求待确认；联网后自动处理。" : "Server cancellation is awaiting confirmation; it resumes online.") : (zh ? "服务器取消请求未确认，本机不会继续下载。" : "Server cancellation was not confirmed. This device will not continue downloading.")}{item.serverCancellation === "failed" ? <button className="ml-2 min-h-11 text-accent underline" disabled={!online || busy} onClick={() => void action(() => retryOfflineCancellation(item.id))}>{zh ? "重试取消服务器任务" : "Retry server cancellation"}</button> : null}</p> : null}
          <OfflineDownloadRecovery item={item} zh={zh} disabled={!online || busy} onAction={action} onRetry={() => void action(() => retryOfflineDownloadWithReview(item.id, review => confirm({
          title: zh ? "重新核对离线下载范围？" : "Review the offline download scope?",
          description: zh
            ? `原计划包含 ${review.previousTargetCount} 个待更新对话。当前范围有 ${review.currentScopeCount} 个对话，其中 ${review.unavailableCount} 个原目标已不可用、${review.newlyIncludedCount} 个为新加入范围；确认后仅下载当前需要更新的项目，已完成副本会保留。`
            : `The previous batch had ${review.previousTargetCount} conversations to update. The current scope contains ${review.currentScopeCount}; ${review.unavailableCount} previous targets are unavailable and ${review.newlyIncludedCount} are newly in scope. Confirm to download only items that need updating; completed copies are retained.`,
          confirmLabel: zh ? "确认新范围" : "Confirm new scope",
        })))} />
          {item.queuePaused ? <button type="button" className="min-h-11 px-3 text-xs text-secondary underline" disabled={busy} onClick={() => void action(async () => {
            const access = captureOfflineAccess();
            if (await confirm({ title: zh ? "停止此项，允许后续下载继续？" : "Stop this item and allow later downloads?",
              description: zh ? "此项的已完成副本与失败记录会保留；没有完成的内容不会被记为成功。" : "Completed copies and the failure record remain. Unfinished content will not be marked successful.",
              confirmLabel: zh ? "停止此项" : "Stop this item" })) { assertOfflineAccess(access); await cancelOfflineDownload(item.id, item.attemptRevision ?? 0); }
          })}>{zh ? "停止此项" : "Stop this item"}</button> : null}
        </li>) : null}{conflictsReady ? conflicts.slice(page * 20, page * 20 + 20).map((item) => <li key={item.key} className="space-y-2 py-3"><p className="text-sm font-medium">{item.key.startsWith("sync-conflict:reading_position:") ? (zh ? "阅读位置存在冲突" : "Reading position conflict") : (zh ? "批注／笔记存在冲突" : "Annotation / notebook conflict")}</p><button className="btn-secondary min-h-9 px-3 text-sm" disabled={!online || busy} onClick={() => setSelectedConflict(item.key)}>{zh ? "比较并解决" : "Compare and resolve"}</button><a className="ml-3 inline-flex min-h-9 items-center text-sm text-accent hover:underline" href={`/library?conversationId=${item.conversationId}&annotations=open`}>{zh ? "打开对话" : "Open conversation"}</a></li>) : null}</ul>
        {failuresReady && syncFailures.length ? <section className="space-y-2 border-t border-ui pt-3"><h3 className="text-sm font-semibold">{zh ? "同步失败" : "Sync failures"}</h3><p className="text-xs text-secondary">{syncFailureCount} {zh ? "项修改仍保留在本机" : syncFailureCount === 1 ? "edit retained on this device" : "edits retained on this device"}</p>{syncFailures.map((item) => <div key={item.operation_id} className="border-b border-ui py-2 last:border-b-0"><a className="block min-h-9 py-1 text-sm text-accent hover:underline" href={item.entity_type === "reading_position" && online ? `/conversations/${item.conversation_id}` : `/library?conversationId=${item.conversation_id}${item.entity_type === "reading_position" ? "" : "&annotations=open"}`}>{item.entity_type === "reading_position" ? (zh ? "查看未同步进度" : "View unsynced progress") : item.entity_type === "notebook" ? (zh ? "查看未同步笔记" : "View unsynced notebook") : (zh ? "查看未同步批注" : "View unsynced annotation")}</a><p className="text-xs text-secondary">{offlineOutboxFailureMessage(item.last_error, zh)} · {zh ? `已尝试 ${item.attempts} 次` : `${item.attempts} ${item.attempts === 1 ? "attempt" : "attempts"}`}</p></div>)}<button className="btn-secondary min-h-9 px-3 text-sm" disabled={!online || busy} onClick={() => void retrySync()}>{zh ? "重试同步" : "Retry sync"}</button></section> : null}
        {failureSectionsReady && !localLoading && !failures.length && !conflicts.length && !syncFailureCount ? <p className="py-6 text-center text-sm text-secondary">{zh ? "没有失败任务或已记录冲突。" : "No failed tasks or recorded conflicts."}</p> : null}
        </> : null}
      </>}
    </div>
    {pageReady && pages > 1 ? <nav className="flex items-center justify-between border-t border-ui pt-3 text-xs" aria-label={zh ? "离线中心分页" : "Offline center pages"}><button className="btn-secondary min-h-9 px-3" disabled={!page} onClick={() => setPage((value) => value - 1)}>{zh ? "上一页" : "Previous"}</button><span>{page + 1} / {pages}</span><button className="btn-secondary min-h-9 px-3" disabled={page + 1 >= pages} onClick={() => setPage((value) => value + 1)}>{zh ? "下一页" : "Next"}</button></nav> : null}
  </section>;
}
