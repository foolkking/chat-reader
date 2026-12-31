"use client";

import { liveQuery } from "dexie";
import { X } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useDialogFocus } from "../../components/use-dialog-focus";
import { usePreferences } from "../../components/preferences-provider";
import { measureOfflineStorage, offlineDb, type OfflineConversationRecord, type OfflineSpaceSummary as SpaceSummary } from "../../lib/offline-db";
import type { OfflineAssetMode } from "../../lib/offline-downloads";
import { filterInventory, inventoryBytes, inventoryRows, type CopySize, type InventoryOrder, type InventoryRow, type InventoryView } from "../../lib/offline-inventory";
import type { OfflineCatalogResponse } from "../../lib/types";
import { OfflineSpaceSummary } from "./offline-space-summary";
import type { CopyAction, useCopyActions } from "./use-copy-actions";

type Props = {
  initial: InventoryView;
  copies: OfflineConversationRecord[];
  catalog?: OfflineCatalogResponse;
  catalogError: boolean;
  online: boolean;
  mode: OfflineAssetMode;
  actions: ReturnType<typeof useCopyActions>;
  onMode: (mode: OfflineAssetMode) => void;
  onOpen: (id: string) => void;
  onClose: () => void;
  refresh: () => void;
  downloadLabel?: string;
  downloadStatusError: boolean;
  readingDownloadStatus: boolean;
  onRetryDownloadStatus: () => void;
};

const control = "min-h-10 min-w-0 max-w-full rounded-md border border-ui bg-surface px-2 text-sm text-primary";
const secondary = "btn-secondary min-h-10 px-3 text-sm";
const primary = "btn-primary min-h-10 px-3 text-sm";
const pageSize = 40;

export function CopyManager({ initial, copies, catalog, catalogError, online, mode, actions, onMode, onOpen, onClose, refresh,
  downloadLabel, downloadStatusError, readingDownloadStatus, onRetryDownloadStatus }: Props) {
  const zh = usePreferences().resolvedLocale === "zh-CN";
  const t = (cn: string, en: string) => zh ? cn : en;
  const root = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const statusFilter = useRef<HTMLSelectElement>(null);
  const actionOpener = useRef<HTMLButtonElement>(null);
  const retryFocused = useRef(false);
  const [view, setView] = useState(initial);
  const [query, setQuery] = useState("");
  const [project, setProject] = useState("");
  const [filter, setFilter] = useState("");
  const [order, setOrder] = useState<InventoryOrder>(initial === "storage" ? "size" : "recent");
  const [selected, setSelected] = useState(new Set<string>());
  const [limit, setLimit] = useState(pageSize);
  const [pending, setPending] = useState(new Set<string>());
  const [pendingError, setPendingError] = useState(false);
  const [pendingReady, setPendingReady] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [measurement, setMeasurement] = useState<{ source: OfflineConversationRecord[]; attempt: number; summary?: SpaceSummary; sizes: Map<string, CopySize> | null } | null>(null);
  const sizes = measurement?.source === copies && measurement.attempt === attempt ? measurement.sizes : null;
  const measuring = view === "storage" && (measurement?.source !== copies || measurement.attempt !== attempt);
  const available = view === "download";
  const canDownload = online && !!catalog && !catalogError;
  const { busy, notice, clearNotice } = actions;
  useDialogFocus({ open: true, rootRef: root, onClose: () => { if (!busy) onClose(); } });

  // Pending-edit checks can disable the opener before the confirmation mounts.
  useLayoutEffect(() => {
    if (busy) return;
    const button = actionOpener.current;
    actionOpener.current = null;
    if (button?.isConnected && document.activeElement === document.body) button.focus();
  }, [busy]);

  useLayoutEffect(() => {
    if (downloadStatusError || !retryFocused.current) return;
    retryFocused.current = false;
    if (document.activeElement === document.body) search.current?.focus();
  }, [downloadStatusError]);

  useEffect(() => {
    const db = offlineDb;
    const subscription = liveQuery(async () => {
      const ids = new Set<string>();
      await db.outbox.each(row => { ids.add(row.conversation_id); });
      await db.settings.where("key").startsWithAnyOf("sync-conflict:", "notebook-draft:", "source-editor-draft:", "annotation-comment-draft:", "continuation-draft:")
        .each(row => { ids.add((row.value as { conversation_id: string }).conversation_id); });
      return ids;
    }).subscribe({ next: ids => { setPending(ids); setPendingError(false); setPendingReady(true); }, error: () => setPendingError(true) });
    return () => subscription.unsubscribe();
  }, [attempt]);
  useEffect(() => {
    if (view !== "storage") return;
    const controller = new AbortController();
    void measureOfflineStorage(controller.signal).then(({ sizes, summary }) => {
      if (!controller.signal.aborted) setMeasurement({ source: copies, attempt, summary, sizes: summary.cacheReadFailed ? null : sizes });
    }).catch(() => { if (!controller.signal.aborted) setMeasurement({ source: copies, attempt, sizes: null }); });
    return () => controller.abort();
  }, [view, copies, attempt]);

  const rows = useMemo(() => inventoryRows(copies, canDownload ? catalog : undefined, available), [copies, catalog, available, canDownload]);
  const projects = new Map(rows.map(row => [row.project ?? "-", row.projectName ?? t("未归类", "Unclassified")]));
  const activeProject = projects.has(project) ? project : "";
  const attachmentFilterUnavailable = (filter === "cached" || filter === "missing") && !sizes;
  const waiting = attachmentFilterUnavailable || (filter === "pending" && pendingError) || (filter === "updates" && !canDownload);
  const filtered = useMemo(() => waiting ? [] : filterInventory(rows, query, activeProject, order, filter, sizes, pending),
    [rows, query, activeProject, order, filter, sizes, pending, waiting]);
  const chosen = rows.filter(row => selected.has(row.id));
  // A failed measurement says nothing about which copies are still selected.
  // Keep their local titles available without presenting them as filter matches.
  const listed = attachmentFilterUnavailable ? chosen : filtered;
  const all = filtered.length > 0 && filtered.every(row => selected.has(row.id));
  const visibleSelected = listed.filter(row => selected.has(row.id)).length;
  const hiddenCount = chosen.length - visibleSelected;
  const canClean = pendingReady && !pendingError && !downloadStatusError && !readingDownloadStatus && !downloadLabel;
  const cleanupBlocked = busy || !canClean || hiddenCount > 0 || (view === "storage" && !sizes);
  const total = (items: InventoryRow[], field: "files" | "records") => items.reduce((n, row) => n + (sizes?.get(row.id)?.[field] ?? 0), 0);
  const cached = chosen.filter(row => sizes?.get(row.id)?.available);
  const releasable = (items: InventoryRow[]) => total(items.filter(row => !pending.has(row.id)), "files");
  const protectedCount = chosen.filter(row => pending.has(row.id)).length;
  const noNetwork = !canDownload || busy;
  const resetList = () => { setLimit(pageSize); list.current?.scrollTo(0, 0); };
  const focusFilters = () => (statusFilter.current ?? search.current)?.focus();
  const clearFilters = () => { setProject(""); setQuery(""); setFilter(""); resetList(); focusFilters(); };
  function changeView(next: InventoryView) {
    if (next === view) return;
    if (available !== (next === "download")) { setSelected(new Set()); setProject(""); setQuery(""); }
    setView(next);
    setOrder(next === "storage" ? "size" : "recent");
    setFilter("");
    if (!notice?.jobs) clearNotice();
    resetList();
  }
  function toggle(items: InventoryRow[], value: boolean) {
    const next = new Set(selected);
    for (const row of items) {
      if (value) next.add(row.id);
      else next.delete(row.id);
    }
    setSelected(next);
    clearNotice();
  }
  function retry() {
    setAttempt(value => value + 1);
    refresh();
  }
  async function act(kind: CopyAction, items: InventoryRow[], policy = mode) {
    const trigger = document.activeElement;
    actionOpener.current = trigger instanceof HTMLButtonElement && root.current?.contains(trigger) ? trigger : null;
    const handled = await actions.run(kind, items, policy, sizes ? total(items, "files") : undefined);
    if (handled.length) {
      setSelected(previous => {
        const next = new Set(previous);
        for (const id of handled) next.delete(id);
        return next;
      });
      if (kind === "remove" || kind === "clear") setAttempt(value => value + 1);
    }
  }
  const views = [["copies", t("已下载", "Downloaded")], ["download", t("下载对话", "Download")], ["storage", t("空间管理", "Storage")]] as const;
  const date = (value?: string | null) => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleDateString(zh ? "zh-CN" : "en-US") : "—";

  return createPortal(<div role="dialog" aria-modal="true" aria-labelledby="copy-manager-title" className="fixed inset-0 z-[330] flex items-end justify-center bg-[var(--overlay)] sm:items-center sm:p-5">
    <div tabIndex={-1} ref={root} className="flex h-[100dvh] min-h-0 w-full max-w-4xl flex-col bg-raised text-sm text-primary shadow-2xl outline-none sm:h-[min(88dvh,52rem)] sm:rounded-xl">
      <header className="flex shrink-0 items-center justify-between gap-3 px-4 pt-2 sm:px-5">
        <h2 id="copy-manager-title" className="text-lg font-semibold">{t("离线资料库", "Offline library")}</h2>
        <button type="button" disabled={busy} onClick={onClose} aria-label={t("关闭管理", "Close manager")} className="grid h-11 w-11 place-items-center rounded-lg hover:bg-subtle"><X className="h-5 w-5" /></button>
      </header>
      <div className="flex shrink-0 gap-4 border-b border-ui px-4 sm:gap-6 sm:px-5">
        {views.map(([key, name]) => <button key={key} type="button" aria-pressed={view === key} disabled={busy}
          className={`min-h-11 border-b-2 font-medium ${view === key ? "border-[var(--accent)] text-primary" : "border-transparent text-secondary"}`}
          onClick={() => changeView(key)}>{name}{key === "copies" ? ` ${copies.length}` : ""}</button>)}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-3 sm:px-5" ref={list}>
        {view === "storage" && <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-3 text-sm tabular-nums" role="status">
          {measuring ? t("正在统计本机占用…", "Measuring local storage…") : sizes ? <>
            <strong>{t("本机副本约", "Local copies ≈")} {inventoryBytes(total(rows, "records") + total(rows, "files"))}</strong>
            <span>{t("正文与索引约", "Records ≈")} {inventoryBytes(total(rows, "records"))}</span>
            <span>{t("已缓存附件", "Cached files")} {inventoryBytes(total(rows, "files"))}</span>
            {canClean && <span>{t("可清理附件约", "Removable files ≈")} {inventoryBytes(releasable(rows))}</span>}
          </> : t("无法统计占用。可继续阅读，重新统计后再清理。", "Could not measure storage. You can still read copies. Measure again before cleanup.")}
          <button className="min-h-9 text-[var(--link)]" disabled={busy} aria-disabled={measuring || busy} onClick={() => { if (!measuring) retry(); }}>{t("重新统计", "Measure again")}</button>
        </div>}
        {view === "storage" && !measuring && measurement?.summary && <OfflineSpaceSummary summary={measurement.summary} />}
        <div className="grid grid-cols-2 gap-2 py-3 sm:flex sm:flex-wrap">
          <input ref={search} type="search" value={query} className={`${control} col-span-2 w-full grow sm:w-44`} placeholder={t("搜索对话标题或项目", "Search titles or projects")}
            aria-label={t("搜索对话标题或项目", "Search titles or projects")} onChange={e => { setQuery(e.target.value); resetList(); }} />
          <select className={`${control} ${available ? "" : "col-span-2"} sm:w-40`} aria-label={t("筛选项目", "Filter project")} value={activeProject} onChange={e => { setProject(e.target.value); resetList(); }}>
            <option value="">{t("全部项目", "All projects")}</option>
            {[...projects].map(([id, title]) => <option key={id} value={id}>{title}</option>)}
          </select>
          {!available && <select ref={statusFilter} className={control} aria-label={t("筛选状态", "Filter status")} value={filter} onChange={e => { setFilter(e.target.value); resetList(); }}>
            <option value="">{t("全部状态", "All states")}</option>
            <option disabled={!canDownload} value="updates">{t("有更新", "Updates")}</option>
            <option disabled={pendingError} value="pending">{t("待同步", "Pending edits")}</option>
            {view === "storage" && <><option disabled={!sizes} value="cached">{t("有附件缓存", "Cached files")}</option><option disabled={!sizes} value="missing">{t("缺原件", "Missing files")}</option></>}
          </select>}
          <select className={control} aria-label={t("排序方式", "Sort order")} value={order} onChange={e => { setOrder(e.target.value as InventoryOrder); resetList(); }}>
            <option value="recent">{available ? t("最近更新", "Recently changed") : t("最近阅读", "Recently read")}</option>
            {!available && <option value="downloaded">{t("最近下载", "Last saved")}</option>}
            <option value="title">{t("标题", "Title")}</option>
            {view !== "copies" && <option value="size">{available ? t("完整内容估算", "Full size estimate") : t("占用最大", "Largest first")}</option>}
            {view === "storage" && <option value="files">{t("附件最大", "Largest files")}</option>}
          </select>
        </div>
        {view !== "storage" && <label className="mb-2 flex flex-wrap items-center gap-2 text-xs text-secondary">
          {available ? t("下载内容", "Download") : t("更新内容", "Update")}
          <select className={control} value={mode} disabled={busy} onChange={e => onMode(e.target.value as OfflineAssetMode)}>
            <option value="none">{t("正文及附件信息", "Text and file details")}</option>
            <option value="small">{t("含小附件（≤10 MiB）", "With files ≤10 MiB")}</option>
            <option value="all">{t("含全部附件", "With all files")}</option>
          </select>
        </label>}
        {!canDownload && <p role="status" className="py-2 text-secondary">{!online ? view === "storage" && !sizes ? t("离线中，可阅读本机副本。", "Offline. Local copies remain readable.")
          : t("离线中，可阅读和清理本机副本。", "Offline. Local reading and cleanup are available.")
          : catalogError ? t("在线目录暂不可用。", "Online catalog unavailable.") : t("正在读取在线目录…", "Checking online catalog…")}
          {online && catalogError && <button onClick={retry} className="ml-2 min-h-10 text-[var(--link)]">{t("重试", "Retry")}</button>}</p>}
        {pendingError && <p role="alert">{t("无法核对待同步修改。", "Unable to check pending changes.")} <button className={secondary} onClick={retry}>{t("重试", "Retry")}</button></p>}
        {attachmentFilterUnavailable && <div className="flex flex-wrap items-center justify-between gap-x-2 border-b border-ui text-sm text-secondary">
          <span role="status">{chosen.length ? t("附件筛选暂不可用，仅显示已选副本。", "File filter unavailable. Showing selected copies only.")
            : t("附件筛选暂不可用。", "File filter unavailable.")}</span>
          <button className="min-h-10 text-[var(--link)]" disabled={busy} onClick={clearFilters}>{t("清除筛选", "Clear filters")}</button>
        </div>}
        {!!filtered.length && <label className="flex min-h-11 items-center gap-3 border-b border-ui text-xs text-secondary">
          <input type="checkbox" className="h-4 w-4 accent-[var(--accent)]" checked={all} disabled={busy}
            ref={box => { if (box) box.indeterminate = !all && visibleSelected > 0; }} onChange={event => toggle(filtered, event.target.checked)} />
          {t(`全选筛选结果（${filtered.length}）`, `Select all results (${filtered.length})`)}
        </label>}
        <ul className="divide-y divide-[var(--border)]">
          {listed.slice(0, limit).map(row => {
            const size = sizes?.get(row.id);
            const checked = selected.has(row.id);
            const name = row.title || t("无标题", "Untitled");
            return <li key={row.id} className={`grid grid-cols-[1.25rem_minmax(0,1fr)_auto] items-center gap-x-2 gap-y-1 py-2 sm:gap-x-3 ${view === "storage" ? "sm:grid-cols-[1.25rem_minmax(0,1fr)_auto_6rem]" : "sm:grid-cols-[1.25rem_minmax(0,1fr)_auto_auto]"} ${checked ? "bg-[var(--accent-soft)]" : ""}`}>
              <label className="row-start-1 flex min-h-11 w-5 items-center">
                <input type="checkbox" aria-label={t(`选择 ${name}`, `Select ${name}`)} className="h-4 w-4 accent-[var(--accent)]"
                  checked={checked} disabled={busy} onChange={e => {
                    if (attachmentFilterUnavailable && !e.target.checked) {
                      const item = e.currentTarget.closest("li");
                      const sibling = item?.nextElementSibling ?? item?.previousElementSibling;
                      (sibling?.querySelector("input") ?? statusFilter.current)?.focus();
                    }
                    toggle([row], e.target.checked);
                  }} />
              </label>
              <div className="col-start-2 row-start-1 min-w-0">
                {available ? <p className="break-words font-medium [overflow-wrap:anywhere]">{name}</p> :
                  <button type="button" className="min-h-9 w-full text-left font-medium hover:underline [overflow-wrap:anywhere]" disabled={busy} onClick={() => onOpen(row.id)}>{name}</button>}
                <div className="flex flex-wrap gap-x-2 text-xs text-secondary [overflow-wrap:anywhere]">
                  <span>{row.projectName ?? t("未归类", "Unclassified")}</span>
                  {row.copy && <span>{order === "downloaded" || !row.copy.last_read_at ? t("下载于", "Saved") : t("读于", "Read")} {date(order === "downloaded" ? row.copy.downloaded_at : row.copy.last_read_at ?? row.copy.downloaded_at)}</span>}
                  {row.updated && <span className="text-[var(--link)]">{t("正文有更新", "Update available")}</span>}
                  {!available && canDownload && !row.remote && <span>{t("仅本机可见", "Local only")}</span>}
                  {pending.has(row.id) && <span>{t("待同步", "Pending edits")}</span>}
                </div>
              </div>
              {available && <span className="col-start-2 row-start-2 text-xs tabular-nums text-secondary sm:col-start-3 sm:row-start-1">≈ {inventoryBytes(row.remote!.estimated_bytes)}</span>}
              {view === "storage" && size && <div className="col-start-2 row-start-2 flex flex-wrap gap-x-2 text-xs tabular-nums sm:col-start-3 sm:row-start-1 sm:block sm:text-right">
                <p className="font-medium">≈ {inventoryBytes(size.records + size.files)}</p>
                <p className="text-secondary">{t("附件", "Files")} {size.available}/{size.total} · {inventoryBytes(size.files)}</p>
              </div>}
              {available && <button disabled={noNetwork} className={secondary} onClick={() => void act("download", [row])}>{t("下载", "Download")}</button>}
              {view === "copies" && row.updated && <button disabled={noNetwork} className={secondary} onClick={() => void act("update", [row])}>{t("更新", "Update")}</button>}
              {view === "storage" && !!size?.available && <button disabled={busy || !canClean || pending.has(row.id)} className={secondary} onClick={() => void act("clear", [row])}>{t("清附件", "Clear files")}</button>}
            </li>;
          })}
        </ul>
        {limit < listed.length && <button className={`${secondary} mt-2 w-full`} onClick={() => setLimit(n => n + pageSize)}>{t(`继续显示（剩余 ${listed.length - limit}）`, `Show more (${listed.length - limit} left)`)}</button>}
        {!filtered.length && !waiting && (!available || canDownload) && <div className="space-y-3 py-8 text-center text-secondary">
          {query || activeProject || filter ? <><p>{t("没有匹配的对话", "No matching conversations")}</p>{!hiddenCount && <button className={secondary} onClick={clearFilters}>{t("清除筛选", "Clear filters")}</button>}</>
            : available ? t("没有尚未下载的对话", "No more conversations to download")
            : <><p>{t("本机还没有对话", "No local conversations yet")}</p><button disabled={!online} className={primary} onClick={() => changeView("download")}>{t("选择要下载的对话", "Choose conversations")}</button></>}
        </div>}
      </div>
      {(notice || busy || downloadLabel || downloadStatusError || chosen.length > 0) && <footer className="max-h-[42dvh] shrink-0 space-y-2 overflow-y-auto border-t border-ui p-3 sm:px-5">
        {downloadStatusError && <div className="flex items-center gap-3 rounded-md bg-[var(--danger-soft)] px-3 py-1 text-xs text-[var(--danger)]">
          <p role="alert" className="min-w-0 flex-1 py-1">{t("无法读取下载状态，下载可能仍在继续。", "Cannot read download status. Downloads may still be running.")}</p>
          <button type="button" className="min-h-11 max-w-[40%] font-medium underline underline-offset-2"
            aria-disabled={readingDownloadStatus} onClick={() => {
              if (readingDownloadStatus) return;
              retryFocused.current = true;
              onRetryDownloadStatus();
            }}>{readingDownloadStatus ? t("正在读取…", "Checking…") : t("重试状态读取", "Retry status read")}</button>
        </div>}
        {notice && !(downloadStatusError && notice.jobs) && <>
          <p className={`[overflow-wrap:anywhere] ${notice.error ? "text-[var(--danger)]" : "text-secondary"}`} role={notice.error ? "alert" : "status"}>{notice.message}</p>
          {notice.manageStorage && view !== "storage" && <button type="button" className="min-h-11 text-[var(--link)] underline underline-offset-2"
            onClick={() => { changeView("storage"); search.current?.focus({ preventScroll: true }); }}>
            {t("管理本机空间", "Manage device storage")}
          </button>}
        </>}
        {busy && <p role="status">{t("正在核对所选对话…", "Checking selection…")}</p>}
        {downloadLabel && !notice?.jobs && <p role="status" className="truncate text-xs text-secondary">{downloadLabel}</p>}
        {!available && protectedCount > 0 && <p className="text-xs text-secondary" role="status">
          {t(`已选项中有 ${protectedCount} 个对话待同步。请先同步或取消选择这些对话，再清理本机副本。`,
            protectedCount === 1 ? "One selection has pending edits. Sync or deselect it before cleanup."
              : `${protectedCount} selected conversations have pending edits. Sync or deselect them before cleanup.`)}
        </p>}
        {!!chosen.length && <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <div className="mr-auto flex flex-wrap items-center gap-x-2 sm:gap-x-3">
            <span role="status" className="font-medium tabular-nums">{t(`已选 ${chosen.length}`, `${chosen.length} selected`)}
              {hiddenCount > 0 && <span className="text-xs font-normal text-secondary">{t(`（含筛选外 ${hiddenCount}）`, ` (${hiddenCount} hidden)`)}</span>}
              {view === "storage" && sizes && canClean && t(` · 可清理附件约 ${inventoryBytes(releasable(chosen))}`, ` · Removable files ≈ ${inventoryBytes(releasable(chosen))}`)}</span>
            <div className="flex min-w-0 items-stretch gap-2 sm:gap-3">
              {hiddenCount > 0 &&
                <button className="min-h-10 text-[var(--link)]" disabled={busy} onClick={clearFilters}>{t("清除筛选", "Clear filters")}</button>}
              <button disabled={busy} onClick={() => { setSelected(new Set()); focusFilters(); }} className="min-h-10 text-secondary">{t("取消选择", "Deselect")}</button>
            </div>
          </div>
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            {view !== "storage" && <button disabled={noNetwork} className={primary} onClick={() => void act(available ? "download" : "update", chosen)}>
              {available ? t("下载所选", "Download selected") : t("更新所选", "Update selected")}</button>}
            {view === "storage" && <>
              <button disabled={noNetwork || !sizes || !chosen.some(row => sizes.get(row.id)?.missing)} className={secondary}
                onClick={() => void act("update", chosen.filter(row => sizes?.get(row.id)?.missing), "all")}>{t("补齐附件", "Get missing files")}</button>
              <button disabled={cleanupBlocked || protectedCount > 0 || !cached.length} className={secondary} onClick={() => void act("clear", cached)}>{t("仅清附件", "Clear files only")}</button>
            </>}
            {!available && <button className="min-h-10 px-2 text-[var(--danger)]" disabled={cleanupBlocked || protectedCount > 0} onClick={() => void act("remove", chosen)}>{t("移除本机副本", "Remove copies")}</button>}
          </div>
        </div>}
      </footer>}
    </div>
  </div>, document.body);
}
