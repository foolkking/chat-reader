"use client";
import { releaseExportScope } from "../../lib/export-usage";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import dynamic from "next/dynamic";
import { Fragment, startTransition, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { ArrowLeft, BookmarkPlus, BookOpen, ChevronDown, ChevronUp, Download, FileInput, FileOutput, Focus, GitCompareArrows, ListTree, Merge, MessageSquareText, MoreHorizontal, Paperclip, Pencil, RefreshCw, Scissors, Search, Share2, X } from "lucide-react";
import {
  ApiRequestError,
  deleteMessage,
  getTask,
  organizeConversation,
  previewOrganization,
  restoreDeletedMessage,
} from "../../lib/api";
import { remoteReaderDataSource, type ReaderDataSource, type ReaderTargetContext } from "../../lib/reader-data-source";
import { AUTH_GENERATION_CHANGED_EVENT, authenticationGeneration } from "../../lib/offline-access";
import { getCurrentOfflineRuntimeUserId } from "../../lib/auth-client";
import type { AttachmentRead, BackgroundTaskRead, ConversationDetail, DialogueIndexResponse, LoadedMessageWindow, MessageListItem, NavigateTarget, NavigationResult, ReadingPositionInput, ReaderUtilityPanel, RenderBlockRead, ScrollAnchorSnapshot, ScrollDirection, TocItem, TocRefreshInput, TocResponse } from "../../lib/types";
import { ContinuationWorkspace } from "../exporting/continuation-workspace";
import type { ContinuationViewState } from "../exporting/continuation-index";
import { ExportPanel, type ExportPanelState } from "../exporting/export-panel";
import { OfflineExportPanel } from "../exporting/offline-export-panel";
import { MobileSidebarTrigger, ProjectSidebar } from "../projects/project-sidebar";
import { SharePanel } from "../sharing/share-panel";
import { ConversationIndex } from "../toc/conversation-index";
import { ConversationToc, resolveActiveHeadingId } from "../toc/conversation-toc";
import { ResponsiveReaderFrame } from "../../components/responsive-reader-frame";
import { ReaderKeyboardHelp } from "../../components/reader-keyboard-help";
import { resolveKeyboardMessage, type ReaderMessageShortcut } from "./reader-keyboard-navigation";
import { readReaderBlockLayoutMetrics } from "./reader-block-layout";
import { usePreferences, useTranslations } from "../../components/preferences-provider";
import { MessageItem } from "./message-item";
import { MessageInsertDialog } from "./message-insert-dialog";
import { captureScrollAnchor, estimateCharacterOffsetAtReadingLine, navigateMountedTarget, restoreScrollAnchor, readerPositionBusy } from "./reader-navigation";
import { firstVisibleRangeRect, resolveTextAnchorRange } from "./text-anchor";
import { applySearchHighlight } from "./reader-search-highlight";
import {
  canKeepShortReaderPrefix,
  emptyLoadedWindow,
  INITIAL_WINDOW_TURNS,
  isUnchangedReaderPrefix,
  MAX_WINDOW_MESSAGES,
  loadCompleteTurnWindow as loadTurnNeighborhood,
  mergeLoadedTurnWindow,
  replaceLoadedWindow,
  trimLoadedTurnWindowToProtectedMessages,
  type CompleteTurnWindow,
} from "./reader-window";
import { ReaderHeaderActionRail, type ReaderHeaderAction } from "../../components/reader-header-action-rail";
import { MobileReaderSheet } from "../../components/mobile-reader-sheet";
import { ReaderPanelShell } from "../../components/reader-panel-shell";
import { reserveMobileReaderHeaderSpace, useMobileHeaderAutoHide } from "./use-mobile-header-auto-hide";
import { ConversationSearchPanel, type ConversationSearchPanelState, type SearchNavigationContext, type SearchNavigationTarget } from "../search/conversation-search-panel";
import { invalidateReaderSearch } from "../../lib/reader-search-cache";
import { matchesLibrarySearchTarget, resolveCanonicalSearchAnchor, type SearchResultReplay } from "../search/search-result-target";
import { useInteractionDialog } from "../../components/interaction-dialog-provider";
import { AnnotationWorkspace } from "../annotations/annotation-workspace";
import { ReadingPositionSyncStatus } from "../../components/reading-position-sync-status";
import { ReadingListButton } from "../reading/reading-list-button";
import { ConversationTagStrip } from "../reading/conversation-tag-strip";
import { ConversationTagsPanel } from "../reading/conversation-tags-panel";
import { NewMessagesPanel } from "../reading/new-messages-panel";
import { ConversationSplitWorkspace } from "../editing/conversation-split-workspace";
import { offlineAnnotationRepository, remoteAnnotationRepository } from "../../lib/annotation-repository";
import { ResizableDockPanel } from "../../components/resizable-pane";
import { ReaderUtilityDrawer } from "../../components/reader-utility-drawer";
import { MobilePageHeader } from "../../components/mobile-page-header";
import { useWorkspaceShell } from "../../components/workspace-shell";
import { acquireReaderBlockLease, notifyReaderMessageLayoutChanged, notifyReaderWindowLayoutChanged, READER_WINDOW_LAYOUT_EVENT, type ReaderBlockLease } from "./block-virtualization";
import { SourceEditorWorkspace, type SourceEditorTarget } from "../editing/source-editor-workspace";
import { normalizedMessageBlocks, sourceOffsetForBlock } from "../editing/message-source-position";
import { tocNavigationTarget } from "./reader-locator-target";
import { ConversationFilesPanel } from "../attachments/conversation-files-panel";
import { OfflineConversationFilesPanel } from "../attachments/offline-conversation-files-panel";
import { FloatingWorkspacePanel } from "../../components/floating-workspace-panel";
import { TogetherChooser, type TogetherChoice } from "../compare/together-chooser";
import { captureReadingPosition } from "./reading-position-capture";
import { resolveActiveReadingTarget } from "./reader-active-position";
import { TocRefreshDialog } from "../toc/toc-refresh-dialog";
import { ReaderMarkdownCopyBoundary } from "./reader-markdown-copy";
import { reportReaderPerformance, type ReaderPerformanceOutcome } from "./reader-performance";
import { useDialogFocus } from "../../components/use-dialog-focus";
import {
  parseSearchReadingQueue,
  searchReadingQueueStorageKey,
  withSearchReadingQueue,
  type SearchReadingQueue,
} from "../search/search-reading-queue";
import { buildReaderTurnGroups } from "./reader-turn-folding";
import { useReturnReadingCue } from "./use-return-reading-cue";
import { MARKDOWN_FRAGMENT_NAVIGATION_EVENT, type MarkdownFragmentNavigationDetail } from "./markdown-fragment";

const ACTIVE_READING_OFFSET = 120;
const APP_TITLE = "chat-reader";
const AppendImportDialog=dynamic(()=>import("../import/append-import-dialog").then(m=>m.AppendImportDialog));

// Source-to-reader navigation should preserve the relationship between the
// two panes. Centering the located block gives the user enough surrounding
// context and avoids the source line appearing to point at the previous
// heading when the rendered block is tall (for example, a matrix or code
// block).
function sourceLocateAlignmentOffset(root: HTMLElement | null): number {
  const viewportHeight = root?.clientHeight ?? (typeof window === "undefined" ? 720 : window.innerHeight);
  return Math.max(120, Math.round(viewportHeight * 0.5));
}

// Mounted rows can outlive several window/permission/revision changes.
// Keep a stable prop but call the action from the last committed render.
function useCommittedReaderAction<A extends unknown[], R>(action: (...args: A) => R) {
  const actionRef = useRef(action);
  useLayoutEffect(() => { actionRef.current = action; }, [action]);
  return useCallback((...args: A) => actionRef.current(...args), []);
}

export function ConversationReader({
  conversationId,
  dataSource = remoteReaderDataSource,
  libraryMode = false,
  onOpenLibrary,
  onFocusModeChange,
  onPrepareSearchRetry,
  searchReplay,
}: {
  conversationId: string;
  dataSource?: ReaderDataSource;
  libraryMode?: boolean;
  onOpenLibrary?: () => void;
  onFocusModeChange?: (active: boolean) => void;
  onPrepareSearchRetry?: () => Promise<void>;
  searchReplay?: SearchResultReplay | null;
}) {
  const t = useTranslations();
  const { readerDensityMode, readerFontSizePx, readerWidthMode, readerDefaultFocus, resolvedLocale } = usePreferences();
  const dialog = useInteractionDialog();
  const workspace = useWorkspaceShell();
  const router = useRouter();
  const searchParams = useSearchParams();
  const projectContextId = searchParams?.get("projectId") ?? undefined;
  const queryClient = useQueryClient();
  const targetMessageId = searchParams?.get("messageId") ?? null;
  const targetMessageVersionId = searchParams?.get("messageVersionId") ?? null;
  const targetRenderBlockId = searchParams?.get("renderBlockId") ?? null;
  const targetBlockIndex = numberOrNull(searchParams?.get("blockIndex") ?? null);
  const targetCharacterOffset = numberOrNull(searchParams?.get("characterOffset") ?? null);
  const targetEndCharacterOffset = numberOrNull(searchParams?.get("endCharacterOffset") ?? null);
  const rawBlockOffset = numberOrNull(searchParams?.get("blockOffset") ?? null);
  const targetBlockOffset = rawBlockOffset !== null && Number.isSafeInteger(rawBlockOffset) && rawBlockOffset >= 0 ? rawBlockOffset : null;
  const searchQueueId = searchParams?.get("searchQueue") ?? null;
  const searchQueueOwnerId = getCurrentOfflineRuntimeUserId();
  const rawSearchQueueIndex = searchParams?.get("searchIndex");
  const parsedSearchQueueIndex = Number(rawSearchQueueIndex);
  const searchQueueIndex = rawSearchQueueIndex !== null && Number.isSafeInteger(parsedSearchQueueIndex) && parsedSearchQueueIndex >= 0
    ? parsedSearchQueueIndex : null;
  const requestedAttachmentId = searchParams?.get("attachmentId") ?? null;
  const requestedFilesOpen = searchParams?.get("files") === "open";
  const requestedAnnotationId = searchParams?.get("annotationId") ?? null;
  const requestedAnnotationsOpen = searchParams?.get("annotations") === "open";
  const [descriptionDismissed, setDescriptionDismissed] = useState<string | null>(null);
  const searchReplayKey = libraryMode && searchReplay && matchesLibrarySearchTarget(searchReplay.href, searchParams?.toString() ?? "")
    ? searchReplay.sequence : 0;
  const [loadedWindow, setLoadedWindow] = useState<LoadedMessageWindow>(() => emptyLoadedWindow());
  const messages = loadedWindow.items;
  const [collapsedTurnKeys, setCollapsedTurnKeys] = useState<Set<string>>(() => new Set());
  const collapsedTurnKeysRef = useRef<Set<string>>(new Set());
  const turnGroups = useMemo(() => buildReaderTurnGroups(loadedWindow.turns, messages), [loadedWindow.turns, messages]);
  const turnByMessageId = useMemo(() => {
    const index = new Map<string, (typeof turnGroups)[number]>();
    for (const group of turnGroups) for (const messageId of group.messageIds) index.set(messageId, group);
    return index;
  }, [turnGroups]);
  const [searchReadingQueue, setSearchReadingQueue] = useState<SearchReadingQueue | null>(null);
  const toggleTurnCollapsed = useCallback((key: string) => {
    const next = new Set(collapsedTurnKeysRef.current);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    collapsedTurnKeysRef.current = next;
    setCollapsedTurnKeys(next);
  }, []);
  useEffect(() => {
    collapsedTurnKeysRef.current = new Set();
    setCollapsedTurnKeys(new Set());
  }, [conversationId]);
  useEffect(() => {
    if (!searchQueueId) {
      setSearchReadingQueue(null);
      return;
    }
    let queue: SearchReadingQueue | null = null;
    try {
      const raw = window.sessionStorage.getItem(searchReadingQueueStorageKey(searchQueueId, searchQueueOwnerId));
      queue = raw ? parseSearchReadingQueue(JSON.parse(raw)) : null;
    } catch {
      queue = null;
    }
    if (!queue || searchQueueIndex === null || searchQueueIndex >= queue.hrefs.length) {
      try { window.sessionStorage.removeItem(searchReadingQueueStorageKey(searchQueueId, searchQueueOwnerId)); } catch { /* session storage may be unavailable */ }
      setSearchReadingQueue(null);
      const url = new URL(window.location.href);
      url.searchParams.delete("searchQueue");
      url.searchParams.delete("searchIndex");
      router.replace(`${url.pathname}${url.search}`, { scroll: false });
      return;
    }
    setSearchReadingQueue(queue);
  }, [router, searchQueueId, searchQueueIndex, searchQueueOwnerId]);
  const [selectedMessageIds, setSelectedMessageIds] = useState<Set<string>>(new Set());
  const [organizing, setOrganizing] = useState(false);
  const organizationFlight = useRef(false);
  const [mutationNotice, setMutationNotice] = useState<{
    conversationId: string; message: string; error: boolean; review?: boolean;
  } | null>(null);
  useEffect(() => {
    if (!mutationNotice || mutationNotice.error) return;
    const timer = window.setTimeout(() => setMutationNotice(current => current === mutationNotice ? null : current), 5000);
    return () => window.clearTimeout(timer);
  }, [mutationNotice]);
  const rowChanged = useCommittedReaderAction(applyMessageChange);
  const rowEdit = useCommittedReaderAction(openSourceEditor);
  const rowDelete = useCommittedReaderAction(deleteReaderMessage);
  const rowSelect = useCallback((selected: boolean, id: string) => {
    setSelectedMessageIds((current) => {
      const next = new Set(current);
      if (selected) next.add(id); else next.delete(id);
      return next;
    });
  }, []);
  const rowBookmark = useCallback((message: MessageListItem) => {
    window.dispatchEvent(new CustomEvent("chat-reader:create-bookmark", {
      detail: { conversationId, messageId: message.id, messageVersionId: message.current_version?.id },
    }));
  }, [conversationId]);
  const [showShare, setShowShare] = useState(false);
  const [showTags, setShowTags] = useState(false);
  const [showUpdates, setShowUpdates] = useState(false);
  const [showExport, setShowExport] = useState(false);
  const requestedContinuation = searchParams?.get("continuation");
  const continuationRequestHandledRef = useRef<string | null>(null);
  const [continuationOpen, setContinuationOpen] = useState(requestedContinuation === "current" || requestedContinuation === "index");
  const [continuationGuideRequested, setContinuationGuideRequested] = useState(false);
  const exportPanelState = useMemo<{ current: ExportPanelState | null }>(() => ({ current: null }), [conversationId]);
  // Ephemeral Reader navigation state, never persisted as user content or a draft.
  const continuationView = useMemo<ContinuationViewState>(() => ({ member: requestedContinuation === "index" ? "index" : "current", indexQuery: "" }), [conversationId, requestedContinuation]);
  const [showSearch, setShowSearch] = useState(false);
  const [searchPanelState, setSearchPanelState] = useState<ConversationSearchPanelState>({ query: "", documentType: "message", role: "all", activeIndex: 0 });
  const [searchNavigation, setSearchNavigation] = useState<SearchNavigationContext | null>(null);
  const [searchHighlight, setSearchHighlight] = useState<{ targetId: string; quote: string; start?: number; end?: number; prefix?: string; suffix?: string } | null>(null);
  const searchNavigationRef = useRef<SearchNavigationContext | null>(null);
  const publishSearchNavigation = useCallback((context: SearchNavigationContext | null) => {
    searchNavigationRef.current = context;
    setSearchNavigation(context);
  }, []);
  const clearSearchNavigation = useCallback(() => {
    publishSearchNavigation(null);
    setSearchHighlight(null);
  }, [publishSearchNavigation]);
  const [showFiles, setShowFiles] = useState(false);
  const [togetherOpen, setTogetherOpen] = useState(false);
  useEffect(() => {
    if (dataSource.mode !== "remote") return;
    const show = () => setTogetherOpen(true);
    window.addEventListener("chat-reader:open-together", show);
    return () => window.removeEventListener("chat-reader:open-together", show);
  }, [dataSource.mode]);
  const [searchAttachmentTarget, setSearchAttachmentTarget] = useState<{ conversationId: string; attachmentId: string } | null>(null);
  const fileSearchAttachmentId = searchAttachmentTarget?.conversationId === conversationId ? searchAttachmentTarget.attachmentId : null;
  const [searchAnnotationTarget, setSearchAnnotationTarget] = useState<{ conversationId: string; annotationId: string } | null>(null);
  const searchAnnotationId = searchAnnotationTarget?.conversationId === conversationId
    ? searchAnnotationTarget.annotationId
    : requestedAnnotationId;
  const [tocRefreshOpen, setTocRefreshOpen] = useState(false);
  const [appendDialogTarget,setAppendDialogTarget]=useState<string|null>(null);
  const [appendDialogOpen,setAppendDialogOpen]=useState(false);
  const closeAppendDialog=useCallback(()=>setAppendDialogOpen(false),[]);
  const [tocRefreshTask, setTocRefreshTask] = useState<{ task: BackgroundTaskRead; input: TocRefreshInput } | null>(null);
  const filesPreferenceReadyRef = useRef(false);
  const recentOwner = useMemo(() => ({ conversationId, dataSource, epoch: authenticationGeneration(), active: true, attempted: false }), [conversationId, dataSource]);
  const recentOwnerRef = useRef(recentOwner);
  recentOwnerRef.current = recentOwner;
  useLayoutEffect(() => {
    recentOwner.active = true;
    return () => { recentOwner.active = false; };
  }, [recentOwner]);
  const readRetryButtonRef = useRef<HTMLButtonElement | null>(null);
  const readRetryFocusRef = useRef<{ owner: typeof recentOwner; trigger: HTMLElement } | null>(null);
  const [splitWorkspaceOpen, setSplitWorkspaceOpen] = useState(false);
  const [annotationsOpen, setAnnotationsOpen] = useState(requestedAnnotationsOpen);
  const [focusMode, setFocusMode] = useState(false);
  const [desktopActionsExpanded, setDesktopActionsExpanded] = useState(false);
  const [mobileActionsExpanded, setMobileActionsExpanded] = useState(false);
  const [utilityPanel, setUtilityPanelState] = useState<ReaderUtilityPanel>(null);
  const [navigationActivation, setNavigationActivation] = useState(0);
  const navigationSheetScopeRef = useRef<{
    active: boolean; sequence: number; pendingKey: string | null;
  } | null>(null);
  const retireNavigationSheet = useCallback(() => {
    const scope = navigationSheetScopeRef.current;
    if (!scope) return;
    scope.active = false;
    scope.sequence++;
    scope.pendingKey = null;
  }, []);
  const setUtilityPanel = useCallback((panel: ReaderUtilityPanel) => {
    retireNavigationSheet();
    // A close/open pair may finish with the same utility value. Its new
    // activation must get a new scope, never reactivate retained callbacks.
    if (panel === "navigation") setNavigationActivation((value) => value + 1);
    setUtilityPanelState(panel);
  }, [retireNavigationSheet]);
  const [navigationTab, setNavigationTab] = useState<"dialogue" | "sections">("dialogue");
  const [navigationViewport, setNavigationViewport] = useState<"mobile" | "tablet" | "desktop">("mobile");
  const [mobileSidebarOpenSignal, setMobileSidebarOpenSignal] = useState(0);
  const [showOfflineGuide, setShowOfflineGuide] = useState(false);
  const [activeMessageId, setActiveMessageId] = useState<string | null>(null);
  const [activeBlockId, setActiveBlockId] = useState<string | null>(null);
  const [mergedIntoConversationId, setMergedIntoConversationId] = useState<string | null>(null);
  const [sourceEditorTarget, setSourceEditorTarget] = useState<SourceEditorTarget | null>(null);
  const [pendingSourceEditorTarget, setPendingSourceEditorTarget] = useState<SourceEditorTarget | null>(null);
  const [sourceEditorDirty, setSourceEditorDirty] = useState(false);
  const [sourceRequestedCursorOffset, setSourceRequestedCursorOffset] = useState<number | undefined>(undefined);
  const [pendingSourceAttachment, setPendingSourceAttachment] = useState<{ referenceUri: string; displayName: string; image: boolean; placement: "inline" | "after_message" } | null>(null);
  const [messageInsertTarget, setMessageInsertTarget] = useState<MessageListItem | null>(null);
  const [deletedMessage, setDeletedMessage] = useState<{
    message: MessageListItem;
    conversationRevision: number;
    status: "deleted" | "restoring" | "restore_failed";
    error?: string;
  } | null>(null);
  const desktopUtilityOpenerRef = useRef<HTMLElement | null>(null);
  const desktopUtilityPanelRef = useRef<ReaderUtilityPanel>(null);
  const navigationOpenerRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const update = () => setNavigationViewport(window.innerWidth < 768 ? "mobile" : window.innerWidth < 1280 ? "tablet" : "desktop");
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, []);

  useEffect(() => {
    if (navigationViewport === "desktop" && utilityPanel === "navigation") setUtilityPanel(null);
  }, [navigationViewport, setUtilityPanel, utilityPanel]);

  useEffect(() => {
    const saved = window.localStorage.getItem("chat-reader:conversation-files-open");
    if (saved === "true") setShowFiles(true);
    filesPreferenceReadyRef.current = true;
  }, []);

  useEffect(() => {
    setSearchAttachmentTarget(requestedFilesOpen && requestedAttachmentId ? { conversationId, attachmentId: requestedAttachmentId } : null);
    if (!requestedFilesOpen) return;
    if (window.innerWidth < 768) setUtilityPanel("files");
    else setShowFiles(true);
    setFocusMode(false);
  }, [conversationId, requestedAttachmentId, requestedFilesOpen, searchReplayKey, setUtilityPanel]);

  useEffect(() => {
    setSearchAnnotationTarget(null);
    if (requestedAnnotationsOpen) {
      setAnnotationsOpen(true);
      setFocusMode(false);
    }
  }, [conversationId, requestedAnnotationId, requestedAnnotationsOpen, searchReplayKey]);

  useEffect(() => {
    const clearTocOrigin = () => {
      tocReturnPointRef.current = null;
      setTocReturnPoint(null);
      setTocReturnError(null);
      setReturnCueStartedAt(0);
      tocReturnFlightRef.current = null;
      setTocReturnPending(false);
      tocReturnIdentityRef.current = { conversationId, dataSource, accessGeneration: authenticationGeneration() };
    };
    clearTocOrigin();
    window.addEventListener(AUTH_GENERATION_CHANGED_EVENT, clearTocOrigin);
    return () => {
      window.removeEventListener(AUTH_GENERATION_CHANGED_EVENT, clearTocOrigin);
      tocReturnFlightRef.current = null;
    };
  }, [conversationId, dataSource]);

  useEffect(() => {
    if (!filesPreferenceReadyRef.current) return;
    window.localStorage.setItem("chat-reader:conversation-files-open", String(showFiles));
  }, [showFiles]);

  useEffect(() => {
    setMergedIntoConversationId(null);
    const handleMergeComplete = (event: Event) => {
      const detail = (event as CustomEvent<{ conversationId?: string; sourceConversationIds?: string[] }>).detail;
      if (!detail?.conversationId || detail.conversationId === conversationId) return;
      if (detail.sourceConversationIds?.includes(conversationId)) {
        setMergedIntoConversationId(detail.conversationId);
      }
    };
    window.addEventListener("chat-reader:conversation-merge-complete", handleMergeComplete);
    return () => window.removeEventListener("chat-reader:conversation-merge-complete", handleMergeComplete);
  }, [conversationId]);

  useEffect(() => {
    const active = tocRefreshTask?.task;
    if (!active || !["queued", "processing", "cancelling"].includes(active.status)) return undefined;
    let cancelled = false;
    const poll = async () => {
      try {
        const task = await getTask(active.job_id);
        if (cancelled) return;
        setTocRefreshTask((current) => current?.task.job_id === task.job_id ? { ...current, task } : current);
        if (task.status === "committed") {
          if (tocRefreshTask.input.refreshDialogueIndex) {
            await queryClient.invalidateQueries({ queryKey: ["conversation-index"], predicate: query => query.queryKey[2] === conversationId });
          }
          if (tocRefreshTask.input.refreshSectionToc) {
            await queryClient.invalidateQueries({ queryKey: ["toc"], predicate: query => tocRefreshTask.input.sectionScope === "all_conversations" || query.queryKey[2] === conversationId });
          }
          invalidateReaderSearch(queryClient, { conversationId, mode: dataSource.mode });
          window.setTimeout(() => setTocRefreshTask((current) => current?.task.job_id === task.job_id ? null : current), 6000);
        }
      } catch {
        if (!cancelled) {
          setTocRefreshTask((current) => current ? { ...current, task: { ...current.task, status: "failed", error_message: resolvedLocale === "zh-CN" ? "无法获取目录更新状态。" : "Unable to read refresh status." } } : current);
        }
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 900);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [conversationId, dataSource.mode, queryClient, resolvedLocale, tocRefreshTask?.input.refreshDialogueIndex, tocRefreshTask?.input.refreshSectionToc, tocRefreshTask?.task.job_id, tocRefreshTask?.task.status]);
  const [locatePulse, setLocatePulse] = useState<{ kind: "text" | "marker"; left: number; top: number; width: number; height: number; key: number } | null>(null);
  const locatePulseTimerRef = useRef<number | null>(null);

  useEffect(() => {
    if (!locatePulse) return;
    const clear = () => setLocatePulse(null);
    window.addEventListener("scroll", clear, true);
    window.addEventListener("resize", clear);
    window.addEventListener("pointerdown", clear, true);
    window.addEventListener("wheel", clear, { passive: true, capture: true });
    return () => {
      window.removeEventListener("scroll", clear, true);
      window.removeEventListener("resize", clear);
      window.removeEventListener("pointerdown", clear, true);
      window.removeEventListener("wheel", clear, true);
    };
  }, [locatePulse]);

  useEffect(() => () => {
    if (locatePulseTimerRef.current) window.clearTimeout(locatePulseTimerRef.current);
  }, []);
  const [navigationStatus, setNavigationStatus] = useState<"idle" | "loading" | "failed" | "stale">("idle");
  const [navigationFailureReason, setNavigationFailureReason] = useState<NavigationResult["reason"] | null>(null);
  const [pendingTargetMessageId, setPendingTargetMessageId] = useState<string | null>(targetMessageId);
  const [initialPaintReady, setInitialPaintReady] = useState(false);
  const firstContentStartedAtRef = useRef<number | null>(
    typeof window === "undefined" ? null : window.performance.now(),
  );
  const firstContentReportedRef = useRef(false);
  const isOffline = dataSource.mode === "offline";
  // IndexedDB reads must not wait for the network; remote sources keep the
  // inherited policy. Share this with navigation observers and prefetches.
  const readerQueryNetworkMode = dataSource.mode === "offline" ? "always" : undefined;
  const canManageCanonical = dataSource.capabilities.canonicalManagement;
  const canBrowseAttachments = dataSource.capabilities.attachments !== "none";
  const annotationRepository = isOffline ? offlineAnnotationRepository : remoteAnnotationRepository;
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const loadPreviousSentinelRef = useRef<HTMLDivElement | null>(null);
  const loadMoreSentinelRef = useRef<HTMLDivElement | null>(null);
  const loadingPreviousRef = useRef(false);
  const loadingNextRef = useRef(false);
  const edgeTransitionRef = useRef<"previous" | "next" | null>(null);
  const [edgeLoading, setEdgeLoading] = useState<"previous" | "next" | null>(null);
  const [edgeError, setEdgeError] = useState<"previous" | "next" | null>(null);
  const loadedWindowRef = useRef<LoadedMessageWindow>(emptyLoadedWindow());
  const windowGenerationRef = useRef(0);
  const initialWindowAppliedRef = useRef(false);
  const scrollDirectionRef = useRef<ScrollDirection>(null);
  const scrollIntentSequenceRef = useRef(0);
  const loadPreviousActionRef = useRef<() => void>(() => undefined);
  const loadNextActionRef = useRef<() => void>(() => undefined);
  const requestWindowTrimRef = useRef<() => void>(() => undefined);
  const previousSentinelVisibleRef = useRef(false);
  const nextSentinelVisibleRef = useRef(false);
  const navigationTokenRef = useRef(0);
  const resolvedLocatorKeysRef = useRef<Set<string>>(new Set());
  const targetNavigationKeyRef = useRef<string | null>(null);
  const lastNavigationTargetRef = useRef<NavigateTarget | null>(null);
  const tocReturnPointRef = useRef<ScrollAnchorSnapshot | null>(null);
  const tocReturnIdentityRef = useRef({ conversationId, dataSource, accessGeneration: authenticationGeneration() });
  const pendingFragmentReturnRef = useRef(new Map<number, { anchor: ScrollAnchorSnapshot | null; navigationToken: number }>());
  const [tocReturnPoint, setTocReturnPoint] = useState<ScrollAnchorSnapshot | null>(null);
  const [tocReturnError, setTocReturnError] = useState<string | null>(null);
  const [returnCueStartedAt, setReturnCueStartedAt] = useState(0);
  const tocReturnFlightRef = useRef<object | null>(null);
  const [tocReturnPending, setTocReturnPending] = useState(false);
  const returnBusy = tocReturnPending || navigationStatus === "loading";
  const returnCue = useReturnReadingCue(returnCueStartedAt, Boolean(tocReturnPoint), returnBusy);
  useEffect(() => {
    const pendingReturns = pendingFragmentReturnRef.current;
    const onFragmentNavigation = (event: Event) => {
      const root = scrollContainerRef.current;
      if (!root || event.target !== root) return;
      const detail = (event as CustomEvent<MarkdownFragmentNavigationDetail>).detail;
      if (!detail || !Number.isSafeInteger(detail.navigationId) || !ownsReaderReadRecovery(recentOwner)) return;
      if (detail.phase === "start") {
        cancelPreferenceTransitionRef.current();
        focusTransitionRef.current += 1;
        focusAnchorRef.current = null;
        restoreAttemptedRef.current = true;
        readingRestoreTokenRef.current += 1;
        restoreInProgressRef.current = false;
        scrollIntentSequenceRef.current += 1;
        userScrollIntentRef.current = false;
        const token = ++navigationTokenRef.current;
        detail.isCurrent = () => navigationTokenRef.current === token && ownsReaderReadRecovery(recentOwner);
        navigationInProgressRef.current = true;
        const anchor = tocReturnPointRef.current ?? captureScrollAnchor(root, ACTIVE_READING_OFFSET);
        pendingReturns.clear();
        pendingReturns.set(detail.navigationId, { anchor, navigationToken: token });
        return;
      }
      const pending = pendingReturns.get(detail.navigationId);
      pendingReturns.delete(detail.navigationId);
      if (!pending || pending.navigationToken !== navigationTokenRef.current) return;
      navigationInProgressRef.current = false;
      setNavigationStatus("idle");
      setNavigationFailureReason(null);
      if (detail.phase !== "complete") return;
      const anchor = tocReturnPointRef.current ?? pending.anchor;
      if (!anchor) return;
      if (!tocReturnPointRef.current) {
        tocReturnPointRef.current = anchor;
        tocReturnIdentityRef.current = { conversationId, dataSource, accessGeneration: authenticationGeneration() };
        setTocReturnPoint(anchor);
      }
      setTocReturnError(null);
      setReturnCueStartedAt(Date.now());
    };
    document.addEventListener(MARKDOWN_FRAGMENT_NAVIGATION_EVENT, onFragmentNavigation);
    return () => {
      document.removeEventListener(MARKDOWN_FRAGMENT_NAVIGATION_EVENT, onFragmentNavigation);
      pendingReturns.clear();
    };
  }, [conversationId, dataSource, recentOwner]);
  const previousTurnAnchorRef = useRef<string | null>(null);
  const nextTurnAnchorRef = useRef<string | null>(null);
  const focusAnchorRef = useRef<ReturnType<typeof captureScrollAnchor>>(null);
  const focusTransitionRef = useRef(0);
  const preferenceAnchorRef = useRef<ReturnType<typeof captureScrollAnchor>>(null);
  const preferenceStableAnchorRef = useRef<{
    anchor: NonNullable<ReturnType<typeof captureScrollAnchor>>;
    capturedAt: number;
  } | null>(null);
  const preferenceTransitionRef = useRef(0);
  const preferenceBlockLeaseRef = useRef<Promise<ReaderBlockLease | null> | null>(null);
  const preferenceCompensationFrameRef = useRef<number | null>(null);
  const cancelPreferenceTransitionRef = useRef<() => void>(() => {});
  const annotationTransitionRef = useRef(0);
  const annotationBlockLeaseRef = useRef<Promise<ReaderBlockLease | null> | null>(null);
  const annotationCompensationFrameRef = useRef<number | null>(null);
  const sourceFollowFrameRef = useRef<number | null>(null);
  const sourceFollowOffsetRef = useRef<number | null>(null);
  const readerMainSectionRef = useRef<HTMLElement | null>(null);
  const sourceEditorBaseLeftRef = useRef<number | null>(null);

  useLayoutEffect(() => {
    const anchor = preferenceAnchorRef.current;
    if (anchor) compensateScrollAnchorFrame(scrollContainerRef.current, anchor);
  }, [readerDensityMode, readerFontSizePx, readerWidthMode]);

  useEffect(() => {
    setFocusMode(requestedFilesOpen || requestedAnnotationsOpen ? false : readerDefaultFocus);
  }, [readerDefaultFocus, requestedAnnotationsOpen, requestedFilesOpen]);

  const setWorkspaceReaderFocus = workspace.setReaderFocus;
  useLayoutEffect(() => {
    setWorkspaceReaderFocus(conversationId, focusMode);
    return () => setWorkspaceReaderFocus(conversationId, false);
  }, [conversationId, focusMode, setWorkspaceReaderFocus]);

  useEffect(() => {
    const token = focusTransitionRef.current + 1;
    focusTransitionRef.current = token;
    onFocusModeChange?.(focusMode);
    if (focusMode) {
      setUtilityPanel(null);
      setContinuationOpen(false);
      setShowShare(false);
      setShowExport(false);
      setShowSearch(false);
      setAnnotationsOpen(false);
      setDesktopActionsExpanded(false);
      setMobileActionsExpanded(false);
    }
    const anchor = focusAnchorRef.current;
    if (!anchor) return;
    let active = true;
    const tokenIsCurrent = () => active && focusTransitionRef.current === token;
    void restoreFocusTransitionAnchor({
      root: scrollContainerRef.current,
      anchor,
      tokenIsCurrent,
    });
    return () => {
      active = false;
    };
  }, [focusMode, onFocusModeChange, setUtilityPanel]);

  useEffect(() => {
    // A requested workspace is a deliberate destination, including a cold
    // task link when focus mode is the saved default. Wait for its initial
    // transition; otherwise that transition immediately closes the workspace.
    if (requestedContinuation !== "current" && requestedContinuation !== "index") {
      continuationRequestHandledRef.current = null; return;
    }
    if (!canManageCanonical || dataSource.mode !== "remote") return;
    const request = `${conversationId}:${requestedContinuation}`;
    if (continuationRequestHandledRef.current === request
      || focusMode !== (requestedFilesOpen || requestedAnnotationsOpen ? false : readerDefaultFocus)) return;
    continuationRequestHandledRef.current = request;
    setContinuationOpen(true);
  }, [canManageCanonical, conversationId, dataSource.mode, focusMode, readerDefaultFocus,
    requestedAnnotationsOpen, requestedContinuation, requestedFilesOpen]);

  useEffect(() => {
    let pendingLayoutId: unknown;
    let settlingToken: number | null = null;
    const finishPreferenceTransition = (token: number) => {
      if (preferenceTransitionRef.current !== token) return;
      preferenceAnchorRef.current = null;
      const blockLease = preferenceBlockLeaseRef.current;
      preferenceBlockLeaseRef.current = null;
      if (preferenceCompensationFrameRef.current !== null) {
        window.cancelAnimationFrame(preferenceCompensationFrameRef.current);
        preferenceCompensationFrameRef.current = null;
      }
      const root = scrollContainerRef.current;
      if (root?.dataset.readerLayoutCompensating === "true") {
        delete root.dataset.readerLayoutCompensating;
        // Hand off the actual aligned geometry before releasing virtual pins:
        // their following layout must be corrected, not adopted as a baseline.
        root.dispatchEvent(new CustomEvent("chat-reader:position-released"));
      }
      void blockLease?.then((lease) => lease?.release());
    };
    const cancelPreferenceTransition = () => {
      finishPreferenceTransition(preferenceTransitionRef.current);
      preferenceTransitionRef.current += 1;
      preferenceStableAnchorRef.current = null;
      pendingLayoutId = undefined;
      settlingToken = null;
    };
    cancelPreferenceTransitionRef.current = cancelPreferenceTransition;
    const capturePreferenceAnchor = (event: Event) => {
      preferenceTransitionRef.current += 1;
      const token = preferenceTransitionRef.current;
      pendingLayoutId = (event as CustomEvent<unknown>).detail;
      settlingToken = null;
      const root = scrollContainerRef.current;
      const captured = captureScrollAnchor(root, ACTIVE_READING_OFFSET);
      const stable = preferenceStableAnchorRef.current;
      const stableTarget = stable ? document.getElementById(stable.anchor.targetId) : null;
      const reuseStableAnchor = Boolean(
        root &&
        stable &&
        stableTarget?.isConnected &&
        root.contains(stableTarget) &&
        window.performance.now() - stable.capturedAt < 30_000 &&
        focusAnchorError(root, stable.anchor) <= 64
      );
      const anchor = reuseStableAnchor ? stable!.anchor : captured;
      if (anchor) {
        preferenceStableAnchorRef.current = {
          anchor,
          capturedAt: window.performance.now(),
        };
      }
      preferenceAnchorRef.current = anchor;
      if (root && anchor) root.dataset.readerLayoutCompensating = "true";
      if (preferenceCompensationFrameRef.current !== null) {
        window.cancelAnimationFrame(preferenceCompensationFrameRef.current);
        preferenceCompensationFrameRef.current = null;
      }
      void preferenceBlockLeaseRef.current?.then((lease) => lease?.release());
      const blockTarget = anchor ? parseBlockTargetId(anchor.targetId) : null;
      preferenceBlockLeaseRef.current = blockTarget
        ? acquireReaderBlockLease(
            blockTarget.messageId,
            blockTarget.blockIndex,
            () => preferenceTransitionRef.current === token,
            900,
          )
        : null;
      if (!anchor) {
        // A cold/failed initial body has no DOM position to own. In particular,
        // do not leave the save/geometry guards locked after the body arrives.
        finishPreferenceTransition(token);
        return;
      }
      const compensate = () => {
        if (preferenceTransitionRef.current !== token) return;
        compensateScrollAnchorFrame(scrollContainerRef.current, anchor);
        preferenceCompensationFrameRef.current = window.requestAnimationFrame(compensate);
      };
      preferenceCompensationFrameRef.current = window.requestAnimationFrame(compensate);
    };
    const restorePreferenceAnchor = (event: Event) => {
      const anchor = preferenceAnchorRef.current;
      const token = preferenceTransitionRef.current;
      if ((event as CustomEvent<unknown>).detail !== pendingLayoutId || settlingToken === token) return;
      if (!anchor) { finishPreferenceTransition(token); return; }
      settlingToken = token;
      void settlePreferenceLayoutAnchor({
        root: scrollContainerRef.current,
        anchor,
        tokenIsCurrent: () => preferenceTransitionRef.current === token,
      }).finally(() => finishPreferenceTransition(token));
    };
    window.addEventListener("chat-reader:reader-layout-will-change", capturePreferenceAnchor);
    window.addEventListener("chat-reader:reader-layout-did-change", restorePreferenceAnchor);
    return () => {
      cancelPreferenceTransition();
      cancelPreferenceTransitionRef.current = () => {};
      window.removeEventListener("chat-reader:reader-layout-will-change", capturePreferenceAnchor);
      window.removeEventListener("chat-reader:reader-layout-did-change", restorePreferenceAnchor);
    };
  }, []);
  const restoreAttemptedRef = useRef(false);
  const restoreInProgressRef = useRef(false);
  const readingRestoreTokenRef = useRef(0);
  const lastSavedSignatureRef = useRef("");
  const latestStablePositionRef = useRef<ReadingPositionInput | null>(null);
  const [readingSaveError, setReadingSaveError] = useState(false);
  const lastPersistedIntentRef = useRef(0);
  const messagesRef = useRef<MessageListItem[]>([]);
  const userScrollIntentRef = useRef(false);
  const lastReaderUserIntentAtRef = useRef(0);
  const navigationInProgressRef = useRef(false);
  const pointerDraggingRef = useRef(false);
  const pointerDragMovedRef = useRef(false);
  const pointerDragStartScrollTopRef = useRef(0);
  const pointerScrollTopRef = useRef(0);
  const geometryAnchorRef = useRef<{
    anchor: NonNullable<ReturnType<typeof captureScrollAnchor>>;
    intent: number;
    capturedAt: number;
  } | null>(null);
  const geometryTransitionRef = useRef(0);
  const activeMessageIdRef = useRef<string | null>(null);
  const activeBlockIdRef = useRef<string | null>(null);

  useLayoutEffect(() => {
    clearSearchNavigation();
    setNavigationStatus("idle");
    setNavigationFailureReason(null);
    lastNavigationTargetRef.current = null;
    resolvedLocatorKeysRef.current.clear();
    navigationInProgressRef.current = false;
    if (locatePulseTimerRef.current) window.clearTimeout(locatePulseTimerRef.current);
    locatePulseTimerRef.current = null;
    setLocatePulse(null);
    return () => {
      searchNavigationRef.current = null;
      navigationTokenRef.current += 1;
      navigationInProgressRef.current = false;
    };
  }, [clearSearchNavigation, conversationId, dataSource]);

  const mobileHeaderVisible = useMobileHeaderAutoHide({
    scrollRootRef: scrollContainerRef,
    forcedVisible: mobileActionsExpanded || utilityPanel !== null,
    resetKey: `${conversationId}:${navigationStatus}`,
  });

  useEffect(() => {
    activeMessageIdRef.current = activeMessageId;
  }, [activeMessageId]);

  useEffect(() => {
    activeBlockIdRef.current = activeBlockId;
  }, [activeBlockId]);

  useEffect(() => {
    if (isOffline) return;
    setShowOfflineGuide(window.localStorage.getItem("chat-reader:offline-guide-dismissed") !== "true");
  }, [isOffline]);

  const conversationQuery = useQuery({
    queryKey: ["conversation", dataSource.mode, conversationId],
    queryFn: () => dataSource.getConversation(conversationId),
    ...(readerQueryNetworkMode ? { networkMode: readerQueryNetworkMode } : {}),
  });
  const readerSourceKey = readerCacheIdentity(dataSource, conversationQuery.data);
  useEffect(() => {
    if (!workspace.embedded) return;
    if (conversationQuery.data?.id === conversationId) {
      workspace.setReaderProjectContext(conversationId, conversationQuery.data.project_id);
    } else {
      workspace.setReaderProjectContext(conversationId, undefined);
    }
    return () => workspace.setReaderProjectContext(conversationId, undefined);
  }, [conversationId, conversationQuery.data?.id, conversationQuery.data?.project_id, workspace]);
  const conversationReadUnavailable = !isOffline && conversationQuery.isError
    && conversationQuery.error instanceof ApiRequestError && [401, 403, 404].includes(conversationQuery.error.status);
  const retainReaderOnReadError = !isOffline && conversationQuery.data?.id === conversationId
    && !conversationReadUnavailable && !mergedIntoConversationId;
  const readerSurfaceAvailable = conversationQuery.data?.id === conversationId && !conversationQuery.isLoading
    && (!conversationQuery.isError || retainReaderOnReadError);
  const navigationSheetVisible = readerSurfaceAvailable && utilityPanel === "navigation"
    && navigationViewport !== "desktop" && !sourceEditorTarget;
  const navigationSheetScope = useMemo(() => ({
    active: false, sequence: 0, pendingKey: null as string | null,
  }), [navigationActivation, navigationSheetVisible, navigationTab, navigationViewport, recentOwner]);
  const [mobileNavigation, setMobileNavigation] = useState<{
    scope?: typeof navigationSheetScope; sequence?: number; pending: boolean; error: "failed" | null;
  }>({ pending: false, error: null });
  const currentMobileNavigation = navigationSheetVisible && mobileNavigation.scope === navigationSheetScope
    && mobileNavigation.sequence === navigationSheetScope.sequence && ownsReaderReadRecovery(recentOwner)
    ? mobileNavigation : null;
  useLayoutEffect(() => {
    navigationSheetScopeRef.current = navigationSheetScope;
    navigationSheetScope.active = navigationSheetVisible;
    return () => {
      navigationSheetScope.active = false;
      navigationSheetScope.sequence++;
      navigationSheetScope.pendingKey = null;
      if (navigationSheetScopeRef.current === navigationSheetScope) navigationSheetScopeRef.current = null;
    };
  }, [navigationSheetScope, navigationSheetVisible]);
  const handleNavigationTabChange = useCallback((tab: "dialogue" | "sections") => {
    if (tab === navigationTab) return;
    retireNavigationSheet();
    setNavigationTab(tab);
  }, [navigationTab, retireNavigationSheet]);

  useEffect(() => {
    const conversation = conversationReadUnavailable || conversationQuery.data?.id !== conversationId ? null : conversationQuery.data;
    document.title = conversation ? formatConversationTitle(conversation) : APP_TITLE;
    return () => {
      document.title = APP_TITLE;
    };
  }, [conversationId, conversationQuery.data, conversationReadUnavailable]);

  useLayoutEffect(() => {
    const request = readRetryFocusRef.current;
    if (!request) return;
    if (!ownsReaderReadRecovery(request.owner)) { readRetryFocusRef.current = null; return; }
    if (conversationQuery.isFetching) return;
    const focused = document.activeElement;
    readRetryFocusRef.current = null;
    if (focused === request.trigger && request.trigger.isConnected) return;
    if (focused && focused !== document.body && focused.isConnected) return;
    const target = conversationQuery.isError ? readRetryButtonRef.current : scrollContainerRef.current;
    target?.focus({ preventScroll: true });
  }, [conversationId, conversationQuery.isError, conversationQuery.isFetching, dataSource]);

  useEffect(() => {
    const currentOwner = () => recentOwner.active && recentOwnerRef.current === recentOwner && recentOwner.epoch === authenticationGeneration();
    if (conversationQuery.data?.id !== conversationId || recentOwner.attempted || !currentOwner()) return;
    // A lost response may have counted the open. Query refreshes must not replay
    // this non-idempotent POST; another Reader visit gets a separate reservation.
    recentOwner.attempted = true;
    void dataSource.recordRecent(conversationId, projectContextId ?? null).then((canonicalConversation) => {
      if (!currentOwner() || dataSource.mode !== "remote" || !canonicalConversation
        || canonicalConversation.id !== conversationId || !Number.isSafeInteger(canonicalConversation.offline_revision)
        || canonicalConversation.offline_revision < 1) return;
      const key = ["conversation", dataSource.mode, conversationId];
      const current = queryClient.getQueryData<ConversationDetail>(key);
      const refreshDetail = current?.id === conversationId && canonicalConversation.offline_revision > current.offline_revision;
      if (current?.id === conversationId && current.offline_revision === canonicalConversation.offline_revision) {
        const incomingTime = Date.parse(canonicalConversation.last_read_at ?? "");
        const currentTime = Date.parse(current.last_read_at ?? "");
        // Reading progress can go backwards while rereading. Order the pair by
        // its time, independently of the unchanged canonical content revision.
        if (Number.isFinite(incomingTime) && (!Number.isFinite(currentTime) || incomingTime > currentTime)) {
          queryClient.setQueryData<ConversationDetail>(key, { ...current,
            last_read_at: canonicalConversation.last_read_at, reading_progress: canonicalConversation.reading_progress });
        }
      }
      // A newer ListItem cannot stand in for a complete Reader Detail. Fetch it
      // without relabelling old fields or invalidating the turn/position keys.
      if (refreshDetail) void queryClient.invalidateQueries({ queryKey: key, exact: true }).catch(() => undefined);
      for (const queryKey of [["conversations"], ["projects"], ["recent-items"]]) {
        void queryClient.invalidateQueries({ queryKey }).catch(() => undefined);
      }
    }).catch(() => undefined);
  }, [conversationId, conversationQuery.data, dataSource, projectContextId, queryClient, recentOwner]);

  const positionQuery = useQuery({
    queryKey: ["reading-position", dataSource.mode, conversationId],
    queryFn: () => dataSource.getReadingPosition(conversationId),
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    ...(readerQueryNetworkMode ? { networkMode: readerQueryNetworkMode } : {}),
  });

  const positionContext = `${dataSource.mode}:${conversationId}`;
  const [initialPosition, setInitialPosition] = useState<{ key: string; position: import("../../lib/types").ReadingPositionRead | null } | null>(null);
  useEffect(() => {
    if (initialPosition?.key !== positionContext && !positionQuery.isFetching && (positionQuery.isSuccess || positionQuery.isError)) {
      // A cached first window can already be readable during the fresh GET.
      // Do not change its query key or the active message behind a reader who
      // has already panned it or explicitly navigated somewhere else.
      const takenOver = initialWindowAppliedRef.current && restoreAttemptedRef.current;
      setInitialPosition({ key: positionContext, position: takenOver ? null : positionQuery.data?.position ?? null });
    }
  }, [initialPosition?.key, positionContext, positionQuery.data, positionQuery.isError, positionQuery.isSuccess, positionQuery.isFetching]);
  const savedPosition = targetMessageId || initialPosition?.key !== positionContext ? null : initialPosition.position;
  const initialAnchorMessageId = targetMessageId ?? savedPosition?.message_id ?? null;
  const canLoadInitialWindow = Boolean(targetMessageId) || initialPosition?.key === positionContext;

  const windowQuery = useQuery({
    // The reader window is maintained locally after a mutation. Including the
    // conversation revision here would cause React Query to clear/refetch the
    // whole window whenever delete/merge/restore commits, which loses the
    // user's reading anchor. Explicit mutation reconciliation below refreshes
    // only the current window and restores its stable DOM anchor.
    queryKey: ["reader-turn-window", dataSource.mode, conversationId, initialAnchorMessageId],
    queryFn: () => loadCompleteTurnWindowWithAnchorFallback(
      dataSource,
      conversationId,
      initialAnchorMessageId ?? undefined,
      INITIAL_WINDOW_TURNS,
    ),
    enabled: canLoadInitialWindow && conversationQuery.isSuccess,
    ...(readerQueryNetworkMode ? { networkMode: readerQueryNetworkMode } : {}),
  });
  const initialWindowReadScope = useMemo(() => ({ visit: recentOwner, anchor: initialAnchorMessageId }), [initialAnchorMessageId, recentOwner]);
  const initialWindowReadScopeRef = useRef(initialWindowReadScope);
  initialWindowReadScopeRef.current = initialWindowReadScope;
  const initialWindowRetryButtonRef = useRef<HTMLButtonElement | null>(null);
  const initialWindowRetryFocusRef = useRef<{ scope: typeof initialWindowReadScope; trigger: HTMLElement; navigationToken: number } | null>(null);
  const initialWindowReadUnavailable = windowQuery.error instanceof ApiRequestError && [401, 403, 404].includes(windowQuery.error.status);

  useLayoutEffect(() => {
    const request = initialWindowRetryFocusRef.current;
    if (!request) return;
    if (!ownsInitialWindowReadRecovery(request.scope) || navigationTokenRef.current !== request.navigationToken || navigationInProgressRef.current) {
      initialWindowRetryFocusRef.current = null;
      return;
    }
    if (windowQuery.fetchStatus !== "idle") return;
    const focused = document.activeElement;
    initialWindowRetryFocusRef.current = null;
    if (focused === request.trigger && request.trigger.isConnected) return;
    if (focused && focused !== document.body && focused.isConnected) return;
    const target = windowQuery.isError ? initialWindowRetryButtonRef.current : scrollContainerRef.current;
    target?.focus({ preventScroll: true });
  }, [initialWindowReadScope, windowQuery.fetchStatus, windowQuery.isError]);

  const markReaderScrollIntent = useCallback((direction: ScrollDirection = null) => {
    const root = scrollContainerRef.current;
    if (root?.dataset.readerViewerLocked === "true") return;
    cancelPreferenceTransitionRef.current();
    focusTransitionRef.current += 1;
    focusAnchorRef.current = null;
    userScrollIntentRef.current = true;
    scrollIntentSequenceRef.current += 1;
    geometryTransitionRef.current += 1;
    if (root) delete root.dataset.readerGeometryCompensating;
    lastReaderUserIntentAtRef.current = Date.now();
    // At a physical endpoint wheel/touch intent need not emit a scroll event.
    // It still postpones idle reclamation; don't rebase under an active gesture.
    requestWindowTrimRef.current();
    preferenceStableAnchorRef.current = null;
    setPendingTargetMessageId(null);
    if (direction) {
      // Early directional input wins over a reading-position request that is
      // still in flight. Once it completes, do not start a stale auto-restore.
      if (loadedWindowRef.current.items.length) restoreAttemptedRef.current = true;
      scrollDirectionRef.current = direction;
      if (root) root.dataset.readerIntentDirection = direction;
    }
    if (restoreInProgressRef.current) {
      readingRestoreTokenRef.current += 1;
      restoreInProgressRef.current = false;
    }
    if (navigationInProgressRef.current) {
      navigationTokenRef.current += 1;
      navigationInProgressRef.current = false;
      setNavigationStatus("idle");
      setNavigationFailureReason(null);
    }
  }, []);

  useLayoutEffect(() => {
    const root = scrollContainerRef.current;
    if (!readerSurfaceAvailable || !root) return;
    let lastTouchY: number | null = null;
    const loadVisibleEdge = (direction: ScrollDirection) => {
      if (root.dataset.readerViewerLocked === "true") return;
      if (direction === "up" && previousSentinelVisibleRef.current) loadPreviousActionRef.current();
      if (direction === "down" && nextSentinelVisibleRef.current) loadNextActionRef.current();
    };
    const markWheelIntent = (event: WheelEvent) => {
      if (event.deltaY === 0) return;
      const direction = event.deltaY < 0 ? "up" : "down";
      markReaderScrollIntent(direction);
      loadVisibleEdge(direction);
    };
    const markTouchStart = (event: TouchEvent) => {
      lastTouchY = event.touches[0]?.clientY ?? null;
      markReaderScrollIntent();
    };
    const markTouchMove = (event: TouchEvent) => {
      const currentY = event.touches[0]?.clientY;
      if (currentY === undefined || lastTouchY === null || Math.abs(currentY - lastTouchY) <= 1) return;
      const direction = currentY < lastTouchY ? "down" : "up";
      markReaderScrollIntent(direction);
      lastTouchY = currentY;
      // At a loaded-window endpoint the finger can move while scrollTop and
      // intersection stay unchanged. The observer will not fire again. Use
      // the same guarded edge request as wheel input, not a virtualizer reset.
      loadVisibleEdge(direction);
    };
    const markPointerDown = (event: PointerEvent) => {
      if (root.dataset.readerViewerLocked === "true") return;
      // Touch panning emits pointercancel when the browser takes ownership.
      // It is not a scrollbar-thumb drag and must not suppress edge loading.
      if (event.pointerType === "touch") return;
      cancelPreferenceTransitionRef.current();
      focusTransitionRef.current += 1;
      focusAnchorRef.current = null;
      pointerDraggingRef.current = true;
      pointerDragMovedRef.current = false;
      pointerDragStartScrollTopRef.current = root.scrollTop;
      pointerScrollTopRef.current = root.scrollTop;
      root.dataset.readerPointerDragging = "true";
      // A native scrollbar-thumb drag can jump tens of thousands of pixels in
      // one frame. Rebase every mounted virtual message before the pointer
      // starts moving so a coordinate left stale by earlier row measurement
      // cannot select rows outside the visible message.
      notifyReaderWindowLayoutChanged();
    };
    const markPointerUp = () => {
      const moved = pointerDragMovedRef.current;
      pointerDraggingRef.current = false;
      pointerDragMovedRef.current = false;
      delete root.dataset.readerPointerDragging;
      if (!moved || edgeTransitionRef.current || loadingPreviousRef.current || loadingNextRef.current) return;
      const dragDelta = root.scrollTop - pointerDragStartScrollTopRef.current;
      const direction = dragDelta === 0
        ? scrollDirectionRef.current
        : dragDelta < 0 ? "up" : "down";
      if (!direction) return;
      // The last scroll event during a drag can be a layout correction. Commit
      // the direction of the completed gesture before the edge request so the
      // transition guard does not mistake stale direction state for a reversal.
      markReaderScrollIntent(direction);
      // IntersectionObserver callbacks are intentionally ignored while the
      // thumb is moving. Re-check the final geometry on release instead of
      // relying on a possibly stale visibility ref.
      const rootRect = root.getBoundingClientRect();
      const observerMargin = root.clientHeight * 0.45;
      const isNearEdge = (sentinel: HTMLElement | null) => {
        if (!sentinel) return false;
        const sentinelRect = sentinel.getBoundingClientRect();
        return sentinelRect.bottom > rootRect.top - observerMargin
          && sentinelRect.top < rootRect.bottom + observerMargin;
      };
      if (direction === "up" && isNearEdge(loadPreviousSentinelRef.current)) {
        loadPreviousActionRef.current();
      } else if (direction === "down" && isNearEdge(loadMoreSentinelRef.current)) {
        loadNextActionRef.current();
      }
    };
    root.addEventListener("wheel", markWheelIntent, { passive: true });
    root.addEventListener("touchstart", markTouchStart, { passive: true });
    root.addEventListener("touchmove", markTouchMove, { passive: true });
    root.addEventListener("pointerdown", markPointerDown, { passive: true });
    window.addEventListener("pointerup", markPointerUp, { passive: true });
    window.addEventListener("pointercancel", markPointerUp, { passive: true });
    return () => {
      root.removeEventListener("wheel", markWheelIntent);
      root.removeEventListener("touchstart", markTouchStart);
      root.removeEventListener("touchmove", markTouchMove);
      root.removeEventListener("pointerdown", markPointerDown);
      window.removeEventListener("pointerup", markPointerUp);
      window.removeEventListener("pointercancel", markPointerUp);
      delete root.dataset.readerPointerDragging;
      pointerDraggingRef.current = false;
      pointerDragMovedRef.current = false;
    };
  }, [readerSurfaceAvailable, markReaderScrollIntent]);

  const hasPrevious = loadedWindow.hasPrevious;
  const hasMore = loadedWindow.hasMore;
  const total = loadedWindow.total || windowQuery.data?.total || messages.length;

  // Reset the identity-scoped reader session before the new conversation can
  // accept input. A passive effect can run after the first visible touch:
  // resetting restoreAttemptedRef then would let a delayed saved-position
  // response override a position the reader has already chosen.
  useLayoutEffect(() => {
    windowGenerationRef.current += 1;
    navigationTokenRef.current += 1;
    const emptyWindow = emptyLoadedWindow(windowGenerationRef.current);
    loadedWindowRef.current = emptyWindow;
    setLoadedWindow(emptyWindow);
    initialWindowAppliedRef.current = false;
    loadingPreviousRef.current = false;
    loadingNextRef.current = false;
    edgeTransitionRef.current = null;
    setEdgeLoading(null);
    setEdgeError(null);
    previousTurnAnchorRef.current = null;
    nextTurnAnchorRef.current = null;
    setActiveMessageId(targetMessageId);
    setActiveBlockId(null);
    setNavigationStatus("idle");
    setNavigationFailureReason(null);
    navigationInProgressRef.current = false;
    setSelectedMessageIds(new Set());
    if (sourceEditorTarget) {
      window.dispatchEvent(new Event("chat-reader:reader-layout-will-change"));
      window.requestAnimationFrame(() => window.dispatchEvent(new Event("chat-reader:reader-layout-did-change")));
    }
    sourceEditorBaseLeftRef.current = null;
    setSourceEditorTarget(null);
    setPendingSourceEditorTarget(null);
    setSourceEditorDirty(false);
    setPendingTargetMessageId(targetMessageId);
    targetNavigationKeyRef.current = null;
    userScrollIntentRef.current = false;
    scrollDirectionRef.current = null;
    scrollIntentSequenceRef.current += 1;
    setInitialPaintReady(false);
    lastPersistedIntentRef.current = scrollIntentSequenceRef.current;
    geometryAnchorRef.current = null;
    geometryTransitionRef.current += 1;
    latestStablePositionRef.current = null;
    setReadingSaveError(false);
    firstContentStartedAtRef.current = window.performance.now();
    firstContentReportedRef.current = false;
    restoreAttemptedRef.current = false;
    restoreInProgressRef.current = false;
    readingRestoreTokenRef.current += 1;
    lastSavedSignatureRef.current = "";
    preferenceStableAnchorRef.current = null;
  }, [conversationId, targetMessageId]);

  useEffect(() => {
    if (!initialPaintReady || firstContentReportedRef.current) return;
    let cancelled = false;
    const frame = window.requestAnimationFrame(() => {
      const settleFrame = window.requestAnimationFrame(() => {
        if (cancelled || firstContentReportedRef.current) return;
        firstContentReportedRef.current = true;
        reportReaderPerformance(
          "first-content",
          firstContentStartedAtRef.current ?? window.performance.now(),
          messages.length > 0 ? "success" : "empty",
          "initial",
        );
      });
      if (cancelled) window.cancelAnimationFrame(settleFrame);
    });
    return () => {
      cancelled = true;
      window.cancelAnimationFrame(frame);
    };
  }, [initialPaintReady, messages.length]);

  useEffect(() => {
    messagesRef.current = messages;
    pruneMessageState(messages.map((message) => message.id));
  }, [messages]);

  useEffect(() => {
    if (!targetMessageId && !restoreAttemptedRef.current && savedPosition?.message_id) {
      setActiveMessageId(savedPosition.message_id);
    }
  }, [savedPosition?.message_id, targetMessageId]);

  useEffect(() => {
    const root = scrollContainerRef.current;
    if (initialPaintReady || !readerSurfaceAvailable || !root || !initialWindowAppliedRef.current
      || loadedWindowRef.current !== loadedWindow) return;
    // An independently accepted target window can be readable while the original
    // initial query remains failed. Wait for this committed surface, not that GET.
    const frame = window.requestAnimationFrame(() => {
      if (recentOwner.active && recentOwnerRef.current === recentOwner && recentOwner.epoch === authenticationGeneration()
        && scrollContainerRef.current === root && root.isConnected && initialWindowAppliedRef.current
        && loadedWindowRef.current === loadedWindow && windowGenerationRef.current === loadedWindow.generation) {
        setInitialPaintReady(true);
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [initialPaintReady, loadedWindow, readerSurfaceAvailable, recentOwner]);

  useEffect(() => {
    if (!windowQuery.isSuccess || initialWindowAppliedRef.current) return;
    initialWindowAppliedRef.current = true;
    previousTurnAnchorRef.current = windowQuery.data.previousTurnAnchorMessageId ?? null;
    nextTurnAnchorRef.current = windowQuery.data.nextTurnAnchorMessageId ?? null;
    const next = replaceLoadedWindow(windowQuery.data, windowGenerationRef.current);
    loadedWindowRef.current = next;
    setLoadedWindow(next);
  }, [windowQuery.data, windowQuery.isSuccess]);

  const applyLoadedWindow = useCallback((next: LoadedMessageWindow) => {
    loadedWindowRef.current = next;
    setLoadedWindow(next);
  }, []);

  const commitEdgePage = useCallback(async (
    root: HTMLElement, current: LoadedMessageWindow, page: CompleteTurnWindow,
    transitionIsCurrent: () => boolean,
  ) => {
    const next = mergeLoadedTurnWindow(current, page);
    const currentEdge = () => root.isConnected && transitionIsCurrent() && !navigationInProgressRef.current
      && !pointerDraggingRef.current && root.dataset.readerViewerLocked !== "true";
    for (let attempt = 0; attempt < 3 && currentEdge() && !readerPositionBusy(root); attempt++) {
      // A virtual row lease can take several frames. Never retain a pre-pin
      // pixel position through that wait (a passive event may arrive late).
      const first = captureScrollAnchor(root, ACTIVE_READING_OFFSET);
      if (!first) return false;
      const lease = await acquireScrollAnchorLease(first, currentEdge);
      if (!lease) return false;
      try {
        if (!currentEdge() || loadedWindowRef.current !== current || readerPositionBusy(root)) return false;
        const anchor = captureScrollAnchor(root, ACTIVE_READING_OFFSET);
        if (!anchor || anchor.targetId !== first.targetId) continue;
        const scrollOffsetAtAnchor = root.scrollTop;
        const scrollIntentAtAnchor = scrollIntentSequenceRef.current;
        const restoreIsCurrent = () => currentEdge() && scrollIntentSequenceRef.current === scrollIntentAtAnchor;
        // A strict suffix below unchanged mounted turns cannot move the
        // reading line in an already overflowing, top-aligned scroll root.
        // Keep the live lease and atomic commit, but don't force the entire
        // new DOM through synchronous layout to write back a zero delta.
        if (edgeTransitionRef.current === "next" && isUnchangedReaderPrefix(current, next)
            && root.clientHeight > 0 && root.scrollHeight > root.clientHeight
            && restoreIsCurrent() && root.scrollTop === scrollOffsetAtAnchor) {
          flushSync(() => applyLoadedWindow(next));
          syncTurnAnchorRefs(next, previousTurnAnchorRef, nextTurnAnchorRef);
          return true;
        }
        // One JS turn, one position owner. Painting the prepend and restoring
        // several frames later exposed an entire intervening turn to the eye.
        return await restoreScrollAnchor({
          root, anchor, tokenIsCurrent: restoreIsCurrent, scrollOffsetAtCapture: scrollOffsetAtAnchor,
          minimumMs: 0, settleMs: 0, commitLayout: () => {
            flushSync(() => applyLoadedWindow(next));
            syncTurnAnchorRefs(next, previousTurnAnchorRef, nextTurnAnchorRef);
          },
        });
      } finally { lease.release(); }
    }
    return false;
  }, [applyLoadedWindow]);

  useEffect(() => {
    const root = scrollContainerRef.current;
    if (!root || !readerSurfaceAvailable || sourceEditorTarget) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let active = true, running = false;
    const busy = () => navigationInProgressRef.current || restoreInProgressRef.current || tocReturnFlightRef.current !== null
      || edgeTransitionRef.current !== null || readerPositionBusy(root)
      || pointerDraggingRef.current || root.dataset.readerViewerLocked === "true"
      || root.dataset.readerLayoutCompensating === "true" || root.dataset.readerSurfaceCompensating === "true";
    const trim = async () => {
      timer = undefined;
      if (!active || running || busy() || !ownsReaderReadRecovery(recentOwner)) return;
      const selection = window.getSelection();
      if (selection && !selection.isCollapsed && (
        root.contains(selection.anchorNode) || root.contains(selection.focusNode))) return;
      const current = loadedWindowRef.current;
      if (current.turns.length <= 3 || canKeepShortReaderPrefix(current)) return;
      const measurements = new Map<HTMLElement, DOMRect>();
      const anchor = captureScrollAnchor(root, ACTIVE_READING_OFFSET, measurements);
      const scrollOffsetAtAnchor = root.scrollTop;
      if (!anchor) return;
      const protectedIds = new Set(selectedMessageIds);
      const bounds = measurements.get(root) ?? root.getBoundingClientRect();
      for (const article of root.querySelectorAll<HTMLElement>("article[data-message-id]")) {
        const rect = measurements.get(article) ?? article.getBoundingClientRect();
        if (rect.height > 0 && rect.bottom > bounds.top && rect.top < bounds.bottom) protectedIds.add(article.dataset.messageId!);
      }
      const anchorMessage = messageIdForScrollAnchor(anchor);
      if (anchorMessage) protectedIds.add(anchorMessage);
      const focused = document.activeElement?.closest<HTMLElement>("article[data-message-id]");
      if (focused && root.contains(focused)) protectedIds.add(focused.dataset.messageId!);
      const next = trimLoadedTurnWindowToProtectedMessages(current, protectedIds);
      if (next === current) return;
      const intent = scrollIntentSequenceRef.current;
      const currentRequest = () => active && ownsReaderReadRecovery(recentOwner)
        && scrollIntentSequenceRef.current === intent && loadedWindowRef.current === current && !busy();
      running = true;
      let lease: ReaderBlockLease | null = null;
      try {
        lease = await acquireScrollAnchorLease(anchor, currentRequest);
        if (!lease || !currentRequest() || root.scrollTop !== scrollOffsetAtAnchor) return;
        await restoreScrollAnchor({
          root, anchor, scrollOffsetAtCapture: scrollOffsetAtAnchor, allowWindowTrimClamp: true, minimumMs: 0, settleMs: 0,
          tokenIsCurrent: () => ownsReaderReadRecovery(recentOwner) && scrollIntentSequenceRef.current === intent,
          commitLayout: () => {
            // This is a discrete complete-turn removal. The existing position
            // owner fences viewport compensation and reconciles before paint.
            flushSync(() => applyLoadedWindow(next));
            syncTurnAnchorRefs(next, previousTurnAnchorRef, nextTurnAnchorRef);
          },
        });
        notifyReaderWindowLayoutChanged();
      } finally { lease?.release(); running = false; }
    };
    const schedule = () => {
      if (timer !== undefined) clearTimeout(timer);
      timer = setTimeout(() => {
        // Reclamation is optional: failure keeps the existing readable body,
        // rather than failing navigation or starting an automatic retry loop.
        void trim().catch(() => undefined);
      }, loadedWindowRef.current.items.length > MAX_WINDOW_MESSAGES ? 0 : 250);
    };
    const positionReleased = () => {
      // Another operation may have postponed this pass. Our own failed
      // commit/release is not a reason to schedule an endless retry cycle.
      if (!running) schedule();
    };
    requestWindowTrimRef.current = schedule;
    root.addEventListener("scroll", schedule, { passive: true });
    root.addEventListener("focusout", schedule);
    root.addEventListener("chat-reader:position-released", positionReleased);
    document.addEventListener("selectionchange", schedule);
    window.addEventListener("pointerup", schedule, { passive: true });
    schedule();
    return () => {
      active = false;
      if (timer !== undefined) clearTimeout(timer);
      root.removeEventListener("scroll", schedule);
      root.removeEventListener("focusout", schedule);
      root.removeEventListener("chat-reader:position-released", positionReleased);
      document.removeEventListener("selectionchange", schedule);
      window.removeEventListener("pointerup", schedule);
      if (requestWindowTrimRef.current === schedule) requestWindowTrimRef.current = () => undefined;
    };
  }, [applyLoadedWindow, loadedWindow, readerSurfaceAvailable, recentOwner, selectedMessageIds, sourceEditorTarget]);

  const loadPreviousWindow = useCallback(async () => {
    const root = scrollContainerRef.current;
    const current = loadedWindowRef.current;
    const previousAnchor = previousTurnAnchorRef.current;
    if (!root || navigationInProgressRef.current || edgeTransitionRef.current || loadingPreviousRef.current || !current.hasPrevious || !previousAnchor) return;
    loadingPreviousRef.current = true;
    edgeTransitionRef.current = "previous";
    setReaderEdgeStage(root, "previous:loading");
    setEdgeLoading("previous");
    setEdgeError(null);
    const generation = current.generation;
    const transitionIsCurrent = () => (
      loadedWindowRef.current.generation === generation &&
      edgeTransitionRef.current === "previous" &&
      scrollDirectionRef.current !== "down"
    );
    try {
      const page = await loadCompleteTurnWindow(dataSource, conversationId, previousAnchor);
      if (!transitionIsCurrent()) {
        setReaderEdgeStage(root, `previous:cancelled:${edgeCancellationReason(loadedWindowRef.current, generation, edgeTransitionRef.current, scrollDirectionRef.current, "previous")}`);
        return;
      }
      setReaderEdgeStage(root, "previous:committing");
      if (!await commitEdgePage(root, current, page, transitionIsCurrent)) {
        setReaderEdgeStage(root, "previous:cancelled:anchor");
        return;
      }
      notifyReaderWindowLayoutChanged();
      setReaderEdgeStage(root, "previous:settled");
    } catch {
      setReaderEdgeStage(root, "previous:failed");
      if (loadedWindowRef.current.generation === generation) setEdgeError("previous");
    } finally {
      loadingPreviousRef.current = false;
      if (edgeTransitionRef.current === "previous") edgeTransitionRef.current = null;
      setEdgeLoading((currentLoading) => currentLoading === "previous" ? null : currentLoading);
      requestWindowTrimRef.current();
    }
  }, [commitEdgePage, conversationId, dataSource]);

  const loadNextWindow = useCallback(async () => {
    const root = scrollContainerRef.current;
    const current = loadedWindowRef.current;
    const nextAnchor = nextTurnAnchorRef.current;
    if (!root || navigationInProgressRef.current || edgeTransitionRef.current || loadingNextRef.current || !current.hasMore || !nextAnchor) return;
    loadingNextRef.current = true;
    edgeTransitionRef.current = "next";
    setReaderEdgeStage(root, "next:loading");
    setEdgeLoading("next");
    setEdgeError(null);
    const generation = current.generation;
    const transitionIsCurrent = () => (
      loadedWindowRef.current.generation === generation &&
      edgeTransitionRef.current === "next" &&
      scrollDirectionRef.current !== "up"
    );
    try {
      const page = await loadCompleteTurnWindow(dataSource, conversationId, nextAnchor);
      if (!transitionIsCurrent()) {
        setReaderEdgeStage(root, `next:cancelled:${edgeCancellationReason(loadedWindowRef.current, generation, edgeTransitionRef.current, scrollDirectionRef.current, "next")}`);
        return;
      }
      setReaderEdgeStage(root, "next:committing");
      if (!await commitEdgePage(root, current, page, transitionIsCurrent)) {
        setReaderEdgeStage(root, "next:cancelled:anchor");
        return;
      }
      notifyReaderWindowLayoutChanged();
      setReaderEdgeStage(root, "next:settled");
    } catch {
      setReaderEdgeStage(root, "next:failed");
      if (loadedWindowRef.current.generation === generation) setEdgeError("next");
    } finally {
      loadingNextRef.current = false;
      if (edgeTransitionRef.current === "next") edgeTransitionRef.current = null;
      setEdgeLoading((currentLoading) => currentLoading === "next" ? null : currentLoading);
      requestWindowTrimRef.current();
    }
  }, [commitEdgePage, conversationId, dataSource]);

  loadPreviousActionRef.current = () => { void loadPreviousWindow(); };
  loadNextActionRef.current = () => { void loadNextWindow(); };

  const navigateToTarget = useCallback(
    async (target: NavigateTarget, options?: { restorePosition?: boolean; isCurrent?: () => boolean; checkpoint?: ScrollAnchorSnapshot }): Promise<NavigationResult> => {
      const { messageId, blockIndex, characterOffset, endCharacterOffset, quote, prefix, suffix, alignmentOffset, allowMessageFallback } = target;
      const blockId = blockIndex === undefined ? null : `block-${messageId}-${blockIndex}`;
      const messageIdDom = `message-${messageId}`;
      if (!ownsReaderReadRecovery(recentOwner) || options?.isCurrent?.() === false) {
        return { ok: false, targetId: blockId ?? messageIdDom, reason: "cancelled" };
      }
      cancelPreferenceTransitionRef.current();
      // A focus-width transition must not reclaim the scroll owner after an
      // explicit search/index/Return target has already started aligning.
      focusTransitionRef.current += 1;
      focusAnchorRef.current = null;
      const currentWindow = loadedWindowRef.current;
      const targetTurn = buildReaderTurnGroups(currentWindow.turns, currentWindow.items)
        .find((turn) => turn.messageIds.includes(messageId));
      if (targetTurn && collapsedTurnKeysRef.current.has(targetTurn.key)) {
        const expanded = new Set(collapsedTurnKeysRef.current);
        expanded.delete(targetTurn.key);
        collapsedTurnKeysRef.current = expanded;
        setCollapsedTurnKeys(expanded);
        await new Promise<void>((resolve) => {
          window.requestAnimationFrame(() => window.requestAnimationFrame(() => resolve()));
        });
        if (!ownsReaderReadRecovery(recentOwner) || options?.isCurrent?.() === false) {
          return { ok: false, targetId: blockId ?? messageIdDom, reason: "cancelled" };
        }
      }
      let tocOriginCapturedByThisNavigation: ScrollAnchorSnapshot | null = null;
      let originalWindowIdentity = "";
      if (!options?.restorePosition
        && (target.source === "dialogue-index" || target.source === "section-toc")
        && !tocReturnPointRef.current) {
        const originalPosition = captureScrollAnchor(scrollContainerRef.current, ACTIVE_READING_OFFSET);
        if (originalPosition) {
          tocOriginCapturedByThisNavigation = originalPosition;
          originalWindowIdentity = loadedWindowRef.current.items.map((message) => message.id).join("\u0000");
          tocReturnPointRef.current = originalPosition;
          setTocReturnPoint(originalPosition);
          setReturnCueStartedAt(0);
          setTocReturnError(null);
        }
      }
      const navigationStartedAt = window.performance.now();
      let resolutionReported = false;
      let mountStartedAt: number | null = null;
      let mountReported = false;
       const targetFirst = target.source === "annotation" || target.source === "attachment" ||
         target.source === "search" || target.source === "section-toc" || target.source === "source-editor" || target.preferTocPipeline || characterOffset !== undefined;
      let timingPath: "local" | "remote" | "message-window" = targetFirst ? "remote" : "message-window";
      const resolvedAlignmentOffset = alignmentOffset ?? (targetFirst ? ACTIVE_READING_OFFSET : 12);
      const token = navigationTokenRef.current + 1;
      navigationTokenRef.current = token;
      const tokenIsCurrent = () => navigationTokenRef.current === token && ownsReaderReadRecovery(recentOwner) && options?.isCurrent?.() !== false;
      lastNavigationTargetRef.current = target;
      navigationInProgressRef.current = true;
      // Every explicit choice, including a dialogue-index/message jump, replaces
      // the initial saved-position decision. A restore itself adds no new intent.
      if (!options?.restorePosition) {
        restoreAttemptedRef.current = true;
        readingRestoreTokenRef.current += 1;
        restoreInProgressRef.current = false;
      }
      setNavigationStatus("loading");
      setNavigationFailureReason(null);
      const generation = windowGenerationRef.current + 1;
      windowGenerationRef.current = generation;
      applyLoadedWindow({ ...loadedWindowRef.current, generation });
      userScrollIntentRef.current = false;
      scrollDirectionRef.current = null;
      // Restoring an already saved anchor must not enqueue a new position.
      // Real wheel/touch/key input still increments its own intent and cancels
      // restoration, so a user taking over is never swallowed by this guard.
      if (!options?.restorePosition) scrollIntentSequenceRef.current += 1;
      setActiveMessageId(messageId);
      setActiveBlockId(blockId);
      if (locatePulseTimerRef.current) window.clearTimeout(locatePulseTimerRef.current);
      setLocatePulse(null);
      setNavigationStage(scrollContainerRef.current, targetFirst ? "loading-target-context" : "loading-window");
      let blockLease: ReaderBlockLease | null = null;

      try {
        let targetPage: CompleteTurnWindow | null = null;
        let knownMessage: MessageListItem | undefined;
        let locallyResolved = false;
        let resolvedLocator: ReaderTargetContext["resolvedLocator"];
        if (targetFirst) {
          // Attachment occurrences always require the server-owned identity
          // resolver. An annotation must also be validated once before repeat
          // clicks can use its mounted current-version block locally.
          const locatorKey = navigationTargetIdentity(target);
          const requiresServerLocator = Boolean(target.occurrenceKey || target.attachmentId) ||
            (target.source === "annotation" && !resolvedLocatorKeysRef.current.has(locatorKey));
          const locallyLoadedMessage = requiresServerLocator
            ? undefined
            : locallyResolvableMessage(loadedWindowRef.current.items, target);
          if (locallyLoadedMessage) {
            // Exact version/block identity is already authoritative in the
            // mounted window. Avoid a second reader-turn + neighborhood load
            // for repeated clicks from Search, Files, TOC, or Annotations.
            knownMessage = locallyLoadedMessage;
            locallyResolved = true;
            timingPath = "local";
            setNavigationStage(scrollContainerRef.current, "target-context-local");
          } else {
            let targetContext: ReaderTargetContext;
            let completeWindow: CompleteTurnWindow;
            try {
              // Exact search ranges already disambiguate repeated text.
              // Send identities/offsets, then hydrate quote/context from the
              // authorized current block instead of rematching a stale quote.
              const locatorTarget = target.source === "search" && endCharacterOffset !== undefined
                ? { ...target, quote: undefined, prefix: undefined, suffix: undefined }
                : target;
              targetContext = await dataSource.getTargetContext(conversationId, locatorTarget);
              if (!tokenIsCurrent()) return { ok: false, targetId: blockId ?? messageIdDom, reason: "cancelled" };
              resolvedLocator = targetContext.resolvedLocator;
              completeWindow = await loadCompleteTurnWindow(
                dataSource,
                conversationId,
                messageId,
                undefined,
                targetContext.readerTurn,
              );
              if (!tokenIsCurrent()) return { ok: false, targetId: blockId ?? messageIdDom, reason: "cancelled" };
              if (target.source === "annotation" && resolvedLocator?.status === "EXACT") {
                resolvedLocatorKeysRef.current.add(locatorKey);
              }
            } catch {
              if (!tokenIsCurrent()) return { ok: false, targetId: blockId ?? messageIdDom, reason: "cancelled" };
              setNavigationStatus("failed");
              setNavigationFailureReason("target-context-failed");
              return { ok: false, targetId: blockId ?? messageIdDom, reason: "target-context-failed" };
            }
            if (!tokenIsCurrent()) {
              return { ok: false, targetId: blockId ?? messageIdDom, reason: "cancelled" };
            }
            targetPage = completeWindow;
            previousTurnAnchorRef.current = completeWindow.previousTurnAnchorMessageId;
            nextTurnAnchorRef.current = completeWindow.nextTurnAnchorMessageId;
            knownMessage = completeWindow.items.find((message) => message.id === messageId) ?? targetContext.targetMessage;
            setNavigationStage(scrollContainerRef.current, "target-context-ready");
            const sourceKey = readerCacheIdentity(dataSource, conversationQuery.data);
            for (const mode of ["rail", "sheet"] as const) {
              queryClient.setQueryData(["conversation-index", sourceKey, conversationId, messageId, mode], targetContext.dialogueIndex);
              queryClient.setQueryData(["toc", sourceKey, conversationId, messageId, mode], targetContext.toc);
            }
          }
        } else if (!loadedWindowRef.current.items.some((message) => message.id === messageId)
          || (options?.checkpoint && !checkpointFitsWindow(scrollContainerRef.current, options.checkpoint))) {
          // A three-turn navigation window can be shorter than the focus-mode
          // viewport. Use the ordinary first-reading budget on an explicit
          // exact return; never synthesize padding or load unbounded history.
          const page = await loadCompleteTurnWindow(dataSource, conversationId, messageId, options?.checkpoint ? INITIAL_WINDOW_TURNS : undefined);
          if (!tokenIsCurrent()) {
            return { ok: false, targetId: blockId ?? messageIdDom, reason: "cancelled" };
          }
          targetPage = page;
          previousTurnAnchorRef.current = page.previousTurnAnchorMessageId;
          nextTurnAnchorRef.current = page.nextTurnAnchorMessageId;
        }

        knownMessage = knownMessage ?? targetPage?.items.find((message) => message.id === messageId) ??
          loadedWindowRef.current.items.find((message) => message.id === messageId);
        if (!knownMessage) {
          knownMessage = (await dataSource.getReaderTurn(conversationId, messageId)).items.find((message) => message.id === messageId);
        }
        if (!tokenIsCurrent()) {
          return { ok: false, targetId: blockId ?? messageIdDom, reason: "cancelled" };
        }

        if (!knownMessage) {
          setNavigationStatus("failed");
          setNavigationFailureReason("target-not-mounted");
          return { ok: false, targetId: blockId ?? messageIdDom, reason: "target-not-mounted" };
        }
        if (resolvedLocator?.status === "NOT_FOUND" && target.occurrenceKey) {
          setNavigationStatus("failed");
          setNavigationFailureReason("attachment-not-found");
          return { ok: false, targetId: messageIdDom, reason: "attachment-not-found" };
        }
        if (resolvedLocator?.status === "STALE" && target.occurrenceKey) {
          setNavigationStatus("stale");
          setNavigationFailureReason("stale-anchor");
          return { ok: false, targetId: messageIdDom, reason: "stale-anchor" };
        }
        if (resolvedLocator?.status === "AMBIGUOUS") {
          setNavigationStatus("failed");
          setNavigationFailureReason("ambiguous");
          return { ok: false, targetId: messageIdDom, reason: "ambiguous" };
        }
        const resolvedMessage = knownMessage;
        const hasSearchRange = target.source === "search" && endCharacterOffset !== undefined;
        const searchAnchor = hasSearchRange ? resolveCanonicalSearchAnchor(resolvedMessage, target) : null;
        const invalidSearchRange = hasSearchRange && !searchAnchor;
        const navigationQuote = invalidSearchRange ? undefined : searchAnchor?.quote ?? quote;
        const navigationPrefix = invalidSearchRange ? undefined : searchAnchor?.prefix ?? prefix;
        const navigationSuffix = invalidSearchRange ? undefined : searchAnchor?.suffix ?? suffix;
        const effectiveRenderBlockId = invalidSearchRange ? undefined : searchAnchor?.renderBlockId ?? resolvedLocator?.render_block_id ?? target.renderBlockId;
        const effectiveBlockIndex = invalidSearchRange ? undefined : searchAnchor?.blockIndex ?? resolvedLocator?.block_index ?? blockIndex;
        const effectiveBlockId = effectiveBlockIndex === undefined
          ? null
          : `block-${messageId}-${effectiveBlockIndex}`;
        const effectiveCharacterOffset = invalidSearchRange ? undefined : searchAnchor?.start ?? resolvedLocator?.start_offset ?? characterOffset;
        const effectiveEndCharacterOffset = invalidSearchRange ? undefined : searchAnchor?.end ?? resolvedLocator?.end_offset ?? endCharacterOffset;
        const exactVersionMatches = !invalidSearchRange && resolvedLocator?.status !== "REMAPPED_VERSION" &&
          (!target.messageVersionId || target.messageVersionId === resolvedMessage.current_version?.id);
        const targetBlockIndex = exactVersionMatches
          ? effectiveBlockIndex ?? (
            effectiveRenderBlockId
              ? resolvedMessage.render_blocks?.find((block) => block.id === effectiveRenderBlockId)?.block_index
              : undefined
          )
          : effectiveRenderBlockId
            ? resolvedMessage.render_blocks?.find((block) => block.id === effectiveRenderBlockId)?.block_index
            : undefined;

        if (!tokenIsCurrent()) {
          return { ok: false, targetId: blockId ?? messageIdDom, reason: "cancelled" };
        }

        reportReaderPerformance("locator-resolution", navigationStartedAt, "success", timingPath);
        resolutionReported = true;
        mountStartedAt = window.performance.now();

        if (targetPage) {
          const targetPageTurn = buildReaderTurnGroups(targetPage.turns, targetPage.items)
            .find((turn) => turn.messageIds.includes(messageId));
          const expandsTargetPageTurn = Boolean(targetPageTurn && collapsedTurnKeysRef.current.has(targetPageTurn.key));
          if (targetPageTurn && expandsTargetPageTurn) {
            const expanded = new Set(collapsedTurnKeysRef.current);
            expanded.delete(targetPageTurn.key);
            collapsedTurnKeysRef.current = expanded;
            setCollapsedTurnKeys(expanded);
          }
          initialWindowAppliedRef.current = true;
          const root = scrollContainerRef.current;
          if (root) {
            root.scrollTop = 0;
            root.dataset.previousScrollTop = "0";
          }
          applyLoadedWindow(replaceLoadedWindow(targetPage, generation));
          if (expandsTargetPageTurn) {
            await new Promise<void>((resolve) => {
              window.requestAnimationFrame(() => window.requestAnimationFrame(() => resolve()));
            });
          }
          setNavigationStage(scrollContainerRef.current, "target-window-committed");
        }

        let resolvedTargetId = exactVersionMatches ? (effectiveBlockId ?? messageIdDom) : messageIdDom;
        const resolveStableTarget = () => {
          const messageScope = document.getElementById(messageIdDom) ?? document;
          let blockScope: HTMLElement | Document = messageScope;
          if (effectiveRenderBlockId) {
            const blockByStableId = messageScope.querySelector<HTMLElement>(`[data-block-id="${CSS.escape(effectiveRenderBlockId)}"]`);
            if (blockByStableId?.id) {
              resolvedTargetId = blockByStableId.id;
              blockScope = blockByStableId;
            }
          }
          if (target.occurrenceKey && target.attachmentId) {
            const occurrenceElement = blockScope.querySelector<HTMLElement>(`[data-attachment-id="${CSS.escape(target.attachmentId)}"][data-occurrence-key="${CSS.escape(target.occurrenceKey)}"]`)
              ?? blockScope.querySelector<HTMLElement>(`[data-attachment-id="${CSS.escape(target.attachmentId)}"]`);
            if (occurrenceElement?.id) resolvedTargetId = occurrenceElement.id;
          }
        };
        resolveStableTarget();
        if (targetBlockIndex !== undefined) {
          blockLease = await acquireReaderBlockLease(
            messageId,
            targetBlockIndex,
            tokenIsCurrent,
          );
        }
        if (!tokenIsCurrent()) return { ok: false, targetId: resolvedTargetId, reason: "cancelled" };
        // A virtualized block may not exist during the first lookup. Resolve
        // its stable id again after the lease has mounted the target row.
        resolveStableTarget();
        setNavigationStage(scrollContainerRef.current, `aligning:${resolvedTargetId}`);
        const mountedResult = await navigateMountedTarget({
          root: scrollContainerRef.current,
          targetId: resolvedTargetId,
          fallbackId: resolvedTargetId === messageIdDom ? undefined : messageIdDom,
          tokenIsCurrent,
          offset: resolvedAlignmentOffset,
          keepBelowHeader: target.source === "search",
           characterOffset: exactVersionMatches && (resolvedTargetId === effectiveBlockId || Boolean(effectiveRenderBlockId)) ? effectiveCharacterOffset : undefined,
           endCharacterOffset: exactVersionMatches && (resolvedTargetId === effectiveBlockId || Boolean(effectiveRenderBlockId)) ? effectiveEndCharacterOffset : undefined,
           quote: resolvedTargetId === effectiveBlockId || Boolean(effectiveRenderBlockId) ? navigationQuote : null,
           prefix: resolvedTargetId === effectiveBlockId || Boolean(effectiveRenderBlockId) ? navigationPrefix : null,
           suffix: resolvedTargetId === effectiveBlockId || Boolean(effectiveRenderBlockId) ? navigationSuffix : null,
          timeoutMs: 8000,
          allowFallback: allowMessageFallback ?? Boolean(invalidSearchRange || navigationQuote || effectiveCharacterOffset !== undefined || effectiveRenderBlockId || target.occurrenceKey),
        });
        if (!tokenIsCurrent()) {
          return { ok: false, targetId: mountedResult.targetId, reason: "cancelled" };
        }
        const result: NavigationResult = invalidSearchRange && mountedResult.ok
          ? { ...mountedResult, fallback: true }
          : mountedResult;
        reportReaderPerformance(
          "target-mount",
          mountStartedAt,
          result.ok ? (result.fallback ? "fallback" : "success") : "failed",
          timingPath,
        );
        mountReported = true;
        setNavigationStage(scrollContainerRef.current, result.ok ? "resolved" : `failed:${result.reason ?? "unknown"}`);
        if (result.ok) {
          setNavigationStatus(result.fallback ? "stale" : "idle");
          setNavigationFailureReason(null);
          setActiveMessageId(messageId);
          setActiveBlockId(resolvedTargetId === messageIdDom ? null : resolvedTargetId);
          const root = scrollContainerRef.current;
          const stableAnchor = captureScrollAnchor(root, ACTIVE_READING_OFFSET) ?? {
            targetId: result.targetId,
            offset: resolvedAlignmentOffset,
          };
          await restoreScrollAnchor({
            root,
            anchor: stableAnchor,
            tokenIsCurrent: () => tokenIsCurrent() && !userScrollIntentRef.current,
            // A mounted, exact-version target has already passed the expensive
            // data and virtualization phases. Keep a short layout guard for
            // fonts/attachments, while retaining the conservative window for
            // network-loaded or remapped targets.
            minimumMs: locallyResolved ? 220 : (targetFirst ? 1400 : 700),
            settleMs: locallyResolved ? 100 : (targetFirst ? 360 : 220),
            timeoutMs: targetFirst ? 5000 : 2800,
          });
          if (!tokenIsCurrent()) {
            return { ok: false, targetId: result.targetId, reason: "cancelled" };
          }
          setNavigationStage(root, result.fallback ? "settled:fallback" : "settled");
          const visualTarget = document.getElementById(result.targetId);
          if (visualTarget) {
            const range = !result.fallback && result.targetId !== messageIdDom
              ? resolveTextAnchorRange(visualTarget, {
                 startOffset: effectiveCharacterOffset,
                 endOffset: effectiveEndCharacterOffset,
                quote: navigationQuote,
                prefix: navigationPrefix,
                suffix: navigationSuffix,
              })
              : null;
            const rangeRect = range ? firstVisibleRangeRect(range) : null;
            const targetRect = visualTarget.getBoundingClientRect();
            const nextPulse = rangeRect && rangeRect.width > 0 && rangeRect.height > 0
              ? { kind: "text" as const, left: rangeRect.left, top: rangeRect.top, width: Math.min(rangeRect.width, window.innerWidth - rangeRect.left - 8), height: rangeRect.height, key: token }
              : { kind: "marker" as const, left: Math.max(4, targetRect.left - 7), top: targetRect.top, width: 3, height: Math.min(32, Math.max(18, targetRect.height)), key: token };
            setLocatePulse(nextPulse);
            locatePulseTimerRef.current = window.setTimeout(() => {
              if (tokenIsCurrent()) setLocatePulse(null);
            }, 720);
          }
          if (!result.fallback) setNavigationStatus("idle");
          if (tocReturnPointRef.current && (target.source === "dialogue-index" || target.source === "section-toc")) {
            setReturnCueStartedAt(Date.now());
          }
        } else {
          setNavigationStatus("failed");
          setNavigationFailureReason(result.reason ?? "load-failed");
        }
        return result;
      } catch {
        if (!tokenIsCurrent()) return { ok: false, targetId: blockId ?? messageIdDom, reason: "cancelled" };
        setNavigationStage(scrollContainerRef.current, "failed:load-failed");
        setNavigationStatus("failed");
        setNavigationFailureReason("load-failed");
        return { ok: false, targetId: blockId ?? messageIdDom, reason: "load-failed" };
      } finally {
        const unfinishedOutcome: ReaderPerformanceOutcome = tokenIsCurrent()
          ? "failed"
          : "cancelled";
        if (!resolutionReported) {
          reportReaderPerformance(
            "locator-resolution",
            navigationStartedAt,
            unfinishedOutcome,
            timingPath,
          );
        }
        if (mountStartedAt !== null && !mountReported) {
          reportReaderPerformance(
            "target-mount",
            mountStartedAt,
            unfinishedOutcome,
            timingPath,
          );
        }
        blockLease?.release();
        // Avoid leaving a pointless return action when a same-position TOC
        // choice failed before it moved or replaced the reading window.
        if (tocOriginCapturedByThisNavigation
          && navigationTokenRef.current === token
          && tocReturnPointRef.current === tocOriginCapturedByThisNavigation
          && originalWindowIdentity === loadedWindowRef.current.items.map((message) => message.id).join("\u0000")) {
          const currentPosition = captureScrollAnchor(scrollContainerRef.current, ACTIVE_READING_OFFSET);
          if (currentPosition
            && currentPosition.targetId === tocOriginCapturedByThisNavigation.targetId
            && Math.abs(currentPosition.offset - tocOriginCapturedByThisNavigation.offset) <= 2) {
            tocReturnPointRef.current = null;
            setTocReturnPoint(null);
            setTocReturnError(null);
          }
        }
        if (navigationTokenRef.current === token) {
          navigationInProgressRef.current = false;
        }
      }
    },
    [applyLoadedWindow, conversationId, conversationQuery.data, dataSource, queryClient, recentOwner],
  );

  const openSearchAttachment = useCallback((attachmentId: string) => {
    if (!ownsReaderReadRecovery(recentOwner)) return;
    setSearchAttachmentTarget({ conversationId, attachmentId });
    setSearchAnnotationTarget(null);
    clearSearchNavigation();
    setShowSearch(false);
    setShowShare(false);
    setShowExport(false);
    if (window.innerWidth < 768) {
      setShowFiles(false);
      setUtilityPanel("files");
    } else {
      setUtilityPanel(null);
      setShowFiles(true);
    }
  }, [clearSearchNavigation, conversationId, recentOwner, setUtilityPanel]);

  const openSearchAnnotation = useCallback(async (
    target: SearchNavigationTarget,
    isCurrent?: () => boolean,
  ): Promise<NavigationResult> => {
    if (!target.annotationId || !ownsReaderReadRecovery(recentOwner)) {
      return { ok: false, targetId: `annotation-${target.annotationId ?? "unknown"}`, reason: "target-not-mounted" };
    }
    const result = target.messageId
      ? await navigateToTarget({
        messageId: target.messageId,
        messageVersionId: target.messageVersionId,
        blockIndex: target.blockIndex,
        characterOffset: target.characterOffset,
        annotationId: target.annotationId,
        source: "annotation",
      })
      : { ok: true, targetId: `annotation-${target.annotationId}` };
    if (result.ok && (!isCurrent || isCurrent()) && ownsReaderReadRecovery(recentOwner)) {
      setSearchAnnotationTarget({ conversationId, annotationId: target.annotationId });
      setSearchAttachmentTarget(null);
      clearSearchNavigation();
      setShowSearch(false);
      setShowFiles(false);
      setShowShare(false);
      setShowExport(false);
      setUtilityPanel(null);
      setAnnotationsOpen(true);
    }
    return result;
  }, [clearSearchNavigation, conversationId, navigateToTarget, recentOwner, setUtilityPanel]);

  const handleSearchNavigate = useCallback(async (
    target: SearchNavigationTarget,
    context: SearchNavigationContext,
    isCurrent?: () => boolean,
  ): Promise<NavigationResult> => {
    // Publication ownership only; a begun Reader navigation keeps its own lifecycle.
    if (isCurrent && !isCurrent()) {
      const targetId = target.annotationId ? `annotation-${target.annotationId}`
        : target.attachmentId ? `attachment-${target.attachmentId}` : `message-${target.messageId ?? "unknown"}`;
      return { ok: false, targetId, reason: "cancelled" };
    }
    if (target.attachmentId) {
      if (!ownsReaderReadRecovery(recentOwner)) return { ok: false, targetId: `attachment-${target.attachmentId}`, reason: "cancelled" };
      openSearchAttachment(target.attachmentId);
      return { ok: true, targetId: `attachment-${target.attachmentId}` };
    }
    if (target.annotationId) return openSearchAnnotation(target, isCurrent);
    if (!target.messageId) return { ok: false, targetId: "search-result", reason: "target-not-mounted" };
    const result = await navigateToTarget({
      messageId: target.messageId,
      messageVersionId: target.messageVersionId,
      renderBlockId: target.renderBlockId,
      blockIndex: target.blockIndex,
      characterOffset: target.characterOffset,
      endCharacterOffset: target.endCharacterOffset,
      quote: target.quote,
      prefix: target.prefix,
      suffix: target.suffix,
      source: "search",
    });
    if (result.ok && (!isCurrent || isCurrent())) {
      publishSearchNavigation(context);
      setSearchHighlight(result.fallback ? null : { targetId: result.targetId, quote: target.quote ?? "", start: target.characterOffset, end: target.endCharacterOffset, prefix: target.prefix, suffix: target.suffix });
    }
    return result;
  }, [navigateToTarget, openSearchAnnotation, openSearchAttachment, publishSearchNavigation, recentOwner]);

  const navigateFromNavigationSheet = useCallback(async (target: NavigateTarget) => {
    const scope = navigationSheetScope;
    const ownsSheet = () => scope.active && navigationSheetScopeRef.current === scope && ownsReaderReadRecovery(recentOwner);
    if (!ownsSheet()) return;
    const key = JSON.stringify(target);
    if (scope.pendingKey === key) return;
    const sequence = ++scope.sequence;
    scope.pendingKey = key;
    const isCurrent = () => ownsSheet() && scope.sequence === sequence;
    setMobileNavigation({ scope, sequence, pending: true, error: null });
    try {
      const result = await navigateToTarget(target);
      if (!isCurrent()) return;
      if (result.ok) setUtilityPanel(null);
      else setMobileNavigation({ scope, sequence, pending: false, error: result.reason === "cancelled" ? null : "failed" });
    } catch {
      if (isCurrent()) setMobileNavigation({ scope, sequence, pending: false, error: "failed" });
    } finally {
      if (isCurrent()) scope.pendingKey = null;
    }
  }, [navigateToTarget, navigationSheetScope, recentOwner, setUtilityPanel]);

  const navigateSearchResult = useCallback(async (index: number) => {
    const context = searchNavigation;
    const target = context?.targets[index];
    if (!context || !target || searchNavigationRef.current !== context || !ownsReaderReadRecovery(recentOwner)) return;
    if (target.attachmentId) {
      openSearchAttachment(target.attachmentId);
      return;
    }
    if (target.annotationId) {
      await openSearchAnnotation(target, () => searchNavigationRef.current === context && ownsReaderReadRecovery(recentOwner));
      return;
    }
    if (!target.messageId) return;
    const result = await navigateToTarget({
      messageId: target.messageId,
      messageVersionId: target.messageVersionId,
      renderBlockId: target.renderBlockId,
      blockIndex: target.blockIndex,
      characterOffset: target.characterOffset,
      endCharacterOffset: target.endCharacterOffset,
      quote: target.quote,
      prefix: target.prefix,
      suffix: target.suffix,
      source: "search",
    });
    if (result.ok && searchNavigationRef.current === context && ownsReaderReadRecovery(recentOwner)) {
      publishSearchNavigation({ ...context, index });
      const key = context.occurrenceKeys?.[index];
      if (key) setSearchPanelState(previous => ({ ...previous, activeIndex: index, activeOccurrenceKey: key }));
      setSearchHighlight(result.fallback ? null : { targetId: result.targetId, quote: target.quote ?? "", start: target.characterOffset, end: target.endCharacterOffset, prefix: target.prefix, suffix: target.suffix });
    }
  }, [navigateToTarget, openSearchAnnotation, openSearchAttachment, publishSearchNavigation, recentOwner, searchNavigation]);

  useEffect(() => applySearchHighlight(searchHighlight), [searchHighlight]);

  type KeyboardNavigationFeedback = {
    kind: "error" | "edge" | "pending";
    edge?: "first" | "last";
    key: ReaderMessageShortcut;
    requestId?: number;
  };
  const keyboardNavigationRequestRef = useRef(0);
  const keyboardNavigationPendingRef = useRef<{ key: ReaderMessageShortcut; requestId: number } | null>(null);
  const [keyboardNavigationFeedback, setKeyboardNavigationFeedback] = useState<KeyboardNavigationFeedback | null>(null);
  const cancelKeyboardNavigation = useCallback(() => {
    if (!keyboardNavigationPendingRef.current) return;
    keyboardNavigationRequestRef.current += 1;
    keyboardNavigationPendingRef.current = null;
    setKeyboardNavigationFeedback(null);
  }, []);
  useEffect(() => {
    setKeyboardNavigationFeedback(null);
    // A new control/selection/scroll intent retires the read even if the tool
    // is opened and closed again before its delayed index response arrives.
    const cancel = () => cancelKeyboardNavigation();
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") cancel(); };
    document.addEventListener("pointerdown", cancel, true);
    document.addEventListener("focusin", cancel);
    document.addEventListener("wheel", cancel, { passive: true, capture: true });
    document.addEventListener("touchstart", cancel, { passive: true, capture: true });
    window.addEventListener("keydown", escape);
    return () => {
      keyboardNavigationRequestRef.current += 1;
      keyboardNavigationPendingRef.current = null;
      document.removeEventListener("pointerdown", cancel, true);
      document.removeEventListener("focusin", cancel);
      document.removeEventListener("wheel", cancel, true);
      document.removeEventListener("touchstart", cancel, true);
      window.removeEventListener("keydown", escape);
    };
  }, [cancelKeyboardNavigation, recentOwner]);
  useEffect(() => {
    if (utilityPanel !== null) cancelKeyboardNavigation();
  }, [cancelKeyboardNavigation, utilityPanel]);
  useEffect(() => {
    if (keyboardNavigationFeedback?.kind !== "edge") return;
    const timer = window.setTimeout(() => setKeyboardNavigationFeedback(current => current === keyboardNavigationFeedback ? null : current), 3000);
    return () => window.clearTimeout(timer);
  }, [keyboardNavigationFeedback]);
  const navigateKeyboardMessage = useCallback(async (key: ReaderMessageShortcut, requestId: number) => {
    const root = scrollContainerRef.current;
    if (!root) return;
    const intent = scrollIntentSequenceRef.current;
    const isRequestCurrent = () => requestId === keyboardNavigationRequestRef.current
      && ownsReaderReadRecovery(recentOwner);
    const isResolutionCurrent = () => isRequestCurrent() && intent === scrollIntentSequenceRef.current;
    const current = resolveActiveReadingTarget(root, ACTIVE_READING_OFFSET)?.messageId ?? activeMessageIdRef.current;
    const localIndex = messages.findIndex(message => message.id === current);
    const localNextIndex = localIndex + (key === "j" ? 1 : key === "k" ? -1 : 0);
    const navigateLocalMessage = async (messageId: string) => {
      keyboardNavigationPendingRef.current = { key, requestId };
      try {
        const result = await navigateToTarget({ messageId, source: "message-action" }, { isCurrent: isRequestCurrent });
        if (isRequestCurrent() && !result.ok && result.reason !== "cancelled") {
          setKeyboardNavigationFeedback({ kind: "error", key });
        }
      } catch {
        if (isRequestCurrent()) setKeyboardNavigationFeedback({ kind: "error", key });
      } finally {
        if (keyboardNavigationPendingRef.current?.requestId === requestId) keyboardNavigationPendingRef.current = null;
      }
    };
    if (current && localIndex >= 0) {
      if (key === "home" && messages.length > 0 && !loadedWindow.hasPrevious) {
        await navigateLocalMessage(messages[0]!.id);
        return;
      }
      if (key === "end" && messages.length > 0 && !loadedWindow.hasMore) {
        await navigateLocalMessage(messages.at(-1)!.id);
        return;
      }
      if ((key === "j" || key === "k") && messages[localNextIndex]) {
        await navigateLocalMessage(messages[localNextIndex]!.id);
        return;
      }
      if ((key === "j" || key === "k")
        && (key === "k" && !loadedWindow.hasPrevious || key === "j" && !loadedWindow.hasMore)) {
        setKeyboardNavigationFeedback({ kind: "edge", edge: key === "k" ? "first" : "last", key });
        return;
      }
    }
    keyboardNavigationPendingRef.current = { key, requestId };
    setKeyboardNavigationFeedback({ kind: "pending", key, requestId });
    try {
      const cachedPages = queryClient.getQueriesData<DialogueIndexResponse>({
        queryKey: ["conversation-index", readerSourceKey, conversationId],
      }).flatMap(([queryKey, page]) => {
        const state = queryClient.getQueryState(queryKey);
        return page?.conversation_id === conversationId && state && !state.isInvalidated && state.status === "success" && Date.now() - state.dataUpdatedAt < 60_000
          ? [page] : [];
      });
      const messageId = await resolveKeyboardMessage(key, current,
        options => queryClient.fetchQuery({
          queryKey: ["conversation-index", readerSourceKey, conversationId, "shortcut", options],
          queryFn: () => dataSource.getDialogueIndex(conversationId, options),
          staleTime: 60_000,
          ...(readerQueryNetworkMode ? { networkMode: readerQueryNetworkMode } : {}),
        }), cachedPages);
      if (!isResolutionCurrent()) return;
      if (!messageId) {
        setKeyboardNavigationFeedback({
          kind: "edge",
          edge: !current || key === "k" || key === "home" ? "first" : "last",
          key,
        });
        return;
      }
      const result = await navigateToTarget({ messageId, source: "message-action" }, { isCurrent: isRequestCurrent });
      // navigateToTarget intentionally advances the scroll-intent generation
      // for an explicit jump. Do not compare against the pre-navigation intent
      // when publishing a real navigation error; user scroll cancellation is
      // already represented by the NavigationResult reason.
      if (isRequestCurrent() && !result.ok && result.reason !== "cancelled") {
        void queryClient.invalidateQueries({ queryKey: ["conversation-index", readerSourceKey, conversationId], refetchType: "none" });
        setKeyboardNavigationFeedback({ kind: "error", key });
      }
    } catch {
      if (isResolutionCurrent()) setKeyboardNavigationFeedback({ kind: "error", key });
    } finally {
      if (keyboardNavigationPendingRef.current?.requestId === requestId) keyboardNavigationPendingRef.current = null;
      if (isRequestCurrent()) setKeyboardNavigationFeedback(current => current?.kind === "pending" && current.requestId === requestId ? null : current);
    }
  }, [conversationId, dataSource, loadedWindow.hasMore, loadedWindow.hasPrevious, messages, navigateToTarget, queryClient, readerQueryNetworkMode, readerSourceKey, recentOwner]);
  useEffect(() => {
    if (!readerSurfaceAvailable) return;
    const handleReadingShortcut = (event: KeyboardEvent) => {
      const key = event.key.toLowerCase();
      const messageJump = ["home", "end", "j", "k"].includes(key);
      const target = event.target instanceof Element ? event.target : null;
      const messageLetter = key === "j" || key === "k";
      const auxiliary = target?.closest("[data-reader-auxiliary]");
      const closedHelp = messageLetter && auxiliary?.matches("details:not([open])");
      const focusedAction = target?.closest('button, a[href], summary, [role="button"], [role="checkbox"], [role="slider"], [role="tab"]');
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || utilityPanel !== null
        || isEditableTarget(event.target) || event.ctrlKey || event.metaKey || event.altKey
        || document.querySelector('[role="dialog"][aria-modal="true"]')
        || document.querySelector('details[data-reader-auxiliary][open]')
        || document.querySelector(".reader-favorite-status")
        || auxiliary && !closedHelp
        || target?.closest('[role="dialog"], [role="menu"], [role="listbox"], [role="combobox"], nav, aside, input, select, audio, video')
        || focusedAction && !(closedHelp && focusedAction.matches("summary"))) return;
      const root = scrollContainerRef.current;
      if (!root) return;
      if (!["arrowdown", "arrowup", " ", "pagedown", "pageup", "home", "end", "j", "k"].includes(key)) return;
      if (window.getSelection()?.isCollapsed === false) return;
      // A same-direction key repeat may not invalidate the in-flight target
      // by advancing scroll intent. Opposite/edge input still wins immediately.
      if (event.repeat && messageJump && keyboardNavigationPendingRef.current?.key === key) {
        event.preventDefault();
        return;
      }
      event.preventDefault();
      cancelKeyboardNavigation();
      markReaderScrollIntent(["arrowup", "pageup", "home", "k"].includes(key) || (key === " " && event.shiftKey) ? "up" : "down");
      setKeyboardNavigationFeedback(null);
      const page = Math.max(120, root.clientHeight * 0.88);
      const behavior = window.matchMedia("(prefers-reduced-motion: reduce)").matches || event.repeat ? "instant" : "smooth";
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        const body = root.querySelector<HTMLElement>(".reader-message-body") ?? root;
        const step = readReaderBlockLayoutMetrics(body).lineHeight * 3;
        root.scrollBy({ top: event.key === "ArrowDown" ? step : -step, behavior });
      } else if (event.key === " " || event.key === "PageDown" || event.key === "PageUp") {
        const up = event.shiftKey || event.key === "PageUp";
        root.scrollBy({ top: up ? -page : page, behavior });
      } else if (messageJump) {
        const requestId = ++keyboardNavigationRequestRef.current;
        void navigateKeyboardMessage(key as ReaderMessageShortcut, requestId);
      }
    };
    window.addEventListener("keydown", handleReadingShortcut);
    return () => window.removeEventListener("keydown", handleReadingShortcut);
  }, [cancelKeyboardNavigation, markReaderScrollIntent, navigateKeyboardMessage, readerSurfaceAvailable, utilityPanel]);

  const refreshActiveMessageFromLayout = useCallback(() => {
    const root = scrollContainerRef.current;
    const target = resolveActiveReadingTarget(root, ACTIVE_READING_OFFSET);
    if (!target?.messageId) return;
    const messageChanged = activeMessageIdRef.current !== target.messageId;
    const blockChanged = activeBlockIdRef.current !== target.blockId;
    if (!messageChanged && !blockChanged) return;
    activeMessageIdRef.current = target.messageId;
    activeBlockIdRef.current = target.blockId;
    startTransition(() => {
      if (messageChanged) setActiveMessageId(target.messageId);
      if (blockChanged) setActiveBlockId(target.blockId);
    });
  }, []);

  useEffect(() => {
    const messageId = pendingTargetMessageId ?? targetMessageId;
    if (!messageId) {
      return;
    }
    if (requestedAttachmentId) {
      return;
    }
    const navigationKey = `${messageId}:${targetMessageVersionId ?? ""}:${targetRenderBlockId ?? ""}:${targetBlockIndex ?? ""}:${targetCharacterOffset ?? ""}:${targetEndCharacterOffset ?? ""}:${targetBlockOffset ?? ""}:${requestedAnnotationId ?? ""}:${searchReplayKey}`;
    if (targetNavigationKeyRef.current === navigationKey) {
      return;
    }
    targetNavigationKeyRef.current = navigationKey;
    void navigateToTarget({
      messageId,
      messageVersionId: targetMessageVersionId ?? undefined,
      renderBlockId: targetRenderBlockId ?? undefined,
      blockIndex: targetBlockIndex ?? undefined,
      characterOffset: targetCharacterOffset ?? undefined,
      endCharacterOffset: targetEndCharacterOffset ?? undefined,
      ...(targetCharacterOffset === null && targetBlockOffset !== null ? { alignmentOffset: ACTIVE_READING_OFFSET - targetBlockOffset } : {}),
      annotationId: requestedAnnotationId ?? undefined,
      source: requestedAnnotationId ? "annotation" : "search",
    }).finally(() => {
      restoreAttemptedRef.current = true;
      setPendingTargetMessageId(null);
    });
  }, [navigateToTarget, pendingTargetMessageId, requestedAnnotationId, requestedAttachmentId, searchReplayKey, targetBlockIndex, targetBlockOffset, targetCharacterOffset, targetEndCharacterOffset, targetMessageId, targetMessageVersionId, targetRenderBlockId]);

  useEffect(() => {
    if (!targetMessageId && positionQuery.isError && windowQuery.isSuccess) {
      restoreAttemptedRef.current = true;
      return;
    }
    if (
      targetMessageId ||
      restoreAttemptedRef.current ||
      !canLoadInitialWindow ||
      !positionQuery.isSuccess ||
      !windowQuery.isSuccess
    ) {
      return;
    }
    restoreAttemptedRef.current = true;
    const position = savedPosition;
    if (!position) {
      return;
    }
    restoreInProgressRef.current = true;
    const restoreToken = readingRestoreTokenRef.current + 1;
    readingRestoreTokenRef.current = restoreToken;
    const anchor = position.anchor_data ?? {};
    const headingBlockIndex = numberOrNull(anchor.heading_block_index);
    const anchorBlockId = typeof anchor.block_id === "string" ? anchor.block_id : null;
    // Message ids are the only stable mutation authority. An old order key can
    // be reassigned after delete/merge renumbering, so never use it to jump to
    // a different message when the remembered id is gone.
    const restoreMessage = loadedWindowRef.current.items.find((message) => message.id === position.message_id)
      ?? windowQuery.data?.items.find((message) => message.id === position.message_id);
    if (!restoreMessage) {
      // The remembered message may have been deleted or absorbed by a merge.
      // The initial window query already fell back to the first turn in this
      // case. Do not retry the stale target and leave the reader blank; allow
      // the next real scroll to persist a new position.
      restoreAttemptedRef.current = true;
      restoreInProgressRef.current = false;
      const firstMessage = loadedWindowRef.current.items[0];
      setActiveMessageId(firstMessage?.id ?? null);
      setActiveBlockId(null);
      return;
    }
    const restoreMessageId = restoreMessage.id;
    const savedVersionId = typeof anchor.version_id === "string"
      ? anchor.version_id
      : typeof anchor.current_version_id === "string" ? anchor.current_version_id : null;
    const versionMatches = !savedVersionId || savedVersionId === restoreMessage.current_version?.id;
    const blockIdIndex = versionMatches ? findBlockIndexById(restoreMessage, anchorBlockId) : null;
    const blockIndex = versionMatches ? position.block_index : null;
    const isBlockRelative = anchor.position_mode === "block-relative-v1" || anchor.position_mode === "block-relative-v2";
    const blockOffset = numberOrNull(anchor.block_offset) ?? position.scroll_offset;
    const savedCharacterOffset = numberOrNull(anchor.character_offset);
    const scrollRatio = numberOrNull(anchor.scroll_ratio);
    const blockCandidates = [blockIdIndex, blockIndex, headingBlockIndex].filter(
      (value): value is number => value !== null,
    );
    const candidates: Array<number | undefined> = blockCandidates.filter(
      (value, index, values) => values.indexOf(value) === index,
    );
    candidates.push(undefined);
    void (async () => {
      for (const candidate of candidates) {
        if (readingRestoreTokenRef.current !== restoreToken) return;
        const useCharacterAnchor = candidate !== undefined && savedCharacterOffset !== null &&
          candidate === (blockIdIndex ?? blockIndex ?? headingBlockIndex);
        const alignmentOffset = candidate === undefined
          ? ACTIVE_READING_OFFSET
          : useCharacterAnchor
            ? ACTIVE_READING_OFFSET
            : ACTIVE_READING_OFFSET - (isBlockRelative ? blockOffset : 0);
        const result = await navigateToTarget({
          messageId: restoreMessageId,
          blockIndex: candidate,
          messageVersionId: savedVersionId ?? undefined,
          renderBlockId: versionMatches ? anchorBlockId ?? undefined : undefined,
          characterOffset: useCharacterAnchor ? savedCharacterOffset : undefined,
          alignmentOffset,
          source: "message-action",
        }, { restorePosition: true });
        if (readingRestoreTokenRef.current !== restoreToken) return;
        if (result.ok) {
          return;
        }
      }
      const root = scrollContainerRef.current;
      if (root && scrollRatio !== null) {
        root.scrollTop = Math.max(0, (root.scrollHeight - root.clientHeight) * Math.min(1, Math.max(0, scrollRatio)));
      }
    })().finally(() => {
      if (readingRestoreTokenRef.current === restoreToken) {
        restoreInProgressRef.current = false;
      }
    });
  }, [canLoadInitialWindow, navigateToTarget, savedPosition, positionQuery.isError, positionQuery.isSuccess, targetMessageId, windowQuery.data, windowQuery.isSuccess]);

  useEffect(() => {
    const sentinel = loadPreviousSentinelRef.current;
    const root = scrollContainerRef.current;
    // A deep-link turn window can arrive before conversation details mount the
    // reading surface. Reconnect when that surface becomes available even if
    // the loaded message count and edge flags did not change.
    if (!readerSurfaceAvailable || !sentinel || !root || messages.length === 0 || !hasPrevious) {
      return undefined;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        previousSentinelVisibleRef.current = entries.some((entry) => entry.isIntersecting);
        if (
          userScrollIntentRef.current &&
          !pointerDraggingRef.current &&
          edgeTransitionRef.current === null &&
          !loadingPreviousRef.current &&
          !loadingNextRef.current &&
          scrollDirectionRef.current === "up" &&
          entries.some((entry) => entry.isIntersecting)
        ) void loadPreviousWindow();
      },
      { root, rootMargin: "45% 0px", threshold: 0 },
    );
    observer.observe(sentinel);
    return () => {
      previousSentinelVisibleRef.current = false;
      observer.disconnect();
    };
  }, [hasPrevious, loadPreviousWindow, messages.length, readerSurfaceAvailable]);

  useEffect(() => {
    const sentinel = loadMoreSentinelRef.current;
    const root = scrollContainerRef.current;
    if (!readerSurfaceAvailable || !sentinel || !root || !hasMore) {
      return undefined;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        nextSentinelVisibleRef.current = entries.some((entry) => entry.isIntersecting);
        if (
          userScrollIntentRef.current &&
          !pointerDraggingRef.current &&
          edgeTransitionRef.current === null &&
          !loadingPreviousRef.current &&
          !loadingNextRef.current &&
          scrollDirectionRef.current === "down" &&
          entries.some((entry) => entry.isIntersecting)
        ) void loadNextWindow();
      },
      { root, rootMargin: "45% 0px", threshold: 0 },
    );
    observer.observe(sentinel);
    return () => {
      nextSentinelVisibleRef.current = false;
      observer.disconnect();
    };
  }, [hasMore, loadNextWindow, readerSurfaceAvailable]);

  useEffect(() => {
    const root = scrollContainerRef.current;
    if (!readerSurfaceAvailable || !root) {
      return undefined;
    }

    let sampleFrame = 0;
    let sampleTimer: number | null = null;
    let persistTimer: number | null = null;
    let lastSampleAt = 0;
    let lastScrollAt = 0;
    let initialGeometryAnchorFrame = 0;

    const captureGeometryAnchor = () => {
      if (root.dataset.readerGeometryOwner === "viewport") return;
      const anchor = captureScrollAnchor(root, ACTIVE_READING_OFFSET);
      if (anchor) {
        geometryAnchorRef.current = {
          anchor,
          intent: scrollIntentSequenceRef.current,
          capturedAt: window.performance.now(),
        };
      }
    };
    const restoreGeometryAnchor = () => {
      // Mounted messages install one scroller-wide pre-paint geometry owner.
      // Do not run the older 650ms restore loop against the same mutation.
      if (root.dataset.readerGeometryOwner === "viewport") return;
      const saved = geometryAnchorRef.current;
      if (
        !saved
        || saved.intent !== scrollIntentSequenceRef.current
        || root.dataset.readerPointerDragging === "true"
        || root.dataset.readerLayoutCompensating === "true"
        || root.dataset.readerSurfaceCompensating === "true"
        || root.dataset.readerGeometryCompensating === "true"
        || root.dataset.readerViewerLocked === "true"
        || navigationInProgressRef.current
        || restoreInProgressRef.current
        || edgeTransitionRef.current !== null
        || Date.now() - lastReaderUserIntentAtRef.current < 120
      ) {
        return;
      }
      const token = ++geometryTransitionRef.current;
      root.dataset.readerGeometryCompensating = "true";
      void restoreScrollAnchor({
        root,
        anchor: saved.anchor,
        tokenIsCurrent: () => (
          geometryTransitionRef.current === token
          && scrollIntentSequenceRef.current === saved.intent
          && !navigationInProgressRef.current
          && !restoreInProgressRef.current
          && edgeTransitionRef.current === null
          && root.dataset.readerPointerDragging !== "true"
          && root.dataset.readerViewerLocked !== "true"
        ),
        minimumMs: 80,
        settleMs: 80,
        timeoutMs: 650,
      }).finally(() => {
        if (geometryTransitionRef.current === token) {
          delete root.dataset.readerGeometryCompensating;
        }
      });
    };

    const runActiveSample = () => {
      sampleFrame = 0;
      lastSampleAt = window.performance.now();
      refreshActiveMessageFromLayout();
    };
    const scheduleActiveSample = (immediate = false) => {
      if (sampleFrame || sampleTimer !== null) return;
      const elapsed = window.performance.now() - lastSampleAt;
      const wait = immediate ? 0 : Math.max(0, 80 - elapsed);
      const queueFrame = () => {
        sampleTimer = null;
        sampleFrame = window.requestAnimationFrame(runActiveSample);
      };
      if (wait > 0) sampleTimer = window.setTimeout(queueFrame, wait);
      else queueFrame();
    };

    const persist = () => {
      if (
        !restoreAttemptedRef.current ||
        restoreInProgressRef.current ||
        navigationInProgressRef.current ||
        edgeTransitionRef.current !== null ||
        root.dataset.readerLayoutCompensating === "true" ||
        root.dataset.readerGeometryCompensating === "true" ||
        root.dataset.readerSurfaceCompensating === "true" ||
        root.dataset.readerViewerLocked === "true" ||
        scrollIntentSequenceRef.current <= lastPersistedIntentRef.current
      ) {
        return;
      }
      const payload = captureReadingPosition(root, messagesRef.current, loadedWindowRef.current.total);
      if (!payload) {
        return;
      }
      const signature = JSON.stringify(payload);
      if (signature === lastSavedSignatureRef.current) {
        return;
      }
      latestStablePositionRef.current = payload;
      const intent = scrollIntentSequenceRef.current;
      void dataSource.saveReadingPosition(conversationId, payload).then(() => {
        if (latestStablePositionRef.current === payload) { lastSavedSignatureRef.current = signature; lastPersistedIntentRef.current = intent; setReadingSaveError(false); }
      }).catch(() => setReadingSaveError(true));
    };
    const persistWhenIdle = () => {
      persistTimer = null;
      const remaining = 1000 - (window.performance.now() - lastScrollAt);
      if (remaining > 0) {
        persistTimer = window.setTimeout(persistWhenIdle, remaining);
        return;
      }
      persist();
    };
    const schedulePersist = () => {
      lastScrollAt = window.performance.now();
      if (persistTimer === null) persistTimer = window.setTimeout(persistWhenIdle, 1000);
    };
    const sendCachedPosition = () => {
      persist();
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === "hidden") sendCachedPosition();
    };
    const onPageHide = () => sendCachedPosition();
    const onScroll = () => {
      const current = root.scrollTop;
      if (root.dataset.readerViewerLocked === "true") {
        pointerScrollTopRef.current = current;
        scheduleActiveSample();
        return;
      }
      const scrollDelta = Math.abs(current - pointerScrollTopRef.current);
      if (scrollDelta > Math.max(1200, root.clientHeight * 1.5)) {
        // Home/End, accessibility tooling and scrollbar track jumps do not
        // necessarily have a preceding pointer event. Rebase virtual message
        // coordinates after a viewport-scale jump without adding layout reads
        // to the ordinary wheel path.
        notifyReaderWindowLayoutChanged();
      }
      if (
        pointerDraggingRef.current
        && scrollDelta > 1
        && root.dataset.readerGeometryCompensating !== "true"
        && root.dataset.readerLayoutCompensating !== "true"
        && root.dataset.readerSurfaceCompensating !== "true"
      ) {
        pointerDragMovedRef.current = true;
        markReaderScrollIntent(current < pointerScrollTopRef.current ? "up" : "down");
      }
      pointerScrollTopRef.current = current;
      if (
        !navigationInProgressRef.current
        && !restoreInProgressRef.current
        && edgeTransitionRef.current === null
        && root.dataset.readerGeometryCompensating !== "true"
        && root.dataset.readerLayoutCompensating !== "true"
        && root.dataset.readerSurfaceCompensating !== "true"
      ) captureGeometryAnchor();
      scheduleActiveSample();
      schedulePersist();
    };
    const onClick = () => scheduleActiveSample(true);
    const onReaderWindowLayout = () => restoreGeometryAnchor();

    pointerScrollTopRef.current = root.scrollTop;
    initialGeometryAnchorFrame = window.requestAnimationFrame(captureGeometryAnchor);
    root.addEventListener("scroll", onScroll, { passive: true });
    root.addEventListener("click", onClick, { passive: true });
    window.addEventListener(READER_WINDOW_LAYOUT_EVENT, onReaderWindowLayout);
    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("pagehide", onPageHide);
    scheduleActiveSample(true);
    return () => {
      if (sampleFrame) window.cancelAnimationFrame(sampleFrame);
      if (sampleTimer !== null) window.clearTimeout(sampleTimer);
      if (persistTimer !== null) window.clearTimeout(persistTimer);
      if (initialGeometryAnchorFrame) window.cancelAnimationFrame(initialGeometryAnchorFrame);
      root.removeEventListener("scroll", onScroll);
      root.removeEventListener("click", onClick);
      window.removeEventListener(READER_WINDOW_LAYOUT_EVENT, onReaderWindowLayout);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("pagehide", onPageHide);
      geometryTransitionRef.current += 1;
      delete root.dataset.readerGeometryCompensating;
    };
  }, [conversationId, dataSource, readerSurfaceAvailable, markReaderScrollIntent, refreshActiveMessageFromLayout]);

  const conversation = conversationQuery.data;
  const loadingProgress = initialPaintReady
    ? 100
    : windowQuery.isSuccess
      ? messages.length > 0 || windowQuery.data?.total === 0 ? 90 : 70
      : conversationQuery.isSuccess
        ? 25
        : 10;
  const activeOrdinal = messages.find(message => message.id === activeMessageId)?.ordinal;
  const currentMessageLabel = `${resolvedLocale === "zh-CN" ? "当前消息" : "Current message"} ${activeOrdinal ?? "—"}/${conversation?.message_count ?? total}`;
  const selectedIds = useMemo(() => Array.from(selectedMessageIds), [selectedMessageIds]);
  const selectedOrderedIds = useMemo(
    () => messages.filter((message) => selectedMessageIds.has(message.id)).map((message) => message.id),
    [messages, selectedMessageIds],
  );
  const activeTocItems = useMemo(
    () => deriveActiveTocItems(messages.find((message) => message.id === activeMessageId)),
    [activeMessageId, messages],
  );
  const activeHeadingId = useMemo(
    () => resolveActiveHeadingId(activeTocItems, activeBlockId),
    [activeBlockId, activeTocItems],
  );
  const tocObserverKey = useMemo(
    () => `${activeMessageId ?? "none"}:${messages.length}`,
    [activeMessageId, messages.length],
  );
  function currentReaderLocation(): { conversationId: string; messageId?: string; blockIndex?: number; characterOffset?: number } {
    const root = scrollContainerRef.current;
    const position = root ? captureReadingPosition(root, messagesRef.current, total) : null;
    const messageId = position?.message_id ?? resolveActiveReadingTarget(root, ACTIVE_READING_OFFSET)?.messageId ?? activeMessageId ?? undefined;
    const activeBlockParts = activeBlockId?.split("-") ?? [];
    const activeBlockIndex = activeBlockParts.length ? numberOrNull(activeBlockParts[activeBlockParts.length - 1]) ?? undefined : undefined;
    const blockIndex = position?.block_index ?? activeBlockIndex;
    const offset =
      messageId && blockIndex !== undefined
        ? estimateCharacterOffsetAtReadingLine(root, messageId, blockIndex, ACTIVE_READING_OFFSET)
        : undefined;
    return { conversationId, messageId, blockIndex, characterOffset: offset };
  }

  function sourceTargetForMessage(message: MessageListItem, blockId?: string | null, characterOffset?: number): SourceEditorTarget {
    const text = message.current_version?.display_text ?? message.current_version?.plain_text ?? "";
    const cursorOffset = sourceOffsetForBlock(text, normalizedMessageBlocks(message), blockId, characterOffset);
    return { message, cursorOffset: Math.min(Array.from(text).length, Math.max(0, cursorOffset)) };
  }

  function openSourceEditor(message?: MessageListItem, requestedBlockId?: string | null) {
    if (!canManageCanonical) return;
    if (sourceEditorTarget && (!message || sourceEditorTarget.message.id === message.id)) {
      document.querySelector<HTMLButtonElement>('[data-source-editor-close="true"]')?.click();
      return;
    }
    const location = currentReaderLocation();
    const nextMessage = message ?? messages.find((item) => item.id === location.messageId) ?? messages.find((item) => item.id === activeMessageId) ?? messages[0];
    if (!nextMessage) return;
    const blockId = requestedBlockId ?? (nextMessage.id === location.messageId && location.blockIndex !== undefined
      ? `block-${nextMessage.id}-${location.blockIndex}`
      : nextMessage.id === activeMessageId ? activeBlockId : null);
    const nextTarget = sourceTargetForMessage(nextMessage, blockId, nextMessage.id === location.messageId ? location.characterOffset : undefined);
    if (sourceEditorTarget && sourceEditorTarget.message.id !== nextMessage.id && sourceEditorDirty) {
      setPendingSourceEditorTarget(nextTarget);
      return;
    }
    if (!sourceEditorTarget) {
      window.dispatchEvent(new Event("chat-reader:reader-layout-will-change"));
      sourceEditorBaseLeftRef.current = readerMainSectionRef.current?.getBoundingClientRect().left ?? 0;
    }
    releaseExportScope(`export:${conversationId}`);
    setSourceEditorTarget(nextTarget);
    setSourceRequestedCursorOffset(nextTarget.cursorOffset);
    setPendingSourceEditorTarget(null);
    setAnnotationsOpen(false);
    setUtilityPanel(null);
    setShowSearch(false);
    setShowShare(false);
    setShowExport(false);
    // The file workspace may remain open beside the source editor.
    setDesktopActionsExpanded(false);
    setMobileActionsExpanded(false);
  }

  const closeSourceEditorForWorkspace = useCallback(async (): Promise<boolean> => {
    if (!sourceEditorTarget) return true;
    if (sourceEditorDirty) {
      const discard = await dialog.confirm({
        title: resolvedLocale === "zh-CN" ? "\u653e\u5f03\u672a\u4fdd\u5b58\u7684 Markdown \u4fee\u6539\uff1f" : "Discard unsaved Markdown changes?",
        description: resolvedLocale === "zh-CN" ? "\u7ee7\u7eed\u5c06\u5173\u95ed\u6e90\u7801\u7f16\u8f91\u5668\u5e76\u653e\u5f03\u672c\u6b21\u4fee\u6539\u3002" : "Continuing closes the source editor and discards this edit.",
        confirmLabel: resolvedLocale === "zh-CN" ? "\u653e\u5f03\u5e76\u7ee7\u7eed" : "Discard and continue",
        danger: true,
      });
      if (!discard) return false;
    }
    window.dispatchEvent(new Event("chat-reader:reader-layout-will-change"));
    sourceEditorBaseLeftRef.current = null;
    setSourceEditorTarget(null);
    setPendingSourceEditorTarget(null);
    setSourceEditorDirty(false);
    window.requestAnimationFrame(() => window.dispatchEvent(new Event("chat-reader:reader-layout-did-change")));
    return true;
  }, [dialog, resolvedLocale, sourceEditorDirty, sourceEditorTarget]);

  const sourceEditorOpen = Boolean(sourceEditorTarget);
  useEffect(() => {
    if (!sourceEditorOpen) return undefined;
    let secondFrame = 0;
    const firstFrame = window.requestAnimationFrame(() => {
      secondFrame = window.requestAnimationFrame(() => {
        window.dispatchEvent(new Event("chat-reader:reader-layout-did-change"));
      });
    });
    return () => {
      window.cancelAnimationFrame(firstFrame);
      if (secondFrame) window.cancelAnimationFrame(secondFrame);
    };
  }, [sourceEditorOpen]);

  async function applySourceMessageChange(nextMessage: MessageListItem) {
    const anchor = captureScrollAnchor(scrollContainerRef.current, ACTIVE_READING_OFFSET);
    await applyMessageChange(nextMessage);
    await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
    await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
    if (anchor) compensateScrollAnchorFrame(scrollContainerRef.current, anchor);
  }

  useEffect(() => {
    if (
      !sourceEditorTarget ||
      !activeMessageId ||
      !userScrollIntentRef.current ||
      Date.now() - lastReaderUserIntentAtRef.current > 1500 ||
      navigationInProgressRef.current ||
      restoreInProgressRef.current ||
      edgeTransitionRef.current !== null
    ) return;
    const activeMessage = messages.find((message) => message.id === activeMessageId);
    if (!activeMessage) return;
    const blockIndex = activeBlockId ? parseBlockTargetId(activeBlockId)?.blockIndex : undefined;
    const characterOffset = blockIndex === undefined
      ? undefined
      : estimateCharacterOffsetAtReadingLine(scrollContainerRef.current, activeMessage.id, blockIndex, ACTIVE_READING_OFFSET);
    const nextTarget = sourceTargetForMessage(activeMessage, activeBlockId, characterOffset);
    if (activeMessage.id === sourceEditorTarget.message.id) {
      if (sourceFollowOffsetRef.current !== null && Math.abs(sourceFollowOffsetRef.current - nextTarget.cursorOffset) < 24) return;
      sourceFollowOffsetRef.current = nextTarget.cursorOffset;
      if (sourceFollowFrameRef.current !== null) window.cancelAnimationFrame(sourceFollowFrameRef.current);
      sourceFollowFrameRef.current = window.requestAnimationFrame(() => {
        sourceFollowFrameRef.current = null;
        window.dispatchEvent(new CustomEvent("chat-reader:source-editor-locate", {
          detail: { messageId: activeMessage.id, cursorOffset: nextTarget.cursorOffset },
        }));
      });
      return;
    }
    if (sourceEditorDirty) {
      setPendingSourceEditorTarget(nextTarget);
      return;
    }
    setSourceEditorTarget(nextTarget);
    setSourceRequestedCursorOffset(nextTarget.cursorOffset);
    setPendingSourceEditorTarget(null);
  }, [activeBlockId, activeMessageId, messages, sourceEditorDirty, sourceEditorTarget]);

  useEffect(() => {
    if (sourceEditorDirty || !pendingSourceEditorTarget) return;
    setSourceEditorTarget(pendingSourceEditorTarget);
    setSourceRequestedCursorOffset(pendingSourceEditorTarget.cursorOffset);
    setPendingSourceEditorTarget(null);
  }, [pendingSourceEditorTarget, sourceEditorDirty]);

  useEffect(() => {
    const shell = readerMainSectionRef.current;
    if (!shell) return undefined;
    let resizeAnchor: ReturnType<typeof captureScrollAnchor> = null;
    let compensationFrame = 0;
    const applyOffset = (panelWidth?: number) => {
      if (!sourceEditorTarget || focusMode || window.innerWidth < 1024) {
        shell.style.removeProperty("margin-left");
        return;
      }
      const width = panelWidth ?? document.querySelector<HTMLElement>("[data-testid='floating-source-workspace']")?.getBoundingClientRect().width ?? Math.min(720, Math.max(560, window.innerWidth * 0.32));
      const baseLeft = sourceEditorBaseLeftRef.current ?? shell.getBoundingClientRect().left;
      shell.style.marginLeft = `${Math.max(0, width - baseLeft)}px`;
    };
    const compensateResize = () => {
      if (resizeAnchor) compensateScrollAnchorFrame(scrollContainerRef.current, resizeAnchor);
    };
    const onResizeStart = () => {
      resizeAnchor = captureScrollAnchor(scrollContainerRef.current, ACTIVE_READING_OFFSET);
    };
    const onWidth = (event: Event) => {
      applyOffset(Number((event as CustomEvent<number>).detail));
      compensateResize();
    };
    const onWidthCommitted = (event: Event) => {
      applyOffset(Number((event as CustomEvent<number>).detail));
      compensateResize();
      window.cancelAnimationFrame(compensationFrame);
      compensationFrame = window.requestAnimationFrame(() => {
        compensateResize();
        resizeAnchor = null;
      });
    };
    const onSidebar = () => applyOffset();
    window.addEventListener("chat-reader:source-editor-resize-start", onResizeStart);
    window.addEventListener("chat-reader:source-editor-width-change", onWidth);
    window.addEventListener("chat-reader:source-editor-width-committed", onWidthCommitted);
    window.addEventListener("chat-reader:reader-sidebar-layout-change", onSidebar);
    const frame = window.requestAnimationFrame(() => applyOffset());
    return () => {
      window.cancelAnimationFrame(frame);
      window.cancelAnimationFrame(compensationFrame);
      window.removeEventListener("chat-reader:source-editor-resize-start", onResizeStart);
      window.removeEventListener("chat-reader:source-editor-width-change", onWidth);
      window.removeEventListener("chat-reader:source-editor-width-committed", onWidthCommitted);
      window.removeEventListener("chat-reader:reader-sidebar-layout-change", onSidebar);
      shell.style.removeProperty("margin-left");
    };
  }, [focusMode, sourceEditorTarget]);

  async function reloadReaderWindowPreservingPosition({
    removedMessageIds = [],
    changedMessageIds = [],
    preferredAnchorMessageId,
  }: {
    removedMessageIds?: string[];
    changedMessageIds?: string[];
    preferredAnchorMessageId?: string;
  } = {}) {
    // A target URL navigation may still be settling when a mutation is
    // submitted. Cancel it before replacing the window so its late restore
    // pass cannot overwrite the mutation anchor or jump to a deleted message.
    navigationTokenRef.current += 1;
    navigationInProgressRef.current = false;
    readingRestoreTokenRef.current += 1;
    restoreInProgressRef.current = false;
    setPendingTargetMessageId(null);
    setNavigationStatus("idle");
    const root = scrollContainerRef.current;
    const current = loadedWindowRef.current;
    const removedIds = new Set(removedMessageIds);
    const unstableIds = new Set([...removedMessageIds, ...changedMessageIds]);
    const initialAnchor = captureMutationScrollAnchor(
      root,
      current,
      removedIds,
      unstableIds,
      preferredAnchorMessageId,
    );
    const initialAnchorMessageId = initialAnchor ? messageIdForScrollAnchor(initialAnchor) : null;
    const requestAnchorMessageId = initialAnchorMessageId
      ?? preferredAnchorMessageId
      ?? current.items.find((message) => !removedIds.has(message.id))?.id;

    const [page, nextConversation] = await Promise.all([
      loadCompleteTurnWindowWithAnchorFallback(dataSource, conversationId, requestAnchorMessageId),
      dataSource.getConversation(conversationId).catch(() => null),
    ]);

    // The request does not replace the DOM while it is in flight. If the user
    // scrolls during that time, prefer their latest visible anchor when the
    // refreshed window still contains it.
    const latestCurrent = loadedWindowRef.current;
    const latestAnchor = captureMutationScrollAnchor(
      root,
      latestCurrent,
      removedIds,
      unstableIds,
      preferredAnchorMessageId,
    );
    const latestAnchorMessageId = latestAnchor ? messageIdForScrollAnchor(latestAnchor) : null;
    const pageIds = new Set(page.items.map((message) => message.id));
    const anchor = latestAnchorMessageId && pageIds.has(latestAnchorMessageId)
      ? latestAnchor
      : initialAnchorMessageId && pageIds.has(initialAnchorMessageId)
        ? initialAnchor
        : null;
    const anchorMessageId = anchor ? messageIdForScrollAnchor(anchor) : null;
    const generation = windowGenerationRef.current + 1;
    windowGenerationRef.current = generation;
    const transitionIsCurrent = () => loadedWindowRef.current.generation === generation;
    const anchorLease = anchor ? await acquireScrollAnchorLease(anchor, () => true) : null;

    if (nextConversation) {
      queryClient.setQueryData<ConversationDetail>(
        ["conversation", dataSource.mode, conversationId],
        nextConversation,
      );
    }
    const nextWindow = replaceLoadedWindow(page, generation);
    syncTurnAnchorRefs(nextWindow, previousTurnAnchorRef, nextTurnAnchorRef);
    applyLoadedWindow(nextWindow);
    if (anchorMessageId) await waitForMountedMessage(anchorMessageId, transitionIsCurrent);
    notifyReaderWindowLayoutChanged();
    if (root && anchor) {
      await restoreScrollAnchor({
        root,
        anchor,
        tokenIsCurrent: transitionIsCurrent,
      });
    }
    anchorLease?.release();
    void queryClient.invalidateQueries({ queryKey: ["toc", readerSourceKey, conversationId] });
    void queryClient.invalidateQueries({ queryKey: ["conversations"] });
    void queryClient.invalidateQueries({ queryKey: ["projects"] });
  }

  async function applyMessageChange(nextMessage?: MessageListItem, conversationRevision?: number) {
    if (!nextMessage) {
      await reloadReaderWindowPreservingPosition();
      return;
    }
    if (conversationRevision !== undefined) applyConversationRevision(conversationRevision);
    const replace = (item: MessageListItem) => item.id === nextMessage.id ? nextMessage : item;
    const current = loadedWindowRef.current;
    const nextWindow: LoadedMessageWindow = {
      ...current,
      items: current.items.map(replace),
      turns: current.turns.map((turn) => turn.items.some((item) => item.id === nextMessage.id)
        ? { ...turn, items: turn.items.map(replace) }
        : turn),
    };
    loadedWindowRef.current = nextWindow;
    setLoadedWindow(nextWindow);
    notifyReaderMessageLayoutChanged(nextMessage.id);
    void queryClient.invalidateQueries({ queryKey: ["toc", readerSourceKey, conversationId] });
    invalidateReaderSearch(queryClient, { conversationId, mode: dataSource.mode });
  }

  function applyConversationRevision(revision: number) {
    queryClient.setQueryData<ConversationDetail>(["conversation", dataSource.mode, conversationId], (current) => (
      current ? { ...current, offline_revision: Math.max(current.offline_revision, revision) } : current
    ));
  }

  async function organizeReaderMessages() {
    if (organizationFlight.current) return;
    organizationFlight.current = true;
    setOrganizing(true);
    setMutationNotice(null);
    const zh = resolvedLocale === "zh-CN";
    const notify = (message: string, tone: "success" | "error" = "success", review = false) =>
      setMutationNotice({ conversationId, message, error: tone === "error", review });
    let stage: "preview" | "submit" | "reload" = "preview";
    try {
      if (!(await closeSourceEditorForWorkspace())) return;
      const plan = await previewOrganization(conversationId);
      const scopeNote = plan.protected_boundaries
        ? (zh ? " 单独分享的消息保留原分享范围。" : " Individually shared messages keep their sharing boundaries.") : "";
      if (!plan.groups) {
        notify((zh ? "没有可合并的相邻同角色消息。" : "There are no adjacent messages to combine.") + scopeNote);
        return;
      }
      const count = plan.groups + plan.absorbed;
      if (plan.merge_message_limit && count > plan.merge_message_limit) {
        notify(zh
          ? `本次需合并 ${count} 条消息，上限为 ${plan.merge_message_limit} 条。请联系管理员调整合并上限。`
          : `Organizing would merge ${count} messages. Your limit is ${plan.merge_message_limit}. Ask an administrator to raise it.`, "error");
        return;
      }
      if (!(await dialog.confirm({
        title: zh ? "整理这条对话？" : "Organize this conversation?",
        description: (zh ? `将合并 ${plan.groups} 组相邻同角色消息，整理后减少 ${plan.absorbed} 条。历史版本和附件会保留。`
          : `Combine ${plan.groups} same-role groups into ${plan.absorbed} fewer messages. Versions and attachments are retained.`) + scopeNote,
        confirmLabel: zh ? "整理对话" : "Organize",
      }))) return;
      stage = "submit";
      const result = await organizeConversation(conversationId, plan.edition);
      stage = "reload";
      applyConversationRevision(result.conversation_revision);
      const replacements = result.replacements;
      setSelectedMessageIds(current => new Set([...current].map(id => replacements[id] ?? id)));
      await reloadReaderWindowPreservingPosition({
        removedMessageIds: Object.keys(replacements),
        ...(result.survivor_message_id ? { changedMessageIds: [result.survivor_message_id] }
          : { changedMessageIds: [...new Set(Object.values(replacements))] }),
        preferredAnchorMessageId: activeMessageId ? replacements[activeMessageId] ?? activeMessageId : undefined,
      });
      invalidateReaderSearch(queryClient, { conversationId, mode: dataSource.mode });
      notify(zh ? `已整理 ${result.groups} 组消息。` : `Organized ${result.groups} message ${result.groups === 1 ? "group" : "groups"}.`);
    } catch (error) {
      if (stage === "reload") {
        notify(zh ? "已整理对话，但页面更新失败。请刷新查看。" : "Organized the conversation. Refresh to see the changes.", "error");
        return;
      }
      if (error instanceof ApiRequestError && [401, 403, 404].includes(error.status)) {
        notify(readerMutationError(error, zh, "merge"), "error");
        return;
      }
      if (stage === "preview") {
        notify(zh ? "整理预览加载失败，对话未改动。" : "Could not load the preview. Nothing was modified.", "error", true);
        return;
      }
      if (error instanceof ApiRequestError && error.code === "MERGE_MESSAGE_LIMIT") {
        notify(zh ? "合并上限已更改，对话未改动。"
          : "The merge limit changed. Nothing was modified.", "error", true);
        return;
      }
      const changed = error instanceof ApiRequestError && error.status === 409;
      notify(changed ? (zh ? "对话已更改，请核对最新内容。" : "The conversation changed. Check the updated content.")
        : (zh ? "未能确认整理结果，请重新查看这条对话。" : "The result could not be confirmed. Reopen this conversation."), "error", changed);
    } finally {
      organizationFlight.current = false;
      setOrganizing(false);
    }
  }

  async function deleteReaderMessage(message: MessageListItem) {
    if (!(await dialog.confirm({
      title: resolvedLocale === "zh-CN" ? "删除这条消息？" : "Delete this message?",
      description: resolvedLocale === "zh-CN" ? "消息会从当前阅读视图隐藏，可在短时间内撤销。历史版本和附件不会立即物理删除。" : "The message will be hidden from the reader. Its history and attachments are retained.",
      confirmLabel: resolvedLocale === "zh-CN" ? "删除消息" : "Delete message",
      danger: true,
    }))) return;
    setMutationNotice(null);
    let committed = false;
    try {
      const result = await deleteMessage(message.id, conversation?.offline_revision);
      committed = true;
      applyConversationRevision(result.conversation_revision);
      setDeletedMessage({ message, conversationRevision: result.conversation_revision, status: "deleted" });
      window.setTimeout(() => setDeletedMessage((current) => current?.message.id === message.id && current.status === "deleted" ? null : current), 8000);
      await reloadReaderWindowPreservingPosition({ removedMessageIds: [message.id] });
      invalidateReaderSearch(queryClient, { conversationId, mode: dataSource.mode });
    } catch (error) {
      const zh = resolvedLocale === "zh-CN";
      setMutationNotice({ conversationId, error: true, message: committed
        ? (zh ? "已删除消息，但页面更新失败。请刷新查看。" : "Message deleted. Refresh to see the changes.")
        : readerMutationError(error, zh, "delete") });
    }
  }

  async function restoreReaderMessage() {
    if (!deletedMessage || deletedMessage.status === "restoring") return;
    const message = deletedMessage.message;
    setDeletedMessage((current) => current ? { ...current, status: "restoring", error: undefined } : current);
    setMutationNotice(null);
    let restored = false;
    try {
      const result = await restoreDeletedMessage(message.id, deletedMessage.conversationRevision);
      restored = true;
      applyConversationRevision(result.conversation_revision);
      setDeletedMessage(null);
      await reloadReaderWindowPreservingPosition({ preferredAnchorMessageId: message.id });
      invalidateReaderSearch(queryClient, { conversationId, mode: dataSource.mode });
    } catch {
      if (restored) {
        setMutationNotice({ conversationId, error: true, message: resolvedLocale === "zh-CN"
          ? "消息已恢复，但页面更新失败。请刷新查看。" : "Message restored. Refresh to see the changes." });
        return;
      }
      const messageText = resolvedLocale === "zh-CN"
        ? "\u64a4\u9500\u5931\u8d25\uff0c\u6d88\u606f\u5c1a\u672a\u6062\u590d\u3002"
        : "Undo failed. The message has not been restored.";
      setDeletedMessage((current) => current ? { ...current, status: "restore_failed", error: messageText } : current);
    }
  }

  function readerMutationError(cause: unknown, zh: boolean, action: "merge" | "delete"): string {
    if (cause instanceof ApiRequestError) {
      if (cause.status === 401) return zh ? "登录已过期，请重新登录后继续。" : "Your session expired. Sign in again to continue.";
      if (cause.status === 403) return zh ? "当前权限不允许此操作。" : "Your current permissions do not allow this action.";
      if (cause.status === 404) return zh
        ? (action === "merge" ? "所选消息已不存在，请刷新 Reader 后重新选择。" : "这条消息已不存在，请刷新 Reader 后重试。")
        : (action === "merge" ? "One or more selected messages are no longer available. Refresh the Reader and select again." : "This message is no longer available. Refresh the Reader and retry.");
      if (cause.status === 409) return zh
        ? "对话已在别处更新，请刷新 Reader 后再操作。"
        : "The conversation changed elsewhere. Refresh the Reader before trying again.";
      if (cause.status === 413 || cause.status === 422) return zh
        ? (action === "merge" ? "所选消息不满足合并条件，请刷新后重新选择相邻消息。" : "当前消息无法删除，请刷新 Reader 后重试。")
        : (action === "merge" ? "The selected messages cannot be merged. Refresh and select adjacent messages again." : "This message cannot be deleted. Refresh the Reader and retry.");
      if (cause.status === 429) return zh ? "操作过于频繁，请稍后重试。" : "Too many requests. Try again shortly.";
    }
    return zh
      ? (action === "merge"
        ? "合并结果尚未确认。请先刷新 Reader 检查消息，再决定是否重试。"
        : "删除结果尚未确认。请先刷新 Reader 检查消息状态，再决定是否重试。")
      : (action === "merge"
        ? "The merge result is not confirmed. Refresh the Reader to check the messages before retrying."
        : "The delete result is not confirmed. Refresh the Reader to check the message before retrying.");
  }

  const openUtilityPanel = useCallback(async (panel: Exclude<ReaderUtilityPanel, null | "navigation">) => {
    if (document.activeElement instanceof HTMLElement) {
      desktopUtilityOpenerRef.current = document.activeElement;
      desktopUtilityPanelRef.current = panel === "files" ? null : panel;
    }
    const alreadyOpen = panel === "search" ? showSearch : panel === "share" ? showShare : panel === "export" ? showExport : panel === "tags" ? showTags : panel === "updates" ? showUpdates : showFiles;
    if (alreadyOpen) {
      releaseExportScope(`export:${conversationId}`);
      setShowSearch(false);
      setShowShare(false);
      setShowExport(false);
      setShowTags(false);
      setShowUpdates(false);
      setShowFiles(false);
      setUtilityPanel(null);
      return;
    }
    if (panel !== "files" && !(await closeSourceEditorForWorkspace())) return;
    if (panel !== "export") releaseExportScope(`export:${conversationId}`);
    setDesktopActionsExpanded(false);
    setMobileActionsExpanded(false);
    if (panel !== "files") setAnnotationsOpen(false);
    if (window.innerWidth < 768) {
      setShowShare(false);
      setShowExport(false);
      setShowSearch(false);
      setShowFiles(false);
      setShowTags(false);
      setShowUpdates(false);
      setUtilityPanel(panel);
      return;
    }
    setUtilityPanel(null);
    setShowShare(panel === "share");
    setShowExport(panel === "export");
    setShowSearch(panel === "search");
    setShowFiles(panel === "files");
    setShowTags(panel === "tags");
    setShowUpdates(panel === "updates");
  }, [conversationId, closeSourceEditorForWorkspace, setUtilityPanel, showExport, showFiles, showSearch, showShare, showTags, showUpdates]);

  const refreshAttachmentReferences = useCallback(async () => {
    setNavigationStatus("idle");
    await queryClient.invalidateQueries({ queryKey: ["conversation-attachments", conversationId] });
    await openUtilityPanel("files");
  }, [conversationId, openUtilityPanel, queryClient]);

  const closeDesktopUtilityPanels = useCallback(() => {
    releaseExportScope(`export:${conversationId}`);
    setShowShare(false);
    setShowExport(false);
    setShowSearch(false);
    setShowFiles(false);
    setShowTags(false);
    setShowUpdates(false);
  }, [conversationId]);

  const restoreDesktopUtilityFocus = useCallback(() => {
    // A search -> Files handoff owns focus; the retiring search drawer must
    // not restore its header opener over the newly focused destination row.
    const searchFile = document.querySelector<HTMLElement>("[data-search-target='true'][data-attachment-id]");
    if (searchFile?.getClientRects().length && !searchFile.closest("[aria-hidden='true'],[inert]")) return searchFile;
    const opener = desktopUtilityOpenerRef.current;
    // Header actions are retained while their rail closes, but are then inside
    // an aria-hidden container. Do not restore focus into that hidden subtree.
    if (opener?.isConnected && opener.getClientRects().length && !opener.closest("[aria-hidden='true'],[inert]")) return opener;
    const panel = desktopUtilityPanelRef.current;
    const replacement = panel
      ? readerMainSectionRef.current?.querySelector<HTMLElement>(`[data-reader-header-action="${panel}"]`)
      : null;
    return replacement?.isConnected && replacement.getClientRects().length && !replacement.closest("[aria-hidden='true'],[inert]")
      ? replacement
      : Array.from(readerMainSectionRef.current?.querySelectorAll<HTMLElement>("[data-reader-more-actions='true']") ?? []).find(node => node.getClientRects().length) ?? null;
  }, []);

  const restoreMobileUtilityFocus = useCallback(() => {
    const opener = desktopUtilityOpenerRef.current;
    return opener?.isConnected && opener.getClientRects().length && !opener.closest("[aria-hidden='true'],[inert]")
      ? opener : Array.from(readerMainSectionRef.current?.querySelectorAll<HTMLElement>("[data-reader-more-actions='true']") ?? []).find(node => node.getClientRects().length) ?? null;
  }, []);

  const closeMobileSearch = useCallback(() => {
    setUtilityPanel(null);
    clearSearchNavigation();
    (restoreMobileUtilityFocus() ?? scrollContainerRef.current)?.focus({ preventScroll: true });
  }, [clearSearchNavigation, restoreMobileUtilityFocus, setUtilityPanel]);

  const restoreNavigationFocus = useCallback(() => {
    const opener = navigationOpenerRef.current;
    if (opener?.isConnected && !opener.closest("[aria-hidden='true']")) return opener;
    return document.querySelector<HTMLElement>("[data-reader-navigation-trigger='true']")
      ?? document.querySelector<HTMLElement>("[data-reader-mobile-more-actions='true']");
  }, []);

  const setAnnotationsOpenPreservingAnchor = useCallback((nextOpen: boolean) => {
    if (nextOpen === annotationsOpen) return;
    const token = annotationTransitionRef.current + 1;
    annotationTransitionRef.current = token;
    const root = scrollContainerRef.current;
    const anchor = captureScrollAnchor(root, ACTIVE_READING_OFFSET);
    if (!root || !anchor) {
      setAnnotationsOpen(nextOpen);
      return;
    }

    root.dataset.readerSurfaceCompensating = "true";
    if (annotationCompensationFrameRef.current !== null) {
      window.cancelAnimationFrame(annotationCompensationFrameRef.current);
    }
    void annotationBlockLeaseRef.current?.then((lease) => lease?.release());
    const blockTarget = parseBlockTargetId(anchor.targetId);
    const blockLease = blockTarget
      ? acquireReaderBlockLease(
          blockTarget.messageId,
          blockTarget.blockIndex,
          () => annotationTransitionRef.current === token,
          900,
        )
      : null;
    annotationBlockLeaseRef.current = blockLease;

    const compensate = () => {
      if (annotationTransitionRef.current !== token) return;
      compensateScrollAnchorFrame(scrollContainerRef.current, anchor);
      annotationCompensationFrameRef.current = window.requestAnimationFrame(compensate);
    };
    annotationCompensationFrameRef.current = window.requestAnimationFrame(compensate);
    setAnnotationsOpen(nextOpen);

    window.requestAnimationFrame(() => {
      void settlePreferenceLayoutAnchor({
        root: scrollContainerRef.current,
        anchor,
        tokenIsCurrent: () => annotationTransitionRef.current === token,
      }).finally(() => {
        void blockLease?.then((lease) => lease?.release());
        if (annotationTransitionRef.current !== token) return;
        annotationBlockLeaseRef.current = null;
        if (annotationCompensationFrameRef.current !== null) {
          window.cancelAnimationFrame(annotationCompensationFrameRef.current);
          annotationCompensationFrameRef.current = null;
        }
        delete scrollContainerRef.current?.dataset.readerSurfaceCompensating;
      });
    });
  }, [annotationsOpen]);

  const openAnnotationsWorkspace = useCallback(async () => {
    if (annotationsOpen) {
      setAnnotationsOpenPreservingAnchor(false);
      return;
    }
    if (!(await closeSourceEditorForWorkspace())) return;
    if (document.activeElement instanceof HTMLElement) desktopUtilityOpenerRef.current = document.activeElement;
    setUtilityPanel(null);
    setShowShare(false);
    setShowExport(false);
    setShowSearch(false);
    releaseExportScope(`export:${conversationId}`);
    setAnnotationsOpenPreservingAnchor(true);
  }, [conversationId, annotationsOpen, closeSourceEditorForWorkspace, setAnnotationsOpenPreservingAnchor, setUtilityPanel]);

  const openSplitWorkspace = useCallback(async () => {
    if (!(await closeSourceEditorForWorkspace())) return;
    setSplitWorkspaceOpen(true);
  }, [closeSourceEditorForWorkspace]);

  useEffect(() => () => {
    annotationTransitionRef.current += 1;
    void annotationBlockLeaseRef.current?.then((lease) => lease?.release());
    if (annotationCompensationFrameRef.current !== null) {
      window.cancelAnimationFrame(annotationCompensationFrameRef.current);
    }
    delete scrollContainerRef.current?.dataset.readerSurfaceCompensating;
  }, []);

  const toggleFocusMode = useCallback(async () => {
    if (!(await closeSourceEditorForWorkspace())) return;
    focusAnchorRef.current = captureScrollAnchor(scrollContainerRef.current, ACTIVE_READING_OFFSET);
    restoreAttemptedRef.current = true;
    navigationTokenRef.current += 1;
    readingRestoreTokenRef.current += 1;
    navigationInProgressRef.current = false;
    restoreInProgressRef.current = false;
    setFocusMode((value) => !value);
  }, [closeSourceEditorForWorkspace]);

  useEffect(() => {
    const openSearch = () => { void openUtilityPanel("search"); };
    window.addEventListener("chat-reader:open-reader-search", openSearch);
    return () => window.removeEventListener("chat-reader:open-reader-search", openSearch);
  }, [openUtilityPanel]);

  useEffect(() => {
    const openContinuation = (event: Event) => {
      if (!canManageCanonical || dataSource.mode !== "remote"
        || (event as CustomEvent<{ conversationId?: string }>).detail?.conversationId !== conversationId) return;
      // A task link into this already-mounted Reader need not navigate/rebase it.
      event.preventDefault();
      const access = authenticationGeneration();
      void closeSourceEditorForWorkspace().then(allowed => {
        if (allowed && authenticationGeneration() === access) {
          setContinuationGuideRequested(false); setContinuationOpen(true);
        }
      });
    };
    window.addEventListener("chat-reader:open-continuation", openContinuation);
    return () => window.removeEventListener("chat-reader:open-continuation", openContinuation);
  }, [canManageCanonical, closeSourceEditorForWorkspace, conversationId, dataSource.mode]);

  useEffect(() => {
    const closeTopSurface = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
      if (utilityPanel === "search") { closeMobileSearch(); event.preventDefault(); return; }
      if (utilityPanel !== null) { if (utilityPanel === "export") releaseExportScope(`export:${conversationId}`); setUtilityPanel(null); event.preventDefault(); return; }
      if (showShare || showExport || showSearch || showTags || showUpdates) { closeDesktopUtilityPanels(); event.preventDefault(); return; }
      if (showFiles) { setShowFiles(false); event.preventDefault(); return; }
      if (mobileActionsExpanded || desktopActionsExpanded) { setMobileActionsExpanded(false); setDesktopActionsExpanded(false); event.preventDefault(); }
    };
    window.addEventListener("keydown", closeTopSurface);
    return () => window.removeEventListener("keydown", closeTopSurface);
  }, [closeDesktopUtilityPanels, closeMobileSearch, conversationId, desktopActionsExpanded, mobileActionsExpanded, setUtilityPanel, showExport, showFiles, showSearch, showShare, showTags, showUpdates, utilityPanel]);

  async function openNavigation(tab: "dialogue" | "sections", opener?: HTMLElement | null) {
    if (!(await closeSourceEditorForWorkspace())) return;
    if (opener) navigationOpenerRef.current = opener;
    setNavigationTab(tab);
    setMobileNavigation({ pending: false, error: null });
    setDesktopActionsExpanded(false);
    setMobileActionsExpanded(false);
    setUtilityPanel("navigation");
    const anchorMessageId = activeMessageId ?? undefined;
    void queryClient.prefetchQuery({
      queryKey: ["conversation-index", readerSourceKey, conversationId, anchorMessageId ?? "start"],
      queryFn: () => dataSource.getDialogueIndex(conversationId, { anchorMessageId, limit: 80 }),
      staleTime: 60_000,
      ...(readerQueryNetworkMode ? { networkMode: readerQueryNetworkMode } : {}),
    });
    if (anchorMessageId) {
      void queryClient.prefetchInfiniteQuery({
        queryKey: ["toc", readerSourceKey, conversationId, anchorMessageId, "pages"],
        initialPageParam: 0,
        queryFn: ({ pageParam }) => dataSource.getToc(conversationId, { messageId: anchorMessageId, offset: pageParam, limit: 200 }),
        getNextPageParam: (lastPage: TocResponse) => lastPage.has_more ? lastPage.offset + lastPage.limit : undefined,
        staleTime: 30_000,
        ...(readerQueryNetworkMode ? { networkMode: readerQueryNetworkMode } : {}),
      });
    }
  }

  function insertConversationAttachment(attachment: AttachmentRead, placement: "inline" | "after_message") {
    const mime = attachment.detected_mime_type ?? attachment.asset_object?.detected_mime_type ?? attachment.declared_mime_type ?? "application/octet-stream";
    setPendingSourceAttachment({
      referenceUri: `cr-asset://${attachment.id}`,
      displayName: attachment.display_name,
      image: mime.startsWith("image/"),
      placement,
    });
    setUtilityPanel(null);
    if (!sourceEditorTarget) openSourceEditor();
  }

  function pruneMessageState(retainedIds: string[]) {
    const retained = new Set(retainedIds);
    setSelectedMessageIds((current) => {
      const next = new Set(Array.from(current).filter((messageId) => retained.has(messageId)));
      return next.size === current.size ? current : next;
    });
  }

  function ownsReaderReadRecovery(owner = recentOwner) {
    return owner.active && recentOwnerRef.current === owner && owner.epoch === authenticationGeneration();
  }

  function ownsInitialWindowReadRecovery(scope = initialWindowReadScope) {
    return initialWindowReadScopeRef.current === scope && ownsReaderReadRecovery(scope.visit);
  }

  async function retryInitialWindowRead() {
    if (isOffline || !ownsInitialWindowReadRecovery() || initialWindowAppliedRef.current
      || loadedWindowRef.current.items.length > 0 || navigationInProgressRef.current) return;
    const state = queryClient.getQueryState(["reader-turn-window", dataSource.mode, conversationId, initialAnchorMessageId]);
    if (state?.status !== "error" || state.fetchStatus !== "idle") return;
    const trigger = initialWindowRetryButtonRef.current;
    if (trigger && document.activeElement === trigger) {
      initialWindowRetryFocusRef.current = { scope: initialWindowReadScope, trigger, navigationToken: navigationTokenRef.current };
    }
    // Keep the original complete-turn key/anchor and the existing apply-once guard.
    // An accepted target window must not be replaced by this initial read's result.
    await windowQuery.refetch({ cancelRefetch: false }).catch(() => undefined);
  }

  async function retryConversationRead() {
    if (!ownsReaderReadRecovery() || queryClient.getQueryState(["conversation", dataSource.mode, conversationId])?.fetchStatus === "fetching") return;
    const trigger = readRetryButtonRef.current;
    if (trigger && document.activeElement === trigger) readRetryFocusRef.current = { owner: recentOwner, trigger };
    // Refetch only this read, joining rather than restarting an in-flight GET.
    // Its normal dependent initial reads can resume; no visit or write is replayed.
    await conversationQuery.refetch({ cancelRefetch: false }).catch(() => undefined);
  }

  const initialWindowRetryControl = <button ref={initialWindowRetryButtonRef} type="button" data-reader-initial-read-retry="true"
    onClick={() => void retryInitialWindowRead()} disabled={windowQuery.fetchStatus !== "idle" || navigationStatus === "loading"}
    className="btn-secondary min-h-11 px-3 disabled:opacity-60">{resolvedLocale === "zh-CN" ? "重试读取正文" : "Retry messages"}</button>;
  const retryConversationControl = <button ref={readRetryButtonRef} type="button" data-reader-read-retry="true"
    onClick={() => void retryConversationRead()} disabled={conversationQuery.isFetching}
    className="btn-secondary min-h-11 shrink-0 px-3 disabled:opacity-60">{resolvedLocale === "zh-CN" ? "重试读取对话" : "Retry conversation"}</button>;
  const conversationReadNotice = conversationQuery.isError && retainReaderOnReadError ? (
    <div role="alert" aria-busy={conversationQuery.isFetching} data-reader-read-recovery="true"
      className="absolute inset-x-3 bottom-3 z-40 mx-auto flex max-w-lg flex-wrap items-center gap-3 rounded-lg border border-ui bg-raised p-3 text-sm text-secondary">
      <span className="min-w-0 flex-1">{resolvedLocale === "zh-CN" ? "对话更新失败，仍显示上次读取的内容。" : "Could not update the conversation. Previously loaded content is shown."}</span>
      {retryConversationControl}
    </div>
  ) : null;

  if (conversationQuery.isLoading) {
    return <ReaderLoadingShell progress={loadingProgress} embedded={libraryMode} />;
  }

  if (conversationQuery.isError && !retainReaderOnReadError) {
    if (mergedIntoConversationId) {
      const zh = resolvedLocale === "zh-CN";
      return <ReaderState
        title={zh ? "此对话已合并" : "This conversation was merged"}
        detail={zh ? "原对话已合并到另一个对话，正文和阅读位置已保留。" : "This conversation was merged into another conversation. Your reader context was preserved."}
        action={<button type="button" className="rounded-lg border border-ui bg-surface px-3 py-2 text-sm font-medium text-primary hover:bg-subtle" onClick={() => router.push(`/conversations/${mergedIntoConversationId}`)}>{zh ? "打开合并后的对话" : "Open merged conversation"}</button>}
      />;
    }
    return <ReaderState title={t("conversationUnavailable")}
      detail={isOffline
        ? (resolvedLocale === "zh-CN"
          ? "无法读取此离线对话，请回到资料库确认离线副本后重新打开。"
          : "This offline conversation could not be opened. Check its offline copy, then reopen it.")
        : conversationReadUnavailable
          ? (resolvedLocale === "zh-CN" ? "当前账户无法访问此对话，请恢复访问后重试。" : "This conversation is unavailable for your account. Restore access, then retry.")
          : (resolvedLocale === "zh-CN" ? "暂时无法读取对话，请重试。" : "Could not read this conversation. Try again.")}
      action={isOffline ? undefined : retryConversationControl} />;
  }

  if (!conversation) {
    return <ReaderState title={t("conversationUnavailable")} detail={t("noConversationPayload")} />;
  }

  const navigateSearchQueue = (index: number) => {
    const href = searchReadingQueue?.hrefs[index];
    if (!searchQueueId || !href) return;
    const target = withSearchReadingQueue(href, searchQueueId, index);
    if (target) router.replace(target);
  };
  const closeSearchQueue = () => {
    if (searchQueueId) {
      try { window.sessionStorage.removeItem(searchReadingQueueStorageKey(searchQueueId, searchQueueOwnerId)); } catch { /* session storage may be unavailable */ }
    }
    setSearchReadingQueue(null);
    const url = new URL(window.location.href);
    url.searchParams.delete("searchQueue");
    url.searchParams.delete("searchIndex");
    router.replace(`${url.pathname}${url.search}`, { scroll: false });
  };

  const headerActions: ReaderHeaderAction[] = [
    ...(tocReturnPoint ? [{
      id: "return-to-reading",
      label: resolvedLocale === "zh-CN" ? "返回阅读位置" : "Return to reading position",
      icon: ArrowLeft, disabled: returnBusy,
      onSelect: () => { void returnToTocOrigin(); },
    }] : []),
    ...(canManageCanonical ? [{
      id: "edit-source",
      label: resolvedLocale === "zh-CN" ? "\u7f16\u8f91 Markdown \u6e90\u7801" : "Edit Markdown source",
      icon: Pencil,
      onSelect: () => openSourceEditor(),
    } as ReaderHeaderAction] : []),
    {
      id: "search",
      label: t("search"),
      icon: Search,
      onSelect: () => { void openUtilityPanel("search"); },
    },
    {
      id: "save-position", label: resolvedLocale === "zh-CN" ? "保存当前位置" : "Save reading position", icon: BookmarkPlus,
      onSelect: () => {
        const root = scrollContainerRef.current;
        const position = root ? captureReadingPosition(root, messages, total) : null;
        if (position?.message_id) window.dispatchEvent(new CustomEvent("chat-reader:create-bookmark", { detail: { conversationId, messageId: position.message_id, position } }));
      },
    },
    {
      id: "annotations",
      label: t("annotations"),
      icon: MessageSquareText,
      onSelect: () => { void openAnnotationsWorkspace(); },
    },
    ...(canManageCanonical || dataSource.mode === "offline" ? [{
      id: "continuation",
      label: resolvedLocale === "zh-CN" ? "接续" : "Continuation",
      icon: BookOpen,
      onSelect: () => { setContinuationGuideRequested(false); setContinuationOpen(true); },
    } as ReaderHeaderAction] : []),
    {
      id: "focus-mode",
      label: focusMode ? t("exitFocusMode") : t("focusMode"),
      icon: Focus,
      onSelect: () => { void toggleFocusMode(); },
    },
    ...(dataSource.capabilities.share ? [{
      id: "share",
      label: t("share"),
      icon: Share2,
      onSelect: () => { void openUtilityPanel("share"); },
    } as ReaderHeaderAction] : []),
    ...(dataSource.mode === "remote" ? [{
      id: "compare",
      label: resolvedLocale === "zh-CN" ? "一起阅读" : "Read together",
      icon: GitCompareArrows,
      onSelect: () => window.dispatchEvent(new Event("chat-reader:open-together")),
    } as ReaderHeaderAction] : []),
    ...(dataSource.capabilities.export ? [{
      id: "export",
      label: t("export"),
      icon: FileOutput,
      onSelect: () => { void openUtilityPanel("export"); },
    } as ReaderHeaderAction] : []),
    ...(dataSource.mode === "remote" && canManageCanonical && conversationQuery.data?.status === "active" ? [{
      id:"append-import",label:resolvedLocale === "zh-CN" ? "追加内容" : "Append content",icon:FileInput,
      onSelect:()=>{setAppendDialogTarget(conversationId);setAppendDialogOpen(true);},
    } as ReaderHeaderAction] : []),
    ...(canBrowseAttachments ? [{
      id: "conversation-files",
      label: resolvedLocale === "zh-CN" ? "当前对话文件" : "Conversation files",
      icon: Paperclip,
      onSelect: () => { void openUtilityPanel("files"); },
    } as ReaderHeaderAction] : []),
    ...(canManageCanonical ? [{
      id: "refresh-toc",
      label: resolvedLocale === "zh-CN" ? "更新目录" : "Refresh contents",
      icon: RefreshCw,
      onSelect: () => setTocRefreshOpen(true),
      disabled: Boolean(tocRefreshTask && ["queued", "processing", "cancelling"].includes(tocRefreshTask.task.status)),
      busy: Boolean(tocRefreshTask && ["queued", "processing"].includes(tocRefreshTask.task.status)),
    } as ReaderHeaderAction] : []),
    ...(canManageCanonical ? [{
      id: "organize-conversation",
      label: resolvedLocale === "zh-CN" ? "整理对话" : "Organize conversation",
      icon: Merge,
      busy: organizing,
      disabled: organizing,
      onSelect: () => void organizeReaderMessages(),
    }] : []),
    ...(canManageCanonical ? [{
      id: "split-conversation",
      label: t("splitToNewConversation"),
      icon: Scissors,
      onSelect: () => { void openSplitWorkspace(); },
    }] : []),
  ];
  const desktopPrimaryActionIds = new Set(["search", "save-position", "annotations", "compare", "focus-mode"]);
  const desktopPrimaryActions = ["search", "save-position", "annotations", "compare", "focus-mode"]
    .flatMap(id => headerActions.filter(action => action.id === id));
  const desktopSecondaryActions = headerActions.filter((action) => (!desktopPrimaryActionIds.has(action.id) || ["compare", "focus-mode"].includes(action.id))).map(action => ({ ...action,
    group: ["share", "export", "conversation-files", "append-import"].includes(action.id) ? (resolvedLocale === "zh-CN" ? "数据与分享" : "Data and sharing") : (resolvedLocale === "zh-CN" ? "内容工具" : "Content tools"),
  })).sort((a, b) => Number(["share", "export", "conversation-files", "append-import"].includes(a.id)) - Number(["share", "export", "conversation-files", "append-import"].includes(b.id)));

  const navigationTabs = (
    <div className="flex items-center gap-2">
      <div className="grid min-w-0 flex-1 grid-cols-2 rounded-lg bg-subtle p-1">
        <button type="button" onClick={() => handleNavigationTabChange("dialogue")} className={`min-h-10 rounded-md px-3 text-sm font-medium ${navigationTab === "dialogue" ? "bg-surface text-primary shadow-sm" : "text-secondary"}`}>{t("dialogueTab")}</button>
        <button type="button" onClick={() => handleNavigationTabChange("sections")} className={`min-h-10 rounded-md px-3 text-sm font-medium ${navigationTab === "sections" ? "bg-surface text-primary shadow-sm" : "text-secondary"}`}>{t("sectionsTab")}</button>
      </div>
      <button type="button" onClick={() => setUtilityPanel(null)} className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-lg text-secondary hover:bg-subtle" aria-label={t("close")} title={t("close")}><X className="h-5 w-5" /></button>
    </div>
  );

  const navigationContent = navigationTab === "dialogue" ? (
    <ConversationIndex conversationId={conversationId} sourceKey={readerSourceKey} networkMode={readerQueryNetworkMode} activeMessageId={activeMessageId} fallbackMessages={messages} ready={canLoadInitialWindow} mode="sheet" loadPage={(options) => dataSource.getDialogueIndex(conversationId, options)} onNavigate={(item) => navigateFromNavigationSheet({ messageId: item.messageId, messageVersionId: item.messageVersionId, source: "dialogue-index" })} />
  ) : (
    <ConversationToc conversationId={conversationId} sourceKey={readerSourceKey} networkMode={readerQueryNetworkMode} activeMessageId={activeMessageId} activeItems={activeTocItems} activeHeadingId={activeHeadingId} observerKey={tocObserverKey} ready={canLoadInitialWindow} mode="sheet" loadPage={(options) => dataSource.getToc(conversationId, options)} onNavigate={(item) => navigateFromNavigationSheet(tocNavigationTarget(item))} />
  );

  const returnToTocOrigin = async (messageOnly = false) => {
    const anchor = tocReturnPointRef.current;
    if (!anchor?.messageId || navigationStatus === "loading" || tocReturnFlightRef.current) return;
    if (tocReturnIdentityRef.current.accessGeneration !== authenticationGeneration()) {
      tocReturnPointRef.current = null;
      setTocReturnPoint(null);
      setTocReturnError(null);
      return;
    }
    const flight = {};
    tocReturnFlightRef.current = flight;
    setTocReturnPending(true);
    setTocReturnError(null);
    try {
      const result = await navigateToTarget({
        messageId: anchor.messageId,
        ...(messageOnly ? { allowMessageFallback: true } : {
          messageVersionId: anchor.messageVersionId ?? undefined,
          blockIndex: anchor.blockIndex ?? undefined,
          alignmentOffset: anchor.offset,
        }),
        source: "message-action",
      }, messageOnly ? undefined : { checkpoint: anchor });
      if (tocReturnFlightRef.current !== flight || !ownsReaderReadRecovery(recentOwner)) return;
      if (!result.ok) {
        if (result.reason !== "cancelled") setTocReturnError(resolvedLocale === "zh-CN" ? "未能恢复原阅读位置；检查点仍保留，可重试或定位到原消息。" : "Could not restore the original position. The checkpoint is retained; retry or locate the original message.");
        return;
      }
      if (userScrollIntentRef.current) {
        setTocReturnError(resolvedLocale === "zh-CN" ? "已停止自动定位；原位置仍保留。" : "Automatic positioning stopped. The checkpoint is retained.");
        return;
      }
      const token = navigationTokenRef.current;
      const restored = messageOnly || await restoreScrollAnchor({
        root: scrollContainerRef.current,
        anchor,
        requireExact: true,
        tokenIsCurrent: () => tocReturnFlightRef.current === flight && navigationTokenRef.current === token
          && ownsReaderReadRecovery(recentOwner) && !userScrollIntentRef.current,
        timeoutMs: 3500,
      });
      if (tocReturnFlightRef.current !== flight || !ownsReaderReadRecovery(recentOwner)) return;
      if (restored && tocReturnPointRef.current === anchor && tocReturnIdentityRef.current.conversationId === conversationId) {
        tocReturnPointRef.current = null;
        setTocReturnPoint(null);
        setTocReturnError(null);
      } else if (!userScrollIntentRef.current) {
        setTocReturnError(resolvedLocale === "zh-CN" ? "精确阅读位置不可用；检查点仍保留，可重试或定位到原消息。" : "The exact reading position is unavailable. The checkpoint is retained; retry or locate the original message.");
      }
    } finally {
      if (tocReturnFlightRef.current === flight) {
        tocReturnFlightRef.current = null;
        setTocReturnPending(false);
        requestWindowTrimRef.current();
      }
    }
  };
  const locateTocOriginMessage = () => returnToTocOrigin(true);
  const returnToReadingLabel = resolvedLocale === "zh-CN" ? "返回阅读位置" : "Return to reading position";
  const returnToReadingButton = (compact = false) => returnCue.visible ? (
    <button type="button" onClick={() => void returnToTocOrigin()} disabled={returnBusy}
      aria-busy={returnBusy}
      data-testid="reader-return-to-toc-origin"
      data-return-emphasized={returnCue.emphasized}
      onFocus={returnCue.onFocus} onBlur={returnCue.onBlur}
      className={`inline-flex min-h-11 shrink-0 items-center justify-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium hover:bg-subtle disabled:opacity-50 ${returnCue.emphasized ? "border-[var(--accent)]/30 bg-[var(--accent-soft)] text-primary" : "border-ui bg-surface text-secondary"} ${compact ? "w-11 px-0" : ""}`}
      aria-label={returnToReadingLabel} title={returnToReadingLabel}>
      <ArrowLeft className="h-4 w-4" />{compact ? <span className="sr-only">{returnToReadingLabel}</span> : <span>{resolvedLocale === "zh-CN" ? "返回阅读" : "Return"}</span>}
    </button>
  ) : null;
  const mobileHeaderActions: ReaderHeaderAction[] = [
    ...headerActions.filter(action => ["save-position", "annotations", "compare"].includes(action.id)),
    {
      id: "reader-navigation",
      label: t("readerNavigation"),
      icon: ListTree,
      onSelect: () => { void openNavigation("dialogue"); },
    },
    ...(canManageCanonical ? [{
      id: "edit-source",
      label: resolvedLocale === "zh-CN" ? "编辑 Markdown 源码" : "Edit Markdown source",
      icon: Pencil,
      onSelect: () => openSourceEditor(),
    } as ReaderHeaderAction] : []),
    ...headerActions.filter((action) => !["search", "edit-source", "save-position", "annotations", "compare"].includes(action.id)),
  ];

  const navigationTargetIsAttachment = Boolean(lastNavigationTargetRef.current?.attachmentId);
  const openTogether = (choice: TogetherChoice) => {
    if (choice.conversationId === conversationId) { setTogetherOpen(false); return; }
    const root = scrollContainerRef.current;
    const position = root ? captureReadingPosition(root, messagesRef.current, total) : null;
    const origin = new URL(window.location.href);
    for (const name of ["messageId", "messageVersionId", "renderBlockId", "blockIndex", "characterOffset", "endCharacterOffset", "blockOffset", "annotationId", "attachmentId", "annotations", "files"]) origin.searchParams.delete(name);
    if (position?.message_id) {
      origin.searchParams.set("messageId", position.message_id);
      if (position.block_index != null) origin.searchParams.set("blockIndex", String(position.block_index));
      if (typeof position.anchor_data?.character_offset === "number") origin.searchParams.set("characterOffset", String(position.anchor_data.character_offset));
      else origin.searchParams.set("blockOffset", String(Math.max(0, Math.round(position.scroll_offset))));
      if (typeof position.anchor_data?.version_id === "string") origin.searchParams.set("messageVersionId", position.anchor_data.version_id);
    }
    const returnTo = `${origin.pathname}${origin.search}`;
    setTogetherOpen(false);
    router.push(`/read-together?${new URLSearchParams({ left: conversationId, right: choice.conversationId, leftHref: returnTo, rightHref: choice.href, returnTo })}`);
  };
  const navigationFailureMessage = navigationFailureCopy(navigationFailureReason, resolvedLocale, navigationTargetIsAttachment);

  return (
    <main className={`flex min-h-0 min-w-0 overflow-hidden bg-page text-primary ${libraryMode || workspace.embedded ? "h-full w-full flex-1" : "h-screen w-screen"}`}>
      {!workspace.embedded && !isOffline && !focusMode ? <ProjectSidebar
        currentProjectId={projectContextId}
        readerMode
        mobileOpenSignal={mobileSidebarOpenSignal}
        showMobileTrigger={false}
      /> : null}
      {dataSource.mode === "remote" ? <TogetherChooser open={togetherOpen} onClose={() => setTogetherOpen(false)} onChoose={openTogether} openedIds={[conversationId]} /> : null}
      <section ref={readerMainSectionRef} data-reader-main-section="true" data-reader-focus={focusMode ? "on" : "off"} className="relative flex min-w-0 flex-1 flex-col">
        <header ref={reserveMobileReaderHeaderSpace} data-reader-toolbar data-testid="mobile-reader-header" className={`absolute inset-x-0 top-0 z-40 border-b border-ui bg-surface/95 backdrop-blur transition-transform duration-100 ease-out md:relative md:z-20 md:translate-y-0 ${mobileHeaderVisible || returnCue.visible || tocReturnError ? "translate-y-0" : "-translate-y-full"}`}>
          {mergedIntoConversationId ? <div className="flex items-center gap-2 border-b border-amber-200 bg-amber-50 px-[3vw] py-2 text-sm text-amber-900" role="status"><span className="min-w-0 flex-1">{resolvedLocale === "zh-CN" ? "此对话已合并，当前内容可能正在更新。" : "This conversation was merged and may be updating."}</span><button type="button" className="shrink-0 rounded-md border border-amber-700/30 px-2 py-1 text-xs font-medium hover:bg-white" onClick={() => router.push(`/conversations/${mergedIntoConversationId}`)}>{resolvedLocale === "zh-CN" ? "打开目标对话" : "Open target"}</button></div> : null}
          {loadingProgress < 100 ? (
            <div className="absolute inset-x-0 bottom-0 h-0.5 bg-subtle">
              <div className="h-full bg-accent transition-[width] duration-300" style={{ width: `${loadingProgress}%` }} />
            </div>
          ) : null}
          {!focusMode ? <div className="hidden min-h-14 items-center justify-between gap-3 px-6 py-2 md:flex">
            {!focusMode ? <div className="min-w-0 flex-1">
                <ConversationTagStrip conversationId={conversationId} offline={isOffline} title={conversation.display_title || conversation.title} positionLabel={currentMessageLabel} />
            </div> : <div className="flex-1" />}
            <div className="reader-header-auxiliary flex shrink-0 items-center gap-1.5">
              <button type="button" data-reader-navigation-trigger="true" onClick={(event) => void openNavigation("dialogue", event.currentTarget)} className="hidden h-9 items-center gap-2 rounded-lg border border-ui bg-surface px-3 text-sm text-secondary hover:bg-subtle md:inline-flex xl:hidden" aria-label={t("readerNavigation")}><ListTree className="h-4 w-4" />{t("readerNavigation")}</button>
              <ReaderKeyboardHelp zh={resolvedLocale === "zh-CN"} />
              {returnToReadingButton()}
              <div className="flex shrink-0 items-center gap-1" aria-label="Primary reader actions">
                {desktopPrimaryActions.map((action) => {
                  const Icon = action.icon;
                  return <Fragment key={action.id}><button type="button" onClick={action.onSelect} disabled={action.disabled} data-reader-header-action={action.id} aria-pressed={action.id === "continuation" ? continuationOpen : action.id === "edit-source" ? Boolean(sourceEditorTarget) : undefined} className={`${["compare", "focus-mode"].includes(action.id) ? "reader-wide-action" : "inline-flex"} h-11 w-11 items-center justify-center rounded-lg hover:bg-subtle hover:text-primary focus:outline-none focus:ring-2 focus:ring-[var(--focus)] disabled:opacity-50 ${action.id === "edit-source" && sourceEditorTarget ? "bg-[var(--accent-soft)] text-accent" : "bg-surface text-secondary"}`} aria-label={action.label} title={action.label}><Icon className="h-[1.125rem] w-[1.125rem]" /></button>{action.id === "search" && dataSource.mode === "remote" ? <ReadingListButton conversationId={conversation.id} compact /> : null}</Fragment>;
                })}
              </div>
              <ReaderHeaderActionRail
                expanded={desktopActionsExpanded}
                onExpandedChange={setDesktopActionsExpanded}
                actions={desktopSecondaryActions}
                triggerLabel={t("messageActions")}
                closeLabel={t("collapseActions")}
              />
            </div>
          </div> : null}
          {focusMode ? <div data-reader-focus-controls className="flex min-h-14 items-center justify-center gap-2 px-[3vw] py-2 md:justify-end">
            <button type="button" data-reader-header-action="search" onClick={() => { void openUtilityPanel("search"); }} className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg border border-ui bg-surface text-secondary" aria-label={t("search")} title={t("search")}><Search className="h-5 w-5" /></button>
            {dataSource.mode === "remote" ? <ReadingListButton conversationId={conversation.id} compact /> : null}
            <ReaderKeyboardHelp zh={resolvedLocale === "zh-CN"} />
            {returnToReadingButton(true)}
            <ReaderHeaderActionRail expanded={desktopActionsExpanded} onExpandedChange={setDesktopActionsExpanded}
              actions={headerActions.filter(action => ["return-to-reading", "save-position", "annotations", "conversation-files"].includes(action.id))}
              triggerLabel={t("more")} closeLabel={t("collapseActions")} />
            <button type="button" onClick={toggleFocusMode} className="inline-flex h-11 shrink-0 items-center justify-center gap-2 rounded-lg border border-ui bg-surface px-3 text-sm font-medium text-secondary" aria-label={t("exitFocusMode")} title={t("exitFocusMode")}><Focus className="h-4 w-4" /><span className="hidden md:inline">{t("exitFocusMode")}</span></button>
          </div> : <div className="flex min-h-14 flex-wrap items-center gap-x-2 px-[3vw] py-2 md:hidden">
            <MobileSidebarTrigger
              onOpen={() => isOffline ? onOpenLibrary?.() : workspace.embedded ? workspace.openMobileSidebar() : setMobileSidebarOpenSignal((value) => value + 1)}
            />
            <div className="contents">
              <ConversationTagStrip compact conversationId={conversationId} offline={isOffline} title={conversation.display_title || conversation.title} positionLabel={currentMessageLabel} />
            </div>
            {!mobileActionsExpanded ? <button type="button" onClick={() => { void openUtilityPanel("search"); }} className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg border border-ui bg-surface text-secondary" aria-label={t("search")} title={t("search")}><Search className="h-5 w-5" /></button> : null}
            {returnToReadingButton(true)}
            <button type="button" data-reader-more-actions="true" data-reader-mobile-more-actions="true" onClick={() => setMobileActionsExpanded(true)} className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-[var(--text)] text-[var(--surface)]" aria-label={t("more")} title={t("more")}><MoreHorizontal className="h-5 w-5" /></button>
          </div>}
          {tocReturnError ? (
            <div className="flex flex-wrap items-center gap-2 border-t border-ui bg-[var(--danger-soft)] px-[3vw] py-2 text-sm text-[var(--danger)]" role="alert" data-testid="reader-return-to-toc-origin-error">
              <span className="min-w-0 flex-1">{tocReturnError}</span>
              <button type="button" onClick={() => void returnToTocOrigin()} className="shrink-0 rounded-md border border-[var(--danger)]/30 px-2 py-1 text-xs font-medium hover:bg-surface" disabled={returnBusy}>{resolvedLocale === "zh-CN" ? "重试返回" : "Retry return"}</button>
              <button type="button" onClick={() => void locateTocOriginMessage()} className="shrink-0 rounded-md border border-ui px-2 py-1 text-xs font-medium text-primary hover:bg-subtle" disabled={returnBusy}>{resolvedLocale === "zh-CN" ? "定位原消息" : "Locate message"}</button>
            </div>
          ) : null}
          {navigationStatus === "loading" ? <div className="border-t border-ui bg-subtle px-[3vw] py-2 text-sm text-accent" role="status">{t("locating")}</div> : null}
          {navigationStatus === "stale" ? (
            <div className="flex flex-wrap items-center gap-2 border-t border-ui bg-amber-50 px-[3vw] py-2 text-sm text-amber-800" role="status">
              <span className="min-w-0 flex-1">{navigationTargetIsAttachment ? (resolvedLocale === "zh-CN" ? "附件引用对应的正文版本已变化。" : "The message version for this attachment reference has changed.") : t("locateChanged")}</span>
              <button type="button" onClick={() => { const target = lastNavigationTargetRef.current; if (target) void navigateToTarget(target); }} className="shrink-0 rounded-md border border-amber-700/30 px-2 py-1 text-xs font-medium hover:bg-surface" disabled={!lastNavigationTargetRef.current}>{resolvedLocale === "zh-CN" ? "重新定位" : "Retry locate"}</button>
              <button type="button" onClick={() => { const target = lastNavigationTargetRef.current; if (target) void navigateToTarget({ messageId: target.messageId, source: "message-action", allowMessageFallback: true }); }} className="shrink-0 rounded-md border border-ui bg-surface px-2 py-1 text-xs font-medium text-primary hover:bg-subtle" disabled={!lastNavigationTargetRef.current}>{resolvedLocale === "zh-CN" ? "定位到消息" : "Locate message"}</button>
              {navigationTargetIsAttachment ? <button type="button" onClick={() => void refreshAttachmentReferences()} className="shrink-0 rounded-md border border-ui bg-surface px-2 py-1 text-xs font-medium text-primary hover:bg-subtle">{resolvedLocale === "zh-CN" ? "刷新文件引用" : "Refresh file references"}</button> : null}
            </div>
          ) : null}
          {navigationStatus === "failed" ? (
            <div className="flex flex-wrap items-center gap-2 border-t border-ui bg-[var(--danger-soft)] px-[3vw] py-2 text-sm text-[var(--danger)]" role="alert">
              <span className="min-w-0 flex-1">{navigationFailureMessage}</span>
              <button type="button" onClick={() => { const target = lastNavigationTargetRef.current; if (target) void navigateToTarget({ ...target, allowMessageFallback: true }); }} className="shrink-0 rounded-md border border-[var(--danger)]/30 px-2 py-1 text-xs font-medium hover:bg-surface" disabled={!lastNavigationTargetRef.current}>{resolvedLocale === "zh-CN" ? "重新定位" : "Retry locate"}</button>
              <button type="button" onClick={() => { const target = lastNavigationTargetRef.current; if (target) void navigateToTarget({ messageId: target.messageId, source: "message-action", allowMessageFallback: true }); }} className="shrink-0 rounded-md border border-ui bg-surface px-2 py-1 text-xs font-medium text-primary hover:bg-subtle" disabled={!lastNavigationTargetRef.current}>{resolvedLocale === "zh-CN" ? "定位到消息" : "Locate message"}</button>
              {navigationTargetIsAttachment ? <button type="button" onClick={() => void refreshAttachmentReferences()} className="shrink-0 rounded-md border border-ui bg-surface px-2 py-1 text-xs font-medium text-primary hover:bg-subtle">{resolvedLocale === "zh-CN" ? "刷新文件引用" : "Refresh file references"}</button> : null}
            </div>
          ) : null}
          {utilityPanel === "search" && !sourceEditorTarget ? <div className="shrink-0 border-t border-ui md:hidden">
            <ConversationSearchPanel compact showHeader={false} conversationId={conversation.id} dataSource={dataSource} sourceKey={readerSourceKey} initialState={searchPanelState} onStateChange={setSearchPanelState} onNavigate={handleSearchNavigate} onPrepareRetry={onPrepareSearchRetry} onClose={closeMobileSearch} />
          </div> : null}
          {searchNavigation && utilityPanel !== "search" ? <div className="flex min-w-0 items-center gap-2 border-t border-ui bg-subtle px-[3vw] py-2 text-sm text-primary" role="status">
            <span className="min-w-0 flex-1 truncate font-medium">{searchNavigation.query}</span>
            <span className="shrink-0 text-xs text-secondary">{searchNavigation.index + 1} / {searchNavigation.targets.length}{searchNavigation.hasMore ? "+" : ""}</span>
            <button type="button" onClick={() => void navigateSearchResult(Math.max(0, searchNavigation.index - 1))} disabled={searchNavigation.index === 0} className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-md hover:bg-surface disabled:opacity-40" aria-label={resolvedLocale === "zh-CN" ? "上一个匹配" : "Previous match"}><ChevronUp className="h-4 w-4" /></button>
            {searchNavigation.hasMore && searchNavigation.index === searchNavigation.targets.length - 1 ? <button type="button" className="min-h-11 shrink-0 rounded-md px-2 text-xs hover:bg-surface" onClick={() => {
              const key = searchNavigation.occurrenceKeys?.[searchNavigation.index];
              if (key) setSearchPanelState(previous => ({ ...previous, activeIndex: searchNavigation.index, activeOccurrenceKey: key, continueAfterKey: key }));
              clearSearchNavigation(); void openUtilityPanel("search");
            }}>{resolvedLocale === "zh-CN" ? "更多匹配" : "More matches"}</button> : <button type="button" onClick={() => void navigateSearchResult(Math.min(searchNavigation.targets.length - 1, searchNavigation.index + 1))} disabled={searchNavigation.index >= searchNavigation.targets.length - 1} className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-md hover:bg-surface disabled:opacity-40" aria-label={resolvedLocale === "zh-CN" ? "下一个匹配" : "Next match"}><ChevronDown className="h-4 w-4" /></button>}
            <button type="button" onClick={() => { clearSearchNavigation(); void openUtilityPanel("search"); }} className="shrink-0 rounded-md px-2 py-1 text-xs font-medium hover:bg-surface">{resolvedLocale === "zh-CN" ? "返回搜索" : "Return to search"}</button>
            <button type="button" onClick={() => { clearSearchNavigation(); setLocatePulse(null); }} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md hover:bg-surface" aria-label={t("close")}><X className="h-4 w-4" /></button>
          </div> : null}
          {!focusMode && searchReadingQueue && searchQueueId && searchQueueIndex !== null ? (
            <div className="flex min-w-0 flex-wrap items-center gap-2 border-t border-ui bg-[var(--accent-soft)] px-[3vw] py-2 text-sm text-primary" role="status" data-search-reading-queue="true">
              <span className="w-full min-w-0 truncate font-medium sm:w-auto sm:flex-1">
                {resolvedLocale === "zh-CN" ? `搜索命中连续阅读 · ${searchQueueIndex + 1} / ${searchReadingQueue.hrefs.length}` : `Search-hit reading · ${searchQueueIndex + 1} / ${searchReadingQueue.hrefs.length}`}
              </span>
              <button type="button" onClick={() => navigateSearchQueue(searchQueueIndex - 1)} disabled={searchQueueIndex === 0} className="inline-flex min-h-11 items-center gap-1 rounded-md px-2 text-xs font-medium hover:bg-surface disabled:opacity-40">
                <ChevronUp className="h-4 w-4" aria-hidden="true" />{resolvedLocale === "zh-CN" ? "上一个" : "Previous"}
              </button>
              <button type="button" onClick={() => navigateSearchQueue(searchQueueIndex + 1)} disabled={searchQueueIndex >= searchReadingQueue.hrefs.length - 1} className="inline-flex min-h-11 items-center gap-1 rounded-md px-2 text-xs font-medium hover:bg-surface disabled:opacity-40">
                {resolvedLocale === "zh-CN" ? "下一个" : "Next"}<ChevronDown className="h-4 w-4" aria-hidden="true" />
              </button>
              <button type="button" onClick={() => router.push(searchReadingQueue.returnHref ?? "/search")} className="inline-flex min-h-11 items-center rounded-md px-2 text-xs font-medium hover:bg-surface">
                {resolvedLocale === "zh-CN" ? "返回结果" : "Return to results"}
              </button>
              <button type="button" onClick={closeSearchQueue} className="inline-flex min-h-11 shrink-0 items-center rounded-md px-2 text-xs text-secondary hover:bg-surface" aria-label={resolvedLocale === "zh-CN" ? "退出连续阅读" : "Exit continuous reading"}>
                {resolvedLocale === "zh-CN" ? "退出" : "Exit"}
              </button>
            </div>
          ) : null}
          {showOfflineGuide && !isOffline && !focusMode ? <div className="reader-header-auxiliary relative flex flex-col gap-1 border-t border-ui bg-[var(--accent-soft)] px-[3vw] py-2 pr-12 text-xs text-primary md:flex-row md:items-center md:gap-2 md:pr-[3vw]"><div className="flex min-w-0 flex-1 items-start gap-2"><Download className="mt-0.5 h-4 w-4 shrink-0 text-accent" /><span className="min-w-0">{t("offlineGuide")}</span></div><button type="button" onClick={() => router.push(buildReaderUrl("/library", currentReaderLocation()))} className="ml-6 shrink-0 self-start font-semibold text-accent md:ml-0 md:self-auto">{t("prepareOffline")}</button><button type="button" onClick={() => { window.localStorage.setItem("chat-reader:offline-guide-dismissed", "true"); setShowOfflineGuide(false); }} className="absolute right-[3vw] top-2 flex h-7 w-7 shrink-0 items-center justify-center text-secondary md:static md:h-auto md:w-auto" aria-label={t("dismiss")}><X className="h-4 w-4" /></button></div> : null}
        </header>

        {searchParams?.get("description") === "open" && descriptionDismissed !== conversationId ? <section aria-label={resolvedLocale === "zh-CN" ? "对话简介" : "Conversation description"} className="mx-4 my-2 max-h-48 overflow-auto rounded-lg border border-ui bg-subtle p-3">
          <div className="flex items-center justify-between"><h2 className="text-sm font-semibold">{resolvedLocale === "zh-CN" ? "对话简介" : "Conversation description"}</h2><button type="button" className="min-h-11 px-3 text-sm text-secondary" onClick={() => setDescriptionDismissed(conversationId)}>{resolvedLocale === "zh-CN" ? "关闭" : "Close"}</button></div>
          <p className="whitespace-pre-wrap break-words text-sm leading-6">{conversation.description_markdown || (resolvedLocale === "zh-CN" ? "简介已移除。" : "The description has been removed.")}</p>
        </section> : null}
        {mutationNotice?.conversationId === conversationId && !keyboardNavigationFeedback && !conversationReadNotice ? (
          <div role={mutationNotice.error ? "alert" : "status"} data-reader-mutation-notice="true"
            className={`absolute inset-x-3 ${deletedMessage ? "bottom-28" : "bottom-4"} z-40 mx-auto flex w-fit max-w-[min(32rem,92%)] flex-wrap items-center gap-x-2 rounded-xl border border-ui bg-raised py-1 pl-4 pr-1 text-sm text-primary shadow-lg`}>
            <span className={`min-w-0 flex-1 basis-44 py-2 ${mutationNotice.error ? "text-[var(--danger)]" : ""}`}>{mutationNotice.message}</span>
            {mutationNotice.review ? <button type="button" disabled={organizing} onClick={() => void organizeReaderMessages()}
              className="min-h-11 rounded-lg px-2 font-medium text-accent hover:bg-subtle">
              {resolvedLocale === "zh-CN" ? "重新预览" : "Review again"}
            </button> : null}
            <button type="button" className="inline-flex h-11 w-11 items-center justify-center rounded-lg text-secondary hover:bg-subtle"
              onClick={() => setMutationNotice(null)} aria-label={t("close")}><X className="h-4 w-4" aria-hidden="true" /></button>
          </div>
        ) : null}
        {keyboardNavigationFeedback ? (
          <div className="pointer-events-none absolute inset-x-0 bottom-4 z-30 flex justify-center px-4" aria-live="polite" role="status" data-testid="reader-keyboard-feedback">
            <div className="pointer-events-auto flex max-w-full items-center gap-3 rounded-lg border border-ui bg-raised px-3 py-2 text-sm text-primary shadow-md">
              <span>{keyboardNavigationFeedback.kind === "error"
                ? (resolvedLocale === "zh-CN" ? "快捷键导航失败，请重试。" : "Keyboard navigation failed. Try again.")
                : keyboardNavigationFeedback.kind === "pending"
                  ? (resolvedLocale === "zh-CN" ? "正在定位消息…" : "Locating message…")
                  : keyboardNavigationFeedback.edge === "first"
                  ? (resolvedLocale === "zh-CN" ? "已经是第一条消息。" : "Already at the first message.")
                  : (resolvedLocale === "zh-CN" ? "已经是最后一条消息。" : "Already at the last message.")}</span>
              {keyboardNavigationFeedback.kind === "error" ? (
                <button
                  type="button"
                  className="min-h-11 shrink-0 rounded-md border border-ui px-3 text-xs font-medium hover:bg-subtle"
                  onClick={() => {
                    const feedback = keyboardNavigationFeedback;
                    const requestId = ++keyboardNavigationRequestRef.current;
                    setKeyboardNavigationFeedback(null);
                    void navigateKeyboardMessage(feedback.key, requestId);
                  }}
                >
                  {resolvedLocale === "zh-CN" ? "重试" : "Retry"}
                </button>
              ) : null}
              <button type="button" className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-secondary hover:bg-subtle" onClick={() => { cancelKeyboardNavigation(); setKeyboardNavigationFeedback(null); }} aria-label={t("close")}>
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>
        ) : null}

        {conversationReadNotice}
        <ReadingPositionSyncStatus floating conversationId={conversationId} storageError={readingSaveError} onRetryStorage={async () => {
          if (latestStablePositionRef.current) await dataSource.saveReadingPosition(conversationId, latestStablePositionRef.current);
          setReadingSaveError(false);
        }} onUseServer={async (position) => {
          // Explicit navigation supersedes any pre-choice idle/pagehide save.
          readingRestoreTokenRef.current += 1;
          restoreInProgressRef.current = false;
          lastPersistedIntentRef.current = scrollIntentSequenceRef.current;
          latestStablePositionRef.current = null;
          lastSavedSignatureRef.current = "";
          setReadingSaveError(false);
          const anchor = position.anchor_data;
          if (!position.message_id) return;
          const result = await navigateToTarget({ messageId: position.message_id, blockIndex: position.block_index ?? undefined,
            messageVersionId: typeof anchor.version_id === "string" ? anchor.version_id : undefined,
            renderBlockId: typeof anchor.block_id === "string" ? anchor.block_id : undefined,
            characterOffset: typeof anchor.character_offset === "number" ? anchor.character_offset : undefined,
            alignmentOffset: typeof anchor.character_offset === "number" ? ACTIVE_READING_OFFSET : ACTIVE_READING_OFFSET - position.scroll_offset,
            source: "message-action" }, { restorePosition: true });
          if (!result.ok) throw new Error("Unable to locate the saved reading position.");
        }} />
        {/* Normal rails stay below the toolbar menu. Focus overlays retain their existing viewport-level stacking. */}
        <div ref={scrollContainerRef} role="region" tabIndex={-1} aria-label={resolvedLocale === "zh-CN" ? "对话正文" : "Conversation content"} data-testid="reader-scroll-root" data-reader-scroll-root="true" className={`${focusMode ? "" : "isolate "}min-h-0 flex-1 overflow-y-auto overflow-x-hidden pt-[var(--reader-mobile-header-height,3.5rem)] scroll-pt-[var(--reader-mobile-header-height,3.5rem)] [overflow-anchor:none] md:pt-0 md:scroll-pt-0`}>
          <ResponsiveReaderFrame
            focusMode={focusMode}
            index={<ConversationIndex
                  conversationId={conversationId}
                  fallbackMessages={messages}
                  sourceKey={readerSourceKey}
                  networkMode={readerQueryNetworkMode}
                  activeMessageId={activeMessageId}
                  ready={canLoadInitialWindow}
                  loadPage={(options) => dataSource.getDialogueIndex(conversationId, options)}
                  onNavigate={(item) => {
                    void navigateToTarget({ messageId: item.messageId, messageVersionId: item.messageVersionId, source: "dialogue-index" });
                  }}
                />}
            content={<div className="reader-content-inner min-w-0">
              {windowQuery.isLoading && messages.length === 0 ? (
                <ReaderState title={t("loadingMessages")} detail={t("loadingInitialMessages")} />
              ) : null}

              {windowQuery.isError && (isOffline || !initialWindowAppliedRef.current && messages.length === 0) ? (
                isOffline ? <ReaderState
                  title={t("loadFailed")}
                  detail={resolvedLocale === "zh-CN"
                    ? "此离线副本中的正文暂时无法读取，请回到资料库确认副本后重新打开。"
                    : "Messages in this offline copy could not be loaded. Check the copy in your library, then reopen the conversation."} /> : (
                  <div role="alert" aria-busy={windowQuery.fetchStatus !== "idle"} data-reader-initial-read-recovery="true">
                    <ReaderState title={t("loadFailed")}
                      detail={initialWindowReadUnavailable
                        ? (resolvedLocale === "zh-CN" ? "当前账户无法读取此正文，请恢复访问后重试。" : "Messages are unavailable for your account. Restore access, then retry.")
                        : (resolvedLocale === "zh-CN" ? "暂时无法读取正文，请重试。" : "Could not read the messages. Try again.")}
                      action={initialWindowRetryControl} />
                  </div>
                )
              ) : null}

              {windowQuery.isSuccess && messages.length === 0 ? (
                <ReaderState title={t("noMessagesTitle")} detail={t("noConversationMessages")} />
              ) : null}

              {messages.length > 0 ? (
                <ReaderMarkdownCopyBoundary className="space-y-6">
                  <div ref={loadPreviousSentinelRef} className={`flex items-center justify-center ${hasPrevious ? "min-h-11" : "h-px"}`}>
                    {edgeLoading === "previous" ? <span className="inline-flex items-center gap-2 text-sm text-secondary"><Spinner dark />{t("loadingEarlier")}</span> : null}
                    {edgeError === "previous" ? <button type="button" onClick={() => void loadPreviousWindow()} className="rounded-lg border border-ui bg-surface px-3 py-1.5 text-sm text-secondary hover:bg-subtle">{t("retryEarlier")}</button> : null}
                  </div>
                  {messages.map((message) => {
                    const turn = turnByMessageId.get(message.id);
                    const isTurnLead = turn?.firstMessageId === message.id;
                    const turnCollapsed = Boolean(turn && collapsedTurnKeys.has(turn.key));
                    return (
                    <MessageItem
                      key={message.id}
                      message={message}
                      conversationTitle={conversation.display_title || conversation.title}
                      onChanged={rowChanged}
                      readOnly={!canManageCanonical}
                      highlightTargetId={null}
                      editing={sourceEditorTarget?.message.id === message.id}
                      onEdit={canManageCanonical ? rowEdit : undefined}
                      onInsert={canManageCanonical ? setMessageInsertTarget : undefined}
                      onDelete={canManageCanonical ? rowDelete : undefined}
                      attachmentAccess={libraryMode ? { kind: "offline" } : { kind: "owner" }}
                      turnCollapsed={turnCollapsed}
                      turnLead={isTurnLead}
                      turnMessageCount={turn?.messageIds.length ?? 1}
                      turnKey={isTurnLead ? turn?.key : undefined}
                      hiddenByTurn={turnCollapsed && !isTurnLead}
                      onToggleTurn={isTurnLead && turn ? toggleTurnCollapsed : undefined}
                      selected={selectedMessageIds.has(message.id)}
                      onSelectedChange={canManageCanonical ? rowSelect : undefined}
                      onBookmark={rowBookmark}
                    />
                    );
                  })}
                  <div ref={loadMoreSentinelRef} className={`flex items-center justify-center ${hasMore ? "min-h-11" : "h-px"}`}>
                    {edgeLoading === "next" ? (
                      <span className="inline-flex items-center gap-2 text-sm text-secondary">
                        <Spinner dark />
                        {t("loadingLater")}
                      </span>
                    ) : null}
                    {edgeError === "next" ? <button type="button" onClick={() => void loadNextWindow()} className="rounded-lg border border-ui bg-surface px-3 py-1.5 text-sm text-secondary hover:bg-subtle">{t("retryLater")}</button> : null}
                  </div>
                  {!hasMore ? <div aria-hidden="true" className="h-[calc(100vh-7rem)] min-h-72" /> : null}
                </ReaderMarkdownCopyBoundary>
              ) : null}
            </div>}
            toc={<div className="h-full">
                <ConversationToc
                  conversationId={conversationId}
                  sourceKey={readerSourceKey}
                  networkMode={readerQueryNetworkMode}
                  activeMessageId={activeMessageId}
                  activeItems={activeTocItems}
                  activeHeadingId={activeHeadingId}
                  observerKey={tocObserverKey}
                  ready={canLoadInitialWindow}
                  loadPage={(options) => dataSource.getToc(conversationId, options)}
                  onNavigate={(item) => {
                    void navigateToTarget(tocNavigationTarget(item));
                  }}
                />
              </div>}
          />
        </div>
      </section>
      {locatePulse ? <div key={locatePulse.key} aria-hidden="true" data-locate-pulse={locatePulse.kind} className={`reader-locate-pulse reader-locate-pulse-${locatePulse.kind}`} style={{ left: locatePulse.left, top: locatePulse.top, width: locatePulse.width, height: locatePulse.height }} /> : null}
      {sourceEditorTarget && !focusMode ? <SourceEditorWorkspace
        target={sourceEditorTarget}
        requestedCursorOffset={sourceRequestedCursorOffset}
        pendingAttachmentInsertion={pendingSourceAttachment}
        onAttachmentInsertionApplied={() => setPendingSourceAttachment(null)}
        pendingTarget={pendingSourceEditorTarget}
        onDirtyChange={setSourceEditorDirty}
        onTargetUpdated={(nextTarget) => {
          setSourceEditorTarget(nextTarget);
          setSourceRequestedCursorOffset(nextTarget.cursorOffset);
        }}
        onMessageChanged={applySourceMessageChange}
        onConversationRevision={applyConversationRevision}
        onClose={() => {
          window.dispatchEvent(new Event("chat-reader:reader-layout-will-change"));
          sourceEditorBaseLeftRef.current = null;
          setSourceEditorTarget(null);
          setPendingSourceEditorTarget(null);
          setSourceEditorDirty(false);
          window.requestAnimationFrame(() => window.dispatchEvent(new Event("chat-reader:reader-layout-did-change")));
        }}
        onLocate={async (target) => {
          await navigateToTarget({
            ...target,
            alignmentOffset: sourceLocateAlignmentOffset(scrollContainerRef.current),
          });
        }}
        onDiscardAndSwitch={() => {
          if (!pendingSourceEditorTarget) return;
          setSourceEditorDirty(false);
          setSourceEditorTarget(pendingSourceEditorTarget);
          setSourceRequestedCursorOffset(pendingSourceEditorTarget.cursorOffset);
          setPendingSourceEditorTarget(null);
        }}
      /> : null}
      <MobileReaderSheet open={mobileActionsExpanded} onOpenChange={setMobileActionsExpanded} title={t("readerTools")} header={<div className="flex items-center justify-between"><h2 className="text-base font-semibold">{t("readerTools")}</h2><button type="button" onClick={() => setMobileActionsExpanded(false)} className="h-10 w-10 rounded-lg text-secondary hover:bg-subtle" aria-label={t("close")}><X className="mx-auto h-5 w-5" /></button></div>}>
        <div className="reader-aux-scroll grid min-h-0 gap-1 overflow-y-auto py-3">
          {dataSource.mode === "remote" ? <ReadingListButton conversationId={conversation.id} /> : null}
          {mobileHeaderActions.map((action) => { const Icon = action.icon; return <button key={action.id} type="button" data-reader-header-action={action.id} disabled={action.disabled} onClick={() => { setMobileActionsExpanded(false); action.onSelect(); }} className="flex min-h-11 items-center gap-3 rounded-md px-3 text-left text-sm text-primary hover:bg-subtle disabled:opacity-50"><Icon className="h-[18px] w-[18px] shrink-0 text-secondary" /><span className="min-w-0">{action.label}</span></button>; })}
        </div>
      </MobileReaderSheet>
      <MobileReaderSheet
        open={utilityPanel === "navigation" && navigationViewport === "mobile" && !sourceEditorTarget}
        onOpenChange={(open) => { if (!open && !sourceEditorTarget) setUtilityPanel(null); }}
        title={t("navigationTitle")}
        restoreFocus={restoreNavigationFocus}
        header={navigationTabs}
        status={<>{currentMobileNavigation?.pending ? <p className="text-sm text-accent">{t("locating")}</p> : null}{currentMobileNavigation?.error ? <p className="text-sm text-[var(--danger)]">{t("locateFailed")}</p> : null}</>}
      >
        {navigationContent}
      </MobileReaderSheet>

      <TabletReaderNavigationDrawer
        open={utilityPanel === "navigation" && navigationViewport === "tablet" && !sourceEditorTarget}
        label={t("readerNavigation")}
        closeLabel={t("close")}
        onClose={() => setUtilityPanel(null)}
        restoreFocus={restoreNavigationFocus}
        header={navigationTabs}
        status={<>{currentMobileNavigation?.pending ? <p className="text-sm text-accent">{t("locating")}</p> : null}{currentMobileNavigation?.error ? <p className="text-sm text-[var(--danger)]">{t("locateFailed")}</p> : null}</>}
      >
        {navigationContent}
      </TabletReaderNavigationDrawer>
      <MobileReaderSheet open={utilityPanel === "share" && !sourceEditorTarget} onOpenChange={(open) => { if (!open && !sourceEditorTarget) setUtilityPanel(null); }} title={t("shareConversation")} restoreFocus={restoreMobileUtilityFocus} header={<div className="flex items-center justify-between"><h2 className="text-base font-semibold">{t("shareConversation")}</h2><button type="button" onClick={() => setUtilityPanel(null)} className="h-10 w-10 rounded-lg text-secondary hover:bg-subtle" aria-label={t("close")}><X className="mx-auto h-5 w-5" /></button></div>}>
        <div className="reader-aux-scroll min-h-0 flex-1 overflow-y-auto py-3"><SharePanel key={conversation.id} conversationId={conversation.id} messageCount={conversation.message_count} sourceRevision={conversation.offline_revision} selectedMessageIds={selectedIds} compact /></div>
      </MobileReaderSheet>
      <MobileReaderSheet open={utilityPanel === "export" && !sourceEditorTarget} onOpenChange={(open) => { if (!open && !sourceEditorTarget) { releaseExportScope(`export:${conversationId}`); setUtilityPanel(null); } }} title={t("export")} restoreFocus={restoreMobileUtilityFocus} header={<div className="flex items-center justify-between"><h2 className="text-base font-semibold">{t("export")}</h2><button type="button" onClick={() => { releaseExportScope(`export:${conversationId}`); setUtilityPanel(null); }} className="h-10 w-10 rounded-lg text-secondary hover:bg-subtle" aria-label={t("close")}><X className="mx-auto h-5 w-5" /></button></div>}>
        <div className="reader-aux-scroll min-h-0 flex-1 overflow-y-auto py-3">{dataSource.mode === "offline" ? <OfflineExportPanel conversationId={conversation.id} /> : <ExportPanel stateRef={exportPanelState} sourceRevision={conversation.offline_revision} conversationId={conversation.id} selectedMessageIds={selectedIds} compact readingStartMessageId={activeMessageId} onOpenContinuation={() => { releaseExportScope(`export:${conversationId}`); setUtilityPanel(null); setShowExport(false); setContinuationGuideRequested(true); setContinuationOpen(true); }} />}</div>
      </MobileReaderSheet>
      <MobileReaderSheet open={utilityPanel === "files" && !sourceEditorTarget} onOpenChange={(open) => { if (!open && !sourceEditorTarget) setUtilityPanel(null); }} title={resolvedLocale === "zh-CN" ? "当前对话文件" : "Conversation files"} restoreFocus={restoreMobileUtilityFocus} header={<div className="flex items-center justify-between"><h2 className="text-base font-semibold">{resolvedLocale === "zh-CN" ? "当前对话文件" : "Conversation files"}</h2><button type="button" onClick={() => setUtilityPanel(null)} className="h-10 w-10 rounded-lg text-secondary hover:bg-subtle" aria-label={t("close")}><X className="mx-auto h-5 w-5" /></button></div>}>
        {dataSource.capabilities.attachments === "manage" ? <ConversationFilesPanel conversationId={conversation.id} initialAttachmentId={fileSearchAttachmentId} searchReplayKey={searchReplayKey} onLocate={async (target) => { setUtilityPanel(null); await navigateToTarget(target); }} onInsert={insertConversationAttachment} /> : <OfflineConversationFilesPanel conversationId={conversation.id} initialAttachmentId={fileSearchAttachmentId} searchReplayKey={searchReplayKey} onLocate={async (target) => { setUtilityPanel(null); await navigateToTarget(target); }} />}
      </MobileReaderSheet>
      {(showSearch || (!focusMode && (showShare || showExport || showTags || showUpdates))) ? (
        <ReaderUtilityDrawer active={!sourceEditorTarget} label={showSearch ? t("search") : showShare ? t("shareConversation") : showTags ? (resolvedLocale === "zh-CN" ? "对话标签" : "Conversation tags") : showUpdates ? (resolvedLocale === "zh-CN" ? "新增消息" : "New messages") : t("export")} onClose={closeDesktopUtilityPanels} restoreFocus={restoreDesktopUtilityFocus}>
            <div className="flex h-full min-w-0 w-full overflow-hidden">
              {showSearch ? <ConversationSearchPanel active={!sourceEditorTarget} conversationId={conversation.id} dataSource={dataSource} sourceKey={readerSourceKey} initialState={searchPanelState} onStateChange={setSearchPanelState} onNavigate={handleSearchNavigate} onClose={() => setShowSearch(false)} onPrepareRetry={onPrepareSearchRetry} /> : <ReaderPanelShell title={showShare ? t("shareConversation") : showTags ? (resolvedLocale === "zh-CN" ? "对话标签" : "Conversation tags") : showUpdates ? (resolvedLocale === "zh-CN" ? "新增消息" : "New messages") : t("export")} closeLabel={t("close")} onClose={closeDesktopUtilityPanels}>
                {showShare ? <SharePanel key={conversation.id} conversationId={conversation.id} messageCount={conversation.message_count} sourceRevision={conversation.offline_revision} selectedMessageIds={selectedIds} /> : null}
                {showTags ? <ConversationTagsPanel conversationId={conversation.id} offline={dataSource.mode === "offline"} /> : null}
                {showUpdates ? <NewMessagesPanel conversationId={conversation.id} onNavigate={(messageId) => { setShowUpdates(false); void navigateToTarget({ messageId, source: "message-action" }); }} /> : null}
                {showExport ? dataSource.mode === "offline" ? <OfflineExportPanel conversationId={conversation.id} /> : <ExportPanel stateRef={exportPanelState} sourceRevision={conversation.offline_revision} conversationId={conversation.id} selectedMessageIds={selectedIds} readingStartMessageId={activeMessageId} onOpenContinuation={() => { releaseExportScope(`export:${conversationId}`); setShowExport(false); setUtilityPanel(null); setContinuationGuideRequested(true); setContinuationOpen(true); }} /> : null}
              </ReaderPanelShell>}
            </div>
        </ReaderUtilityDrawer>
      ) : null}
      <MobileReaderSheet open={utilityPanel === "tags" && !sourceEditorTarget} onOpenChange={(open) => { if (!open && !sourceEditorTarget) setUtilityPanel(null); }} title={resolvedLocale === "zh-CN" ? "对话标签" : "Conversation tags"} restoreFocus={restoreMobileUtilityFocus} header={<div className="flex items-center justify-between"><h2 className="text-base font-semibold">{resolvedLocale === "zh-CN" ? "对话标签" : "Conversation tags"}</h2><button type="button" onClick={() => setUtilityPanel(null)} className="h-10 w-10 rounded-lg text-secondary hover:bg-subtle" aria-label={t("close")}><X className="mx-auto h-5 w-5" /></button></div>}>
        <div className="reader-aux-scroll min-h-0 flex-1 overflow-y-auto"><ConversationTagsPanel conversationId={conversation.id} offline={dataSource.mode === "offline"} /></div>
      </MobileReaderSheet>
      <MobileReaderSheet open={utilityPanel === "updates" && !sourceEditorTarget} onOpenChange={(open) => { if (!open && !sourceEditorTarget) setUtilityPanel(null); }} title={resolvedLocale === "zh-CN" ? "新增消息" : "New messages"} restoreFocus={restoreMobileUtilityFocus} header={<div className="flex items-center justify-between"><h2 className="text-base font-semibold">{resolvedLocale === "zh-CN" ? "新增消息" : "New messages"}</h2><button type="button" onClick={() => setUtilityPanel(null)} className="h-10 w-10 rounded-lg text-secondary hover:bg-subtle" aria-label={t("close")}><X className="mx-auto h-5 w-5" /></button></div>}>
        <div className="reader-aux-scroll min-h-0 flex-1 overflow-y-auto"><NewMessagesPanel conversationId={conversation.id} onNavigate={(messageId) => { setUtilityPanel(null); void navigateToTarget({ messageId, source: "message-action" }); }} /></div>
      </MobileReaderSheet>
      {showFiles ? (
        <FloatingWorkspacePanel
          storageKey="chat-reader:conversation-files-workspace-floating-v2"
          placement="reader-floating"
          testId="conversation-files-workspace"
          title={resolvedLocale === "zh-CN" ? "当前对话文件" : "Conversation files"}
          closeLabel={t("close")}
          resetLabel={resolvedLocale === "zh-CN" ? "重置文件窗口位置" : "Reset file window position"}
          onClose={() => setShowFiles(false)}
          restoreFocus={restoreDesktopUtilityFocus}
        >
          {dataSource.capabilities.attachments === "manage" ? <ConversationFilesPanel
              conversationId={conversation.id}
              onLocate={async (target) => { setShowFiles(false); await navigateToTarget(target); }}
              onInsert={insertConversationAttachment}
              initialAttachmentId={fileSearchAttachmentId}
              searchReplayKey={searchReplayKey}
            /> : <OfflineConversationFilesPanel conversationId={conversation.id} initialAttachmentId={fileSearchAttachmentId} searchReplayKey={searchReplayKey} onLocate={async (target) => { setShowFiles(false); await navigateToTarget(target); }} />}
        </FloatingWorkspacePanel>
      ) : null}
      {continuationOpen && (canManageCanonical || dataSource.mode === "offline") ? <ContinuationWorkspace key={conversationId} conversationId={conversationId} viewState={continuationView} showGuideInitially={continuationGuideRequested} offline={dataSource.mode === "offline"} onClose={() => setContinuationOpen(false)} onNavigate={async reference => {
        let messageId = reference.messageId;
        if (!messageId && reference.sequence) {
          const page = await dataSource.getDialogueIndex(conversationId, { offset: reference.sequence - 1, limit: 1 });
          messageId = page.items.find(item => item.ordinal === reference.sequence)?.message_id;
        }
        if (!messageId) return false;
        // Index navigation is an explicit destination. Cancel any startup
        // restoration before it can retry its old anchor over this jump.
        return (await navigateToTarget({ messageId, messageVersionId: reference.messageVersionId,
          blockIndex: reference.blockIndex, source: "dialogue-index", preferTocPipeline: true })).ok;
      }} restoreFocus={() => window.innerWidth < 768 ? document.querySelector<HTMLElement>("[data-reader-mobile-more-actions='true']") : document.querySelector<HTMLElement>("[data-reader-header-more-actions='true']")} /> : null}
      <AnnotationWorkspace
        conversationId={conversation.id}
        messages={messages}
        activeMessageId={activeMessageId}
        initialAnnotationId={searchAnnotationId}
        requestedView={searchParams?.get("annotation_view") === "notebook" ? "notebook" : undefined}
        searchReplayKey={searchReplayKey}
        repository={annotationRepository}
        open={annotationsOpen && !sourceEditorTarget}
        onOpenChange={setAnnotationsOpenPreservingAnchor}
        restoreFocus={restoreDesktopUtilityFocus}
        onNavigate={navigateToTarget}
      />
      {canManageCanonical ? <ConversationSplitWorkspace
        open={splitWorkspaceOpen}
        conversationId={conversation.id}
        conversationTitle={conversation.display_title || conversation.title}
        selectedMessageIds={selectedOrderedIds}
        onClose={() => setSplitWorkspaceOpen(false)}
        restoreFocus={() => document.querySelector<HTMLElement>(window.innerWidth < 768
          ? "[data-reader-mobile-more-actions='true']" : "[data-reader-header-more-actions='true']")}
        onCompleted={async () => {
          setSelectedMessageIds(new Set());
          await queryClient.invalidateQueries({ queryKey: ["conversations"] });
        }}
      /> : null}
      {canManageCanonical&&dataSource.mode==="remote"&&appendDialogTarget===conversationId ? <AppendImportDialog key={conversationId}
        open={appendDialogOpen} target={conversationId} title={conversation.display_title||conversation.title}
        onClose={closeAppendDialog}/> : null}
      {canManageCanonical ? <MessageInsertDialog
        key={messageInsertTarget?.id ?? "closed"}
        open={Boolean(messageInsertTarget)}
        conversationId={conversation.id}
        anchor={messageInsertTarget}
        revision={conversation.offline_revision}
        onClose={() => setMessageInsertTarget(null)}
        onSubmitted={async (result) => {
          const anchorMessageId = messageInsertTarget?.id;
          setMessageInsertTarget(null);
          applyConversationRevision(result.conversation.offline_revision);
          await reloadReaderWindowPreservingPosition({ preferredAnchorMessageId: anchorMessageId });
        }}
      /> : null}
      {canManageCanonical ? <TocRefreshDialog
        open={tocRefreshOpen}
        conversationId={conversation.id}
        locale={resolvedLocale}
        onClose={() => setTocRefreshOpen(false)}
        onQueued={(task, input) => setTocRefreshTask({ task, input })}
      /> : null}
      {tocRefreshTask ? <div role={tocRefreshTask.task.status === "failed" ? "alert" : "status"} aria-live="polite" className="fixed bottom-4 left-1/2 z-[275] flex max-w-[min(92vw,34rem)] -translate-x-1/2 items-center gap-3 rounded-xl border border-ui bg-raised px-4 py-3 text-sm text-primary shadow-xl"><RefreshCw className={`h-4 w-4 shrink-0 text-accent ${["queued", "processing"].includes(tocRefreshTask.task.status) ? "animate-spin" : ""}`} /><span className="min-w-0 flex-1">{tocRefreshStatusText(tocRefreshTask.task, resolvedLocale)}</span>{tocRefreshTask.task.status === "failed" ? <button type="button" onClick={() => { setTocRefreshTask(null); setTocRefreshOpen(true); }} className="min-h-10 shrink-0 rounded-lg px-3 font-medium text-accent hover:bg-[var(--accent-soft)]">{resolvedLocale === "zh-CN" ? "重试" : "Retry"}</button> : null}{tocRefreshTask.task.status === "committed" ? <button type="button" onClick={() => setTocRefreshTask(null)} className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-secondary hover:bg-subtle" aria-label={t("close")}><X className="h-4 w-4" /></button> : null}</div> : null}
      {deletedMessage ? <div role={deletedMessage.status === "restore_failed" ? "alert" : "status"} aria-live="assertive" className="fixed bottom-4 left-1/2 z-[280] flex w-max max-w-[min(92vw,30rem)] -translate-x-1/2 items-center gap-3 rounded-xl border border-ui bg-raised px-4 py-3 text-sm text-primary shadow-xl">
        <span className="min-w-0 flex-1">{deletedMessage.status === "restore_failed"
          ? (deletedMessage.error ?? (resolvedLocale === "zh-CN" ? "撤销失败，消息尚未恢复。" : "Undo failed. The message has not been restored."))
          : deletedMessage.status === "restoring" ? (resolvedLocale === "zh-CN" ? "正在恢复消息…" : "Restoring message…")
          : (resolvedLocale === "zh-CN" ? "消息已删除" : "Message deleted")}</span>
        {deletedMessage.status !== "restoring" ? <button type="button" onClick={() => void restoreReaderMessage()} className="min-h-11 shrink-0 rounded-lg px-3 font-medium text-accent hover:bg-[var(--accent-soft)]">
          {deletedMessage.status === "restore_failed" ? (resolvedLocale === "zh-CN" ? "重试" : "Retry") : (resolvedLocale === "zh-CN" ? "撤销" : "Undo")}
        </button> : null}
      </div> : null}
    </main>
  );
}

function tocRefreshStatusText(task: BackgroundTaskRead, locale: "zh-CN" | "en-US"): string {
  const zh = locale === "zh-CN";
  if (task.status === "committed") {
    const headings = Number(task.result.heading_count ?? 0);
    return zh ? `目录更新完成${headings > 0 ? `，已生成 ${headings} 个章节` : ""}。` : `Contents refreshed${headings > 0 ? ` with ${headings} sections` : ""}.`;
  }
  if (task.status === "failed") return zh ? "目录更新失败，当前目录未被替换。" : "Contents refresh failed; the current contents were not replaced.";
  if (task.status === "queued") return zh ? "目录更新任务已排队。" : "Contents refresh is queued.";
  return zh ? `正在更新目录… ${task.progress}%` : `Refreshing contents… ${task.progress}%`;
}

function deriveActiveTocItems(message: MessageListItem | undefined): TocItem[] {
  if (!message) {
    return [];
  }
  const blocks = message.render_blocks ?? message.current_version?.blocks ?? [];
  return blocks
    .filter((block) => block.block_type === "heading")
    .map((block, index) => {
      const text = readHeadingText(block);
      const level = normalizeHeadingLevel(block.data.level);
      return {
        id: `local-${message.id}-${block.block_index}`,
        heading_index: index,
        level,
        text,
        slug: `message-${message.id}-heading-${block.block_index}`,
        message_id: message.id,
        message_order_key: message.order_key,
        block_index: block.block_index,
      };
    })
    .filter((item) => item.text.trim().length > 0);
}

function readHeadingText(block: RenderBlockRead): string {
  const text = block.data.title ?? block.data.text ?? block.plain_text ?? "";
  return typeof text === "string" ? text : "";
}

function normalizeHeadingLevel(value: unknown): number {
  const level = typeof value === "number" ? value : Number(value);
  if (Number.isFinite(level)) {
    return Math.max(1, Math.min(6, level));
  }
  return 2;
}

function isEditableTarget(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && Boolean(target.closest("[data-source-editor-shell='true'], [role='dialog'], input, textarea, select, button, [contenteditable='true'], [role='textbox']"));
}

async function waitForMountedMessage(
  messageId: string,
  tokenIsCurrent: () => boolean,
  timeoutMs = 2000,
): Promise<boolean> {
  const targetId = `message-${messageId}`;
  const startedAt = window.performance.now();
  while (window.performance.now() - startedAt < timeoutMs) {
    if (!tokenIsCurrent()) return false;
    const target = document.getElementById(targetId);
    if (target?.isConnected) {
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
      return tokenIsCurrent() && target.isConnected;
    }
    await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
  }
  return false;
}

async function loadCompleteTurnWindow(
  dataSource: ReaderDataSource,
  conversationId: string,
  anchorMessageId?: string,
  targetTurnCount?: number,
  initialTurn?: Awaited<ReturnType<ReaderDataSource["getReaderTurn"]>>,
): Promise<CompleteTurnWindow> {
  return loadTurnNeighborhood(
    (anchor) => dataSource.getReaderTurn(conversationId, anchor),
    anchorMessageId,
    targetTurnCount,
    initialTurn,
  );
}

async function loadCompleteTurnWindowWithAnchorFallback(
  dataSource: ReaderDataSource,
  conversationId: string,
  anchorMessageId?: string,
  targetTurnCount?: number,
): Promise<CompleteTurnWindow> {
  try {
    return await loadCompleteTurnWindow(dataSource, conversationId, anchorMessageId, targetTurnCount);
  } catch (error) {
    // A delete/merge can legitimately invalidate the remembered message id.
    // The first turn is the safe compatibility fallback: it renders a usable
    // reader and lets the next user scroll persist a fresh anchor.
    if (!anchorMessageId || !isMissingReaderAnchorError(error)) throw error;
    return loadCompleteTurnWindow(dataSource, conversationId, undefined, targetTurnCount);
  }
}

function isMissingReaderAnchorError(error: unknown): boolean {
  return error instanceof Error && /anchor message not found|message not found/i.test(error.message);
}

function syncTurnAnchorRefs(
  window: LoadedMessageWindow,
  previousRef: { current: string | null },
  nextRef: { current: string | null },
): void {
  previousRef.current = window.turns[0]?.previous_anchor_message_id ?? null;
  nextRef.current = window.turns.at(-1)?.next_anchor_message_id ?? null;
}

function messageIdForScrollAnchor(anchor: ScrollAnchorSnapshot): string | null {
  return document.getElementById(anchor.targetId)
    ?.closest<HTMLElement>("article[data-message-id]")
    ?.dataset.messageId ?? null;
}

function captureMutationScrollAnchor(
  root: HTMLElement | null,
  current: LoadedMessageWindow,
  removedMessageIds: Set<string>,
  unstableMessageIds: Set<string>,
  preferredAnchorMessageId?: string,
): ScrollAnchorSnapshot | null {
  if (!root) return null;
  const readingAnchor = captureScrollAnchor(root, ACTIVE_READING_OFFSET);
  const readingMessageId = readingAnchor ? messageIdForScrollAnchor(readingAnchor) : null;
  if (readingAnchor && readingMessageId && !unstableMessageIds.has(readingMessageId)) {
    return readingAnchor;
  }

  const readingIndex = readingMessageId
    ? current.items.findIndex((message) => message.id === readingMessageId)
    : -1;
  const candidates = readingIndex >= 0
    ? [
        ...current.items.slice(readingIndex + 1),
        ...current.items.slice(0, readingIndex).reverse(),
      ]
    : current.items;
  const fallbackMessageId = candidates.find((message) => (
    !removedMessageIds.has(message.id) && !unstableMessageIds.has(message.id)
  ))?.id
    ?? (preferredAnchorMessageId && !removedMessageIds.has(preferredAnchorMessageId)
      ? preferredAnchorMessageId
      : current.items.find((message) => !removedMessageIds.has(message.id))?.id);
  if (!fallbackMessageId) return null;
  const target = document.getElementById(`message-${fallbackMessageId}`);
  if (!target || !root.contains(target)) return null;
  return {
    targetId: target.id,
    offset: target.getBoundingClientRect().top - root.getBoundingClientRect().top,
  };
}

function checkpointFitsWindow(root: HTMLElement | null, anchor: ScrollAnchorSnapshot): boolean {
  const target = document.getElementById(anchor.targetId);
  if (!root || !target || !root.contains(target)) return false;
  const needed = root.scrollTop + target.getBoundingClientRect().top - root.getBoundingClientRect().top - anchor.offset;
  return needed >= -1 && needed <= root.scrollHeight - root.clientHeight + 1;
}

async function acquireScrollAnchorLease(
  anchor: ScrollAnchorSnapshot,
  tokenIsCurrent: () => boolean,
): Promise<ReaderBlockLease | null> {
  const target = document.getElementById(anchor.targetId);
  const article = target?.closest<HTMLElement>("article[data-message-id]");
  const block = target?.closest<HTMLElement>("[data-block-index]");
  const messageId = article?.dataset.messageId;
  const blockIndex = block?.dataset.blockIndex === undefined
    ? Number.NaN
    : Number.parseInt(block.dataset.blockIndex, 10);
  if (!messageId || !Number.isFinite(blockIndex)) {
    return target && tokenIsCurrent()
      ? { targetId: anchor.targetId, release: () => undefined }
      : null;
  }
  return acquireReaderBlockLease(messageId, blockIndex, tokenIsCurrent);
}


function findBlockIndexById(message: MessageListItem | undefined, blockId: string | null): number | null {
  if (!message || !blockId) return null;
  const blocks = message.render_blocks ?? message.current_version?.blocks ?? [];
  return blocks.find((block) => block.id === blockId)?.block_index ?? null;
}

async function restoreFocusTransitionAnchor({
  root,
  anchor,
  tokenIsCurrent,
}: {
  root: HTMLElement | null;
  anchor: ScrollAnchorSnapshot;
  tokenIsCurrent: () => boolean;
}): Promise<boolean> {
  if (!root) return false;
  const blockTarget = parseBlockTargetId(anchor.targetId);
  const deadline = window.performance.now() + 3600;
  let alignedPasses = 0;
  let blockLease: ReaderBlockLease | null = null;

  try {
    if (blockTarget) {
      blockLease = await acquireReaderBlockLease(
        blockTarget.messageId,
        blockTarget.blockIndex,
        tokenIsCurrent,
        Math.min(1600, Math.max(100, deadline - window.performance.now())),
      );
      if (!blockLease) return false;
    }
    while (tokenIsCurrent() && window.performance.now() < deadline) {
      await restoreScrollAnchor({
        root,
        anchor,
        tokenIsCurrent,
        minimumMs: 320,
        settleMs: 160,
        timeoutMs: 900,
      });
      if (!tokenIsCurrent()) return false;

      const aligned = await focusAnchorAlignedAcrossFrames(root, anchor, tokenIsCurrent);
      alignedPasses = aligned ? alignedPasses + 1 : 0;
      // Two independently measured restore passes prevent the first width-change
      // frame from ending the transition before virtual row sizes settle.
      if (alignedPasses >= 2) return true;
      await focusTransitionDelay(120);
    }
    return tokenIsCurrent() && focusAnchorError(root, anchor) <= 24;
  } finally {
    blockLease?.release();
  }
}

async function settlePreferenceLayoutAnchor({
  root,
  anchor,
  tokenIsCurrent,
}: {
  root: HTMLElement | null;
  anchor: ScrollAnchorSnapshot;
  tokenIsCurrent: () => boolean;
}): Promise<boolean> {
  if (!root) return false;
  const startedAt = window.performance.now();
  const deadline = startedAt + 2400;
  let stableFrames = 0;
  while (tokenIsCurrent() && window.performance.now() < deadline) {
    await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
    if (!tokenIsCurrent()) return false;
    // The transition's single RAF writer owns correction. This waiter only
    // observes it; an older suspended waiter must never write after takeover.
    stableFrames = focusAnchorError(root, anchor) <= 1 ? stableFrames + 1 : 0;
    // Width/font changes update the estimator first and commit TanStack's
    // rebuilt measurement cache on the following layout pass. Keep the
    // anchor lease through that second phase instead of declaring success on
    // the first three visually stable frames.
    if (window.performance.now() - startedAt >= 1000 && stableFrames >= 8) return true;
  }
  return tokenIsCurrent() && focusAnchorError(root, anchor) <= 24;
}

function parseBlockTargetId(targetId: string): { messageId: string; blockIndex: number } | null {
  const match = /^block-(.+)-(\d+)$/.exec(targetId);
  if (!match) return null;
  const blockIndex = Number(match[2]);
  return Number.isSafeInteger(blockIndex) ? { messageId: match[1], blockIndex } : null;
}

async function focusAnchorAlignedAcrossFrames(
  root: HTMLElement,
  anchor: ScrollAnchorSnapshot,
  tokenIsCurrent: () => boolean,
): Promise<boolean> {
  for (let frame = 0; frame < 3; frame += 1) {
    await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
    if (!tokenIsCurrent() || focusAnchorError(root, anchor) > 24) return false;
  }
  return true;
}

function focusAnchorError(root: HTMLElement, anchor: ScrollAnchorSnapshot): number {
  const target = document.getElementById(anchor.targetId);
  if (!target?.isConnected) return Number.POSITIVE_INFINITY;
  const expectedTop = root.getBoundingClientRect().top + anchor.offset;
  return Math.abs(target.getBoundingClientRect().top - expectedTop);
}

function compensateScrollAnchorFrame(root: HTMLElement | null, anchor: ScrollAnchorSnapshot): void {
  if (!root) return;
  const target = document.getElementById(anchor.targetId);
  if (!target?.isConnected) return;
  const expectedTop = root.getBoundingClientRect().top + anchor.offset;
  const delta = target.getBoundingClientRect().top - expectedTop;
  if (Math.abs(delta) > 0.5) {
    root.dataset.readerLastScrollWriter = "layout";
    root.scrollTop += delta;
  }
}

function focusTransitionDelay(timeoutMs: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, timeoutMs));
}

function numberOrNull(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (typeof value !== "string" || value.trim() === "") {
    return null;
  }
  const number = Number.parseInt(value, 10);
  return Number.isFinite(number) ? number : null;
}

function locallyResolvableMessage(items: MessageListItem[], target: NavigateTarget): MessageListItem | undefined {
  const message = items.find((item) => item.id === target.messageId);
  if (!message) return undefined;
  const currentVersionId = message.current_version?.id;
  if (!target.messageVersionId || target.messageVersionId !== currentVersionId) return undefined;
  const blocks = message.render_blocks ?? [];
  if (target.renderBlockId && !blocks.some((block) => block.id === target.renderBlockId)) return undefined;
  if (target.blockIndex !== undefined && !blocks.some((block) => block.block_index === target.blockIndex)) return undefined;
  // A stable block identity or index is required. Quote-only anchors still
  // need server remapping so duplicate text never picks an arbitrary match.
  if (target.renderBlockId || target.blockIndex !== undefined) return message;
  return undefined;
}

function navigationTargetIdentity(target: NavigateTarget): string {
  return JSON.stringify([
    target.source,
    target.annotationId,
    target.messageId,
    target.messageVersionId,
    target.renderBlockId,
    target.blockIndex,
    target.characterOffset,
    target.endCharacterOffset,
    target.quote,
    target.prefix,
    target.suffix,
  ]);
}

function formatConversationTitle(conversation: Pick<ConversationDetail, "title" | "display_title" | "project_name">): string {
  const title = (conversation.display_title || conversation.title || APP_TITLE).trim() || APP_TITLE;
  const project = conversation.project_name?.trim();
  return project ? `${project} / ${title}` : title;
}

function readerCacheIdentity(dataSource: ReaderDataSource, conversation?: Pick<ConversationDetail, "offline_revision" | "render_version">): string {
  return `${dataSource.mode}:${conversation?.offline_revision ?? "unknown"}:${conversation?.render_version ?? "unknown"}`;
}

function setNavigationStage(root: HTMLElement | null, stage: string): void {
  if (root) root.dataset.navigationStage = stage;
}

function setReaderEdgeStage(root: HTMLElement | null, stage: string): void {
  if (root) root.dataset.readerEdgeStage = stage;
}

function edgeCancellationReason(
  current: LoadedMessageWindow,
  generation: number,
  owner: "previous" | "next" | null,
  direction: ScrollDirection,
  expectedOwner: "previous" | "next",
): string {
  if (current.generation !== generation) return "generation";
  if (owner !== expectedOwner) return "ownership";
  if (expectedOwner === "previous" && direction === "down") return "direction";
  if (expectedOwner === "next" && direction === "up") return "direction";
  return "timeout";
}

function buildReaderUrl(basePath: string, location: { conversationId: string; messageId?: string; blockIndex?: number; characterOffset?: number }): string {
  const params = new URLSearchParams();
  if (basePath === "/library") params.set("conversationId", location.conversationId);
  if (location.messageId) params.set("messageId", location.messageId);
  if (location.blockIndex !== undefined) params.set("blockIndex", String(location.blockIndex));
  if (location.characterOffset !== undefined) params.set("characterOffset", String(location.characterOffset));
  const query = params.toString();
  return query ? `${basePath}?${query}` : basePath;
}


function navigationFailureCopy(
  reason: NavigationResult["reason"] | null,
  locale: string,
  attachment: boolean,
): string {
  // Keep the recovery wording explicit for stale attachment references while
  // preserving compatibility with existing UI-contract checks.
  // 附件引用已失效，当前正文保持不变。
  if (locale === "zh-CN") {
    if (attachment || reason === "attachment-not-found") return "附件引用已失效，当前正文已保留。";
    if (reason === "ambiguous") return "存在多个可能位置，请选择具体引用。";
    if (reason === "target-context-failed" || reason === "target-not-mounted") return "无法定位该消息，它可能已被删除或合并；当前正文已保留。";
    if (reason === "target-not-aligned") return "未能将目标移到可见位置。请重试或打开所在消息。";
    if (reason === "block-not-found" || reason === "stale-anchor") return "消息版本已变化，无法定位原始正文位置。";
    return "无法加载目标内容，当前正文已保留。";
  }
  if (attachment || reason === "attachment-not-found") return "The attachment reference is no longer valid. The current reader content was preserved.";
  if (reason === "ambiguous") return "Multiple matching positions were found. Choose a specific reference.";
  if (reason === "target-context-failed" || reason === "target-not-mounted") return "Unable to locate this message. It may have been deleted or merged; the current reader content was preserved.";
  if (reason === "target-not-aligned") return "The target could not be brought into view. Retry or open its message.";
  if (reason === "block-not-found" || reason === "stale-anchor") return "The message version changed, so the exact position could not be located.";
  return "Unable to load the target content. The current reader content was preserved.";
}

function Spinner({ dark = false }: { dark?: boolean }) {
  return (
    <span
      className={`h-4 w-4 animate-spin rounded-full border-2 border-current/25 ${dark ? "border-t-current" : "border-t-[var(--accent)]"}`}
    />
  );
}

function TabletReaderNavigationDrawer({
  open,
  label,
  closeLabel,
  onClose,
  restoreFocus,
  header,
  status,
  children,
}: {
  open: boolean;
  label: string;
  closeLabel: string;
  onClose: () => void;
  restoreFocus: () => HTMLElement | null;
  header: React.ReactNode;
  status?: React.ReactNode;
  children: React.ReactNode;
}) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  useDialogFocus({ open, rootRef: panelRef, onClose, restoreFocus });
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 hidden justify-end bg-black/25 md:flex xl:hidden">
      <button type="button" data-dialog-backdrop aria-label={closeLabel} className="absolute inset-0" onPointerDown={onClose} />
      <ResizableDockPanel storageKey="chat-reader:reader-navigation-width" defaultSize={448} minSize={320} maxSize={() => Math.min(720, window.innerWidth * 0.6)} side="left" className="relative z-10 border-l border-ui bg-page shadow-2xl">
        <section ref={panelRef} role="dialog" aria-modal="true" aria-label={label} tabIndex={-1} className="flex h-full w-full flex-col outline-none">
          <header className="shrink-0 border-b border-ui bg-surface p-4">{header}</header>
          {status ? <div className="shrink-0 px-4 py-2" aria-live="polite">{status}</div> : null}
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden px-4 pb-4">{children}</div>
        </section>
      </ResizableDockPanel>
    </div>
  );
}

function ReaderState({
  title,
  detail,
  action,
}: {
  title: string;
  detail: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="rounded-lg border border-ui bg-surface p-5">
      <h2 className="text-base font-semibold text-primary">{title}</h2>
      <p className="mt-2 text-sm leading-6 text-secondary">{detail}</p>
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}

function ReaderLoadingShell({ progress, embedded = false }: { progress: number; embedded?: boolean }) {
  const t = useTranslations();
  const workspace = useWorkspaceShell();
  const [mobileSidebarOpenSignal, setMobileSidebarOpenSignal] = useState(0);
  const inWorkspace = embedded || workspace.embedded;
  return (
    <main className={`flex min-h-0 min-w-0 overflow-hidden bg-page text-primary ${inWorkspace ? "h-full w-full flex-1" : "h-screen w-screen"}`}>
      {!inWorkspace ? <ProjectSidebar mobileOpenSignal={mobileSidebarOpenSignal} showMobileTrigger={false} /> : null}
      <section className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <div className="absolute inset-x-0 top-0 z-10 h-0.5 bg-subtle">
          <div className="h-full bg-accent transition-[width] duration-300" style={{ width: `${progress}%` }} />
        </div>
        {!inWorkspace ? <MobilePageHeader title="Chat Reader" description={t("loadingMessages")} onOpenSidebar={() => setMobileSidebarOpenSignal((value) => value + 1)} className="md:hidden" /> : null}
        <div className="mx-auto w-full max-w-3xl animate-pulse space-y-10 px-3 py-12 sm:px-6 md:py-20">
          <div className="h-5 w-48 rounded bg-subtle" />
          <div className="ml-auto h-28 w-full rounded-2xl bg-subtle sm:w-2/3" />
          <div className="space-y-3">
            <div className="h-4 w-full rounded bg-subtle" />
            <div className="h-4 w-5/6 rounded bg-subtle" />
            <div className="h-4 w-3/4 rounded bg-subtle" />
          </div>
        </div>
      </section>
    </main>
  );
}
