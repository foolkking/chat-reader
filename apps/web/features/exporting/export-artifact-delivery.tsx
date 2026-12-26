"use client";

import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Download, RefreshCw } from "lucide-react";
import { exportArtifactApi } from "../../lib/api";
import { ExportUsage, type ExportUsageState } from "../../lib/export-usage";
import { authenticationGeneration } from "../../lib/offline-access";
import type { BackgroundTaskRead } from "../../lib/types";
import { usePreferences } from "../../components/preferences-provider";

export function ExportArtifactDelivery(props: { artifactId: string; scope: string; label?: string; single?: boolean; onRegenerated?: (task: BackgroundTaskRead) => void }) {
  // A new artifact needs its own request key, state and session, even when React
  // keeps the containing task row or dialog mounted.
  return <Delivery key={`${props.scope}:${props.artifactId}`} {...props} />;
}

function Delivery({ artifactId, scope, label, single, onRegenerated }: { artifactId: string; scope: string; label?: string; single?: boolean; onRegenerated?: (task: BackgroundTaskRead) => void }) {
  const zh = usePreferences().resolvedLocale === "zh-CN";
  const client = useQueryClient();
  const usage = useRef<ExportUsage | null>(null);
  const [state, setState] = useState<ExportUsageState>({ status: null, error: false });
  const [busy, setBusy] = useState<"download" | "regenerate" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [handedOff, setHandedOff] = useState(false);
  const lock = useRef(false), mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    const session = new ExportUsage(artifactId, scope);
    usage.current = session;
    const stop = session.observe(setState);
    const resume = () => void session.refresh();
    window.addEventListener("online", resume);
    return () => { mounted.current = false; stop(); window.removeEventListener("online", resume); };
  }, [artifactId, scope]);
  const available = state.status?.status === "available";
  const expired = !!state.status && !available;
  const retentionSeconds = state.status?.retention_seconds;
  const availableNotice = retentionSeconds != null && retentionSeconds > 0
    ? (zh ? `临时下载，生成后保留 ${Math.ceil(retentionSeconds / 60)} 分钟。` : `Temporary download, retained for ${Math.ceil(retentionSeconds / 60)} minutes after generation.`)
    : (zh ? "临时下载，到期后可重新生成。" : "Temporary download. Generate it again after expiry.");
  async function act(action: "download" | "regenerate") {
    if (lock.current) return;
    lock.current = true; setBusy(action); setError(null); setHandedOff(false);
    const generation = authenticationGeneration();
    try {
      if (action === "download") {
        const session = usage.current;
        if (!session) throw new Error("Export closed");
        await session.download();
        if (mounted.current && session === usage.current && generation === authenticationGeneration()) setHandedOff(true);
      } else {
        // The task center can remount while a receipt is missing. Keep the
        // same request scoped to this artifact and signed-in account.
        const receiptKey = ["regenerate-export", generation, artifactId] as const;
        const key = client.getQueryData<string>(receiptKey) ?? crypto.randomUUID();
        client.setQueryData(receiptKey, key);
        const task = await exportArtifactApi.regenerate(artifactId, key);
        if (generation !== authenticationGeneration()) return;
        if (task.status === "failed" || task.status === "cancelled") {
          client.removeQueries({ queryKey: receiptKey, exact: true });
        }
        client.setQueryData(["task", task.job_id], task);
        // The result owner can outlive this delivery control (e.g. a background
        // continuation refresh temporarily hides it). Bind the new job as soon
        // as the server accepts it, even if only this child was unmounted.
        onRegenerated?.(task);
        if (!onRegenerated) {
          client.setQueryData(["requested-export", generation], task);
          if (mounted.current) window.dispatchEvent(new Event("chat-reader:open-task-center"));
        }
        for (const key of ["active-tasks", "personal-archive-tasks", "system-archive-tasks"]) {
          void client.invalidateQueries({ queryKey: [key] });
        }
      }
    } catch {
      if (mounted.current && generation === authenticationGeneration()) {
        setError(action === "download" ? (zh ? "无法开始下载，请检查连接并重试。" : "Could not start the download. Check your connection and retry.") : (zh ? "重新生成失败，请重试；来源已删除时请返回重新选择。" : "Could not regenerate. Retry, or choose another source if it was deleted."));
        void usage.current?.refresh();
      }
    } finally { lock.current = false; if (mounted.current) setBusy(null); }
  }
  if (!single && available && state.status?.parts?.length) return <div className="grid min-w-0 gap-3" data-testid="export-parts-delivery">
    <p className="text-sm text-primary">{zh ? `共 ${state.status.parts.length} 包，请下载全部分包。` : `${state.status.parts.length} parts. Download all parts.`}</p>
    {state.status.parts.map(part => <div key={part.artifact_id} className="min-w-0 border-b border-ui pb-3 last:border-0">
      <p className="mb-1 break-all text-xs text-secondary">{part.filename} · {(part.byte_size / 1_000_000).toLocaleString(undefined, { maximumFractionDigits: 2 })} MB</p>
      <ExportArtifactDelivery single artifactId={part.artifact_id} scope={`${scope}:part-${part.part_index}`}
        label={zh ? `下载第 ${part.part_index} 包` : `Download part ${part.part_index}`} onRegenerated={onRegenerated} />
    </div>)}
  </div>;
  return <div className="grid min-w-0 gap-2" data-testid="export-artifact-delivery">
    {state.error ? <button type="button" className="btn-secondary min-h-11 px-3 text-sm" onClick={() => void usage.current?.refresh()}>{zh ? "下载状态暂不可用，重试" : "Download status unavailable; retry"}</button> : <button type="button" data-testid="task-result-download" disabled={!!busy || !state.status} onClick={() => void act(expired ? "regenerate" : "download")} className="btn-primary inline-flex min-h-11 items-center justify-center gap-2 px-3 text-sm disabled:opacity-60">
      {expired ? <RefreshCw className="h-4 w-4 shrink-0" aria-hidden /> : <Download className="h-4 w-4 shrink-0" aria-hidden />}
      {busy === "download" ? (zh ? "正在开始下载…" : "Starting download…") : busy === "regenerate" ? (zh ? "正在创建任务…" : "Creating task…") : !state.status ? (zh ? "正在读取下载状态…" : "Checking download…") : expired ? (zh ? "重新生成" : "Generate again") : label ?? (zh ? "下载结果" : "Download result")}
    </button>}
    <p className="text-xs leading-5 text-secondary" role="status">{expired ? (zh ? "临时文件已失效，将按原选项从当前资料重新生成。" : "This temporary file is no longer available. Regeneration uses the original options and current data.") : available ? availableNotice : null}</p>
    {handedOff && available ? <p role="status" className="text-sm text-secondary">{zh ? "下载已交给浏览器。" : "Download handed to your browser."}</p> : null}
    {error ? <p role="alert" className="text-sm text-[var(--danger)]">{error}</p> : null}
  </div>;
}
