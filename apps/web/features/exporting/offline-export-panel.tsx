"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronDown, Download, FileArchive, FileJson2, FileText } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { usePreferences } from "../../components/preferences-provider";
import { offlineDb } from "../../lib/offline-db";
import { exportOfflineConversation, type OfflineExportFormat } from "../../lib/offline-export";
import { OfflineFileWriter } from "../../lib/offline-file-writer";
import { ContextPackageDelivery } from "./export-panel";

type ExportResultState = {
  url?: string;
  filename: string;
  contextPackage: boolean;
  missingAttachmentCount: number;
  unavailableAnnotationAnchorCount: number;
};

type SavePicker = (options: { suggestedName: string }) => Promise<FileSystemFileHandle>;
type PanelProps = { conversationId: string; maintenance?: boolean };

function savePicker() {
  return (window as Window & { showSaveFilePicker?: SavePicker }).showSaveFilePicker?.bind(window);
}

export function OfflineExportPanel(props: PanelProps) {
  return <OfflineExportForm key={props.conversationId} {...props} />;
}

function OfflineExportForm({ conversationId, maintenance = false }: PanelProps) {
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const [format, setFormat] = useState<OfflineExportFormat>("context");
  const [includeContinuation, setIncludeContinuation] = useState(true);
  const [includeAttachments, setIncludeAttachments] = useState(false);
  const [includeDescription, setIncludeDescription] = useState(false);
  const [includeAnnotations, setIncludeAnnotations] = useState(false);
  const [includeNotebook, setIncludeNotebook] = useState(false);
  const [direct, setDirect] = useState(false);
  const [canSave, setCanSave] = useState(false);
  const active = useRef<AbortController | null>(null);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ExportResultState | null>(null);
  const suffix = format === "context" ? ".context.zip" : format === "canjson" ? includeAttachments ? ".context.zip" : ".canonical.jsonl" : includeAttachments ? "-markdown.zip" : ".md";
  const attachmentCountQuery = useQuery({
    queryKey: ["offline-export-attachment-count", conversationId],
    queryFn: () => offlineDb.attachments.where("conversation_id").equals(conversationId).count(),
    staleTime: 10_000,
    networkMode: "always",
  });

  useEffect(() => () => {
    if (result?.url) URL.revokeObjectURL(result.url);
  }, [result]);

  useEffect(() => {
    setCanSave(Boolean(savePicker()));
    return () => active.current?.abort();
  }, []);

  function resetResult() {
    setError(null);
    setResult(null);
  }

  async function generate() {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setGenerating(true);
    setError(null);
    let savedName = "";
    try {
      const exported = await exportOfflineConversation(conversationId, {
        format,
        includeAttachments,
        includeDescription,
        includeAnnotations,
        includeNotebook,
        includeContinuation,
        signal: controller.signal,
        openFile: direct ? async check => {
          const pick = savePicker();
          if (!pick) throw new Error("File picker is unavailable.");
          const handle = await pick({ suggestedName: `conversation${suffix}` });
          check();
          savedName = handle.name;
          return new OfflineFileWriter(handle, check);
        } : undefined,
      });
      if (controller.signal.aborted && exported.blob) return;
      setResult({
        url: exported.blob ? URL.createObjectURL(exported.blob) : undefined,
        filename: savedName || exported.filename,
        contextPackage: exported.contextPackage,
        missingAttachmentCount: exported.missingAttachmentCount,
        unavailableAnnotationAnchorCount: exported.unavailableAnnotationAnchorCount,
      });
    } catch (reason) {
      if (controller.signal.aborted || (reason instanceof DOMException && reason.name === "AbortError")) return;
      if (!direct && canSave && reason instanceof Error && /256 MiB|16 MiB|ZIP32/.test(reason.message)) {
        setDirect(true);
        setError(zh ? "这个导出超出浏览器内存保护范围。请选择保存位置，直接写入文件。" : "This export exceeds the in-memory limit. Choose a location to write it directly to a file.");
      } else if (reason instanceof DOMException && ["QuotaExceededError", "NotAllowedError", "NoModificationAllowedError"].includes(reason.name)) {
        setError(zh ? "无法写入文件。请检查可用空间和写入权限，或换一个保存位置。" : "Unable to write the file. Check free space and write permission or choose a different location.");
      } else {
        setError(reason instanceof Error ? localizeOfflineExportError(reason.message, zh) : (zh ? "无法生成离线导出。" : "Unable to create the offline export."));
      }
    } finally {
      active.current = null;
      setGenerating(false);
    }
  }

  return (
    <section className="min-w-0 space-y-5" data-testid="offline-export-panel">
      <fieldset disabled={generating} className="min-w-0 space-y-5">
      <div className="rounded-lg bg-subtle px-3 py-2 text-xs leading-5 text-secondary">
        {zh ? "离线导出使用当前已下载快照，不连接服务器。未缓存的附件只保留元数据。" : "Offline export uses the downloaded snapshot and never contacts the server. Uncached files remain as metadata only."}
      </div>
      {!maintenance ? <div className="grid grid-cols-1 gap-1 rounded-lg bg-subtle p-1 sm:grid-cols-3" role="group" aria-label={zh ? "导出格式" : "Export format"}>
        <FormatButton active={format === "context"} onClick={() => { setFormat("context"); resetResult(); }} icon={<FileArchive className="h-4 w-4" />} label={zh ? "交给 AI" : "For AI"} />
        <FormatButton active={format === "canjson"} onClick={() => { setFormat("canjson"); resetResult(); }} icon={<FileJson2 className="h-4 w-4" />} label="CanJSON" />
        <FormatButton active={format === "markdown"} onClick={() => { setFormat("markdown"); resetResult(); }} icon={<FileText className="h-4 w-4" />} label="Markdown" />
      </div> : null}
      <div className="space-y-2">
        <label className="flex min-h-11 items-center justify-between gap-4 rounded-lg border border-ui px-3 text-sm text-primary">
          <span className="min-w-0"><span className="block font-medium">{zh ? "包含已缓存附件" : "Include cached attachments"}</span><span className="block text-xs leading-5 text-secondary">{attachmentCountQuery.isLoading ? (zh ? "正在读取附件记录…" : "Reading attachment records…") : attachmentCountQuery.isError ? (zh ? "附件记录数暂时无法确认" : "Attachment count unavailable") : (zh ? `${attachmentCountQuery.data ?? 0} 个附件记录` : `${attachmentCountQuery.data ?? 0} attachment records`)}</span></span>
          <input type="checkbox" checked={includeAttachments} onChange={(event) => { setIncludeAttachments(event.target.checked); resetResult(); }} className="h-5 w-5 accent-[var(--accent)]" />
        </label>
        {attachmentCountQuery.isError ? <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-[var(--color-semantic-warning-soft)] px-3 py-2 text-xs leading-5 text-[var(--color-semantic-warning)]">
          <span>{zh ? "导出仍可继续；重试后可确认当前离线副本中的附件数量。" : "You can still export; retry to confirm the attachment count in this offline copy."}</span>
          <button type="button" className="min-h-9 rounded-md px-2 font-medium text-primary hover:bg-surface disabled:opacity-60" disabled={attachmentCountQuery.isFetching} onClick={() => void attachmentCountQuery.refetch()}>{attachmentCountQuery.isFetching ? (zh ? "正在重试…" : "Retrying…") : (zh ? "重试读取" : "Retry count")}</button>
        </div> : null}
      </div>
      <details className="group rounded-lg border border-ui bg-surface">
        <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-3 px-3 text-sm font-medium text-primary"><span>{zh ? "更多内容选项" : "More content options"}</span><ChevronDown className="h-4 w-4 text-secondary transition-transform group-open:rotate-180" /></summary>
        <div className="space-y-1 border-t border-ui p-2">
          {format === "context" || (format === "canjson" && includeAttachments) ? <CompactOption checked={includeContinuation} onChange={(value) => { setIncludeContinuation(value); resetResult(); }} label={zh ? "携带已缓存的接续文件" : "Include cached continuation files"} /> : null}
          <CompactOption checked={includeDescription} onChange={(value) => { setIncludeDescription(value); resetResult(); }} label={zh ? "包含对话简介" : "Include conversation description"} />
          <CompactOption checked={includeAnnotations} onChange={(value) => { setIncludeAnnotations(value); resetResult(); }} label={zh ? "包含批注" : "Include annotations"} />
          <CompactOption checked={includeNotebook} onChange={(value) => { setIncludeNotebook(value); resetResult(); }} label={zh ? "包含笔记" : "Include notebook"} />
          {canSave ? <CompactOption checked={direct} onChange={(value) => { setDirect(value); resetResult(); }} label={zh ? "直接写入本地文件（适合大文件）" : "Write directly to disk for large exports"} /> : null}
        </div>
      </details>
      <div className="rounded-lg bg-subtle px-3 py-3 text-sm leading-6 text-secondary">
        <div className="mb-1 flex items-center gap-2 font-medium text-primary">{includeAttachments || format === "context" ? <FileArchive className="h-4 w-4" /> : format === "canjson" ? <FileJson2 className="h-4 w-4" /> : <FileText className="h-4 w-4" />}<span>{suffix}</span></div>
        <p>{zh ? "导出只包含该离线副本中已有的当前版本数据。" : "The export contains the current-version data available in this offline copy."}</p>
      </div>
      </fieldset>
      {result && !result.url ? <div className="flex flex-wrap items-center gap-2">
        <span role="status" className="min-w-0 flex-1 break-all text-sm text-primary">{zh ? `已保存 ${result.filename}` : `Saved ${result.filename}`}</span>
        <button type="button" className="min-h-11 px-2 text-sm text-primary underline" onClick={resetResult}>{zh ? "再次导出" : "Export again"}</button>
      </div> : null}
      {result ? result.contextPackage ? (
        <ContextPackageDelivery downloadUrl={result.url ?? ""} downloadControl={result.url ? undefined : false} downloadFilename={result.filename} defaultSkillLocale={zh ? "zh-CN" : "en"} offline purpose={maintenance ? "maintenance" : "acquisition"} />
      ) : result.url ? (
        <a href={result.url} download={result.filename} className="inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-lg bg-[var(--text)] px-4 text-sm font-medium text-[var(--surface)] hover:opacity-85"><Download className="h-4 w-4" />{zh ? "下载导出文件" : "Download export"}</a>
      ) : null : (
        <div className="flex gap-2">
          <button type="button" disabled={generating} onClick={() => void generate()} className="inline-flex min-h-11 min-w-0 flex-1 items-center justify-center gap-2 rounded-lg bg-[var(--text)] px-4 text-sm font-medium text-[var(--surface)] hover:opacity-85 disabled:cursor-wait disabled:opacity-60"><FileArchive className="h-4 w-4" />{generating ? (zh ? "正在本地生成…" : "Generating locally…") : direct ? (zh ? "选择位置并保存…" : "Choose location and save…") : (zh ? "生成离线导出" : "Generate offline export")}</button>
          {generating ? <button type="button" className="min-h-11 rounded-lg border border-ui px-3 text-sm text-primary" onClick={() => active.current?.abort()}>{zh ? "取消导出" : "Cancel export"}</button> : null}
        </div>
      )}
      {result?.missingAttachmentCount ? <p className="text-xs leading-5 text-secondary">{zh ? `${result.missingAttachmentCount} 个附件未缓存，已保留元数据但未写入文件。` : `${result.missingAttachmentCount} uncached attachments remain as metadata and were not written as files.`}</p> : null}
      {result?.unavailableAnnotationAnchorCount ? <p role="status" className="text-xs leading-5 text-secondary">{zh ? `${result.unavailableAnnotationAnchorCount} 条批注已保留引用文字，但原消息版本未缓存。联网更新离线副本后可补齐。` : `${result.unavailableAnnotationAnchorCount} annotations retain their quotes, but their original message versions are not cached. Update the offline copy online to include them.`}</p> : null}
      {error ? <p role="alert" className="rounded-md bg-[var(--danger-soft)] px-3 py-2 text-sm text-[var(--danger)]">{error}</p> : null}
    </section>
  );
}

function FormatButton({ active, onClick, icon, label }: { active: boolean; onClick: () => void; icon: React.ReactNode; label: string }) {
  return <button type="button" onClick={onClick} className={`flex min-h-10 items-center justify-center gap-2 rounded-md px-3 text-sm ${active ? "bg-surface font-medium text-primary shadow-sm" : "text-secondary hover:text-primary"}`}>{icon}{label}</button>;
}

function CompactOption({ checked, onChange, label }: { checked: boolean; onChange: (checked: boolean) => void; label: string }) {
  return <label className="flex min-h-10 items-center justify-between gap-3 rounded-md px-2 text-sm text-primary hover:bg-subtle"><span>{label}</span><input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} className="h-4 w-4 accent-[var(--accent)]" /></label>;
}

function localizeOfflineExportError(message: string, zh: boolean): string {
  const normalized = message.toLocaleLowerCase();
  if (normalized.includes("16 mib") || normalized.includes("zip32")) {
    return zh ? "浏览器无法在内存中生成这么大的文件。请使用支持直接写入文件的浏览器，或联网后导出。" : "This file is too large for an in-memory export. Use a browser with direct file saving or export online.";
  }
  if (normalized.includes("256 mib")) {
    return zh
      ? "离线导出超过 256 MiB 浏览器安全上限，请联网后导出。"
      : "This offline export exceeds the 256 MiB browser safety limit. Export it while online instead.";
  }
  if (normalized.includes("offline conversation was not found")) {
    return zh
      ? "找不到当前离线对话，请重新打开离线资料库后重试。"
      : "This offline conversation is no longer available. Reopen the offline library and try again.";
  }
  return zh
    ? "无法从当前离线副本生成导出，请重试。"
    : "Unable to create an export from this offline copy. Try again.";
}
