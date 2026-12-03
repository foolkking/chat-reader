"use client";

import { Suspense, createContext, lazy, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { DismissableLayer } from "@radix-ui/react-dismissable-layer";
import { useQuery } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ChevronLeft, ChevronRight, Download, Grid2X2, Loader2, Maximize2, Minimize2, PanelLeftClose, PanelLeftOpen, X, ZoomIn, ZoomOut } from "lucide-react";
import { ImageViewerCanvas } from "./image-viewer-canvas";
import { getAttachment } from "../../lib/api";
import { getOfflineAttachment, releaseOfflineAttachmentUrls } from "../../lib/offline-db";
import type { AttachmentRead } from "../../lib/types";
import { MarkdownRenderer } from "../conversations/markdown-renderer";
import { loadPdfJs } from "./pdfjs-runtime";
import { useDialogFocus } from "../../components/use-dialog-focus";
import type { AttachmentAccess } from "./attachment-access";
import { AttachmentViewerOpenContext } from "./attachment-viewer-state";
import {
  attachmentAssetIdentity,
  friendlyAttachmentType,
  legacyTableDelimiter,
  resolveAttachmentCapability,
  resolveAttachmentDataState,
  type AttachmentViewerKind,
  type AttachmentViewerMode,
} from "./preview-adapter-registry";
import { decodePreviewChunk } from "./inline-text-preview";
import {
  isMobileViewerViewport,
  resolveViewerPresentation,
  viewerPresentationStyle,
  type ViewerContentMetrics,
  type ViewerMediaDimensions,
  type ViewerViewport,
} from "./viewer-presentation";
import { parseDelimitedPreview, tablePreviewPageSize, type TablePreviewLimit } from "./attachment-table-policy";
import { usePreferences } from "../../components/preferences-provider";
import { acquirePdfPage, createPdfRenderQueue, isViewerShortcut, parsePdfPageInput, pdfPageLayout, type PdfFitMode, type PdfPageSize, type PdfRenderQueue } from "./pdf-viewer-policy";

const ComplexAttachmentViewer = lazy(() => import("./complex-attachment-viewer").then((module) => ({ default: module.ComplexAttachmentViewer })));

export type AttachmentViewerItem = {
  itemKey: string;
  attachmentId: string;
  messageId?: string;
  messageVersionId?: string;
  occurrenceKey?: string;
  blockIndex?: number;
  displayOrder?: number;
  displayMode?: "auto" | "small" | "medium" | "large";
  alt?: string;
  caption?: string;
};

export type AttachmentViewerSession = {
  source: "reader" | "file-panel" | "search-result" | "share" | "offline";
  scope: "single" | "message-gallery" | "conversation-gallery";
  items: AttachmentViewerItem[];
  activeItemKey: string;
  /** Optional transient entry mode; used by the inline +N Gallery tile. */
  initialMode?: AttachmentViewerMode;
  /** Presentation hint only; content/permissions still require the scoped read. */
  initialKind?: AttachmentViewerKind;
  access?: AttachmentAccess;
  permissions: {
    downloadOriginal: boolean;
    enumerateConversationImages: boolean;
    batchDownload: boolean;
  };
  trigger: HTMLElement | null;
  onLocate?: (item: AttachmentViewerItem) => void;
  onClosed?: () => void;
};

type ViewerContextValue = {
  open: (session: AttachmentViewerSession) => void;
  close: () => void;
};

type AttachmentViewerSessionState = AttachmentViewerSession & {
  viewerSessionId: number;
};

const AttachmentViewerContext = createContext<ViewerContextValue>({ open: () => undefined, close: () => undefined });

export function AttachmentViewerProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<AttachmentViewerSessionState | null>(null);
  const viewerSessionId = useRef(0);
  const open = useCallback((next: AttachmentViewerSession) => {
    // Overlap the public renderer import with the scoped metadata request after
    // an explicit open. This hint never fetches an attachment or starts a PDF
    // worker; PdfViewer still owns authorization, errors, retries and disposal.
    if (next.initialKind === "pdf") void loadPdfJs().catch(() => undefined);
    viewerSessionId.current += 1;
    setSession({
      ...next,
      viewerSessionId: viewerSessionId.current,
      items: next.items.length ? next.items : [{ itemKey: next.activeItemKey, attachmentId: next.activeItemKey }],
    });
  }, []);
  const close = useCallback(() => {
    setSession((current) => {
      current?.onClosed?.();
      return null;
    });
  }, []);
  const value = useMemo(() => ({ open, close }), [close, open]);
  return (
    <AttachmentViewerOpenContext.Provider value={Boolean(session)}>
      <AttachmentViewerContext.Provider value={value}>
        {children}
        {session ? <AttachmentViewerShell session={session} key={session.viewerSessionId} onClose={close} /> : null}
      </AttachmentViewerContext.Provider>
    </AttachmentViewerOpenContext.Provider>
  );
}

let viewerScrollLockCount = 0;
let viewerPreviousOverflow = "";
let viewerScrollPosition: { left: number; top: number } | null = null;
let viewerReaderPosition: { root: HTMLElement; trigger: HTMLElement | null; offset: number | null; top: number; previousFlag?: string } | null = null;
let viewerReleaseFrame = 0;

function finishViewerScrollLock() {
  if (viewerReleaseFrame) window.cancelAnimationFrame(viewerReleaseFrame);
  viewerReleaseFrame = 0;
  const position = viewerReaderPosition;
  viewerReaderPosition = null;
  viewerScrollPosition = null;
  if (position) {
    if (position.previousFlag === undefined) delete position.root.dataset.readerViewerLocked;
    else position.root.dataset.readerViewerLocked = position.previousFlag;
    position.root.dispatchEvent(new CustomEvent("chat-reader:position-released"));
  }
}

function acquireViewerScrollLock(trigger: HTMLElement | null) {
  if (viewerScrollLockCount === 0) {
    finishViewerScrollLock();
    const root = trigger?.closest<HTMLElement>('[data-reader-scroll-root="true"]') ?? document.documentElement;
    const rootTop = root === document.documentElement ? 0 : root.getBoundingClientRect().top;
    viewerReaderPosition = { root, trigger, offset: trigger?.isConnected ? trigger.getBoundingClientRect().top - rootTop : null,
      top: root.scrollTop, previousFlag: root.dataset.readerViewerLocked };
    root.dataset.readerViewerLocked = "true";
    viewerPreviousOverflow = document.body.style.overflow;
    // ScrollToOptions uses left/top, not x/y. A spread of x/y type-checks but
    // the browser ignores it, leaving a virtualized Share at the wrong offset.
    viewerScrollPosition = { left: window.scrollX, top: window.scrollY };
    document.body.style.overflow = "hidden";
  }
  viewerScrollLockCount += 1;
}

function releaseViewerScrollLock() {
  viewerScrollLockCount = Math.max(0, viewerScrollLockCount - 1);
  if (viewerScrollLockCount > 0) return;
  document.body.style.overflow = viewerPreviousOverflow;
  if (viewerScrollPosition) window.scrollTo({ ...viewerScrollPosition, behavior: "auto" });
  const position = viewerReaderPosition;
  if (position) {
    const { root, trigger, offset } = position;
    root.dataset.readerLastScrollWriter = "viewer";
    if (trigger?.isConnected && offset !== null) {
      const delta = trigger.getBoundingClientRect().top - (root === document.documentElement ? 0 : root.getBoundingClientRect().top) - offset;
      if (Math.abs(delta) > .5) {
        if (root === document.documentElement) window.scrollBy({ top: delta, behavior: "auto" });
        else root.scrollTop += delta;
      }
    } else if (root !== document.documentElement) root.scrollTop = position.top;
  }
  // Keep programmatic scroll events fenced until the next frame, then rebase
  // the geometry owner. No timer loop or stale scrollTop restoration task.
  viewerReleaseFrame = window.requestAnimationFrame(finishViewerScrollLock);
}

export function useAttachmentViewer(): ViewerContextValue {
  return useContext(AttachmentViewerContext);
}

export function AttachmentViewerShell({ session, onClose }: { session: AttachmentViewerSession; onClose: () => void }) {
  const access = session.access ?? { kind: "owner" as const };
  const zh = usePreferences().resolvedLocale === "zh-CN";
  const [activeKey, setActiveKey] = useState(session.activeItemKey);
  const item = session.items.find((candidate) => candidate.itemKey === activeKey) ?? session.items[0];
  const index = Math.max(0, session.items.findIndex((candidate) => candidate.itemKey === item?.itemKey));
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const [mode, setMode] = useState<AttachmentViewerMode | null>(session.initialMode ?? null);
  const [maximized, setMaximized] = useState(false);
  const maximizedRef = useRef(false);
  const [mediaDimensions, setMediaDimensions] = useState<ViewerMediaDimensions>(null);
  const [pdfPageCount, setPdfPageCount] = useState<number | null>(null);
  const [contentMetrics, setContentMetrics] = useState<ViewerContentMetrics | null>(null);
  const [toolbarHost, setToolbarHost] = useState<HTMLDivElement | null>(null);
  const [thumbnailsExpanded, setThumbnailsExpanded] = useState(false);
  const [imageSession, setImageSession] = useState(session.initialKind === "image"
    || session.scope === "message-gallery" || session.scope === "conversation-gallery"
    || session.initialMode === "image-overview");
  const viewport = useViewerViewport();

  const attachmentQuery = useQuery({
    queryKey: ["attachment-viewer", access.kind, access.kind === "admin" ? access.userId : access.kind === "share" ? access.token : "owner", item?.attachmentId],
    queryFn: () => access.kind === "offline" ? getOfflineAttachment(item!.attachmentId) : getAttachment(item!.attachmentId, access.kind === "share" ? access.token : undefined, access.kind === "admin" ? access.userId : undefined),
    enabled: Boolean(item),
    staleTime: access.kind === "offline" ? 0 : 5 * 60 * 1000,
    gcTime: access.kind === "offline" ? 0 : 5 * 60 * 1000,
    ...(access.kind === "offline" ? { networkMode: "always" as const } : {}),
  });
  const attachment = attachmentQuery.data;
  const attachmentIdentity = attachmentAssetIdentity(attachment);
  const offlineUnavailable = access.kind === "offline" && attachment?.resolution_status === "offline_unavailable";
  useEffect(() => () => {
    if (access.kind === "offline") releaseOfflineAttachmentUrls(attachment);
  }, [access.kind, attachment]);
  const viewerKind = attachment ? resolveAttachmentCapability(attachment).viewerKind : null;
  useLayoutEffect(() => {
    if (viewerKind === "image") setImageSession(true);
  }, [viewerKind]);
  const effectiveMode = mode ?? defaultMode(viewerKind);
  const imageShell = imageSession && (!viewerKind || viewerKind === "image");
  const presentation = resolveViewerPresentation({ viewerKind: viewerKind ?? (imageShell ? "image" : null), viewerMode: effectiveMode, itemCount: session.items.length, pdfPageCount, contentMetrics });
  const panelStyle = (imageShell || viewerKind === "image") && !isMobileViewerViewport(viewport) && !maximized
    ? { width: Math.min(1100, viewport.width * .9), height: viewport.height * .9, maxWidth: "90vw", maxHeight: "90dvh" }
    : viewerPresentationStyle({ ...presentation, maximized, viewport, mediaDimensions, itemCount: session.items.length });
  const mobileFullscreen = isMobileViewerViewport(viewport);

  useLayoutEffect(() => {
    acquireViewerScrollLock(session.trigger);
    return releaseViewerScrollLock;
  }, [session.trigger]);

  useDialogFocus({
    open: true,
    rootRef: dialogRef,
    initialFocusRef: closeRef,
    restoreFocus: () => {
      if (session.trigger?.isConnected) return session.trigger;
      const container = document.querySelector<HTMLElement>(`[data-attachment-id="${CSS.escape(item?.attachmentId ?? "")}"]`);
      return container?.querySelector<HTMLElement>("button:not([disabled]),a[href]") ?? null;
    },
    onClose: () => {
      if (maximizedRef.current) {
        setMaximized(false);
        return;
      }
      onClose();
    },
  });

  useEffect(() => {
    maximizedRef.current = maximized;
  }, [maximized]);

  useEffect(() => {
    setMediaDimensions(null);
    setPdfPageCount(null);
    setContentMetrics(null);
  }, [attachmentIdentity]);

  useLayoutEffect(() => {
    // Replacing the active renderer can remove its focused zoom/next control.
    // Recover only lost focus; never interrupt another control the reader chose.
    if (!document.activeElement || document.activeElement === document.body) {
      closeRef.current?.focus({ preventScroll: true });
    }
  }, [activeKey, attachmentIdentity]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!isViewerShortcut(event) || !dialogRef.current?.contains(event.target as Node)) return;
      if (event.key === "ArrowLeft" && session.items.length > 1) {
        event.preventDefault();
        setActiveIndex(-1);
      } else if (event.key === "ArrowRight" && session.items.length > 1) {
        event.preventDefault();
        setActiveIndex(1);
      } else if (event.key === "+" || event.key === "=") {
        const button = dialogRef.current.querySelector<HTMLButtonElement>('[data-viewer-zoom="in"]:not([disabled])');
        if (button) { event.preventDefault(); button.click(); }
      } else if (event.key === "-") {
        const button = dialogRef.current.querySelector<HTMLButtonElement>('[data-viewer-zoom="out"]:not([disabled])');
        if (button) { event.preventDefault(); button.click(); }
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [session.items]);

  function setActiveIndex(delta: number) {
    setActiveKey((current) => {
      const currentIndex = Math.max(0, session.items.findIndex((candidate) => candidate.itemKey === current));
      const next = (currentIndex + delta + session.items.length) % session.items.length;
      return session.items[next]?.itemKey ?? current;
    });
    setMode(null);
  }

  if (!item || typeof document === "undefined") return null;
  return createPortal(
    // Register above Vaul's retained drawer. Escape stays with useDialogFocus:
    // a capture-phase onDismiss would bypass child/IME keyboard ownership.
    // Disable lower pointer layers before a close can queue an outside click.
    <DismissableLayer asChild disableOutsidePointerEvents>
    <div
      ref={dialogRef}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-label={attachment?.display_name ?? (zh ? "附件查看器" : "Attachment viewer")}
      className="pointer-events-auto fixed inset-0 z-[1000] flex items-center justify-center bg-black/70 p-0 outline-none sm:p-4"
      onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}
      data-testid="attachment-viewer-shell"
    >
      <section
        className="grid min-h-0 grid-rows-[auto,minmax(0,1fr),auto] overflow-hidden bg-page shadow-2xl motion-safe:transition-[width,height] motion-safe:duration-200 sm:rounded-xl"
        data-testid="attachment-viewer-panel"
        data-viewer-presentation={presentation.presentation}
        data-viewer-size={presentation.size}
        data-viewer-maximized={maximized ? "true" : "false"}
        style={panelStyle}
      >
        <header className="flex min-h-14 flex-wrap items-center gap-2 border-b border-ui px-3 py-1 sm:px-4">
          <button ref={closeRef} type="button" className={`${viewerKind === "image" ? "order-last " : ""}inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-secondary hover:bg-subtle`} onClick={onClose} aria-label={zh ? "关闭附件查看器" : "Close attachment viewer"} title={zh ? "关闭" : "Close"}><X className="h-5 w-5" /></button>
          <div className="min-w-32 flex-1">
            <h2 className="truncate text-sm font-semibold text-primary" title={attachment?.display_name}>{attachment?.display_name ?? (zh ? "正在加载附件" : "Loading attachment")}</h2>
            <p className="truncate text-xs text-secondary">{attachment ? `${friendlyAttachmentType(attachment, zh)} · ${formatBytes(attachment.asset_object?.byte_size ?? 0)}${attachment.scan_status === "scanner_disabled" || attachment.scan_status === "unscanned" ? (zh ? " · 未扫描" : " · Not scanned") : ""}` : ""}{session.items.length > 1 ? ` · ${index + 1} / ${session.items.length}` : ""}</p>
          </div>
          <div ref={setToolbarHost} className="order-3 flex min-w-0 max-w-full basis-full flex-wrap items-center justify-start gap-1 sm:order-none sm:basis-auto">
            {viewerKind === "markdown" ? <><ModeButton active={effectiveMode === "markdown-rendered"} onClick={() => setMode("markdown-rendered")}>{zh ? "渲染" : "Rendered"}</ModeButton><ModeButton active={effectiveMode === "markdown-source"} onClick={() => setMode("markdown-source")}>{zh ? "原文" : "Source"}</ModeButton></> : null}
            {viewerKind === "table" ? <><ModeButton active={effectiveMode === "table"} onClick={() => setMode("table")}>{zh ? "表格" : "Table"}</ModeButton><ModeButton active={effectiveMode === "table-raw"} onClick={() => setMode("table-raw")}>{zh ? "原文" : "Raw"}</ModeButton></> : null}
          </div>
          {!mobileFullscreen ? <button type="button" className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-secondary hover:bg-subtle" onClick={() => setMaximized((value) => !value)} aria-label={maximized ? (zh ? "退出最大化" : "Exit fullscreen") : (zh ? "最大化查看器" : "Maximize viewer")} title={maximized ? (zh ? "退出最大化" : "Exit fullscreen") : (zh ? "最大化查看器" : "Maximize viewer")}>{maximized ? <Minimize2 className="h-5 w-5" /> : <Maximize2 className="h-5 w-5" />}</button> : null}
          {session.permissions.downloadOriginal && attachment?.download_url ? <a href={attachment.download_url} download className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-secondary hover:bg-subtle" aria-label={viewerKind === "image" ? (zh ? `下载原图 ${attachment.display_name}` : `Download original ${attachment.display_name}`) : (zh ? `下载 ${attachment.display_name}` : `Download ${attachment.display_name}`)} title={viewerKind === "image" ? (zh ? "下载原图" : "Download original") : (zh ? "下载" : "Download")}><Download className="h-5 w-5" /></a> : null}
          {viewerKind === "image" && session.items.length > 1 ? <><button type="button" className="inline-flex h-11 shrink-0 items-center gap-1 rounded-md px-3 text-sm text-secondary hover:bg-subtle" onClick={() => setMode("image-overview")} aria-label={zh ? "查看全部图片" : "View all images"}><Grid2X2 className="h-4 w-4" />{zh ? "全部" : "All"}</button>
            {mobileFullscreen ? <button type="button" className="attachment-inline-action" aria-expanded={thumbnailsExpanded} onClick={() => setThumbnailsExpanded(value => !value)}>{zh ? "缩略图" : "Thumbnails"}</button> : null}</> : null}
        </header>
        <div className="min-h-0 overflow-hidden overscroll-contain" data-testid="attachment-viewer-content">
          {attachmentQuery.isPending ? <div className="flex h-full items-center justify-center text-secondary"><Loader2 className="h-5 w-5 animate-spin" /></div> : attachmentQuery.isError || !attachment ? <ViewerError zh={zh} message={zh ? "附件无法加载。" : "The attachment could not be loaded."} onRetry={() => void attachmentQuery.refetch()} downloadUrl={undefined} /> : offlineUnavailable ? <ViewerError zh={zh} message={zh ? "离线资源未缓存。重新联网或更新离线副本后重试。" : "This attachment is not cached offline. Reconnect or update the offline copy, then retry."} onRetry={() => void attachmentQuery.refetch()} downloadUrl={undefined} /> : <ViewerBody key={`${item.itemKey}:${attachmentIdentity}`} attachment={attachment} kind={viewerKind} mode={effectiveMode} onModeChange={setMode} session={session} activeIndex={index} onSelect={(next) => { setActiveKey(session.items[next]?.itemKey ?? activeKey); setMode("image-focus"); }} onPrevious={() => setActiveIndex(-1)} onNext={() => setActiveIndex(1)} onMediaDimensions={setMediaDimensions} onPdfPageCount={setPdfPageCount} onComplexPresentationMetrics={setContentMetrics} toolbarHost={toolbarHost} zh={zh} />}
        </div>
        {viewerKind === "image" && session.items.length > 1 && effectiveMode !== "image-overview" && (!mobileFullscreen || thumbnailsExpanded) ? <div className="flex min-h-16 gap-2 overflow-x-auto border-t border-ui bg-subtle p-2" role="list" aria-label={zh ? "图片缩略图列表" : "Image thumbnails"}>{session.items.map((candidate, candidateIndex) => <ViewerThumbnail key={candidate.itemKey} item={candidate} access={access} active={candidate.itemKey === activeKey} label={zh ? `第 ${candidateIndex + 1} 张` : `Image ${candidateIndex + 1}`} onClick={() => { setActiveKey(candidate.itemKey); setMode("image-focus"); }} />)}</div> : null}
      </section>
    </div>
    </DismissableLayer>,
    document.body,
  );
}

function ViewerBody({ attachment: sourceAttachment, kind, mode, onModeChange, session, activeIndex, onSelect, onPrevious, onNext, onMediaDimensions, onPdfPageCount, onComplexPresentationMetrics, toolbarHost, zh }: { attachment: AttachmentRead; kind: AttachmentViewerKind | null; mode: AttachmentViewerMode | null; onModeChange: (mode: AttachmentViewerMode) => void; session: AttachmentViewerSession; activeIndex: number; onSelect: (index: number) => void; onPrevious: () => void; onNext: () => void; onMediaDimensions: (dimensions: ViewerMediaDimensions) => void; onPdfPageCount: (count: number | null) => void; onComplexPresentationMetrics: (metrics: ViewerContentMetrics | null) => void; toolbarHost: HTMLDivElement | null; zh: boolean }) {
  const dataState = resolveAttachmentDataState(sourceAttachment);
  const downloadUrl = session.permissions.downloadOriginal && dataState !== "missing" && sourceAttachment.resolution_status !== "offline_unavailable" ? sourceAttachment.download_url ?? undefined : undefined;
  // All renderer recovery actions obey the same session permission as the header.
  const attachment = useMemo(() => downloadUrl ? sourceAttachment : { ...sourceAttachment, download_url: null }, [sourceAttachment, downloadUrl]);
  if (dataState === "uploading" || dataState === "upload_failed") return <ViewerError zh={zh} message={dataState === "uploading" ? (zh ? "附件尚未上传完成。" : "The attachment upload is not complete yet.") : (zh ? "附件上传未完成，请返回编辑器重试上传。" : "The attachment upload did not finish. Return to the editor and retry the upload.")} />;
  if (attachment.resolution_status === "offline_unavailable" || dataState === "missing" || !attachment.content_url) {
    return <ViewerError zh={zh} message={zh ? "附件内容暂不可用。请关闭后重新打开；离线时可先更新本机副本。" : "The attachment content is unavailable. Close and reopen it; offline users can update the local copy first."} downloadUrl={downloadUrl} />;
  }
  if (dataState === "empty") return <ViewerError zh={zh} message={zh ? "这是空文件，没有可预览的内容。" : "This file is empty and has no previewable content."} downloadUrl={downloadUrl} />;
  if (!kind) return <ViewerError zh={zh} message={downloadUrl ? (zh ? "此格式暂不支持浏览器内预览。可下载后使用相应应用打开。" : "This format cannot be previewed in the browser. Download it and open it with a suitable application.") : (zh ? "此格式暂不支持浏览器内预览。" : "This format cannot be previewed in the browser.")} downloadUrl={downloadUrl} />;
  if ((attachment.asset_object?.byte_size ?? 0) > 50 * 1024 * 1024) {
    return <ViewerError zh={zh} message={zh ? "文件超过 50 MiB 浏览器预览上限。" : "This file exceeds the 50 MiB browser preview limit."} downloadUrl={downloadUrl} />;
  }
  if (kind === "image") return <ImageViewer attachment={attachment} session={session} activeIndex={activeIndex} mode={mode === "image-overview" ? "overview" : "focus"} onSelect={onSelect} onPrevious={onPrevious} onNext={onNext} zh={zh} />;
  if (kind === "markdown") return <TextualViewer attachment={attachment} mode={mode === "markdown-source" ? "source" : "rendered"} onModeChange={onModeChange} markdown zh={zh} />;
  if (kind === "code") return <TextualViewer attachment={attachment} mode="source" onModeChange={onModeChange} code zh={zh} />;
  if (kind === "json") return <JsonViewer attachment={attachment} zh={zh} />;
  if (kind === "table") return <TextualViewer attachment={attachment} mode={mode === "table-raw" ? "source" : "rendered"} onModeChange={onModeChange} table zh={zh} />;
  if (kind === "audio") return <MediaViewer attachment={attachment} audio onMediaDimensions={onMediaDimensions} zh={zh} />;
  if (kind === "video") return <MediaViewer attachment={attachment} onMediaDimensions={onMediaDimensions} zh={zh} />;
  if (kind === "pdf") return <PdfViewer attachment={attachment} toolbarHost={toolbarHost} onPageCountChange={onPdfPageCount} />;
  if (kind === "document" || kind === "spreadsheet" || kind === "presentation" || kind === "archive") {
    return <Suspense fallback={<div className="flex h-full items-center justify-center gap-2 text-secondary"><Loader2 className="h-5 w-5 animate-spin" />{zh ? "正在加载预览组件…" : "Loading preview…"}</div>}><ComplexAttachmentViewer attachment={attachment} kind={kind} onPresentationMetrics={onComplexPresentationMetrics} zh={zh} /></Suspense>;
  }
  return <TextualViewer attachment={attachment} mode="source" onModeChange={onModeChange} zh={zh} />;
}

function ImageViewer({ attachment, session, activeIndex, mode, onSelect, onPrevious, onNext, zh }: { attachment: AttachmentRead; session: AttachmentViewerSession; activeIndex: number; mode: "focus" | "overview"; onSelect: (index: number) => void; onPrevious: () => void; onNext: () => void; zh: boolean }) {
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const attachmentIdentity = attachmentAssetIdentity(attachment);
  useEffect(() => {
    setFailed(false);
    setAttempt(0);
  }, [attachmentIdentity]);
  if (mode === "overview") return <div className="h-full overflow-y-auto overscroll-contain p-4" data-testid="image-overview"><div className="columns-2 gap-3 md:columns-3 lg:columns-4">{session.items.map((item, index) => <ViewerOverviewImage key={item.itemKey} item={item} access={session.access ?? { kind: "owner" }} index={index} onSelect={onSelect} zh={zh} />)}</div></div>;
  if (failed) return <ViewerError zh={zh} message={zh ? "无法加载图片预览。" : "The image preview could not be loaded."} onRetry={() => { setFailed(false); setAttempt((value) => value + 1); }} downloadUrl={attachment.download_url ?? undefined} />;
  return <ImageViewerCanvas key={`${attachmentIdentity}:${attempt}`} src={retryableUrl(attachment.content_url, attempt)}
    alt={session.items[activeIndex]?.alt ?? attachment.display_name} zh={zh} onError={() => setFailed(true)}
    onPrevious={session.items.length > 1 ? onPrevious : undefined} onNext={session.items.length > 1 ? onNext : undefined} />;
}

function ViewerOverviewImage({ item, access, index, onSelect, zh }: { item: AttachmentViewerItem; access: AttachmentAccess; index: number; onSelect: (index: number) => void; zh: boolean }) {
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const [nearViewport, setNearViewport] = useState(false);
  const query = useViewerAttachment(item.attachmentId, access, nearViewport);
  useEffect(() => {
    const element = buttonRef.current;
    if (!element || typeof IntersectionObserver === "undefined") {
      setNearViewport(true);
      return;
    }
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry?.isIntersecting) return;
      setNearViewport(true);
      observer.disconnect();
    }, { rootMargin: "240px" });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return <button ref={buttonRef} type="button" onClick={() => onSelect(index)} className="mb-3 flex min-h-28 w-full break-inside-avoid items-center justify-center rounded-lg border border-ui bg-subtle p-2 focus-visible:ring-2 focus-visible:ring-[var(--accent)]" aria-label={zh ? `查看第 ${index + 1} 张图片` : `View image ${index + 1}`}>{!nearViewport ? <span className="text-xs text-secondary">{index + 1}</span> : query.data ? <ViewerThumbnailImage attachment={query.data} alt={item.alt ?? query.data.display_name} fallbackLabel={`${index + 1}`} className="h-auto max-h-80 max-w-full object-contain" /> : query.isError ? <span className="text-sm text-secondary">{zh ? `第 ${index + 1} 张 · 打开重试` : `Image ${index + 1} · retry to open`}</span> : <Loader2 className="h-4 w-4 animate-spin text-secondary" />}</button>;
}

function ViewerThumbnail({ item, access, active, label, onClick }: { item: AttachmentViewerItem; access: AttachmentAccess; active: boolean; label: string; onClick: () => void }) {
  const query = useViewerAttachment(item.attachmentId, access, active);
  return <button type="button" role="listitem" aria-current={active ? "true" : undefined} aria-label={label} onClick={onClick} className={`flex h-12 min-w-12 items-center justify-center rounded-md border p-1 ${active ? "border-[var(--accent)] ring-1 ring-[var(--accent)]" : "border-ui"}`} title={query.data?.display_name ?? item.alt ?? label}>{query.data ? <ViewerThumbnailImage attachment={query.data} alt="" fallbackLabel={label.replace(/\D/g, "")} className="h-10 w-10 object-contain" /> : <span className="text-xs text-secondary">{label.replace(/\D/g, "")}</span>}</button>;
}

function ViewerThumbnailImage({ attachment, alt, fallbackLabel, className }: { attachment: AttachmentRead; alt: string; fallbackLabel: string; className: string }) {
  const [failed, setFailed] = useState(false);
  const capability = resolveAttachmentCapability(attachment);
  const source = capability.rendererKey === "image" ? attachment.content_url : null;
  const attachmentIdentity = attachmentAssetIdentity(attachment);
  useEffect(() => setFailed(false), [attachmentIdentity]);
  if (!source || failed) return <span className="flex h-10 min-w-10 items-center justify-center rounded bg-surface px-1 text-xs font-medium text-secondary">{fallbackLabel}</span>;
  return <img src={source} alt={alt} loading="lazy" decoding="async" className={className} onError={() => setFailed(true)} />;
}

function useViewerAttachment(attachmentId: string, access: AttachmentAccess, enabled = true) {
  const query = useQuery({
    queryKey: ["attachment-viewer-item", access.kind, access.kind === "admin" ? access.userId : access.kind === "share" ? access.token : "owner", attachmentId],
    queryFn: () => access.kind === "offline" ? getOfflineAttachment(attachmentId) : getAttachment(attachmentId, access.kind === "share" ? access.token : undefined, access.kind === "admin" ? access.userId : undefined),
    enabled,
    staleTime: access.kind === "offline" ? 0 : 5 * 60 * 1000,
    gcTime: access.kind === "offline" ? 0 : 5 * 60 * 1000,
    ...(access.kind === "offline" ? { networkMode: "always" as const } : {}),
  });
  useEffect(() => () => {
    if (access.kind === "offline") releaseOfflineAttachmentUrls(query.data);
  }, [access.kind, query.data]);
  return query;
}

function TextualViewer({ attachment, mode, onModeChange, markdown = false, code = false, table = false, zh }: { attachment: AttachmentRead; mode: "rendered" | "source"; onModeChange: (mode: AttachmentViewerMode) => void; markdown?: boolean; code?: boolean; table?: boolean; zh: boolean }) {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<boolean | "binary">(false);
  const [attempt, setAttempt] = useState(0);
  const legacyDelimiter = table ? legacyTableDelimiter(attachment) : null;
  useEffect(() => {
    const controller = new AbortController();
    setText(null);
    setError(false);
    if (!attachment.content_url) { setError(true); return () => controller.abort(); }
    void readPreviewText(retryableUrl(attachment.content_url, attempt)!, controller.signal, !!legacyDelimiter).then((value) => {
      if (!controller.signal.aborted) setText(value);
    }).catch((reason: unknown) => { if (!controller.signal.aborted) setError(reason instanceof Error && reason.message === "PREVIEW_NOT_TEXT" ? "binary" : true); });
    return () => controller.abort();
  }, [attachment.content_url, attempt, legacyDelimiter]);
  if (error === "binary") return <ViewerError zh={zh} message={zh ? "原件不是可预览的文本表格。可下载原文件。" : "The original is not a text table. You can download the file instead."} downloadUrl={attachment.download_url ?? undefined} />;
  if (error) return <ViewerError zh={zh} message={zh ? "预览加载失败。请重试读取。" : "The preview could not be loaded. Please retry."} onRetry={() => setAttempt((value) => value + 1)} downloadUrl={attachment.download_url ?? undefined} />;
  if (text === null) return <div className="flex h-full items-center justify-center text-secondary"><Loader2 className="h-5 w-5 animate-spin" /></div>;
  if (markdown && mode === "rendered") return <div className="h-full overflow-y-auto overscroll-contain bg-page p-5"><div className="mx-auto max-w-[900px]"><MarkdownRenderer text={text} isAssistant={false} scopeId={`attachment-${attachment.id}`} /></div></div>;
  if (table && mode === "rendered") return <DelimitedTableViewer text={text} delimiter={legacyDelimiter ?? (attachment.display_name.toLowerCase().endsWith(".tsv") ? "\t" : ",")} onSource={() => onModeChange("table-raw")} />;
  return <pre className={`h-full overflow-auto overscroll-contain whitespace-pre-wrap break-words bg-page p-5 text-sm text-primary ${code || !markdown ? "font-mono" : ""}`}>{text}</pre>;
}

function DelimitedTableViewer({ text, delimiter, onSource }: { text: string; delimiter: string; onSource: () => void }) {
  const zh = usePreferences().resolvedLocale === "zh-CN";
  const preview = useMemo(() => parseDelimitedPreview(text, delimiter), [text, delimiter]);
  const { rows, columns, stoppedAt } = preview;
  const [page, setPage] = useState(0);
  const scroll = useRef<HTMLDivElement>(null);
  useEffect(() => { setPage(0); }, [preview]);
  if (!rows.length) return <div className="flex h-full items-center justify-center p-6 text-sm text-secondary">空表格 · 没有可显示的行</div>;
  const pageSize = tablePreviewPageSize(columns), totalRows = rows.length - 1;
  const pages = Math.max(1, Math.ceil(totalRows / pageSize)), currentPage = Math.min(page, pages - 1);
  const start = currentPage * pageSize, end = Math.min(totalRows, start + pageSize);
  const go = (index: number) => { setPage(index); if (scroll.current) scroll.current.scrollTop = 0; };
  const reasons: Record<TablePreviewLimit, string> = {
    rows: zh ? "行数较多" : "Row limit reached", columns: zh ? "列数较多" : "Column limit reached",
    cells: zh ? "单元格较多" : "Cell limit reached", field: zh ? "单个字段较长" : "A field is too long",
    input: zh ? "内容较多" : "Text preview limit reached", quotes: zh ? "引号未闭合" : "Unclosed quoted field",
  };
  return (
    <div className="flex h-full min-h-0 flex-col bg-page" data-testid="attachment-table-viewer">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-ui px-3 py-2 text-xs">
        <p className="min-w-0 flex-1" aria-live="polite">{zh ? `第 ${totalRows ? start + 1 : 0}–${end} 行，共 ${totalRows} 行${stoppedAt ? "预览" : ""} · ${columns} 列` : `Rows ${totalRows ? start + 1 : 0}–${end} of ${totalRows}${stoppedAt ? " preview rows" : ""} · ${columns} columns`}</p>
        {pages > 1 ? <><button type="button" className="btn-secondary min-h-11 px-3" disabled={currentPage === 0} onClick={() => go(currentPage - 1)}>{zh ? "上一页" : "Previous page"}</button><span>{currentPage + 1} / {pages}</span><button type="button" className="btn-secondary min-h-11 px-3" disabled={currentPage === pages - 1} onClick={() => go(currentPage + 1)}>{zh ? "下一页" : "Next page"}</button></> : null}
      </div>
      {stoppedAt ? <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-ui px-3 py-2 text-sm text-secondary" role="status"><p className="min-w-0 flex-1">{reasons[stoppedAt]}{zh ? "：仅预览文件开头，最后一行或字段可能不完整。原文件未更改，可查看原文或下载。" : ": showing the file's beginning only. The last row or field may be incomplete. The original file is unchanged; view the source or download it."}</p><button type="button" className="btn-secondary min-h-11 px-3" onClick={onSource}>{zh ? "查看原文" : "View source"}</button></div> : null}
      <div ref={scroll} className="min-h-0 flex-1 overflow-auto overscroll-contain p-4" tabIndex={0} aria-label={zh ? "表格内容，可横向滚动" : "Table content, horizontally scrollable"}>
      <table className="min-w-max border-separate border-spacing-0 text-sm">
        <thead className="sticky top-0 z-10 bg-subtle"><tr><th className="sticky left-0 border-b border-r border-ui bg-subtle px-2 py-2 text-right font-normal text-secondary">#</th>{Array.from({ length: columns }, (_, index) => <th scope="col" key={index} className="max-w-80 border-b border-r border-ui px-3 py-2 text-left font-medium text-primary"><span className="line-clamp-3" title={rows[0]?.[index] ?? ""}>{rows[0]?.[index] || `${zh ? "列" : "Column"} ${index + 1}`}</span></th>)}</tr></thead>
        <tbody>{rows.slice(start + 1, end + 1).map((row, rowIndex) => <tr key={start + rowIndex}><th scope="row" className="sticky left-0 border-b border-r border-ui bg-page px-2 py-1.5 text-right font-normal text-secondary">{start + rowIndex + 1}</th>{Array.from({ length: columns }, (_, columnIndex) => <td key={columnIndex} className="max-w-80 border-b border-r border-ui px-3 py-1.5 align-top text-primary"><span className="line-clamp-3" title={row[columnIndex] ?? ""}>{row[columnIndex] ?? ""}</span></td>)}</tr>)}</tbody>
      </table>
      </div>
    </div>
  );
}


function JsonViewer({ attachment, zh }: { attachment: AttachmentRead; zh: boolean }) {
  const [text, setText] = useState<string | null>(null);
  const [raw, setRaw] = useState(false);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setText(null);
    setError(false);
    if (!attachment.content_url) { setError(true); return () => controller.abort(); }
    void readPreviewText(retryableUrl(attachment.content_url, attempt)!, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setText(value); })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [attachment.content_url, attempt]);
  const formatted = useMemo(() => {
    if (text === null || raw) return null;
    if ((attachment.asset_object?.byte_size ?? 0) > 8 * 1024 * 1024 || text.length > 8 * 1024 * 1024) return { error: zh ? "文件较大，已显示原文。" : "The file is large; showing the source instead." };
    let value: unknown;
    try { value = JSON.parse(text); } catch { return { error: zh ? "内容不是有效的 JSON，已显示原文。" : "This is not valid JSON; showing the source instead." }; }
    if (!inspectJsonComplexity(value).valid) return { error: zh ? "JSON 结构超出格式化预览上限，已显示原文。" : "The JSON structure exceeds the formatted preview limit; showing the source instead." };
    const json = JSON.stringify(value, null, 2);
    return json.length > 8 * 1024 * 1024 ? { error: zh ? "格式化内容较大，已显示原文。" : "The formatted content is large; showing the source instead." } : { text: json };
  }, [text, raw, attachment.asset_object?.byte_size, zh]);
  if (error) return <ViewerError zh={zh} message={zh ? "JSON 读取失败。请重试读取。" : "The JSON could not be read. Please retry."} onRetry={() => setAttempt((value) => value + 1)} downloadUrl={attachment.download_url ?? undefined} />;
  if (text === null) return <div className="flex h-full items-center justify-center text-secondary"><Loader2 className="h-5 w-5 animate-spin" /></div>;
  return <div className="flex h-full min-h-0 flex-col bg-page" data-testid="json-viewer">
    <div className="flex shrink-0 flex-wrap items-center gap-1 border-b border-ui px-3 py-1"><ModeButton active={!raw} onClick={() => setRaw(false)}>{zh ? "格式化" : "Formatted"}</ModeButton><ModeButton active={raw} onClick={() => setRaw(true)}>Raw</ModeButton></div>
    <div className="min-h-0 flex-1 overflow-auto overscroll-contain p-5">{formatted?.error ? <p className="mb-3 text-sm text-secondary">{formatted.error}</p> : null}<pre className="whitespace-pre-wrap break-words font-mono text-sm text-primary">{formatted?.text ?? text}</pre></div>
  </div>;
}

const TEXT_PREVIEW_LIMIT = 50 * 1024 * 1024;
const TEXT_RANGE_CHUNK = 8 * 1024 * 1024;

async function readPreviewText(url: string, signal: AbortSignal, strictText = false): Promise<string> {
  const chunks: Uint8Array[] = [];
  let offset = 0;
  let total: number | null = null;
  while (offset < TEXT_PREVIEW_LIMIT && (total === null || offset < total)) {
    const end = Math.min(TEXT_PREVIEW_LIMIT, offset + TEXT_RANGE_CHUNK) - 1;
    const response = await fetch(url, { headers: { Range: `bytes=${offset}-${end}` }, signal, cache: "no-store" });
    if (!response.ok && response.status !== 206) throw new Error("preview");
    const range = response.headers.get("content-range")?.match(/\/(\d+)$/);
    if (range) {
      total = Number(range[1]);
      if (total > TEXT_PREVIEW_LIMIT) throw new Error("preview-limit");
    }
    const chunk = new Uint8Array(await response.arrayBuffer());
    if (response.status === 200) {
      if (chunk.byteLength > TEXT_PREVIEW_LIMIT) throw new Error("preview-limit");
      chunks.push(chunk);
      break;
    }
    if (!chunk.byteLength) break;
    chunks.push(chunk);
    offset += chunk.byteLength;
    if (!range && chunk.byteLength < end - Math.max(0, offset - chunk.byteLength) + 1) break;
  }
  const bytes = new Uint8Array(chunks.reduce((sum, chunk) => sum + chunk.byteLength, 0));
  let cursor = 0;
  for (const chunk of chunks) { bytes.set(chunk, cursor); cursor += chunk.byteLength; }
  return decodePreviewChunk(new TextDecoder("utf-8", { fatal: strictText }), bytes, false, strictText);
}

function inspectJsonComplexity(root: unknown): { valid: true } | { valid: false; reason: string } {
  const stack: Array<{ value: unknown; depth: number }> = [{ value: root, depth: 0 }];
  let nodes = 0;
  while (stack.length) {
    const current = stack.pop()!;
    nodes += 1;
    if (nodes > 50_000) return { valid: false, reason: "node-limit" };
    if (current.depth > 64) return { valid: false, reason: "depth-limit" };
    if (typeof current.value === "string" && Array.from(current.value).length > 4096) continue;
    if (!current.value || typeof current.value !== "object") continue;
    const entries = Array.isArray(current.value) ? current.value.map((value, index) => [String(index), value] as const) : Object.entries(current.value);
    if (entries.length > 2_000) return { valid: false, reason: "children-limit" };
    for (const [key, value] of entries) {
      if (Array.from(key).length > 256) return { valid: false, reason: "key-limit" };
      stack.push({ value, depth: current.depth + 1 });
    }
  }
  return { valid: true };
}

function PdfViewer({ attachment, toolbarHost, onPageCountChange }: { attachment: AttachmentRead; toolbarHost: HTMLDivElement | null; onPageCountChange: (count: number | null) => void }) {
  const zh = usePreferences().resolvedLocale === "zh-CN";
  const [documentProxy, setDocumentProxy] = useState<import("pdfjs-dist").PDFDocumentProxy | null>(null);
  const [pdfjsVersion, setPdfjsVersion] = useState<string | null>(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [fitMode, setFitMode] = useState<PdfFitMode>("page");
  const [zoom, setZoom] = useState(1);
  const [currentPage, setCurrentPage] = useState(1);
  const [pageDraft, setPageDraft] = useState<string | null>(null);
  const [pageInputError, setPageInputError] = useState(false);
  const [scrollRequest, setScrollRequest] = useState({ page: 1 });
  const [thumbnailRail, setThumbnailRail] = useState(false);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const [viewportSize, setViewportSize] = useState({ width: 0, height: 0 });
  const pageSizesRef = useRef(new Map<number, PdfPageSize>());
  const [, setGeometryRevision] = useState(0);
  const renderQueue = useMemo(() => createPdfRenderQueue(), [documentProxy]);
  const onPageSize = useCallback((pageNumber: number, size: PdfPageSize) => {
    const previous = pageSizesRef.current.get(pageNumber);
    if (previous?.width === size.width && previous.height === size.height) return;
    pageSizesRef.current.set(pageNumber, size);
    setGeometryRevision((value) => value + 1);
  }, []);
  useEffect(() => {
    let active = true;
    let task: import("pdfjs-dist").PDFDocumentLoadingTask | null = null;
    setDocumentProxy(null);
    setPdfjsVersion(null);
    setError(false);
    pageSizesRef.current.clear();
    if (!attachment.content_url) { setError(true); return; }
    const sourceUrl = retryableUrl(attachment.content_url, attempt)!;
    void loadPdfJs().then((pdfjs) => {
      if (!active) return null;
      setPdfjsVersion(pdfjs.version);
      task = pdfjs.getDocument({
        url: sourceUrl,
        ...(sourceUrl.startsWith("/api/") || /^https?:/i.test(sourceUrl)
          ? { disableStream: true, disableAutoFetch: true, rangeChunkSize: 64 * 1024 }
          : {}),
        useWasm: false,
      });
      return task.promise;
    }).then((pdf) => {
      if (!active || !pdf) return;
      setDocumentProxy(pdf);
      setCurrentPage(1);
      setPageDraft(null);
      setPageInputError(false);
      setScrollRequest({ page: 1 });
      setFitMode("page");
      setZoom(1);
      onPageCountChange(pdf.numPages);
    }).catch(() => { if (active) setError(true); });
    return () => { active = false; void task?.destroy().catch(() => undefined); };
  }, [attachment.content_url, attempt, onPageCountChange]);
  useEffect(() => () => onPageCountChange(null), [onPageCountChange]);
  useEffect(() => {
    const viewportElement = viewportRef.current;
    if (!viewportElement) return;
    const update = () => setViewportSize((current) => current.width === viewportElement.clientWidth && current.height === viewportElement.clientHeight ? current : { width: viewportElement.clientWidth, height: viewportElement.clientHeight });
    update();
    const observer = new ResizeObserver(update);
    observer.observe(viewportElement);
    return () => observer.disconnect();
  }, [documentProxy, thumbnailRail]);
  if (error) return <ViewerError zh={zh} message={zh ? "无法加载 PDF 预览。请重试读取。" : "The PDF preview could not be loaded. Please retry."} onRetry={() => setAttempt((value) => value + 1)} downloadUrl={attachment.download_url ?? undefined} />;
  if (!documentProxy) return <div className="flex h-full items-center justify-center text-secondary"><Loader2 className="h-5 w-5 animate-spin" /></div>;
  let actualScale: number | null = null;
  const currentSize = pageSizesRef.current.get(currentPage);
  if (currentSize && viewportSize.width && viewportSize.height) {
    try { actualScale = pdfPageLayout(currentSize, viewportSize, fitMode, zoom).scale; } catch { /* The page supplies local recovery. */ }
  }
  const selectPage = (pageNumber: number) => {
    const nextPage = Math.min(documentProxy.numPages, Math.max(1, pageNumber));
    setCurrentPage(nextPage);
    setPageDraft(null);
    setPageInputError(false);
    setScrollRequest({ page: nextPage });
  };
  const changeFit = (next: PdfFitMode) => {
    setFitMode(next);
    setScrollRequest({ page: currentPage });
  };
  const changeZoom = (next: number) => {
    setZoom(Math.min(4, Math.max(0.25, next)));
    changeFit("custom");
  };
  const toolbar = toolbarHost ? createPortal(
    <div className="flex min-w-0 max-w-full flex-wrap items-center gap-x-3 gap-y-1" aria-label={zh ? "PDF 查看工具" : "PDF controls"}>
      <div className="flex items-center gap-1">
        {documentProxy.numPages > 1 ? <button type="button" className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-secondary hover:bg-subtle" onClick={() => setThumbnailRail((value) => !value)} aria-expanded={thumbnailRail} aria-label={thumbnailRail ? (zh ? "收起页面缩略图" : "Hide page thumbnails") : (zh ? "展开页面缩略图" : "Show page thumbnails")} title={thumbnailRail ? (zh ? "收起页面缩略图" : "Hide page thumbnails") : (zh ? "展开页面缩略图" : "Show page thumbnails")}>{thumbnailRail ? <PanelLeftClose className="h-4 w-4" /> : <PanelLeftOpen className="h-4 w-4" />}</button> : null}
        <button type="button" className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-secondary hover:bg-subtle disabled:opacity-40" onClick={() => selectPage(currentPage - 1)} disabled={currentPage <= 1} aria-label={zh ? "上一页" : "Previous page"}><ChevronLeft className="h-4 w-4" /></button>
        <form className="flex items-center gap-1" onSubmit={(event) => {
          event.preventDefault();
          const pageNumber = parsePdfPageInput(pageDraft ?? String(currentPage), documentProxy.numPages);
          if (pageNumber === null) { setPageInputError(true); return; }
          selectPage(pageNumber);
        }}>
          <input aria-label={zh ? "PDF 页码" : "PDF page number"} aria-describedby={pageInputError ? "pdf-page-error pdf-page-total" : "pdf-page-total"} aria-invalid={pageInputError} inputMode="numeric" enterKeyHint="go" autoComplete="off" value={pageDraft ?? String(currentPage)} onChange={(event) => { setPageDraft(event.target.value); setPageInputError(false); }} className="h-11 w-14 rounded-md border border-ui bg-surface px-2 text-center text-base tabular-nums text-primary" />
          <span id="pdf-page-total" className="text-xs tabular-nums text-secondary" aria-label={zh ? `共 ${documentProxy.numPages} 页` : `${documentProxy.numPages} pages`}>/ {documentProxy.numPages}</span>
          <button type="submit" className="min-h-11 rounded-md px-2 text-xs text-secondary hover:bg-subtle">{zh ? "跳转" : "Go"}</button>
        </form>
        <button type="button" className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-secondary hover:bg-subtle disabled:opacity-40" onClick={() => selectPage(currentPage + 1)} disabled={currentPage >= documentProxy.numPages} aria-label={zh ? "下一页" : "Next page"} data-testid="pdf-next-page"><ChevronRight className="h-4 w-4" /></button>
      </div>
      <div className="flex items-center gap-1"><ModeButton active={fitMode === "page"} onClick={() => changeFit("page")}>{zh ? "适合页面" : "Fit page"}</ModeButton><ModeButton active={fitMode === "width"} onClick={() => changeFit("width")}>{zh ? "适合宽度" : "Fit width"}</ModeButton></div>
      <div className="flex items-center gap-1">
        <button type="button" data-viewer-zoom="out" className="inline-flex h-11 w-11 items-center justify-center rounded-md text-secondary hover:bg-subtle disabled:opacity-40" disabled={actualScale === null || actualScale <= 0.25} onClick={() => changeZoom((actualScale ?? zoom) - 0.1)} aria-label={zh ? "缩小 PDF" : "Zoom out PDF"}><ZoomOut className="h-4 w-4" /></button>
        <button type="button" className="min-h-11 min-w-14 rounded-md px-2 text-xs tabular-nums text-secondary hover:bg-subtle" onClick={() => changeZoom(1)} aria-label={zh ? "PDF 缩放 100%" : "PDF zoom 100%"} title={zh ? "恢复 100%" : "Reset to 100%"} data-testid="pdf-zoom">{actualScale === null ? "—" : `${Math.round(actualScale * 100)}%`}</button>
        <button type="button" data-viewer-zoom="in" className="inline-flex h-11 w-11 items-center justify-center rounded-md text-secondary hover:bg-subtle disabled:opacity-40" disabled={actualScale === null || actualScale >= 4} onClick={() => changeZoom((actualScale ?? zoom) + 0.1)} aria-label={zh ? "放大 PDF" : "Zoom in PDF"}><ZoomIn className="h-4 w-4" /></button>
      </div>
      {pageInputError ? <p id="pdf-page-error" role="alert" className="basis-full text-sm text-secondary">{zh ? `请输入 1 到 ${documentProxy.numPages} 之间的页码。` : `Enter a page number from 1 to ${documentProxy.numPages}.`}</p> : null}
    </div>,
    toolbarHost,
  ) : null;
  return (
    <div className="flex h-full min-h-0 bg-subtle" data-testid="pdf-viewer" data-pdfjs-version={pdfjsVersion ?? undefined}>
      {toolbar}
      {thumbnailRail && documentProxy.numPages > 1 ? <PdfThumbnailRail documentProxy={documentProxy} currentPage={currentPage} onSelect={selectPage} renderQueue={renderQueue} zh={zh} /> : null}
      <div ref={viewportRef} tabIndex={0} aria-label={zh ? "PDF 阅读区域" : "PDF reading area"} className={`min-h-0 min-w-0 flex-1 overscroll-contain ${fitMode === "page" ? "overflow-hidden" : "overflow-auto"}`} data-testid="pdf-viewer-pages" data-pdf-fit={fitMode}>
        {fitMode === "page" ? <div className="flex h-full min-h-0 items-center justify-center p-3"><PdfPage documentProxy={documentProxy} pageNumber={currentPage} fitMode="page" zoom={zoom} containerWidth={viewportSize.width} containerHeight={viewportSize.height} knownSize={currentSize} renderQueue={renderQueue} onPageSize={onPageSize} zh={zh} /></div> : <PdfPageList documentProxy={documentProxy} currentPage={currentPage} scrollRequest={scrollRequest} onVisiblePageChange={setCurrentPage} fitMode={fitMode} zoom={zoom} containerWidth={viewportSize.width} containerHeight={viewportSize.height} viewportRef={viewportRef} pageSizesRef={pageSizesRef} renderQueue={renderQueue} onPageSize={onPageSize} zh={zh} />}
      </div>
    </div>
  );
}

function PdfPageList({ documentProxy, currentPage, scrollRequest, onVisiblePageChange, fitMode, zoom, containerWidth, containerHeight, viewportRef, pageSizesRef, renderQueue, onPageSize, zh }: { documentProxy: import("pdfjs-dist").PDFDocumentProxy; currentPage: number; scrollRequest: { page: number }; onVisiblePageChange: (page: number) => void; fitMode: PdfFitMode; zoom: number; containerWidth: number; containerHeight: number; viewportRef: RefObject<HTMLDivElement | null>; pageSizesRef: RefObject<Map<number, PdfPageSize>>; renderQueue: PdfRenderQueue; onPageSize: (page: number, size: PdfPageSize) => void; zh: boolean }) {
  const currentPageRef = useRef(currentPage);
  currentPageRef.current = currentPage;
  const pendingPageRef = useRef<number | null>(currentPage);
  const estimateLayout = (index: number) => {
    try { return pdfPageLayout(pageSizesRef.current.get(index + 1) ?? { width: 612, height: 792 }, { width: containerWidth, height: containerHeight }, fitMode, zoom); }
    catch { return { width: Math.max(1, containerWidth - 32), height: 240 }; }
  };
  const virtualizer = useVirtualizer({
    count: documentProxy.numPages,
    getScrollElement: () => viewportRef.current,
    estimateSize: (index) => estimateLayout(index).height,
    overscan: 1,
    gap: 16,
    paddingStart: 16,
    paddingEnd: 16,
    scrollPaddingStart: 16,
  });
  useLayoutEffect(() => {
    if (!containerWidth || !containerHeight) return;
    pendingPageRef.current = currentPageRef.current;
    virtualizer.measure();
  }, [containerWidth, containerHeight, fitMode, zoom, virtualizer]);
  useLayoutEffect(() => {
    pendingPageRef.current = scrollRequest.page;
  }, [scrollRequest]);
  useLayoutEffect(() => {
    const root = viewportRef.current;
    if (!root || !containerWidth || !containerHeight || pendingPageRef.current === null) return;
    // measure() only invalidates. Rebuild through the public size API, then
    // wait for that sizer to commit so native scrolling cannot clamp against
    // the previous scale's extent. Existing measurement renders retry this.
    const total = virtualizer.getTotalSize();
    if (Math.abs(root.scrollHeight - Math.max(root.clientHeight, total)) > 2) return;
    const target = virtualizer.getOffsetForIndex(pendingPageRef.current - 1, "start");
    if (!target) return;
    root.scrollTo({ top: target[0], behavior: "auto" });
    pendingPageRef.current = null;
  });
  useEffect(() => {
    const root = viewportRef.current;
    if (!root) return;
    const update = () => {
      // A layout scroll before the new sizer commits is not a reading choice.
      if (pendingPageRef.current !== null) return;
      // A short final page cannot align with the viewport top once scrolling
      // reaches its limit. Keep the end-of-document page number truthful.
      if (root.scrollTop > 0 && root.scrollHeight - root.clientHeight - root.scrollTop <= 2) {
        onVisiblePageChange(documentProxy.numPages);
        return;
      }
      // Native scrolling can round a fractional page start down. Sample one CSS
      // pixel inside the 16px inset so alignment does not report the prior page.
      const item = virtualizer.getVirtualItemForOffset(root.scrollTop + 17);
      if (item) onVisiblePageChange(item.index + 1);
    };
    // Real input takes over immediately, including while an alignment is still
    // reconciling. No timer, polling or additional page render is needed.
    const interruptAlignment = () => { pendingPageRef.current = null; };
    const onKeyDown = (event: KeyboardEvent) => {
      if (isViewerShortcut(event) && ["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "].includes(event.key)) interruptAlignment();
    };
    root.addEventListener("scroll", update, { passive: true });
    root.addEventListener("wheel", interruptAlignment, { passive: true });
    root.addEventListener("touchstart", interruptAlignment, { passive: true });
    root.addEventListener("pointerdown", interruptAlignment, { passive: true });
    root.addEventListener("keydown", onKeyDown);
    return () => {
      root.removeEventListener("scroll", update);
      root.removeEventListener("wheel", interruptAlignment);
      root.removeEventListener("touchstart", interruptAlignment);
      root.removeEventListener("pointerdown", interruptAlignment);
      root.removeEventListener("keydown", onKeyDown);
    };
  }, [documentProxy.numPages, onVisiblePageChange, viewportRef, virtualizer]);
  const items = virtualizer.getVirtualItems();
  const width = Math.max(containerWidth, ...items.map((item) => estimateLayout(item.index).width + 32));
  return <div className="relative min-w-full" style={{ height: virtualizer.getTotalSize(), width }} data-testid="pdf-virtual-pages">
    {items.map((item) => <div key={item.key} data-index={item.index} ref={virtualizer.measureElement} className="absolute left-0 top-0 flex w-full justify-center px-4" style={{ transform: `translateY(${item.start}px)` }}>
      <PdfPage documentProxy={documentProxy} pageNumber={item.index + 1} fitMode={fitMode} zoom={zoom} containerWidth={containerWidth} containerHeight={containerHeight} knownSize={pageSizesRef.current.get(item.index + 1)} renderQueue={renderQueue} onPageSize={onPageSize} zh={zh} />
    </div>)}
  </div>;
}

function PdfPage({ documentProxy, pageNumber, fitMode, zoom, containerWidth, containerHeight, knownSize, renderQueue, onPageSize, zh }: { documentProxy: import("pdfjs-dist").PDFDocumentProxy; pageNumber: number; fitMode: PdfFitMode; zoom: number; containerWidth: number; containerHeight: number; knownSize?: PdfPageSize; renderQueue: PdfRenderQueue; onPageSize?: (page: number, size: PdfPageSize) => void; zh: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const renderingRef = useRef<Promise<void>>(Promise.resolve());
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const [geometry, setGeometry] = useState<{ documentProxy: import("pdfjs-dist").PDFDocumentProxy; pageNumber: number; size: PdfPageSize } | null>(null);
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !containerWidth || !containerHeight) return;
    const controller = new AbortController();
    let lease: ReturnType<typeof acquirePdfPage> | null = null;
    let renderTask: import("pdfjs-dist").RenderTask | null = null;
    setError(false);
    setLoading(true);
    // A cancelled PDF.js task must settle before the same canvas is reused.
    const work = renderingRef.current.then(() => renderQueue.run(controller.signal, async () => {
      lease = acquirePdfPage(documentProxy, pageNumber);
      const page = await lease.promise;
      if (controller.signal.aborted) return;
      const base = page.getViewport({ scale: 1 });
      const layout = pdfPageLayout(base, { width: containerWidth, height: containerHeight }, fitMode, zoom, window.devicePixelRatio);
      onPageSize?.(pageNumber, { width: base.width, height: base.height });
      setGeometry((previous) => previous?.documentProxy === documentProxy && previous.pageNumber === pageNumber && previous.size.width === base.width && previous.size.height === base.height ? previous : { documentProxy, pageNumber, size: { width: base.width, height: base.height } });
      canvas.width = layout.pixelWidth;
      canvas.height = layout.pixelHeight;
      canvas.style.width = `${layout.width}px`;
      canvas.style.height = `${layout.height}px`;
      renderTask = page.render({ canvas, viewport: page.getViewport({ scale: layout.scale }), transform: layout.ratio === 1 ? undefined : [layout.ratio, 0, 0, layout.ratio, 0, 0] });
      await renderTask.promise;
      if (!controller.signal.aborted) setLoading(false);
    })).catch(() => { if (!controller.signal.aborted) { setError(true); setLoading(false); } });
    renderingRef.current = work;
    return () => {
      controller.abort();
      renderTask?.cancel();
      void work.then(() => { canvas.width = 0; canvas.height = 0; lease?.release(); });
    };
  }, [containerHeight, containerWidth, documentProxy, fitMode, pageNumber, zoom, attempt, renderQueue, onPageSize]);
  // Intrinsic size belongs to this document/page, while CSS size always belongs
  // to the current layout. A queued/cancelled bitmap must not freeze old geometry.
  const baseSize = geometry?.documentProxy === documentProxy && geometry.pageNumber === pageNumber ? geometry.size : knownSize ?? { width: 612, height: 792 };
  let displaySize: PdfPageSize;
  try { const layout = pdfPageLayout(baseSize, { width: containerWidth, height: containerHeight }, fitMode, zoom); displaySize = { width: layout.width, height: layout.height }; }
  catch { displaySize = { width: Math.max(1, Math.min(320, containerWidth - 32)), height: Math.max(1, Math.min(240, containerHeight - 32)) }; }
  return <div data-pdf-page={pageNumber} aria-busy={loading} className="relative flex shrink-0 items-center justify-center" style={displaySize}>
    <canvas ref={canvasRef} width={0} height={0} hidden={error || loading} style={displaySize} className="bg-white shadow" aria-label={`PDF 第 ${pageNumber} 页`} />
    {error ? <div className="absolute inset-0 overflow-auto"><ViewerError zh={zh} message={zh ? `第 ${pageNumber} 页预览失败。` : `Page ${pageNumber} preview failed.`} onRetry={() => setAttempt((value) => value + 1)} /></div> : loading ? <span className="absolute text-sm text-secondary">{zh ? `正在加载第 ${pageNumber} 页…` : `Loading page ${pageNumber}…`}</span> : null}
  </div>;
}

function PdfThumbnailRail({ documentProxy, currentPage, onSelect, renderQueue, zh }: { documentProxy: import("pdfjs-dist").PDFDocumentProxy; currentPage: number; onSelect: (page: number) => void; renderQueue: PdfRenderQueue; zh: boolean }) {
  const viewportRef = useRef<HTMLElement | null>(null);
  const virtualizer = useVirtualizer({ count: documentProxy.numPages, getScrollElement: () => viewportRef.current, estimateSize: () => 144, gap: 8, paddingStart: 8, paddingEnd: 8, overscan: 1 });
  useEffect(() => { virtualizer.scrollToIndex(currentPage - 1, { align: "auto", behavior: "auto" }); }, [currentPage, virtualizer]);
  return <aside ref={viewportRef} className="w-28 shrink-0 overflow-y-auto overscroll-contain border-r border-ui bg-page" aria-label={zh ? "PDF 页面缩略图" : "PDF page thumbnails"}>
    <div className="relative w-full" style={{ height: virtualizer.getTotalSize() }}>
      {virtualizer.getVirtualItems().map((item) => <div key={item.key} className="absolute left-0 top-0 w-full px-2" style={{ height: item.size, transform: `translateY(${item.start}px)` }}><PdfThumbnail documentProxy={documentProxy} pageNumber={item.index + 1} active={currentPage === item.index + 1} onClick={() => onSelect(item.index + 1)} renderQueue={renderQueue} zh={zh} /></div>)}
    </div>
  </aside>;
}

function PdfThumbnail({ documentProxy, pageNumber, active, onClick, renderQueue, zh }: { documentProxy: import("pdfjs-dist").PDFDocumentProxy; pageNumber: number; active: boolean; onClick: () => void; renderQueue: PdfRenderQueue; zh: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const renderingRef = useRef<Promise<void>>(Promise.resolve());
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const controller = new AbortController();
    let lease: ReturnType<typeof acquirePdfPage> | null = null;
    let renderTask: import("pdfjs-dist").RenderTask | null = null;
    setFailed(false);
    const work = renderingRef.current.then(() => renderQueue.run(controller.signal, async () => {
      lease = acquirePdfPage(documentProxy, pageNumber);
      const page = await lease.promise;
      if (controller.signal.aborted) return;
      const base = page.getViewport({ scale: 1 });
      const layout = pdfPageLayout(base, { width: 114, height: 136 }, "page", 1);
      canvas.width = layout.pixelWidth;
      canvas.height = layout.pixelHeight;
      renderTask = page.render({ canvas, viewport: page.getViewport({ scale: layout.scale }) });
      await renderTask.promise;
    }, 1)).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    renderingRef.current = work;
    return () => { controller.abort(); renderTask?.cancel(); void work.then(() => { canvas.width = 0; canvas.height = 0; lease?.release(); }); };
  }, [documentProxy, pageNumber, renderQueue]);
  return <button type="button" onClick={onClick} aria-current={active ? "page" : undefined} aria-label={zh ? `打开 PDF 第 ${pageNumber} 页` : `Open PDF page ${pageNumber}`} className={`flex h-full w-full flex-col items-center justify-between gap-1 rounded-md border p-1 text-xs text-secondary ${active ? "border-[var(--accent)] font-semibold" : "border-ui"}`}><canvas ref={canvasRef} width={0} height={0} hidden={failed} className="max-w-full bg-white" />{failed ? <span>{zh ? "预览不可用" : "Preview unavailable"}</span> : null}<span>{pageNumber}</span></button>;
}

function MediaViewer({ attachment, audio = false, onMediaDimensions, zh }: { attachment: AttachmentRead; audio?: boolean; onMediaDimensions: (dimensions: ViewerMediaDimensions) => void; zh: boolean }) {
  const [failure, setFailure] = useState<"unsupported" | "failed" | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => setFailure(null), [attachment.id, attempt]);
  const handleError = (element: HTMLMediaElement) => {
    const mime = attachment.detected_mime_type || attachment.asset_object?.detected_mime_type || attachment.declared_mime_type || "";
    setFailure(mime && element.canPlayType(mime) === "" ? "unsupported" : "failed");
  };
  if (failure) return <ViewerError zh={zh} message={failure === "unsupported" ? (zh ? "当前浏览器不支持直接播放此格式。" : "This browser cannot play this format directly.") : (zh ? "媒体预览加载失败，原文件仍可下载。" : "The media preview failed to load; the original file is still available for download.")} onRetry={() => setAttempt((value) => value + 1)} downloadUrl={attachment.download_url ?? undefined} />;
  return <div className={`flex h-full items-center justify-center p-4 ${audio ? "bg-page" : "bg-black"}`}>{audio ? <audio src={retryableUrl(attachment.content_url, attempt)} controls preload="metadata" className="w-full max-w-[680px]" onError={(event) => handleError(event.currentTarget)} /> : <video src={retryableUrl(attachment.content_url, attempt)} controls preload="metadata" playsInline className="max-h-full max-w-full object-contain" onLoadedMetadata={(event) => onMediaDimensions({ width: event.currentTarget.videoWidth, height: event.currentTarget.videoHeight })} onError={(event) => handleError(event.currentTarget)} />}</div>;
}

function ViewerError({ message, onRetry, downloadUrl, zh }: { message: string; onRetry?: () => void; downloadUrl?: string; zh: boolean }) {
  return <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center text-secondary"><p>{message}</p><div className="flex gap-2">{onRetry ? <button type="button" onClick={onRetry} className="min-h-11 rounded-md border border-ui px-4">{zh ? "重试" : "Retry"}</button> : null}{downloadUrl ? <a href={downloadUrl} download className="inline-flex min-h-11 items-center gap-2 rounded-md bg-[var(--text)] px-4 text-[var(--surface)]"><Download className="h-4 w-4" />{zh ? "下载" : "Download"}</a> : null}</div></div>;
}

function ModeButton({ active, onClick, children }: { active: boolean; onClick: () => void; children: ReactNode }) {
  return <button type="button" onClick={onClick} aria-pressed={active} className={`min-h-11 shrink-0 rounded-md px-3 text-xs ${active ? "bg-subtle text-primary" : "text-secondary hover:bg-subtle"}`}>{children}</button>;
}

function defaultMode(kind: AttachmentViewerKind | null): AttachmentViewerMode | null {
  if (kind === "image") return "image-focus";
  if (kind === "markdown") return "markdown-rendered";
  if (kind === "json") return "json-tree";
  if (kind === "table") return "table";
  if (kind === "code") return "code";
  if (kind === "text") return "text";
  if (kind === "pdf") return "pdf";
  if (kind === "audio") return "audio";
  if (kind === "video") return "video";
  if (kind === "document") return "document";
  if (kind === "spreadsheet") return "spreadsheet";
  if (kind === "presentation") return "presentation";
  if (kind === "archive") return "archive";
  return null;
}

function useViewerViewport(): ViewerViewport {
  const [viewport, setViewport] = useState<ViewerViewport>(() => typeof window === "undefined" ? { width: 1280, height: 800 } : { width: window.innerWidth, height: window.innerHeight });
  useEffect(() => {
    let frame = 0;
    const update = () => {
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(() => setViewport({ width: window.innerWidth, height: window.innerHeight }));
    };
    window.addEventListener("resize", update);
    return () => {
      window.removeEventListener("resize", update);
      window.cancelAnimationFrame(frame);
    };
  }, []);
  return viewport;
}

export function retryableUrl(url: string | null | undefined, attempt: number): string | undefined {
  if (!url) return undefined;
  if (attempt === 0) return url;
  const parsed = new URL(url, window.location.origin);
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return url;
  parsed.searchParams.set("viewer_retry", String(attempt));
  return parsed.toString();
}

export function AttachmentPreviewDialog({ attachment, alt, onClose }: { attachment: AttachmentRead; alt?: string; onClose: () => void }) {
  const viewer = useAttachmentViewer();
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  useEffect(() => {
    let active = true;
    const item: AttachmentViewerItem = { itemKey: `single:${attachment.id}`, attachmentId: attachment.id, alt, displayMode: "auto" };
    viewer.open({
      source: "file-panel",
      scope: "single",
      items: [item],
      activeItemKey: item.itemKey,
      initialKind: resolveAttachmentCapability(attachment).viewerKind ?? undefined,
      permissions: { downloadOriginal: true, enumerateConversationImages: true, batchDownload: true },
      trigger: document.activeElement instanceof HTMLElement ? document.activeElement : null,
      onClosed: () => {
        if (!active) return;
        active = false;
        onCloseRef.current();
      },
    });
    // Disposing an old bridge is not a user close of its replacement. Callback
    // identity changes (e.g. a responsive parent redraw) do not dispose it.
    return () => { active = false; viewer.close(); };
  }, [attachment.id, alt, viewer]);
  return null;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}
