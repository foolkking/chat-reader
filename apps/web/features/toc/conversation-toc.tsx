"use client";

import { useInfiniteQuery, type NetworkMode } from "@tanstack/react-query";
import { memo, useCallback, useEffect, useMemo, useRef, useState, type MutableRefObject } from "react";
import { useTranslations } from "../../components/preferences-provider";
import { usePreferences } from "../../components/preferences-provider";
import { PanelRightOpen, PinOff } from "lucide-react";
import { getConversationToc } from "../../lib/api";
import type { TocItem, TocResponse } from "../../lib/types";
import { markdownHeadingLabel } from "../conversations/markdown-renderer";
import { useReaderAuxiliaryVisibility } from "../../components/reader-auxiliary-visibility";

export function ConversationToc({ conversationId, sourceKey = "remote", networkMode, activeMessageId, activeItems = [], activeBlockId, activeHeadingId: suppliedActiveHeadingId, items, ready = true, mode: suppliedMode = "panel", loadPage, onNavigate }: { conversationId: string; sourceKey?: string; networkMode?: NetworkMode; activeMessageId?: string | null; activeItems?: TocItem[]; observerKey?: string; activeBlockId?: string | null; activeHeadingId?: string | null; items?: TocItem[]; ready?: boolean; mode?: "panel" | "sheet"; loadPage?: (options: { messageId?: string; offset?: number; limit?: number; maxLevel?: number }) => Promise<TocResponse>; onNavigate?: (item: TocItem) => void | Promise<void>; }) {
  const t = useTranslations();
  const { resolvedLocale, sectionTocMode: preferredSectionTocMode, setSectionTocMode } = usePreferences();
  const auxiliary = useReaderAuxiliaryVisibility();
  const sectionTocMode = auxiliary.overlay ? "visible" : preferredSectionTocMode;
  const mode = auxiliary.overlay ? "sheet" : suppliedMode;
  const cacheScope = JSON.stringify([sourceKey, conversationId]);
  const [cache, setCache] = useState<{ scope: string; items: Record<string, TocItem[]> }>({ scope: cacheScope, items: {} });
  const [lastActive, setLastActive] = useState({ scope: cacheScope, messageId: activeMessageId ?? null });
  const cachedItems = useMemo(() => cache.scope === cacheScope ? cache.items : {}, [cache, cacheScope]);
  const activeRowRef = useRef<HTMLButtonElement | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const previousTocView = useRef<{ scope: string; activeHeadingId: string; row: HTMLButtonElement; container: HTMLDivElement } | null>(null);
  const onNavigateRef = useRef(onNavigate);
  useEffect(() => { onNavigateRef.current = onNavigate; }, [onNavigate]);
  const stableNavigate = useCallback((item: TocItem) => onNavigateRef.current?.(item), []);
  const collapse = useCallback(() => { void setSectionTocMode("rail"); }, [setSectionTocMode]);
  const expand = useCallback(() => { void setSectionTocMode("visible"); }, [setSectionTocMode]);
  useEffect(() => {
    if (activeMessageId) setLastActive({ scope: cacheScope, messageId: activeMessageId });
  }, [activeMessageId, cacheScope]);
  const effectiveMessageId = activeMessageId ?? (lastActive.scope === cacheScope ? lastActive.messageId : null);
  // Render headings from the current turn immediately. While the reading
  // line crosses short messages, only refresh the remote panel for the
  // message the reader settles on. Explicit sheets and local reads stay eager.
  const [settled, setSettled] = useState({ scope: cacheScope, messageId: effectiveMessageId });
  const settling = items === undefined && mode === "panel" && networkMode !== "always"
    && ready && auxiliary.visible && Boolean(effectiveMessageId)
    && (settled.scope !== cacheScope || settled.messageId !== effectiveMessageId);
  useEffect(() => {
    if (!settling) return;
    const timer = window.setTimeout(() => setSettled({ scope: cacheScope, messageId: effectiveMessageId }), 120);
    return () => window.clearTimeout(timer);
  }, [cacheScope, effectiveMessageId, settling]);
  const tocQuery = useInfiniteQuery({
    queryKey: ["toc", sourceKey, conversationId, effectiveMessageId, "pages"],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => (loadPage ?? ((options) => getConversationToc(conversationId, options)))({
      messageId: effectiveMessageId ?? undefined, offset: pageParam, limit: 200,
    }),
    getNextPageParam: (lastPage) => lastPage.has_more ? lastPage.offset + lastPage.limit : undefined,
    enabled: items === undefined && ready && Boolean(effectiveMessageId) && auxiliary.visible && !settling,
    staleTime: 30_000,
    ...(networkMode ? { networkMode } : {}),
  });
  const loadedApiItems = useMemo(() => tocQuery.data?.pages.flatMap((page) => page.items) ?? [], [tocQuery.data]);
  const totalApiItems = tocQuery.data?.pages[0]?.total ?? loadedApiItems.length;
  useEffect(() => {
    if (!effectiveMessageId || !tocQuery.data) return;
    const matching = loadedApiItems.filter((item) => item.message_id === effectiveMessageId);
    // An empty canonical response is meaningful after a manual TOC rebuild:
    // replace the previous entry as well so removed headings cannot survive in
    // the local fallback cache.
    setCache((current) => ({ scope: cacheScope, items: {
      ...(current.scope === cacheScope ? current.items : {}), [effectiveMessageId]: matching,
    } }));
  }, [cacheScope, effectiveMessageId, loadedApiItems, tocQuery.data]);
  const visibleItems = useMemo(() => {
    if (!effectiveMessageId) return [];
    const cached = cachedItems[effectiveMessageId] ?? [];
    const apiItems = items ?? (tocQuery.isSuccess ? loadedApiItems : (loadedApiItems.length ? loadedApiItems : cached));
    const currentApiItems = apiItems.filter((item) => item.message_id === effectiveMessageId);
    if (items !== undefined || tocQuery.isSuccess) return currentApiItems;
    const currentCachedItems = cached.filter((item) => item.message_id === effectiveMessageId);
    return currentCachedItems.length ? currentCachedItems : activeItems.filter((item) => item.message_id === effectiveMessageId);
  }, [activeItems, cachedItems, effectiveMessageId, items, loadedApiItems, tocQuery.isSuccess]);
  const activeHeadingId = suppliedActiveHeadingId ?? resolveActiveHeadingId(visibleItems, activeBlockId);

  useEffect(() => {
    const row = activeRowRef.current;
    const container = scrollContainerRef.current;
    if (!activeHeadingId || !row || !container || container.clientHeight === 0 || (mode === "panel" && sectionTocMode === "rail")) return;
    const previous = previousTocView.current;
    // Includes the cache publication render after an append/refetch. Data
    // changes alone must not undo the user's real TOC scroll position.
    if (previous?.scope === cacheScope && previous.activeHeadingId === activeHeadingId
      && previous.row === row && previous.container === container) return;
    const frame = window.requestAnimationFrame(() => {
      const rowRect = row.getBoundingClientRect();
      const containerRect = container.getBoundingClientRect();
      const rowTop = rowRect.top - containerRect.top + container.scrollTop;
      const rowHeight = Math.max(1, rowRect.height);
      const centeredTop = rowTop - Math.max(0, (container.clientHeight - rowHeight) / 2);
      const maxTop = Math.max(0, container.scrollHeight - container.clientHeight);
      const nextTop = Math.max(0, Math.min(maxTop, centeredTop));
      if (Math.abs(container.scrollTop - nextTop) > 1) container.scrollTop = nextTop;
      previousTocView.current = { scope: cacheScope, activeHeadingId, row, container };
    });
    return () => window.cancelAnimationFrame(frame);
  }, [activeHeadingId, cacheScope, mode, sectionTocMode, visibleItems]);

  if (mode === "panel" && sectionTocMode === "rail") return <TocRail items={visibleItems} activeHeadingId={activeHeadingId} onExpand={expand} onNavigate={stableNavigate} />;
  if (items === undefined && (!ready || (settling && !tocQuery.data) || (Boolean(effectiveMessageId) && tocQuery.isFetching)) && visibleItems.length === 0) return <TocShell mode={mode} state="loading" label={resolvedLocale === "zh-CN" ? "\u6b63\u5728\u52a0\u8f7d\u7ae0\u8282\u76ee\u5f55" : "Loading section contents"} onCollapse={mode === "panel" ? collapse : undefined} />;
  if (items === undefined && tocQuery.isError && visibleItems.length === 0) return <TocShell mode={mode} state="error" label={resolvedLocale === "zh-CN" ? "\u7ae0\u8282\u76ee\u5f55\u52a0\u8f7d\u5931\u8d25" : "Failed to load section contents"} onRetry={() => void tocQuery.refetch()} onCollapse={mode === "panel" ? collapse : undefined} />;
  if (!effectiveMessageId || visibleItems.length === 0) return <TocShell mode={mode} state="empty" label={t("currentNoSections")} onCollapse={mode === "panel" ? collapse : undefined} />;

  const staleReadError = items === undefined && tocQuery.isError && visibleItems.length > 0;
  const body = <TocButtonList items={visibleItems} activeHeadingId={activeHeadingId} activeRowRef={activeRowRef} onNavigate={stableNavigate} />;
  const hasMore = items === undefined && tocQuery.hasNextPage;
  return <TocFrame mode={mode} title={t("sectionToc")} count={items === undefined && tocQuery.data ? totalApiItems : visibleItems.length} scrollContainerRef={scrollContainerRef} onCollapse={mode === "panel" ? collapse : undefined}>
    {staleReadError ? (
      <div role="alert" className="mb-2 flex items-center justify-between gap-2 rounded-md border border-ui bg-subtle px-2 py-2 text-xs text-secondary">
        <span>{resolvedLocale === "zh-CN" ? "章节目录更新失败，仍显示上次内容。" : "Could not update section contents. Showing the previous entries."}</span>
        <button type="button" disabled={tocQuery.isFetching} onClick={() => void (tocQuery.isFetchNextPageError ? tocQuery.fetchNextPage() : tocQuery.refetch())} className="min-h-11 shrink-0 rounded-md border border-ui bg-surface px-2 text-xs font-medium text-primary hover:bg-subtle disabled:opacity-50">{t("retry")}</button>
      </div>
    ) : null}
    {body}
    {hasMore ? <button type="button" className="mt-2 min-h-11 w-full rounded-md border border-ui bg-surface px-3 text-sm font-medium text-primary hover:bg-subtle disabled:opacity-60" disabled={tocQuery.isFetchingNextPage} onClick={() => void tocQuery.fetchNextPage()}>{tocQuery.isFetchingNextPage ? (resolvedLocale === "zh-CN" ? "正在加载更多…" : "Loading more…") : (resolvedLocale === "zh-CN" ? `加载更多章节（已显示 ${visibleItems.length} / ${totalApiItems}）` : `Load more sections (${visibleItems.length} of ${totalApiItems})`)}</button> : null}
  </TocFrame>;
}

const TocRail = memo(function TocRail({ items, activeHeadingId, onExpand, onNavigate }: { items: TocItem[]; activeHeadingId: string | null; onExpand: () => void; onNavigate?: (item: TocItem) => void | Promise<void> }) {
  return <aside className="flex h-full w-full flex-col items-center border-l border-ui bg-raised py-2" aria-label="章节刻度"><button type="button" onClick={onExpand} className="flex h-9 w-9 items-center justify-center rounded-md text-secondary hover:bg-subtle" aria-label="展开章节目录" title="展开章节目录"><PanelRightOpen className="h-4 w-4" /></button><div className="my-2 h-px w-5 bg-[var(--border)]" /><nav className="flex min-h-0 flex-1 flex-col items-center justify-center gap-1.5 overflow-hidden">{items.slice(0, 80).map((item) => { const active = blockDomId(item) === activeHeadingId; const label = markdownHeadingLabel(item.text) || item.text; return <button key={item.id} type="button" onClick={() => void onNavigate?.(item)} className={`block rounded-full transition-[width,height,background-color] ${active ? "h-2.5 w-5 bg-amber-500" : item.level <= 2 ? "h-1.5 w-4 bg-indigo-500" : "h-1 w-2.5 bg-indigo-200"}`} aria-label={label} title={label} />; })}</nav></aside>;
});

const TocButtonList = memo(function TocButtonList({ items, activeHeadingId, activeRowRef, onNavigate }: { items: TocItem[]; activeHeadingId: string | null; activeRowRef: MutableRefObject<HTMLButtonElement | null>; onNavigate?: (item: TocItem) => void | Promise<void>; }) {
  return <nav className="space-y-0.5">{items.map((item) => { const blockId = blockDomId(item); const active = blockId === activeHeadingId; const label = markdownHeadingLabel(item.text) || item.text; return <button key={item.id} ref={active ? activeRowRef : undefined} type="button" data-toc-block-id={blockId} data-toc-active={active ? "true" : undefined} onClick={() => void onNavigate?.(item)} aria-label={label} title={label} className={`flex min-h-9 w-full min-w-0 items-start gap-2 rounded-md px-1 py-1.5 text-left text-sm leading-5 hover:bg-subtle focus:outline-none focus:ring-2 focus:ring-[var(--focus)] ${active ? "font-semibold text-amber-600" : item.level <= 2 ? "font-medium text-primary" : "text-secondary"}`} style={{ paddingLeft: `${Math.max(0, item.level - 1) * 8 + 4}px` }}><span className={`mt-0.5 h-5 w-0.5 shrink-0 rounded-full ${active ? "bg-amber-500" : item.level <= 2 ? "bg-indigo-500" : "bg-indigo-200"}`} /><span className="line-clamp-2 min-w-0 flex-1">{label}</span></button>; })}</nav>;
});

function TocFrame({ mode, title, count, children, onCollapse, scrollContainerRef }: { mode: "panel" | "sheet"; title: string; count?: number; children: React.ReactNode; onCollapse?: () => void; scrollContainerRef?: MutableRefObject<HTMLDivElement | null> }) {
  return <aside aria-label={title} className={`flex min-h-0 w-full flex-col overflow-hidden bg-raised ${mode === "panel" ? "h-full rounded-md border border-ui shadow-lg" : "h-full"}`}><div className="sticky top-0 z-10 flex shrink-0 items-center gap-2 border-b border-ui bg-raised px-3 py-3"><h2 className="min-w-0 flex-1 truncate text-[15px] font-semibold text-primary">{title}</h2>{count !== undefined ? <span className="text-[13px] text-secondary">{count}</span> : null}{onCollapse ? <button type="button" onClick={onCollapse} className="flex h-8 w-8 items-center justify-center rounded-md text-secondary hover:bg-subtle" aria-label="收起章节目录" title="收起章节目录"><PinOff className="h-4 w-4" /></button> : null}</div><div ref={scrollContainerRef} data-section-toc-scroll="true" className="reader-aux-scroll min-h-0 flex-1 overflow-y-auto px-2 py-2 text-[14px] leading-6">{children}</div></aside>;
}

function TocShell({ label, mode, state, onRetry, onCollapse }: { label: string; mode: "panel" | "sheet"; state: "loading" | "error" | "empty"; onRetry?: () => void; onCollapse?: () => void }) {
  const t = useTranslations();
  return <TocFrame mode={mode} title={t("sectionToc")} onCollapse={onCollapse}><div data-toc-state={state} role={state === "error" ? "alert" : "status"} aria-busy={state === "loading"} className="flex min-h-24 flex-col items-start justify-center gap-2 px-2 py-3 text-sm leading-6 text-secondary"><p>{label}</p>{state === "loading" ? <div className="h-1 w-24 overflow-hidden rounded-full bg-subtle" aria-hidden="true"><div className="h-full w-1/2 animate-pulse rounded-full bg-accent" /></div> : null}{state === "error" && onRetry ? <button type="button" onClick={onRetry} className="min-h-9 rounded-md border border-ui bg-surface px-3 text-sm font-medium text-primary hover:bg-subtle">{t("retry")}</button> : null}</div></TocFrame>;
}
function blockDomId(item: TocItem): string { return `block-${item.message_id}-${item.block_index}`; }

export function resolveActiveHeadingId(items: TocItem[], activeBlockId?: string | null): string | null {
  if (!activeBlockId) return null;
  const exact = items.find((item) => blockDomId(item) === activeBlockId);
  if (exact) return activeBlockId;
  const blockIndex = Number.parseInt(activeBlockId.split("-").at(-1) ?? "", 10);
  if (!Number.isFinite(blockIndex)) return null;
  const nearest = items.filter(item => activeBlockId.startsWith(`block-${item.message_id}-`)).reduce<TocItem | null>((current, item) => (
    item.block_index <= blockIndex && (!current || item.block_index > current.block_index)
      ? item
      : current
  ), null);
  return nearest ? blockDomId(nearest) : null;
}

