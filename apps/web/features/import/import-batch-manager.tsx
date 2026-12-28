"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiRequestError, cancelAdaptiveImportSession, cancelTask, getAdaptiveImportSession, getUnfinishedImports, retryTask, type UnfinishedImport } from "../../lib/api";
import { authenticationGeneration } from "../../lib/offline-access";
import { useImportDialog } from "../../components/import-dialog-provider";
import { usePreferences } from "../../components/preferences-provider";
import { useInteractionDialog } from "../../components/interaction-dialog-provider";
import { importFailureMessage, importStateLabel } from "./import-workspace-copy";
import { dispositionOutcome, restoreDisposition, type ImportDispositionControl } from "./import-disposition-state";
import type { AdaptiveImportSession } from "../../lib/types";
import { getCurrentOfflineRuntimeUserId } from "../../lib/auth-client";

const pageSize = 20;

export function ImportBatchManager({ onSessions, renderStages }: {
  onSessions?: (items: UnfinishedImport[], total: number) => void;
  renderStages?: (item: UnfinishedImport) => ReactNode;
}) {
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const [offset, setOffset] = useState(0);
  const root = useRef<HTMLElement>(null);
  const focusOrigin = useRef<HTMLElement | null>(null);
  const query = useQuery({
    queryKey: ["unfinished-imports", authenticationGeneration(), offset],
    queryFn: ({ signal }) => getUnfinishedImports(offset, signal),
    staleTime: 0, refetchInterval: 5000, retry: false,
  });
  // Keep the batch and its independently refreshed task controls together on
  // transient errors. Never display the old account's rows after access is lost.
  const denied = query.error instanceof ApiRequestError && [401, 403].includes(query.error.status);
  // A different page can still contain cached actions for completed imports.
  // Recheck it on entry, but keep showing live rows during background polls.
  const entering = query.isFetching && !query.isFetchedAfterMount;
  const batches = denied || entering ? undefined : query.data;
  const lastOffset = Math.floor(Math.max(0, (batches?.total ?? offset) - 1) / pageSize) * pageSize;
  const outOfRange = query.isSuccess && batches?.items.length === 0 && offset > lastOffset;
  useEffect(() => {
    if (outOfRange) setOffset(lastOffset);
  }, [outOfRange, lastOffset]);
  useEffect(() => { onSessions?.(batches?.items ?? [], batches?.total ?? 0); }, [onSessions, batches]);
  useEffect(() => {
    // A confirmed discard can remove its focused row. Recover only lost focus,
    // never take it from another control the person has already chosen.
    if (focusOrigin.current && !focusOrigin.current.isConnected && document.activeElement === document.body) {
      (root.current?.querySelector<HTMLElement>("button:not(:disabled)") ?? root.current)?.focus({ preventScroll: true });
    }
  }, [query.data]);
  return <section ref={root} tabIndex={-1} onFocusCapture={event => { focusOrigin.current = event.target; }}
    aria-label={zh ? "导入批次" : "Import batches"} className="mb-5 space-y-2 outline-none">
    <h3 className="text-sm font-semibold">{zh ? "导入批次" : "Import batches"}{batches ? ` (${batches.total ?? batches.items.length})` : ""}</h3>
    {query.isError ? <div className="flex flex-wrap items-center gap-x-3 border-l-2 border-[var(--warning)] pl-3 text-sm text-secondary">
      <span role="status">{batches?.items.length
        ? (zh ? "批次刷新失败，显示上次读取的批次。" : "Refresh failed. Showing the last known batches.")
        : (zh ? "暂时无法读取导入批次。" : "Cannot load import batches.")}</span>
      <button type="button" className="min-h-11 font-medium text-accent" disabled={query.isFetching}
        onClick={() => void query.refetch({ cancelRefetch: false })}>{zh ? "重新核对" : "Check again"}</button>
    </div> : null}
    {query.isPending || entering || outOfRange ? <p role="status" className="text-sm text-secondary">{zh ? "正在读取…" : "Loading…"}</p>
      : batches?.items.length ? <div className="divide-y divide-ui">{batches.items.map(item => <BatchRow key={item.import_id} item={item}
        stages={renderStages?.(item)} stale={query.isError} checking={query.isFetching} onCheck={() => void query.refetch({ cancelRefetch: false })} />)}</div>
        : !query.isError ? <p className="text-sm text-secondary">{zh ? "没有待处理导入。" : "No pending imports."}</p> : null}
    <div className="flex gap-3">{offset > 0 ? <button className="min-h-11 text-sm text-accent" onClick={() => setOffset(value => Math.max(0, value - pageSize))}>{zh ? "上一页" : "Previous"}</button> : null}
      {batches?.has_more ? <button className="min-h-11 text-sm text-accent" onClick={() => setOffset(value => value + pageSize)}>{zh ? "下一页" : "Next"}</button> : null}</div>
  </section>;
}

export function ImportRecoveryAction({ mode, importId, zh, onNavigate }: {
  mode: "extension" | "selective_append"; importId: string; zh: boolean; onNavigate?: () => void;
}) {
  if (mode === "extension") return <p className="text-sm leading-6 text-secondary">
    {zh ? "请在发起导入的浏览器中打开 Reader 插件，进入「最近任务」继续。"
      : "Continue in Recent tasks in the Reader extension on the browser that started this import."}
  </p>;
  return <Link className="inline-flex min-h-11 items-center text-sm font-medium text-accent underline underline-offset-2"
    href={`/append-imports/${encodeURIComponent(importId)}`} onNavigate={onNavigate}>
    {zh ? "查看并继续追加" : "Review and continue append"}
  </Link>;
}

function BatchRow({ item, stages, stale, checking, onCheck }: {
  item: UnfinishedImport; stages?: ReactNode; stale: boolean; checking: boolean; onCheck: () => void;
}) {
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const { openImportDialog } = useImportDialog();
  const committing = item.state === "IMPORTING" || (item.state === "READY" && (
    item.status === "queued" || item.status === "processing" || (!item.status && ["queued", "waiting_resources"].includes(item.phase ?? ""))
  ));
  const active = committing || ["COLLECTING", "ANALYZING", "CANCELING"].includes(item.state);
  const discarded = item.state === "CANCELED";
  // expires_at belongs to the preview. Only the server can tell us that
  // source retention actually ended, including after replacement or a retry.
  const expired = item.phase === "source_expired" || item.error_message === "IMPORT_SOURCE_EXPIRED";
  const available = !expired && item.source_available && item.source_status !== "missing";
  const stopped = item.state === "PAUSED" || (item.state === "READY" && ["cancelled", "canceled"].includes(item.status ?? ""));
  const rebuild = available && !active && ["expired", "missing"].includes(item.draft_status ?? "")
    && item.allowed_actions?.includes("rebuild_preview");
  const problem = !active && !discarded && !expired && available && item.error_message
    ? importFailureMessage(null, item.error_message, item.phase === "analysis_failed" ? "analysis" : "commit", zh)
    : null;
  const checkOnly = committing || item.state === "CANCELING";
  const action = checkOnly ? (zh ? "核对状态" : "Check status")
    : expired ? (zh ? "重新选择文件" : "Choose files again")
    : !active && !available ? (zh ? "检查来源" : "Review sources")
    : stopped ? (zh ? "查看并继续" : "Review and continue")
    : item.state === "FAILED" ? (zh ? "查看并处理" : "Review issue")
    : (zh ? "查看详情" : "View details");
  return <article className="space-y-2 py-4" data-import-session-id={item.import_id}>
    <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
      <h4 className="min-w-0 break-words text-sm font-semibold [overflow-wrap:anywhere]">{item.title}</h4>
      <span className="shrink-0 text-xs text-secondary">{item.state === "READY" && !active && !stopped && (!available || rebuild)
        ? (zh ? "需要处理" : "Needs attention")
        : importStateLabel(item.state, zh, item.status, item.phase, available)}</span>
    </div>
    <p className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-secondary">
      <span>{item.target_project_name || (zh ? "未归类" : "Unclassified")}</span>
      <time dateTime={item.updated_at} title={zh ? "最后活动" : "Last activity"}>{new Date(item.updated_at).toLocaleString(resolvedLocale)}</time>
      {!active && !discarded && !expired && !available ? <span className="text-[var(--danger)]">{zh ? "来源不可用" : "Source unavailable"}</span>
        : rebuild ? <span>{zh ? "预览需重建" : "Preview needs rebuilding"}</span> : null}
    </p>
    {problem ? <p className="break-words border-l-2 border-[var(--danger)] pl-3 text-sm text-[var(--danger)]">{problem}</p> : null}
    {available && (item.state === "FAILED" || item.state === "PAUSED") ? <p className="text-xs text-secondary">
      {zh ? "源文件从首次上传起保留 24 小时，请在到期前继续。" : "Source files are kept for 24 hours from the first upload. Continue before they expire."}
    </p> : null}
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      {!discarded && !checkOnly && !expired && (item.recovery_mode === "extension" || item.recovery_mode === "selective_append")
        ? <ImportRecoveryAction mode={item.recovery_mode} importId={item.import_id} zh={zh}
          onNavigate={() => window.dispatchEvent(new Event("chat-reader:close-task-center"))} />
        : !discarded ? <button type="button" disabled={checkOnly && checking} className="btn-secondary min-h-11 px-3 text-sm" onClick={() => {
        if (checkOnly) return onCheck();
        window.dispatchEvent(new Event("chat-reader:close-task-center"));
        openImportDialog(expired ? { projectId: item.target_project_id ?? null } : { resumeImportId: item.import_id });
      }}>{action}</button> : null}
      <ImportDisposition importId={item.import_id} updatedAt={item.updated_at} cleanup={discarded ? item.source_cleanup : null} title={item.title} taskId={item.analysis_task_id}
        canStop={!stale && !stages && !!item.analysis_task_id && item.allowed_actions?.includes("stop_retain")}
        canDiscard={!stale && !checkOnly && !expired && item.allowed_actions?.includes("discard")} />
    </div>
    {item.created_at ? <details className="text-xs text-secondary">
      <summary className="min-h-11 cursor-pointer content-center">{zh ? "批次信息" : "Batch info"}</summary>
      <p className="pb-2">{zh ? "创建于 " : "Created "}<time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString(resolvedLocale)}</time>
        {available && !discarded ? (zh ? " · 来源保留" : " · Source retained") : null}</p>
    </details> : null}
    {stages ? <div className="mt-2 border-l border-ui pl-3" aria-label={zh ? "本批处理阶段" : "Batch stages"}>{stages}</div> : null}
  </article>;
}

/** Unknown writes survive closing the panel in the existing account-bound cache. */
export function ImportDisposition({ importId, updatedAt, title, taskId, cleanup, canStop, canDiscard, onChanged }: {
  importId: string; updatedAt?: string; title: string; taskId?: string | null; canStop?: boolean; canDiscard?: boolean;
  cleanup?: AdaptiveImportSession["source_cleanup"];
  onChanged?: (session: Awaited<ReturnType<typeof getAdaptiveImportSession>>) => void;
}) {
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const { confirm } = useInteractionDialog();
  const client = useQueryClient();
  const generation = authenticationGeneration();
  const key = ["import-disposition", generation, importId];
  const user = getCurrentOfflineRuntimeUserId();
  const storageKey = user ? `chat-reader:import-disposition:${user}:${importId}` : null;
  const persist = (value: ImportDispositionControl | null) => {
    try {
      if (storageKey && generation === authenticationGeneration()) {
        if (value) sessionStorage.setItem(storageKey, JSON.stringify(value));
        else sessionStorage.removeItem(storageKey);
      }
    } catch { /* The live account cache still blocks duplicate submissions. */ }
  };
  const state = useQuery<ImportDispositionControl | null>({ queryKey: key, queryFn: async () => null, enabled: false,
    initialData: () => {
      try { return storageKey ? restoreDisposition(sessionStorage, storageKey) : null; } catch { return null; }
    }, staleTime: Infinity, gcTime: Infinity });
  const operation = state.data;
  useEffect(() => {
    if (!operation && cleanup && cleanup.state !== "completed") {
      client.setQueryData(["import-disposition", generation, importId], {
        operationId: `cleanup:${cleanup.revision}`, action: "cleanup", state: "unknown",
      } satisfies ImportDispositionControl);
    }
  }, [cleanup, client, generation, importId, operation]);
  const changed = useRef(onChanged);
  changed.current = onChanged;
  const read = useQuery({
    // A previous check (even for the same batch) can never confirm a new write.
    queryKey: ["import-disposition-check", generation, importId, operation?.operationId],
    queryFn: ({ signal }) => getAdaptiveImportSession(importId, signal),
    enabled: operation?.state === "unknown",
    refetchInterval: query => operation?.state === "unknown" && !query.state.error
      && (["COLLECTING", "ANALYZING", "IMPORTING", "CANCELING"].includes(query.state.data?.state ?? "")
      || query.state.data?.source_cleanup?.state === "pending") ? 1500 : false,
    retry: false,
  });
  useEffect(() => {
    if (operation?.state !== "unknown" || !read.data || read.error || generation !== authenticationGeneration()) return;
    const current = client.getQueryData<ImportDispositionControl>(["import-disposition", generation, importId]);
    if (current?.operationId !== operation.operationId || read.data.import_id !== importId) return;
    const value = read.data;
    changed.current?.(value);
    if (dispositionOutcome(operation.action, value) || operation.rejected) {
      try { if (storageKey) sessionStorage.removeItem(storageKey); } catch { /* Optional persistence. */ }
      client.setQueryData(["import-disposition", generation, importId], { ...operation,
        state: dispositionOutcome(operation.action, value) ? "confirmed" : "rejected" });
      void client.invalidateQueries({ queryKey: ["unfinished-imports"] });
      void client.invalidateQueries({ queryKey: ["active-tasks"] });
    }
  }, [client, generation, importId, operation, read.data, read.error, storageKey]);
  const run = async (action: ImportDispositionControl["action"]) => {
    const current = client.getQueryData<ImportDispositionControl>(key);
    if (action === "cleanup") {
      if (current?.state !== "unknown" || current.operationId !== operation?.operationId || read.isFetching
        || read.error || read.data?.import_id !== importId || read.data.state !== "CANCELED"
        || !read.data.source_cleanup?.retryable || !["failed", "blocked"].includes(read.data.source_cleanup.state)) return;
    } else if (current && ["pending", "unknown"].includes(current.state)) return;
    if (action === "discard" && !await confirm({
      title: zh ? "放弃本次导入？" : "Discard this import?",
      description: `${title}\n${zh ? "停止并删除本批暂存来源和草稿。已导入对话、已保存格式保留。" : "Stop and delete this batch's temporary sources and draft. Imported conversations and saved formats remain."}`,
      danger: true, confirmLabel: zh ? "放弃本次导入" : "Discard import",
    })) return;
    if (generation !== authenticationGeneration()) return;
    // Recheck after the confirmation dialog: another mounted surface may own it.
    const latest = client.getQueryData<ImportDispositionControl>(key);
    if (latest !== current) return;
    const next: ImportDispositionControl = { operationId: crypto.randomUUID(), action, state: "pending" };
    client.setQueryData(key, next);
    persist(next);
    try {
      if (action === "discard") await cancelAdaptiveImportSession(importId, updatedAt);
      else if (action === "cleanup") await retryTask(importId);
      else if (action === "retain" && taskId) await cancelTask(taskId, undefined, "retain");
      else next.rejected = true;
    } catch (error) {
      // Network/5xx outcomes remain unknown, never replayed. A definite refusal
      // can be released only after a fresh authoritative session read.
      next.rejected = error instanceof ApiRequestError && [400, 403, 404, 409, 422].includes(error.status);
    }
    if (generation !== authenticationGeneration() || client.getQueryData<ImportDispositionControl>(key)?.operationId !== next.operationId) return;
    const unknown = { ...next, state: "unknown" as const };
    persist(unknown);
    client.setQueryData(key, unknown);
  };
  const busy = operation?.state === "pending" || operation?.state === "unknown";
  const cleanupFailed = operation?.state === "unknown" && read.data?.import_id === importId && read.data.state === "CANCELED"
    && ["failed", "blocked"].includes(read.data.source_cleanup?.state ?? "");
  return <>
    {canStop ? <button type="button" disabled={busy} className="btn-secondary min-h-11 px-3 text-sm disabled:opacity-50" onClick={() => void run("retain")}>{zh ? "停止并保留" : "Stop and keep"}</button> : null}
    {canDiscard ? <button type="button" disabled={busy || !updatedAt} className="min-h-11 px-3 text-sm text-[var(--danger)] disabled:opacity-50" onClick={() => void run("discard")}>{zh ? "放弃本次导入" : "Discard import"}</button> : null}
    {busy ? <span role="status" className="flex w-full flex-wrap items-center gap-x-2 text-xs text-secondary">{cleanupFailed
      ? (zh ? "已停止，来源清理未完成。" : "Stopped; source cleanup is incomplete.")
      : operation?.action === "cleanup" || read.data?.source_cleanup?.state === "pending"
        ? (zh ? "正在核对临时文件清理结果。" : "Checking temporary file cleanup.")
        : operation?.action === "discard"
          ? (zh ? "放弃结果待确认，请核对后再操作。" : "Discard not yet confirmed. Check the result before continuing.")
          : (zh ? "停止和保留结果待确认。" : "Checking whether analysis stopped and files were kept.")}
      <button type="button" disabled={operation?.state === "pending" || read.isFetching} className="min-h-11 px-2 text-accent underline" onClick={() => void read.refetch()}>{zh ? "核对结果" : "Check result"}</button>
      {cleanupFailed && !read.error && read.data?.source_cleanup?.retryable ? <button type="button" disabled={read.isFetching} className="btn-secondary min-h-11 px-3" onClick={() => void run("cleanup")}>{zh ? "仅重试清理" : "Retry cleanup only"}</button> : null}
    </span> : null}
    {operation?.state === "rejected" ? <span role="alert" className="text-xs text-[var(--danger)]">{zh ? "操作未被接受，请核对批次状态。" : "Operation refused. Check this batch's status."}</span> : null}
    {operation?.state === "confirmed" ? <span role="status" className="text-xs text-secondary">{read.data?.state === "COMPLETED"
      ? (zh ? "停止前导入已完成；已有对话未删除。" : "Import completed before stopping; conversations remain.")
      : (zh ? "已核对处理结果" : "Outcome confirmed")}</span> : null}
  </>;
}
