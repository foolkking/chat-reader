"use client";

import { useEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, ChevronDown, RefreshCw } from "lucide-react";
import { adminApi, AdminRequestError, type AdminRuntimeStatus } from "../lib/admin-client";
import { usePreferences } from "./preferences-provider";
import { authenticationGeneration, AUTH_GENERATION_CHANGED_EVENT } from "../lib/offline-access";
import { withRequestDeadline } from "../lib/request-deadline";
import { AdminExecutionRecovery } from "./admin-execution-recovery";
import { VersionUpdatePanel } from "./version-update-panel";

function subscribeAuthentication(listener: () => void) {
  window.addEventListener(AUTH_GENERATION_CHANGED_EVENT, listener);
  return () => window.removeEventListener(AUTH_GENERATION_CHANGED_EVENT, listener);
}
function accessDenied(error: unknown) {
  return error instanceof AdminRequestError && [401, 403, 404].includes(error.status);
}

export function AdminRuntimePanel() {
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const generation = useSyncExternalStore(subscribeAuthentication, authenticationGeneration, () => 0);
  const [deniedGeneration, setDeniedGeneration] = useState<number | null>(null);
  const [visible, setVisible] = useState(false);
  const [recoveryGeneration, setRecoveryGeneration] = useState<number | null>(null);
  const recoveryTrigger = useRef<HTMLButtonElement | null>(null);
  const openRecovery = (trigger: HTMLButtonElement) => { recoveryTrigger.current = trigger; setRecoveryGeneration(generation); };
  useEffect(() => {
    const update = () => setVisible(document.visibilityState === "visible");
    update(); document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  const query = useQuery({ queryKey: ["admin", "runtime-status", generation], queryFn: async ({ signal }) => {
    try {
      const result = await withRequestDeadline(next => adminApi.runtimeStatus(next), signal, 15_000);
      if (generation !== authenticationGeneration()) throw new Error("Runtime authentication retired");
      if (!signal.aborted) setDeniedGeneration(null);
      return result;
    } catch (error) {
      // A later transport failure must not resurrect a cache that was denied.
      // Only a successful current read re-establishes access.
      if (!signal.aborted && generation === authenticationGeneration() && accessDenied(error)) setDeniedGeneration(generation);
      throw error;
    }
  }, enabled: visible,
    refetchInterval: visible ? 30_000 : false, refetchIntervalInBackground: false, refetchOnWindowFocus: false, staleTime: 0, gcTime: 0, retry: false });
  const denied = deniedGeneration === generation || accessDenied(query.error);
  const data = denied ? undefined : query.data;
  const unavailable = zh ? "不可用" : "Unavailable";
  const date = (value: string | null) => value ? new Date(value).toLocaleString(resolvedLocale) : "—";
  const states: Record<string, string> = { QUEUED: zh ? "排队中" : "Queued", RUNNING: zh ? "进行中" : "Running", COMPLETED: zh ? "已完成" : "Completed", FAILED: zh ? "失败" : "Failed", CANCELLED: zh ? "已取消" : "Cancelled" };
  const workerStates = { alive_idle: zh ? "在线 · 空闲" : "Online · Idle", alive_busy: zh ? "在线 · 工作中" : "Online · Busy", stale: zh ? "心跳已过期" : "Heartbeat is stale", unavailable };
  const archive = (metric: AdminRuntimeStatus["backup"]) => !metric.available ? unavailable : !metric.record ? (zh ? "暂无记录" : "No records yet") : <><span>{states[metric.record.status] ?? unavailable}</span><span className="mt-1 block text-xs text-secondary">{zh ? "发起：" : "Started: "}{date(metric.record.created_at)}{metric.record.completed_at ? <><br />{zh ? "完成：" : "Finished: "}{date(metric.record.completed_at)}</> : null}</span></>;
  return <section aria-label={zh ? "运行状态" : "Runtime status"} className="space-y-6">
    <div className="flex justify-end"><button type="button" className="btn-secondary inline-flex min-h-11 items-center gap-2 px-3 text-sm" disabled={query.isFetching} onClick={() => void query.refetch()}><RefreshCw className="h-4 w-4" aria-hidden="true" />{query.isFetching ? (zh ? "读取中…" : "Loading…") : (zh ? "刷新状态" : "Refresh status")}</button></div>
    {query.isPending ? <p role="status" className="text-sm text-secondary">{zh ? "正在读取运行状态…" : "Reading runtime status…"}</p> : null}
    {query.isError ? <p role="alert" className="text-sm text-[var(--danger)]">{denied
      ? (zh ? "当前账户无法查看运行状态，请恢复访问后刷新。" : "Runtime status is unavailable for your account. Restore access, then refresh.")
      : data ? (zh ? "刷新失败，以下为上次结果，可能已过时。请重试。" : "Refresh failed. The previous result below may be outdated. Retry when connected.") : (zh ? "无法读取运行状态，请检查连接并重试。" : "Runtime status is unavailable. Check your connection and retry.")}</p> : null}
    {data ? <>
      <div className="flex items-start gap-3 rounded-lg bg-subtle p-4"><Activity className="mt-0.5 h-5 w-5 shrink-0 text-secondary" aria-hidden="true" /><div><h3 className="text-sm font-semibold text-primary">{zh ? "后台 Worker" : "Background worker"} · {data.worker.available ? workerStates[data.worker.status] : unavailable}</h3><p className="mt-1 text-xs leading-5 text-secondary">{zh ? "采集时间：" : "Snapshot: "}{date(data.generated_at)}{!data.complete ? ` · ${zh ? "统计不完整" : "Incomplete metrics"}` : ""}</p>{data.worker.available ? <p className="mt-1 text-xs leading-5 text-secondary">{zh ? "最近心跳：" : "Last heartbeat: "}{date(data.worker.heartbeat_at)}{data.worker.heartbeat_age_seconds !== null ? ` (${Math.floor(data.worker.heartbeat_age_seconds)}s)` : ""}</p> : null}</div></div>
      <div><h3 className="mb-2 text-sm font-semibold">{zh ? "任务队列" : "Task queues"}</h3>{data.queue.available ? <dl className="divide-y divide-[var(--border)] border-y border-ui">{(["jobs", "imports"] as const).map((kind) => {
        const counts = data.queue.available ? data.queue[kind] : null;
        const extra = { paused: zh ? "已暂停" : "Paused", previewed: zh ? "待确认" : "Awaiting review", analyzing: zh ? "分析会话" : "Analysis sessions", other: zh ? "其他状态" : "Other states" };
        return <StatusRow key={kind} label={kind === "jobs" ? (zh ? "后台任务" : "Background jobs") : (zh ? "导入" : "Imports")}>
          <span className="flex flex-wrap justify-end gap-x-4 gap-y-1">
            <span>{zh ? "排队" : "Queued"} {counts?.queued ?? "—"}</span>
            <span>{zh ? "处理中" : "Processing"} {counts ? counts.processing + counts.cancelling : "—"}</span>
            <span>{zh ? "失败记录" : "Failure records"} {counts?.failed ?? "—"}</span>
            {(Object.keys(extra) as (keyof typeof extra)[]).map(state => (counts?.[state] ?? 0) > 0 ? <span key={state}>{extra[state]} {counts?.[state]}</span> : null)}
          </span>
        </StatusRow>;
      })}</dl> : <p className="text-sm text-secondary">{unavailable}</p>}</div>
      {data.worker.available && data.worker.execution && recoveryGeneration !== generation ? <p className="text-sm text-secondary" role="status">
        {data.worker.execution.state === "running"
          ? (zh ? `任务最近推进：${data.worker.execution.progress_age_seconds} 秒前。` : `Last task progress: ${data.worker.execution.progress_age_seconds}s ago.`)
          : data.worker.execution.state === "reconciling"
            ? (zh ? "正在核对上一项执行结果，核对后继续排队任务。" : "Checking the previous execution before starting the next task.")
            : data.worker.execution.state === "stalled"
              ? (zh ? "任务暂未推进，等待后台核对和停止；尚未确认退出。" : "No recent task progress. Waiting for the worker to check and stop it; exit is not confirmed.")
            : (zh ? "正在安全停止执行；确认退出并核对结果后继续队列。" : "Safely stopping execution; the queue continues after exit and outcome checks.")}
      </p> : null}
      {data.worker.available && (data.worker.execution || (data.worker.status === "stale" && (data.worker.processing_task_count ?? 0) > 0))
        ? <button type="button" aria-expanded={recoveryGeneration === generation} className="btn-secondary min-h-11 px-3 text-sm" onClick={event => openRecovery(event.currentTarget)}>{zh ? "处理当前执行" : "Review current execution"}</button> : null}
      {recoveryGeneration === generation ? <AdminExecutionRecovery key={`execution:${generation}`} generation={generation} zh={zh} locale={resolvedLocale} onClose={() => {
        setRecoveryGeneration(null);
        if (recoveryTrigger.current?.isConnected) recoveryTrigger.current.focus({ preventScroll: true });
      }} /> : null}
      <div><h3 className="mb-2 text-sm font-semibold">{zh ? "存储" : "Storage"}</h3><dl className="divide-y divide-[var(--border)] border-y border-ui">{(["imports", "exports", "offline", "assets"] as const).map((key) => { const value = data.storage[key]; return <StatusRow key={key} label={({ imports: zh ? "导入资料" : "Imports", exports: zh ? "导出与归档" : "Exports & archives", offline: zh ? "离线包" : "Offline packages", assets: zh ? "附件" : "Attachments" })[key]}>{!value.available ? unavailable : <>{formatStorageBytes(value.bytes)} · {value.file_count} {value.kind === "object_records" ? (zh ? "对象（逻辑用量）" : "objects (logical size)") : (zh ? "文件" : "files")}{!value.complete ? <span className="block text-xs text-secondary">{zh ? "扫描不完整 · 仅已统计部分" : "Incomplete scan · counted portion only"}</span> : null}</>}</StatusRow>; })}</dl></div>
      {data.export_cleanup && (!data.export_cleanup.available || data.export_cleanup.pending_count > 0 || data.export_cleanup.failed_count > 0) ? <div><h3 className="mb-2 text-sm font-semibold">{zh ? "临时文件回收" : "Temporary file cleanup"}</h3><dl className="divide-y divide-[var(--border)] border-y border-ui"><StatusRow label={zh ? "等待释放" : "Pending reclamation"}>{data.export_cleanup.available ? `${data.export_cleanup.pending_count} · ${formatStorageBytes(data.export_cleanup.pending_bytes)}` : unavailable}</StatusRow>{data.export_cleanup.available && data.export_cleanup.failed_count > 0 ? <StatusRow label={zh ? "回收失败，等待重试" : "Failed, awaiting retry"}>{data.export_cleanup.failed_count}</StatusRow> : null}</dl></div> : null}
      {data.source_cleanup && (!data.source_cleanup.available || data.source_cleanup.pending_count > 0) ? <div className="text-sm">
        <h3 className="font-semibold">{zh ? "已放弃的导入来源" : "Discarded import sources"}</h3>
        <p className="mt-1 text-secondary">{!data.source_cleanup.available ? unavailable
          : zh ? `${data.source_cleanup.pending_count} 个会话待清理，可由原任务重试；其中 ${data.source_cleanup.blocked_count} 个需检查存储位置。`
            : `${data.source_cleanup.pending_count} sessions need cleanup; retry from their original tasks. ${data.source_cleanup.blocked_count} need a storage-location check.`}</p>
      </div> : null}
      {data.upload_cleanup && (!data.upload_cleanup.available || data.upload_cleanup.pending_count > 0) ? <p className="text-sm text-secondary">
        {!data.upload_cleanup.available ? unavailable : zh
          ? `${data.upload_cleanup.pending_count} 个已完成或已放弃上传待清理，${data.upload_cleanup.failed_count} 个等待重试。未完成来源受保护。`
          : `${data.upload_cleanup.pending_count} completed or discarded uploads await cleanup; ${data.upload_cleanup.failed_count} will be retried. Unfinished sources remain protected.`}
      </p> : null}
      <details className="border-t border-ui">
        <summary className="min-h-11 cursor-pointer content-center py-3 text-sm text-secondary">{zh ? "更多运行信息" : "More runtime information"}
          {[data.backup, data.restore].some(metric => !metric.available || (metric.record && ["FAILED", "UNKNOWN"].includes(metric.record.status))) ? <span className="ml-2 text-[var(--danger)]">{zh ? "归档记录需检查" : "Check archive records"}</span> : null}
        </summary>
        <p className="mb-3 text-xs leading-5 text-secondary">{zh
          ? "以下仅为应用 .cr 归档任务记录，不包含服务器备份；完成不代表文件仍可下载或已验证恢复。"
          : "These are application .cr archive task records; this does not include server backups. Completion does not verify file availability or recovery."}</p>
        <button type="button" className="btn-secondary mb-3 min-h-11 px-3 text-sm" onClick={event => openRecovery(event.currentTarget)}>{zh ? "查看执行与停止记录" : "View execution and stop records"}</button>
        <dl className="divide-y divide-[var(--border)] border-y border-ui">
          <StatusRow label={zh ? "最近应用归档" : "Latest application archive"}>{archive(data.backup)}</StatusRow>
          <StatusRow label={zh ? "最近应用恢复" : "Latest application restore"}>{archive(data.restore)}</StatusRow>
          <StatusRow label={zh ? "邮件配置" : "Email configuration"}>{data.mail.configured ? (zh ? "已配置（未测试投递）" : "Configured (delivery not tested)") : (zh ? "未配置" : "Not configured")}</StatusRow>
        </dl>
      </details>
      <CoreBackupStatus key={`backup:${generation}`} generation={generation} zh={zh} />
      <RuntimeVersions key={`versions:${generation}`} zh={zh} />
    </> : null}
  </section>;
}

// Mount only after the runtime endpoint has verified the root identity, and
// only read host/version information after the operator opens this disclosure.
function RuntimeVersions({ zh }: { zh: boolean }) {
  const [open, setOpen] = useState(false);
  const [tracking, setTracking] = useState(false);
  const id = useId();
  return <div className="border-t border-ui">
    <h3><button type="button" aria-controls={id} aria-expanded={open} onClick={() => setOpen(!open)}
      className="flex min-h-11 w-full items-center justify-between gap-3 text-left text-sm font-medium text-primary">
      {zh ? "版本更新" : "Version updates"}<ChevronDown aria-hidden="true" className={`size-4 shrink-0 text-secondary ${open ? "rotate-180" : ""}`} />
    </button></h3>
    {/* Collapsing the disclosure must not drop an in-flight monitor while the API is fenced. */}
    <div id={id} hidden={!open}>{(open || tracking) && <VersionUpdatePanel onTrackingChange={setTracking} />}</div>
  </div>;
}

function StatusRow({ label, children }: { label: string; children: ReactNode }) {
  return <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2 py-3 text-sm"><dt className="text-secondary">{label}</dt><dd className="min-w-0 text-right text-primary">{children}</dd></div>;
}
function formatStorageBytes(value: number) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 ** 2) return `${(value / 1024).toFixed(1)} KiB`;
  if (value < 1024 ** 3) return `${(value / 1024 ** 2).toFixed(1)} MiB`;
  return `${(value / 1024 ** 3).toFixed(1)} GiB`;
}

function CoreBackupStatus({ generation, zh }: { generation: number; zh: boolean }) {
  const client = useQueryClient();
  const key = ["admin", "core-backup", generation];
  const query = useQuery({ queryKey: key, queryFn: ({ signal }) => withRequestDeadline(
    next => adminApi.coreBackup(next), signal, 15_000), retry: false,
    refetchInterval: current => ["queued", "running"].includes(current.state.data?.state ?? "") ? 4_000 : 60_000 });
  const run = useMutation({ mutationFn: () => withRequestDeadline(
    next => adminApi.requestCoreBackup(next), new AbortController().signal, 15_000), retry: false,
    onSuccess: data => { if (generation === authenticationGeneration()) client.setQueryData(key, data); },
    onSettled: () => { if (generation === authenticationGeneration()) void query.refetch(); } });
  const value = query.isError ? undefined : query.data;
  const states = zh
    ? { idle: "等待首次备份", disabled: "未启用", offline: "备份服务离线", queued: "已排队", running: "正在备份", success: "已完成", failed: "上次备份失败", stale: "备份链已失效" }
    : { idle: "Awaiting first backup", disabled: "Disabled", offline: "Service offline", queued: "Queued", running: "Backing up", success: "Completed", failed: "Last run failed", stale: "Backup chain stale" };
  const busy = run.isPending || value?.state === "queued" || value?.state === "running";
  const enabled = value && value.state !== "disabled";
  const bytes = (size?: number | null) => size == null ? "—" : formatStorageBytes(size);
  return <section aria-label={zh ? "核心数据备份" : "Core data backup"} className="border-t border-ui pt-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h3 className="text-sm font-semibold">{zh ? "核心数据备份" : "Core data backup"}</h3>
      <span className="text-sm text-secondary" role="status">{value ? states[value.state] : query.isPending ? (zh ? "读取中…" : "Loading…") : (zh ? "无法读取" : "Unavailable")}</span>
    </div>
    {enabled ? <>
      <dl className="mt-2 divide-y divide-[var(--border)]">
        <StatusRow label={zh ? "最近成功" : "Last successful backup"}>{value.last_success ? new Date(value.last_success).toLocaleString(zh ? "zh-CN" : "en-US") : "—"}</StatusRow>
        <StatusRow label={zh ? "目标剩余空间" : "Destination space left"}>{value.target_available ? bytes(value.available_bytes) : (zh ? "目标不可用" : "Destination unavailable")}</StatusRow>
      </dl>
      {value.error || value.state === "offline" ? <p role="alert" className="mb-2 text-sm text-[var(--danger)]">{value.state === "stale" ? (zh ? "请检查复制槽和恢复点，保留原备份。" : "Check the replication slot and recovery point. Retain the previous backup.") : value.error === "insufficient_space" ? (zh ? "目标空间不足，请先腾出空间。" : "Free space at the destination before retrying.") : (zh ? "请检查宿主备份服务及目标连接。" : "Check the host backup service and destination connection.")}</p> : null}
      <details className="border-y border-ui text-sm"><summary className="cursor-pointer py-3 text-secondary">{zh ? "增量与复制状态" : "Changes and replication"}</summary>
        <dl><StatusRow label={zh ? "本次写入" : "Last write"}>{bytes(value.written_bytes)}</StatusRow>
          <StatusRow label="LSN">{value.lsn ?? "—"}</StatusRow>
          <StatusRow label={zh ? "未同步 / 保留的 WAL" : "Lag / retained WAL"}>{bytes(value.lag_bytes)} / {bytes(value.wal_bytes)}</StatusRow></dl>
      </details>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2"><span className="text-xs text-secondary">{zh ? "每日" : "Daily"} {value.schedule} · {value.timezone}</span>
        <button type="button" className="btn-secondary min-h-11 px-3 text-sm" disabled={busy || value.state === "offline"} onClick={() => run.mutate()}>{zh ? "立即备份" : "Back up now"}</button></div>
      {run.isError ? <p role="alert" className="mt-2 text-sm text-[var(--danger)]">{zh ? "未能确认请求，请刷新状态后再试。" : "Request unconfirmed. Refresh the status before retrying."}</p> : null}
    </> : query.isError ? <button type="button" className="btn-secondary mt-2 min-h-11 px-3 text-sm" onClick={() => void query.refetch()}>{zh ? "重试" : "Retry"}</button> : null}
  </section>;
}
