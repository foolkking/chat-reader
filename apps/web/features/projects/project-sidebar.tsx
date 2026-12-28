"use client";

import { useScopedSort } from "../../components/use-scoped-sort";
import { rowDragListeners } from "../../components/list-row-gestures";
import { useNavigationDeviceState } from "../../components/navigation-device-state";
import { useInteractionDialog } from "../../components/interaction-dialog-provider";
import { authenticationGeneration } from "../../lib/offline-access";

import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  TouchSensor,
  closestCenter,
  pointerWithin,
  rectIntersection,
  useDraggable,
  useDroppable,
  useDndContext,
  useSensor,
  useSensors,
  type DragEndEvent,
  type CollisionDetection,
  type DragOverEvent,
  type DragStartEvent,
} from "@dnd-kit/core";
import { CSS } from "@dnd-kit/utilities";
import { SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { Archive, ChevronDown, ChevronRight, Command, Folder, Import, ListTodo, PanelLeftClose, Plus, X } from "lucide-react";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import {
  ApiRequestError,
  createProject,
  getConversations,
  getProjectConversations,
  changeConversationOrder, getConversationOrder, updateProject,
  getProjects,
  placeConversation,
  placeProject,
} from "../../lib/api";
import type { ConversationCreateResponse, ConversationListItem, ProjectConversationRead, ProjectRead } from "../../lib/types";
import { ConversationActionMenu } from "../conversations/conversation-action-menu";
import { SidebarMetadataHost } from "../conversations/conversation-metadata-dialog";
import { ConversationPlacementSurface, useConversationPlacement, type ConversationPlacementController } from "../conversations/conversation-placement";
import { NewConversationDialog } from "../conversations/new-conversation-dialog";
import { ImportTaskMonitor } from "../import/import-task-monitor";
import { ProjectSymbol } from "./project-symbol";
import { TaskCenterDialog } from "../import/task-center-dialog";
import { ReaderSidebarFrame } from "../../components/reader-sidebar-frame";
import { SidebarPreferences } from "../../components/sidebar-preferences";
import { useTranslations } from "../../components/preferences-provider";
import { usePreferences } from "../../components/preferences-provider";
import { useImportDialog } from "../../components/import-dialog-provider";
import { SidebarSearch } from "../search/sidebar-search";
import { ConversationSortMenu, ProjectSortMenu } from "../../components/sort-menu";
import { formatActivityTime, fullActivityTime, sortTimeLabel } from "../../lib/activity-time";
import { ProjectActionMenu, ProjectArchiveFeedback, useProjectArchive, type ProjectArchiveController } from "./project-action-menu";
import { projectMutationError } from "./project-error-copy";
import { flattenPages, type ListPage } from "../../lib/list-pagination";

type DragConversation = { activeType: "conversation"; id: string; title: string; description?: string; projectName?: string | null; projectId: string | null; projectPinned: boolean; globalPinned: boolean; offlineRevision: number; orderVersion?: string };
type DragProject = { activeType: "project"; id: string; orderVersion?: string | null };
type ProjectOrderDrop = { dropType: "project-order-slot"; projectId: string };
type ConversationContainerDrop = { dropType: "project-conversation-container" | "unclassified-container"; projectId: string | null };
type ConversationInsertDrop = { dropType: "conversation-insert-slot"; projectId: string | null; beforeConversationId: string | null; afterConversationId: string | null };
type ConversationRowDrop = { dropType: "conversation-row"; projectId: string | null; conversationId: string; beforeConversationId: string; afterConversationId: string | null };
type DropData = ProjectOrderDrop | ConversationContainerDrop | ConversationInsertDrop | ConversationRowDrop;
type DropIntent =
  | { kind: "project-order"; projectId: string }
  | { kind: "conversation-placement"; projectId: string | null; beforeId: string | null; afterId: string | null };

type ConversationMove = {
  conversationId: string;
  projectId: string | null;
  sourceProjectId: string | null;
  offlineRevision: number;
  beforeId?: string;
  afterId?: string;
  reversed?: boolean;
};

const sidebarCollisionDetection: CollisionDetection = (args) => {
  const activeType = (args.active.data.current as DragConversation | DragProject | undefined)?.activeType;
  const droppableContainers = args.droppableContainers.filter((container) => {
    const drop = container.data.current as DropData | undefined;
    const dropType = drop?.dropType;
    return activeType === "project"
      ? dropType === "project-order-slot"
      : (dropType === "conversation-insert-slot" || dropType === "conversation-row" || dropType === "project-conversation-container" || dropType === "unclassified-container")
        && !(dropType === "conversation-row" && drop?.conversationId === String(args.active.id).replace(/^conversation:/, ""));
  });
  const scoped = { ...args, droppableContainers };
  const collisions = pointerWithin(scoped);
  const fallback = collisions.length ? collisions : rectIntersection(scoped);
  const centered = fallback.length ? fallback : closestCenter(scoped);
  return [...centered].sort((left, right) => dropPriority(left.data?.droppableContainer.data.current as DropData | undefined) - dropPriority(right.data?.droppableContainer.data.current as DropData | undefined));
};

function dropPriority(drop: DropData | undefined): number {
  if (drop?.dropType === "conversation-insert-slot") return 0;
  if (drop?.dropType === "conversation-row") return 1;
  if (drop?.dropType === "project-conversation-container") return 2;
  if (drop?.dropType === "unclassified-container") return 3;
  return 4;
}

function dropIntentFromData(drop: DropData | undefined): DropIntent | null {
  if (!drop) return null;
  if (drop.dropType === "project-order-slot") return { kind: "project-order", projectId: drop.projectId };
  if (drop.dropType === "conversation-insert-slot") {
    return { kind: "conversation-placement", projectId: drop.projectId, beforeId: drop.beforeConversationId, afterId: drop.afterConversationId };
  }
  if (drop.dropType === "conversation-row") {
    return { kind: "conversation-placement", projectId: drop.projectId, beforeId: drop.beforeConversationId, afterId: drop.afterConversationId };
  }
  return { kind: "conversation-placement", projectId: drop.projectId, beforeId: null, afterId: null };
}

export function MobileSidebarTrigger({
  onOpen,
  className = "",
}: {
  onOpen: () => void;
  className?: string;
}) {
  const t = useTranslations();
  return (
    <button
      type="button"
      aria-label={t("openSidebar")}
      title={t("openSidebar")}
      data-testid="mobile-sidebar-button"
      onClick={onOpen}
      className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-ui bg-surface text-xs font-semibold text-primary shadow-sm focus:outline-none focus:ring-2 focus:ring-[var(--focus)] md:hidden ${className}`}
    >
      CR
    </button>
  );
}

const SidebarMenuOrder = createContext<(() => () => void) | undefined>(undefined);

// A late preference response must not unmount a focused row or its parent
// branch mid-gesture. Hold only sort arguments, never rows or permissions.
function useSidebarMenuOrder(sorting: ReturnType<typeof useScopedSort>) {
  const { conversationSortMode: mode, conversationSortDirection: direction } = sorting;
  const { projectSortMode, projectSortDirection } = usePreferences();
  const holdParent = useContext(SidebarMenuOrder);
  const order = useMemo(() => ({ mode, direction, projectSortMode, projectSortDirection }),
    [mode, direction, projectSortMode, projectSortDirection]);
  const [held, setHeld] = useState<(typeof order & { epoch: number }) | null>(null);
  const current = held && held.epoch === authenticationGeneration() ? held : order;
  const hold = useCallback(() => {
    const releaseParent = holdParent?.();
    const ticket = { ...current, epoch: authenticationGeneration() };
    setHeld(ticket);
    return () => {
      releaseParent?.();
      setHeld(active => active === ticket ? null : active);
    };
  }, [current, holdParent]);
  return { conversationSortMode: current.mode, conversationSortDirection: current.direction,
    projectSortMode: current.projectSortMode, projectSortDirection: current.projectSortDirection, hold };
}

export function ProjectSidebar({
  currentProjectId,
  currentProjectDropTargetId,
  onImportClick,
  readerMode = false,
  mobileOpenSignal = 0,
  showMobileTrigger = false,
}: {
  currentProjectId?: string;
  currentProjectDropTargetId?: string;
  onImportClick?: () => void;
  readerMode?: boolean;
  mobileOpenSignal?: number;
  showMobileTrigger?: boolean;
}) {
  const t = useTranslations();
  const { openImportDialog } = useImportDialog();
  const { resolvedLocale, navigationSort, setProjectSort } = usePreferences();
  const { confirm } = useInteractionDialog();
  const unclassified = useScopedSort("unclassified");
  const { setSort: setUnclassifiedSort } = unclassified;
  const queryClient = useQueryClient();
  const pathname = usePathname();
  const router = useRouter();
  const [name, setName] = useState("");
  const [showMobileDrawer, setShowMobileDrawer] = useState(false);
  // Quick actions and browser history navigate outside a sidebar link. Keep
  // the persistent workspace, but never leave its drawer over the new page.
  useEffect(() => setShowMobileDrawer(false), [pathname]);
  const [showProjectForm, setShowProjectForm] = useState(false);
  const [showNewConversation, setShowNewConversation] = useState(false);
  const [showTaskCenter, setShowTaskCenter] = useState(false);
  useEffect(() => {
    const openTasks = () => { setShowMobileDrawer(false); setShowTaskCenter(true); };
    window.addEventListener("chat-reader:open-task-center", openTasks);
    return () => window.removeEventListener("chat-reader:open-task-center", openTasks);
  }, []);
  const [desktopExpanded, setDesktopExpanded] = useState(!readerMode);
  const [expandedProjects, setExpandedProjects] = useState<Set<string>>(new Set(currentProjectId ? [currentProjectId] : []));
  const [savedExpanded, saveExpanded] = useNavigationDeviceState<string[]>("expanded-projects", [], (value): value is string[] => Array.isArray(value) && value.length <= 5000 && value.every(id => typeof id === "string"));
  useEffect(() => { setExpandedProjects(new Set(savedExpanded)); }, [savedExpanded]);
  useEffect(() => {
    if (currentProjectId) setExpandedProjects(current => new Set(current).add(currentProjectId));
  }, [currentProjectId]);
  const [activeDrag, setActiveDrag] = useState<DragConversation | DragProject | null>(null);
  const dragOrigin = useRef<DragConversation | DragProject | null>(null);
  const [activeDragSize, setActiveDragSize] = useState<{ width: number; height: number } | null>(null);
  const [dropIntent, setDropIntent] = useState<DropIntent | null>(null);
  const dropIntentRef = useRef<DropIntent | null>(null);
  const [dragError, setDragError] = useState<string | null>(null);
  const [dragNotice, setDragNotice] = useState<string | null>(null);
  const dragNoticeTimerRef = useRef<number | null>(null);
  const autoExpandRef = useRef<{ projectId: string; timer: ReturnType<typeof setTimeout> } | null>(null);
  const pendingGlobalSearchFocusRef = useRef(false);
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 250, tolerance: 8 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const { conversationSortMode, conversationSortDirection, projectSortMode, projectSortDirection, hold } = useSidebarMenuOrder(unclassified);
  const projectsQuery = useQuery({
    queryKey: ["projects", projectSortMode, projectSortDirection],
    queryFn: ({ signal }) => getProjects({ sort: projectSortMode, direction: projectSortDirection }, signal),
    refetchOnReconnect: "always",
    // Keep droppable project rows mounted while a background refresh runs.
    // Unmounting a target mid-drag makes dnd-kit fall back to the unclassified
    // container and loses the placement intent.
    placeholderData: (previous) => previous,
  });
  const pageSize = 100;
  const conversationsQuery = useInfiniteQuery({
    queryKey: ["conversations", "history", conversationSortMode, conversationSortDirection],
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }): Promise<ListPage<ConversationListItem>> => {
      const rows = await getConversations({
        scope: "unclassified", sort: conversationSortMode, direction: conversationSortDirection,
        limit: pageSize + 1, offset: pageParam,
      }, signal);
      return { items: rows.slice(0, pageSize), offset: pageParam, hasMore: rows.length > pageSize };
    },
    refetchOnReconnect: "always",
    getNextPageParam: (lastPage) => lastPage.hasMore ? lastPage.offset + pageSize : undefined,
  });
  const createMutation = useMutation({
    mutationFn: createProject,
    onSuccess: (project) => {
      setName("");
      setShowProjectForm(false);
      setExpandedProjects((current) => new Set(current).add(project.id));
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });
  const moveMutation = useMutation({
    mutationFn: ({ conversationId, projectId, beforeId, afterId, reversed, offlineRevision }: ConversationMove) =>
      placeConversation(conversationId, {
        target_project_id: projectId,
        target_section: "normal",
        // Keep screen order in the optimistic pages. Only the API uses ascending ranks.
        before_conversation_id: (reversed ? afterId : beforeId) ?? null,
        after_conversation_id: (reversed ? beforeId : afterId) ?? null,
        expected_offline_revision: offlineRevision,
      }),
    onMutate: async (variables) => {
      setDragError(null);
      clearDragNotice();
      await Promise.all([
        queryClient.cancelQueries({ queryKey: ["projects"] }),
        queryClient.cancelQueries({ queryKey: ["project-conversations"] }),
        queryClient.cancelQueries({ queryKey: ["conversations", "history"] }),
      ]);
      const projectSnapshots = queryClient.getQueriesData<ProjectRead[]>({ queryKey: ["projects"] });
      const branchSnapshots = queryClient.getQueriesData<InfiniteData<ListPage<ProjectConversationRead>>>({ queryKey: ["project-conversations"] });
      const historySnapshots = queryClient.getQueriesData<InfiniteData<ListPage<ConversationListItem>>>({ queryKey: ["conversations", "history"] });
      const targetProject = projects.find((project) => project.id === variables.projectId);
      const optimisticConversation = findConversationInSnapshots(variables.conversationId, branchSnapshots, historySnapshots);
      if (optimisticConversation) {
        const moved: ConversationListItem = {
          ...optimisticConversation,
          project_id: variables.projectId,
          project_name: targetProject?.name ?? null,
          offline_revision: optimisticConversation.offline_revision + 1,
        };
        const movedProjectConversation: ProjectConversationRead = {
          ...moved,
          project_relation: {
            is_pinned: false,
            pinned_at: null,
            added_at: isProjectConversation(optimisticConversation)
              ? optimisticConversation.project_relation.added_at
              : new Date().toISOString(),
            sort_order: isProjectConversation(optimisticConversation)
              ? optimisticConversation.project_relation.sort_order
              : 0,
          },
        };
        for (const [key, data] of branchSnapshots) {
          if (!data) continue;
          const projectId = String(key[1] ?? "");
          queryClient.setQueryData(key, patchPagedRows(
            data, variables.conversationId,
            projectId === variables.projectId ? movedProjectConversation : undefined,
            variables.beforeId, variables.afterId,
          ));
        }
        for (const [key, data] of historySnapshots) {
          if (!data) continue;
          queryClient.setQueryData(key, patchPagedRows(
            data, variables.conversationId, variables.projectId === null ? moved : undefined,
            variables.beforeId, variables.afterId,
          ));
        }
      }
      for (const [key, rows] of projectSnapshots) {
        if (!rows || variables.sourceProjectId === variables.projectId) continue;
        queryClient.setQueryData(key, rows.map((project) => ({
          ...project,
          conversation_count: project.id === variables.sourceProjectId
            ? Math.max(0, project.conversation_count - 1)
            : project.id === variables.projectId
              ? project.conversation_count + 1
              : project.conversation_count,
        })));
      }
      return { projectSnapshots, branchSnapshots, historySnapshots };
    },
    onSuccess: (_result, variables) => {
      const movedProjectId = variables.projectId;
      if (typeof movedProjectId === "string") setExpandedProjects((current) => new Set(current).add(movedProjectId));
      const targetName = projects.find((project) => project.id === movedProjectId)?.name;
      showDragNotice(movedProjectId
        ? (resolvedLocale === "zh-CN" ? `已移入「${targetName ?? "项目"}」` : `Moved to “${targetName ?? "project"}”`)
        : (resolvedLocale === "zh-CN" ? "已移至未分类" : "Moved to unclassified"));
    },
    onError: (error, _variables, context) => {
      for (const [key, value] of context?.projectSnapshots ?? []) queryClient.setQueryData(key, value);
      for (const [key, value] of context?.branchSnapshots ?? []) queryClient.setQueryData(key, value);
      for (const [key, value] of context?.historySnapshots ?? []) queryClient.setQueryData(key, value);
      setDragError(formatMoveError(error, resolvedLocale === "zh-CN"));
    },
    onSettled: () => {
      void refreshSidebar();
    },
  });

  useEffect(() => {
    if (currentProjectId) setExpandedProjects((current) => new Set(current).add(currentProjectId));
  }, [currentProjectId]);

  useEffect(() => () => {
    if (dragNoticeTimerRef.current !== null) window.clearTimeout(dragNoticeTimerRef.current);
    if (autoExpandRef.current) window.clearTimeout(autoExpandRef.current.timer);
    dragNoticeTimerRef.current = null;
    autoExpandRef.current = null;
  }, []);

  useEffect(() => {
    if (mobileOpenSignal > 0) setShowMobileDrawer(true);
  }, [mobileOpenSignal]);

  useEffect(() => {
    if (!readerMode) return;
    try {
      setDesktopExpanded(window.localStorage.getItem("chat-reader:reader-sidebar-expanded") === "true");
    } catch { /* The online workspace also works when browser storage is disabled. */ }
  }, [currentProjectId, readerMode]);

  useEffect(() => {
    if (!readerMode) return;
    const openGlobalSearch = () => {
      const existingInput = document.querySelector<HTMLInputElement>('[data-testid="sidebar-global-search"]');
      if (existingInput) {
        existingInput.focus();
        return;
      }
      pendingGlobalSearchFocusRef.current = true;
      if (window.matchMedia("(max-width: 767px)").matches) {
        setShowMobileDrawer(true);
      } else {
        setDesktopExpanded(true);
      }
    };
    window.addEventListener("chat-reader:focus-global-search", openGlobalSearch);
    return () => window.removeEventListener("chat-reader:focus-global-search", openGlobalSearch);
  }, [readerMode]);

  useEffect(() => {
    if (!pendingGlobalSearchFocusRef.current || (!desktopExpanded && !showMobileDrawer)) return;
    const frame = window.requestAnimationFrame(() => {
      const input = document.querySelector<HTMLInputElement>('[data-testid="sidebar-global-search"]');
      if (!input) return;
      pendingGlobalSearchFocusRef.current = false;
      input.focus();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [desktopExpanded, showMobileDrawer]);

  function setReaderSidebarExpanded(expanded: boolean) {
    setDesktopExpanded(expanded);
    if (readerMode) {
      try { window.localStorage.setItem("chat-reader:reader-sidebar-expanded", String(expanded)); } catch { /* Optional preference. */ }
    }
  }

  const projectsUnavailable = projectsQuery.isError && isSidebarReadUnavailable(projectsQuery.error);
  const conversationsUnavailable = conversationsQuery.isError && isSidebarReadUnavailable(conversationsQuery.error);
  const projects = useMemo(() => projectsUnavailable ? [] : (projectsQuery.data ?? []).filter((project) => !project.is_default && !project.is_archived), [projectsQuery.data, projectsUnavailable]);
  const conversations = conversationsUnavailable ? [] : flattenPages(conversationsQuery.data?.pages);
  const projectArchive = useProjectArchive({ projects, unavailable: projectsUnavailable, onChanged: refreshSidebar });
  const placement = useConversationPlacement({ scope: "sidebar:" + (pathname ?? ""), unavailable: projectsUnavailable || conversationsUnavailable, onChanged: refreshSidebar });

  async function refreshSidebar() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["conversations", "history"] }),
      queryClient.invalidateQueries({ queryKey: ["conversations"] }),
      queryClient.invalidateQueries({ queryKey: ["projects"] }),
      queryClient.invalidateQueries({ queryKey: ["project-conversations"] }),
      queryClient.invalidateQueries({ queryKey: ["conversation-order"] }),
    ]);
  }

  function handleDragStart(event: DragStartEvent) {
    setDragError(null);
    clearDragNotice();
    window.dispatchEvent(new Event("reader:dnd-start"));
    const raw = event.active.data.current as DragConversation | DragProject | undefined;
    dragOrigin.current = raw ? { ...raw } : null;
    if (raw?.activeType === "conversation" || raw?.activeType === "project") setActiveDrag(raw);
    const fallbackNode = raw?.activeType === "project"
      ? document.querySelector<HTMLElement>(`[data-testid="project-order-slot-${raw.id}"] .reader-interactive-row`)
      : raw?.activeType === "conversation"
        ? document.querySelector<HTMLElement>(`[data-testid="conversation-row-${raw.id}"]`)
        : null;
    const initial = event.active.rect.current.initial
      ?? event.active.rect.current.translated
      ?? fallbackNode?.getBoundingClientRect();
    setActiveDragSize(initial ? { width: initial.width, height: initial.height } : null);
    updateDropIntent(null);
  }

  async function handleDragEnd(event: DragEndEvent) {
    const account = authenticationGeneration();
    const projectDrag = dragOrigin.current?.activeType === "project" ? dragOrigin.current : undefined;
    const intent = dropIntentRef.current;
    updateDropIntent(null);
    if (projectDrag?.activeType === "project") {
      const targetId = intent?.kind === "project-order" ? intent.projectId : null;
      if (targetId && targetId !== projectDrag.id) await reorderProject(projectDrag.id, targetId, event, projectDrag.orderVersion);
      dragOrigin.current = null;
      setActiveDrag(null);
      setActiveDragSize(null);
      clearAutoExpand();
      return;
    }
    const data = dragOrigin.current?.activeType === "conversation" ? dragOrigin.current : undefined;
    dragOrigin.current = null;
    setActiveDrag(null);
    setActiveDragSize(null);
    clearAutoExpand();
    if (!data || data.activeType !== "conversation" || intent?.kind !== "conversation-placement") return;
    const projectId = intent.projectId;
    if (projectId === data.projectId && !intent.beforeId && !intent.afterId) return;
    if (intent.beforeId || intent.afterId) {
      const projectSort = projectId ? projectsQuery.data?.find(item => item.id === projectId)?.conversation_sort ?? navigationSort.project_default : navigationSort.unclassified;
      if (projectId === data.projectId && projectSort.mode !== "custom") {
        if (await confirm({ title: resolvedLocale === "zh-CN" ? "切换此范围为手动排序？" : "Switch this scope to manual order?",
          description: resolvedLocale === "zh-CN" ? "恢复保存的位置；首次使用按当前完整列表建立。切换后请再次移动。" : "Restore saved positions, or initialize the complete current list. Move again after switching." })) {
          try {
            if (account !== authenticationGeneration()) return;
            if (!projectId) await setUnclassifiedSort("custom", "asc");
            else {
              const project = projectsQuery.data?.find(item => item.id === projectId);
              if (!project) throw new Error("Project unavailable");
              const scope = { scope: "project" as const, project_id: projectId };
              const snapshot = await getConversationOrder(scope);
              if (account !== authenticationGeneration()) return;
              if (!snapshot.initialized) await changeConversationOrder({ ...scope, expected_version: snapshot.version, initialize_from: projectSort });
              if (account !== authenticationGeneration()) return;
              await updateProject(projectId, { conversation_sort: { mode: "custom", direction: "asc" }, expected_sort_revision: project.sort_revision ?? 1 });
              await queryClient.invalidateQueries({ queryKey: ["projects"] });
              await queryClient.invalidateQueries({ queryKey: ["conversation-order"] });
            }
          } catch { setDragError(resolvedLocale === "zh-CN" ? "排序保存未确认，请刷新后核对。" : "Sort save unconfirmed. Refresh to check."); }
        }
        return;
      }
      const target = projectId
        ? queryClient.getQueryData<InfiniteData<ListPage<ProjectConversationRead>>>(["project-conversations", projectId, projectSort.mode, projectSort.direction])
        : conversationsQuery.data;
      const rows = flattenPages<ConversationListItem>(target?.pages);
      if ([intent.beforeId, intent.afterId].some(id => id && !rows.some(row => row.id === id))) {
        setDragError(resolvedLocale === "zh-CN" ? "顺序已变化，请刷新后重试。" : "Order changed. Refresh and retry.");
        return;
      }
      const pinned = projectId ? projectId === data.projectId && data.projectPinned : data.globalPinned;
      const anchor = (id: string | null) => {
        const row = rows.find(item => item.id === id);
        if (!row || row.id === data.id) return undefined;
        const rowPinned = projectId && isProjectConversation(row) ? row.project_relation.is_pinned : row.is_global_pinned;
        return rowPinned === pinned ? row.id : undefined;
      };
      const before = anchor(intent.beforeId);
      const after = anchor(intent.afterId);
      if (!before && !after) {
        if (intent.beforeId === data.id || intent.afterId === data.id) return;
        setDragError(resolvedLocale === "zh-CN" ? "请在同一置顶分组内选择有效位置，或拖到目录标题。" : "Choose a position in the same pin group or drop on the directory heading.");
        return;
      }
      if (projectId === data.projectId) {
        if (!data.orderVersion) { setDragError(resolvedLocale === "zh-CN" ? "顺序状态未确认，请刷新。" : "Order unconfirmed. Refresh first."); return; }
        try {
          await changeConversationOrder({ scope: projectId ? "project" : "unclassified", ...(projectId ? { project_id: projectId } : {}), expected_version: data.orderVersion, conversation_id: data.id,
            before_id: (projectSort.direction === "desc" ? after : before) ?? null, after_id: (projectSort.direction === "desc" ? before : after) ?? null });
          await queryClient.invalidateQueries({ queryKey: ["conversation-order"] });
          await queryClient.invalidateQueries({ queryKey: ["project-conversations"] });
          await queryClient.invalidateQueries({ queryKey: ["conversations"] });
        } catch { setDragError(resolvedLocale === "zh-CN" ? "顺序已变化，请刷新后重试。" : "Order changed. Refresh and retry."); }
        return;
      }
      moveMutation.mutate({
        conversationId: data.id,
        projectId,
        sourceProjectId: data.projectId,
        beforeId: before,
        // Automatic views can display neighbors that are unrelated in saved manual order.
        afterId: projectSort.mode === "custom" || !before ? after : undefined,
        reversed: projectSort.mode === "custom" && projectSort.direction === "desc",
        offlineRevision: data.offlineRevision,
      });
      return;
    }
    moveMutation.mutate({ conversationId: data.id, projectId, sourceProjectId: data.projectId, offlineRevision: data.offlineRevision });
  }

  function handleDragOver(event: DragOverEvent) {
    const active = event.active.data.current as DragConversation | DragProject | undefined;
    const nextIntent = dropIntentFromData(event.over?.data.current as DropData | undefined);
    updateDropIntent(nextIntent);
    const projectId = nextIntent?.kind === "conversation-placement" ? nextIntent.projectId : null;
    if (active?.activeType !== "conversation" || !projectId || expandedProjects.has(projectId)) {
      clearAutoExpand();
      return;
    }
    if (autoExpandRef.current?.projectId === projectId) return;
    clearAutoExpand();
    autoExpandRef.current = {
      projectId,
      timer: setTimeout(() => {
        setExpandedProjects((current) => new Set(current).add(projectId));
        autoExpandRef.current = null;
      }, 650),
    };
  }

  function updateDropIntent(intent: DropIntent | null) {
    dropIntentRef.current = intent;
    setDropIntent(intent);
  }

  function clearAutoExpand() {
    if (autoExpandRef.current) clearTimeout(autoExpandRef.current.timer);
    autoExpandRef.current = null;
  }

  function showDragNotice(message: string) {
    clearDragNotice();
    setDragNotice(message);
    dragNoticeTimerRef.current = window.setTimeout(() => {
      dragNoticeTimerRef.current = null;
      setDragNotice(null);
    }, 3200);
  }

  function clearDragNotice() {
    if (dragNoticeTimerRef.current !== null) {
      window.clearTimeout(dragNoticeTimerRef.current);
      dragNoticeTimerRef.current = null;
    }
    setDragNotice(null);
  }

  async function reorderProject(activeId: string, targetId: string, event: DragEndEvent, version?: string | null) {
    const account = authenticationGeneration();
    if (projectSortMode !== "custom" || projectSortDirection !== "asc") {
      if (await confirm({ title: resolvedLocale === "zh-CN" ? "切换项目为手动排序？" : "Switch projects to manual order?",
        description: resolvedLocale === "zh-CN" ? "恢复保存的项目位置。切换后再次移动；不改变项目内对话的排序。" : "Restore saved project positions, then move again. Conversation sorting stays unchanged." })) {
        if (account !== authenticationGeneration()) return;
        try { await setProjectSort("custom", "asc"); } catch { if (account === authenticationGeneration()) setDragError(resolvedLocale === "zh-CN" ? "排序保存未确认。" : "Sort save unconfirmed."); }
      }
      return;
    }
    const activeRect = event.active.rect.current.translated;
    if (!version) { setDragError(resolvedLocale === "zh-CN" ? "请刷新项目顺序后再移动。" : "Refresh the project order before moving."); return; }
    const beforeTarget = !activeRect || activeRect.top + activeRect.height / 2 < event.over!.rect.top + event.over!.rect.height / 2;
    const remaining = projects.filter((project) => project.id !== activeId);
    const targetIndex = remaining.findIndex((project) => project.id === targetId);
    if (targetIndex < 0) return;
    const insertAt = targetIndex + (beforeTarget ? 0 : 1);
    const moved = projects.find((project) => project.id === activeId);
    if (!moved) return;
    const ordered = [...remaining];
    ordered.splice(insertAt, 0, moved);
    const index = ordered.findIndex((project) => project.id === activeId);
    const snapshots = queryClient.getQueriesData<ProjectRead[]>({ queryKey: ["projects"] });
    for (const [key, value] of snapshots) if (value) queryClient.setQueryData(key, ordered);
    try {
      await placeProject(activeId, {
        expected_order_version: version,
        after_project_id: ordered[index - 1]?.id ?? null,
        before_project_id: ordered[index + 1]?.id ?? null,
      });
    } catch (error) {
      if (account !== authenticationGeneration()) return;
      for (const [key, value] of snapshots) queryClient.setQueryData(key, value);
      setDragError(projectMutationError(error, resolvedLocale === "zh-CN", "reorder"));
    } finally {
      if (account === authenticationGeneration()) await queryClient.invalidateQueries({ queryKey: ["projects"] });
    }
  }

  const content = (
    <SidebarContent
      pathname={pathname ?? ""}
      currentProjectId={currentProjectId}
      projects={projects}
      projectsLoading={projectsQuery.isLoading}
      projectsError={projectsQuery.isError}
      projectsFetching={projectsQuery.isFetching}
      onRetryProjects={() => { void projectsQuery.refetch(); }}
      conversations={conversations}
      conversationsLoading={conversationsQuery.isLoading}
      conversationsError={conversationsQuery.isError}
      conversationsFetching={conversationsQuery.isFetching}
      conversationsHasMore={conversationsQuery.hasNextPage}
      conversationsLoadingMore={conversationsQuery.isFetchingNextPage}
      onLoadMoreConversations={() => { void conversationsQuery.fetchNextPage(); }}
      onRetryConversations={() => { void conversationsQuery.refetch(); }}
      expandedProjects={expandedProjects}
      toggleProject={(projectId) => { const next = toggleSet(expandedProjects, projectId); setExpandedProjects(next); saveExpanded([...next]); }}
      onImportClick={() => {
        setShowMobileDrawer(false);
        if (onImportClick) onImportClick();
        else openImportDialog({ projectId: currentProjectId ?? null });
      }}
      onTasksClick={() => { setShowMobileDrawer(false); setShowTaskCenter(true); }}
      onNewConversation={() => {
        setShowMobileDrawer(false);
        setShowNewConversation(true);
      }}
      showProjectForm={showProjectForm}
      setShowProjectForm={setShowProjectForm}
      name={name}
      setName={setName}
      createPending={createMutation.isPending}
      createError={createMutation.isError ? projectMutationError(createMutation.error, resolvedLocale === "zh-CN", "create") : null}
      onCreateProject={() => { const trimmed = name.trim(); if (trimmed) createMutation.mutate({ name: trimmed, icon: "folder" }); }}
      onConversationChanged={refreshSidebar}
      onProjectChanged={refreshSidebar}
      projectArchive={projectArchive}
      placement={placement}
      closeMobile={() => setShowMobileDrawer(false)}
      onCollapse={readerMode ? () => setReaderSidebarExpanded(false) : undefined}
    />
  );

  return (
    <DndContext sensors={sensors} autoScroll collisionDetection={sidebarCollisionDetection} onDragStart={handleDragStart} onDragOver={handleDragOver} onDragEnd={(event) => void handleDragEnd(event)} onDragCancel={() => { setActiveDrag(null); setActiveDragSize(null); updateDropIntent(null); clearAutoExpand(); }}>
      {showMobileTrigger ? <button type="button" aria-label={t("openSidebar")} data-testid="mobile-sidebar-button" onClick={() => setShowMobileDrawer(true)} className="fixed left-3 top-3 z-50 flex h-11 w-11 items-center justify-center rounded-xl border border-ui bg-surface text-sm font-semibold text-primary shadow-sm md:hidden">CR</button> : null}
      <ImportTaskMonitor placement="mobile" />
      <SidebarMetadataHost pathname={pathname ?? ""} onChanged={refreshSidebar}>
        <ReaderSidebarFrame
          desktopExpanded={!readerMode || desktopExpanded}
          onDesktopExpand={() => setReaderSidebarExpanded(true)}
          mobileOpen={showMobileDrawer}
          onMobileClose={() => setShowMobileDrawer(false)}
          railExtra={currentProjectId ? <Folder className="mt-4 h-4 w-4 text-accent" aria-hidden="true" /> : null}
        >
          <SidebarMenuOrder.Provider value={hold}>{content}</SidebarMenuOrder.Provider>
        </ReaderSidebarFrame>
      </SidebarMetadataHost>
      <DragOverlay adjustScale={false}>{activeDrag ? <SidebarDragPreview drag={activeDrag} size={activeDragSize} dropIntent={dropIntent} project={activeDrag.activeType === "project" ? projects.find((item) => item.id === activeDrag.id) : undefined} locale={resolvedLocale} /> : null}</DragOverlay>
      {dragError ? <DismissibleDragMessage kind="error" message={dragError} onClose={() => setDragError(null)} /> : null}
      {dragNotice ? <DismissibleDragMessage kind="notice" message={dragNotice} onClose={clearDragNotice} /> : null}
      {currentProjectDropTargetId ? <CurrentProjectDropPortal projectId={currentProjectDropTargetId} projectName={projects.find((project) => project.id === currentProjectDropTargetId)?.name} zh={resolvedLocale === "zh-CN"} /> : null}
      <NewConversationDialog
        open={showNewConversation}
        projects={projects}
        initialProjectId={currentProjectId}
        onClose={() => setShowNewConversation(false)}
        onCreated={(result: ConversationCreateResponse) => {
          setShowNewConversation(false);
          void refreshSidebar();
          queryClient.setQueryData(["conversation", "remote", result.conversation.id], result.conversation);
          router.push(`/conversations/${result.conversation.id}`);
        }}
      />
      <TaskCenterDialog open={showTaskCenter} onClose={() => setShowTaskCenter(false)} />
      <ConversationPlacementSurface placement={placement} floating />
    </DndContext>
  );
}

function CurrentProjectDropPortal({ projectId, projectName, zh }: { projectId: string; projectName?: string; zh: boolean }) {
  const { active } = useDndContext();
  const { setNodeRef, isOver } = useDroppable({
    id: `current-project-drop:${projectId}`,
    data: { dropType: "project-conversation-container", projectId } satisfies ConversationContainerDrop,
  });
  const [host, setHost] = useState<HTMLElement | null>(null);
  const activeType = active?.data.current?.activeType;
  const activeConversation = activeType === "conversation";

  useEffect(() => {
    const selector = `[data-project-drop-target="${projectId}"]`;
    setHost(document.querySelector<HTMLElement>(selector));
  }, [projectId]);

  if (!host) return null;
  return createPortal(
    <div
      data-testid="current-project-drop-zone"
      ref={setNodeRef}
      role={activeConversation ? "region" : undefined}
      aria-label={zh ? `放入当前项目${projectName ? `：${projectName}` : ""}` : `Move into current project${projectName ? `: ${projectName}` : ""}`}
      aria-hidden={!activeConversation}
      tabIndex={activeConversation ? 0 : -1}
      className={`absolute inset-3 z-30 flex items-end justify-center rounded-lg border-2 border-dashed pb-10 transition-[opacity,background-color,border-color,transform] duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:ring-offset-2 motion-reduce:transition-none ${
        activeConversation
          ? isOver
            ? "pointer-events-auto scale-[1.005] border-[var(--accent)] bg-[var(--accent-soft)]/90 opacity-100 shadow-[var(--shadow-medium)]"
            : "pointer-events-auto border-[var(--callout-warning-border)] bg-[var(--callout-warning-bg)]/90 opacity-100"
          : "pointer-events-none border-transparent opacity-0"
      }`}
    >
      {activeConversation ? (
        <div className="max-w-sm px-6 text-center">
          <p className="text-sm font-semibold text-primary">{isOver ? (zh ? "松开以放入当前项目" : "Drop into the current project") : (zh ? "拖到这里放入当前项目" : "Drag here to move into this project")}</p>
          <p className="mt-1 text-xs text-secondary">{projectName ?? (zh ? "当前项目" : "Current project")} · {zh ? "移动后保留当前页面" : "This page stays open"}</p>
        </div>
      ) : null}
    </div>,
    host,
  );
}

function SidebarDragPreview({ drag, size, dropIntent, project, locale }: { drag: DragConversation | DragProject; size: { width: number; height: number } | null; dropIntent: DropIntent | null; project?: ProjectRead; locale: "zh-CN" | "en-US" }) {
  if (drag.activeType === "project") {
    return <div data-testid="sidebar-drag-overlay" data-drop-intent={dropIntent?.kind ?? "none"} className="reader-drag-overlay flex items-center gap-2 px-3 text-sm text-primary" style={size ? { width: size.width, height: size.height } : undefined} aria-hidden="true"><ProjectSymbol project={project} /><span className="min-w-0 flex-1 truncate font-medium">{project?.name ?? (locale === "zh-CN" ? "项目" : "Project")}</span><span className="shrink-0 text-[11px] text-secondary">{project?.conversation_count ?? 0}</span></div>;
  }
  return <div data-testid="sidebar-drag-overlay" data-drop-intent={dropIntent?.kind ?? "none"} className="reader-drag-overlay px-3 py-2 text-sm text-primary" style={size ? { width: size.width, height: size.height } : undefined} aria-hidden="true"><p className="truncate font-medium">{drag.title}</p>{drag.description ? <p className="mt-0.5 line-clamp-2 text-[11px] leading-4 text-secondary">{drag.description}</p> : null}{drag.projectName ? <p className="mt-0.5 truncate text-[10px] text-accent">{drag.projectName}</p> : null}</div>;
}

function formatMoveError(error: unknown, zh: boolean): string {
  return projectMutationError(error, zh, "move");
}

type SidebarContentProps = {
  pathname: string;
  currentProjectId?: string;
  projects: ProjectRead[];
  projectsLoading: boolean;
  projectsError: boolean;
  projectsFetching: boolean;
  onRetryProjects: () => void;
  conversations: ConversationListItem[];
  conversationsLoading: boolean;
  conversationsError: boolean;
  conversationsFetching: boolean;
  conversationsHasMore: boolean;
  conversationsLoadingMore: boolean;
  onLoadMoreConversations: () => void;
  onRetryConversations: () => void;
  expandedProjects: Set<string>;
  toggleProject: (projectId: string) => void;
  onImportClick: () => void;
  onTasksClick: () => void;
  onNewConversation: () => void;
  showProjectForm: boolean;
  setShowProjectForm: (value: boolean) => void;
  name: string;
  setName: (value: string) => void;
  createPending: boolean;
  createError: string | null;
  onCreateProject: () => void;
  onConversationChanged: () => Promise<void>;
  onProjectChanged: () => Promise<void>;
  projectArchive: ProjectArchiveController;
  placement: ConversationPlacementController;
  closeMobile: () => void;
  onCollapse?: () => void;
};

const headerAction = "flex size-8 shrink-0 items-center justify-center rounded-md text-secondary hover:bg-surface hover:text-primary [@media(pointer:coarse)]:size-11";

function SectionHeading({ title, collapsed, toggle, children }: { title: string; collapsed: boolean; toggle: () => void; children: ReactNode }) {
  const Arrow = collapsed ? ChevronRight : ChevronDown;
  return <div className="flex min-w-0 items-center gap-1 px-1">
    <h2 className="min-w-0 flex-1"><button type="button" aria-expanded={!collapsed} onClick={toggle}
      className="flex min-h-9 w-full items-center gap-1 rounded-md px-1 text-left text-xs font-semibold text-secondary hover:text-primary [@media(pointer:coarse)]:min-h-11">
      <Arrow aria-hidden="true" className="size-3.5 shrink-0" />{title}
    </button></h2>
    {!collapsed && children}
  </div>;
}

function SidebarContent(props: SidebarContentProps) {
  const [collapsed, setCollapsed] = useNavigationDeviceState<string[]>("collapsed-blocks", [], (value): value is string[] => Array.isArray(value) && value.every(item => item === "projects" || item === "unclassified"));
  const { navigationSort } = usePreferences();
  const t = useTranslations();
  const zh = usePreferences().resolvedLocale === "zh-CN";
  const projectCreateTriggerRef = useRef<HTMLButtonElement | null>(null);
  const closeProjectCreateForm = () => {
    props.setShowProjectForm(false);
    window.setTimeout(() => projectCreateTriggerRef.current?.focus({ preventScroll: true }), 0);
  };
  return (
    <>
      <div className="flex h-14 shrink-0 items-center gap-2 border-b border-ui px-4">
        <Link href="/" onClick={props.closeMobile} className="flex min-w-0 items-center gap-2 rounded-lg focus:outline-none focus:ring-2 focus:ring-[var(--focus)]" aria-label="Chat Reader 首页">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--accent)] text-xs font-semibold text-white">CR</span>
          <span className="truncate text-sm font-semibold">Chat Reader</span>
        </Link>
        {props.onCollapse ? <button type="button" onClick={props.onCollapse} className="ml-auto flex h-9 w-9 items-center justify-center rounded-lg text-secondary hover:bg-surface hover:text-primary" aria-label={t("closeSidebar")} title={t("closeSidebar")}><PanelLeftClose className="h-5 w-5" /></button> : null}
      </div>
      <div data-sidebar-navigation-scroll className="min-h-0 flex-1 overflow-y-auto px-3 py-3">
        <div className="mb-3">
          <button type="button" data-testid="sidebar-import-button" data-workspace-import-drop-target="true" onClick={props.onImportClick} className="min-h-11 w-full rounded-xl border border-ui bg-surface px-3 text-sm font-medium shadow-sm hover:bg-subtle"><span className="inline-flex items-center justify-center gap-2"><Import className="h-4 w-4" />{t("importData")}</span></button>
        </div>
        <SidebarSearch onNavigate={props.closeMobile} />
        <button type="button" data-testid="sidebar-action-palette-button" onClick={() => window.dispatchEvent(new Event("chat-reader:open-action-palette"))} className="mt-2 flex min-h-10 w-full items-center gap-2 rounded-lg border border-ui bg-surface px-3 text-sm font-medium text-primary hover:bg-subtle focus:outline-none focus:ring-2 focus:ring-[var(--focus)]"><Command className="h-4 w-4 text-accent" />{zh ? "快捷操作" : "Quick actions"}<kbd className="ml-auto text-[11px] text-secondary">Alt⇧P</kbd></button>
        <button type="button" data-testid="sidebar-tasks-button" onClick={props.onTasksClick} className="mt-2 flex min-h-10 w-full items-center gap-2 rounded-lg border border-ui bg-surface px-3 text-sm font-medium text-primary hover:bg-subtle focus:outline-none focus:ring-2 focus:ring-[var(--focus)]"><ListTodo className="h-4 w-4 text-accent" />{t("tasks")}</button>
        <ImportTaskMonitor placement="sidebar" />
        <nav aria-label={t("quickNavigation")}>
          <NavLink href="/archived" label={t("archived")} active={props.pathname === "/archived"} icon={<Archive className="h-4 w-4" />} onClick={props.closeMobile} />
        </nav>

        <ProjectArchiveFeedback archive={props.projectArchive} />
        {(navigationSort.blocks === "projects_first" ? ["projects", "unclassified"] : ["unclassified", "projects"]).map(block => block === "projects" ? (
        <section key="projects" className="mt-1" aria-label={t("projects")} aria-busy={props.projectsFetching}>
          <SectionHeading title={t("projects")} collapsed={collapsed.includes("projects")} toggle={() => setCollapsed(collapsed.includes("projects") ? collapsed.filter(item => item !== "projects") : [...collapsed, "projects"])}>
            <ProjectSortMenu sidebar />
            <button ref={projectCreateTriggerRef} type="button" aria-label={zh ? "新建项目" : "New project"} title={zh ? "新建项目" : "New project"} aria-expanded={props.showProjectForm} onClick={() => props.setShowProjectForm(!props.showProjectForm)} className={headerAction}><Plus className="h-4 w-4" /></button>
          </SectionHeading>
          <div hidden={collapsed.includes("projects")}>
          {props.showProjectForm ? <ProjectCreateForm {...props} onCancel={closeProjectCreateForm} /> : null}
          <SortableContext items={props.projects.map((project) => `project-order:${project.id}`)} strategy={verticalListSortingStrategy}><div className="mt-1 space-y-1">
            {props.projects.map((project) => (
              <ProjectBranch
                key={project.id}
                project={project}
                expanded={props.expandedProjects.has(project.id)}
                active={props.currentProjectId === project.id}
                pathname={props.pathname}
                toggle={() => props.toggleProject(project.id)}
                closeMobile={props.closeMobile}
                onChanged={props.onConversationChanged}
                onProjectChanged={props.onProjectChanged}
                projectArchive={props.projectArchive}
                placement={props.placement}
              />
            ))}
          </div></SortableContext>
          {props.projectsLoading ? <p role="status" className="px-2 py-2 text-xs text-secondary">{t("loadingProjects")}</p> : null}
          {props.projectsError ? <SidebarReadError
            message={props.projects.length
              ? (zh ? "项目更新失败，仍显示上次内容。" : "Could not update projects. Previously loaded items are shown.")
              : (zh ? "项目加载失败。" : "Could not load projects.")}
            fetching={props.projectsFetching}
            onRetry={props.onRetryProjects}
          /> : null}
          </div>
        </section>) : (

        <HistoryDropZone key="unclassified" pathname={props.pathname} conversations={props.conversations} loading={props.conversationsLoading} error={props.conversationsError} fetching={props.conversationsFetching} hasMore={props.conversationsHasMore} loadingMore={props.conversationsLoadingMore} onLoadMore={props.onLoadMoreConversations} onRetry={props.onRetryConversations} closeMobile={props.closeMobile} onChanged={props.onConversationChanged} onNewConversation={props.onNewConversation} placement={props.placement} />
        ))}
      </div>
      <div className="shrink-0 border-t border-ui p-3">
        <SidebarPreferences onNavigate={props.closeMobile} />
      </div>
    </>
  );
}

function ProjectCreateForm(props: SidebarContentProps & { onCancel: () => void }) {
  const zh = usePreferences().resolvedLocale === "zh-CN";
  return (
    <form className="mt-2 rounded-xl border border-ui bg-surface p-2" onSubmit={(event) => { event.preventDefault(); if (!props.createPending) props.onCreateProject(); }} onKeyDown={(event) => { if (event.key === "Escape" && !props.createPending) { event.preventDefault(); event.stopPropagation(); props.onCancel(); } }}>
      <input autoFocus disabled={props.createPending} value={props.name} onChange={(event) => props.setName(event.target.value)} className="min-h-10 w-full rounded-lg border border-ui bg-page px-3 text-sm text-primary outline-none focus:border-[var(--accent)]" placeholder={zh ? "项目名称" : "Project name"} aria-label={zh ? "项目名称" : "Project name"} />
      <div className="mt-2 flex gap-2"><button type="button" disabled={props.createPending} onClick={props.onCancel} className="min-h-10 rounded-lg border border-ui px-3 text-sm text-primary">{zh ? "取消" : "Cancel"}</button><button type="submit" disabled={!props.name.trim() || props.createPending} className="min-h-10 flex-1 rounded-lg bg-[var(--text)] px-3 text-sm font-medium text-[var(--surface)] disabled:opacity-50">{props.createPending ? (zh ? "正在创建…" : "Creating…") : (zh ? "创建项目" : "Create project")}</button></div>
      {props.createError ? <p className="mt-2 text-xs text-[var(--danger)]">{props.createError}</p> : null}
    </form>
  );
}

function ProjectBranch({ project, expanded, active, pathname, toggle, closeMobile, onChanged, onProjectChanged, projectArchive, placement }: { project: ProjectRead; expanded: boolean; active: boolean; pathname: string; toggle: () => void; closeMobile: () => void; onChanged: () => Promise<void>; onProjectChanged: () => Promise<void>; projectArchive: ProjectArchiveController; placement: ConversationPlacementController }) {
  const { resolvedLocale, projectSortMode } = usePreferences();
  const sorting = useScopedSort(`project:${project.id}`, { orderVisible: expanded });
  const { conversationSortMode, conversationSortDirection, hold } = useSidebarMenuOrder(sorting);
  const zh = resolvedLocale === "zh-CN";
  const sortable = useSortable({ id: `project-order:${project.id}`, data: { activeType: "project", dropType: "project-order-slot", id: project.id, projectId: project.id, orderVersion: project.order_version } satisfies DragProject & ProjectOrderDrop });
  const { setNodeRef, isOver } = useDroppable({ id: `project-conversation-container:${project.id}`, data: { dropType: "project-conversation-container", projectId: project.id } satisfies ConversationContainerDrop });
  const pageSize = 100;
  const conversationsQuery = useInfiniteQuery({
    queryKey: ["project-conversations", project.id, conversationSortMode, conversationSortDirection],
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }): Promise<ListPage<ProjectConversationRead>> => {
      const rows = await getProjectConversations(project.id, {
        sort: conversationSortMode, direction: conversationSortDirection,
        limit: pageSize + 1, offset: pageParam, signal,
      });
      return { items: rows.slice(0, pageSize), offset: pageParam, hasMore: rows.length > pageSize };
    },
    refetchOnReconnect: "always",
    getNextPageParam: (lastPage) => lastPage.hasMore ? lastPage.offset + pageSize : undefined,
    enabled: expanded && sorting.ready !== false,
  });
  const unavailable = conversationsQuery.isError && isSidebarReadUnavailable(conversationsQuery.error);
  const conversations = unavailable ? [] : flattenPages(conversationsQuery.data?.pages);
  const projectActivityTime = projectSortMode === "recent_read" ? project.last_read_at
    : projectSortMode === "created" ? project.created_at : projectSortMode === "updated" ? project.updated_at : null;
  return (
    <div data-testid={`project-order-slot-${project.id}`} style={{ transform: CSS.Transform.toString(sortable.transform), transition: sortable.transition }}><div ref={setNodeRef} data-testid={`project-conversation-container-${project.id}`} className={`rounded-lg ${isOver ? "bg-[var(--accent-soft)] ring-1 ring-[var(--accent)]" : ""}`}>
      <div ref={sortable.setNodeRef} {...sortable.attributes} {...rowDragListeners(sortable.listeners)} data-state={sortable.isDragging ? "dragging" : active ? "current" : "hover"} aria-current={active ? "page" : undefined} className={`reader-interactive-row group flex min-h-9 items-center rounded-lg text-primary outline-none ${sortable.isDragging ? "cursor-grabbing" : "cursor-pointer"}`}>
        <button type="button" aria-label={`${expanded ? "Collapse" : "Expand"} ${project.name}`} data-no-dnd onPointerDown={(event) => event.stopPropagation()} onClick={toggle} className="flex h-9 w-8 shrink-0 items-center justify-center text-secondary">{expanded ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}</button>
        <Link href={`/projects/${project.id}`} draggable={false} onDragStart={(event) => event.preventDefault()} onClick={closeMobile} className="flex min-w-0 flex-1 items-center gap-2 py-2 text-sm text-primary"
          title={`${projectActivityTime ? `${sortTimeLabel(projectSortMode, resolvedLocale)} · ${fullActivityTime(projectActivityTime, resolvedLocale)} · ` : ""}${project.conversation_count} ${zh ? "个对话" : "conversations"}`}>
          <ProjectSymbol project={project} /><span className="min-w-0 flex-1 truncate font-medium">{project.name}</span>
          <span className="shrink-0 text-[11px] tabular-nums text-secondary">{projectActivityTime ? formatActivityTime(projectActivityTime, resolvedLocale) : projectSortMode === "recent_read" ? (zh ? "尚未阅读" : "Not read yet") : project.conversation_count}</span>
        </Link>
        <ProjectActionMenu project={project} onChanged={onProjectChanged} archive={projectArchive} />
      </div>
      {expanded ? (
        <div className="ml-6 border-l border-ui pl-1" role="group" aria-label={zh ? `项目对话：${project.name}` : `Conversations in ${project.name}`} aria-busy={conversationsQuery.isFetching}>
          <SidebarMenuOrder.Provider value={hold}>
            {conversations.map((conversation, index) => <div key={conversation.id}><ConversationInsertSlot projectId={project.id} beforeConversationId={conversation.id} afterConversationId={conversations[index - 1]?.id ?? null} /><DraggableConversationRow sorting={sorting} conversation={conversation} projectId={project.id} beforeConversationId={conversation.id} afterConversationId={conversations[index - 1]?.id ?? null} active={pathname === `/conversations/${conversation.id}`} closeMobile={closeMobile} onChanged={onChanged} placement={placement} /></div>)}
          </SidebarMenuOrder.Provider>
          {conversations.length && !conversationsQuery.hasNextPage ? <ConversationInsertSlot projectId={project.id} beforeConversationId={null} afterConversationId={conversations[conversations.length - 1].id} /> : null}
          {conversationsQuery.isLoading ? <p role="status" className="px-3 py-2 text-xs text-secondary">{zh ? "正在加载项目对话…" : "Loading project conversations…"}</p> : null}
          {conversationsQuery.isError ? <SidebarReadError
            message={conversations.length
              ? (zh ? "项目对话更新失败，仍显示上次内容。" : "Could not update project conversations. Previously loaded items are shown.")
              : (zh ? "项目对话加载失败。" : "Could not load project conversations.")}
            fetching={conversationsQuery.isFetching}
            onRetry={() => { void conversationsQuery.refetch(); }}
          /> : null}
          {conversationsQuery.isSuccess && conversations.length === 0 ? <p className="px-3 py-2 text-xs text-secondary">{zh ? "拖动对话到这里" : "Drag conversations here"}</p> : null}
          {conversationsQuery.hasNextPage ? <button type="button" disabled={conversationsQuery.isFetching} onClick={() => void conversationsQuery.fetchNextPage()} className="mx-2 my-1 min-h-10 rounded-md px-2 text-xs text-accent hover:bg-surface disabled:opacity-50">{conversationsQuery.isFetchingNextPage ? (zh ? "正在加载…" : "Loading…") : conversationsQuery.isFetchNextPageError ? (zh ? "重试加载更多" : "Retry loading more") : (zh ? `加载更多（已显示 ${conversations.length}）` : `Load more (${conversations.length} shown)`)}</button> : null}
        </div>
      ) : null}
    </div></div>
  );
}

function HistoryDropZone({ pathname, conversations, loading, error, fetching, hasMore, loadingMore, onLoadMore, onRetry, closeMobile, onChanged, onNewConversation, placement }: { pathname: string; conversations: ConversationListItem[]; loading: boolean; error: boolean; fetching: boolean; hasMore: boolean; loadingMore: boolean; onLoadMore: () => void; onRetry: () => void; closeMobile: () => void; onChanged: () => Promise<void>; onNewConversation: () => void; placement: ConversationPlacementController }) {
  const [collapsed, setCollapsed] = useNavigationDeviceState<boolean>("unclassified-collapsed", false, (value): value is boolean => typeof value === "boolean");
  const sorting = useScopedSort("unclassified");
  const { setNodeRef, isOver } = useDroppable({ id: "unclassified-container", data: { dropType: "unclassified-container", projectId: null } satisfies ConversationContainerDrop });
  const t = useTranslations();
  const zh = usePreferences().resolvedLocale === "zh-CN";
  return (
    <div className="mt-1 rounded-lg">
      <div ref={setNodeRef} data-testid="unclassified-container" className={`rounded-lg ${isOver ? "bg-[var(--accent-soft)] ring-1 ring-[var(--accent)]" : ""}`}>
        <SectionHeading title={t("unclassified")} collapsed={collapsed} toggle={() => setCollapsed(!collapsed)}>
          <ConversationSortMenu scope="unclassified" sidebar compact />
          <span className="text-[11px] text-secondary">{loading || error && conversations.length === 0 ? "—" : `${conversations.length}${hasMore ? "+" : ""}`}</span>
          <button type="button" data-testid="unclassified-new-conversation-button" onClick={() => { onNewConversation(); closeMobile(); }} className={headerAction} aria-label={zh ? "新建对话" : "New conversation"} title={zh ? "新建对话" : "New conversation"}><Plus className="h-4 w-4" /></button>
        </SectionHeading>
      </div>
      <nav hidden={collapsed} className="mt-2 space-y-1" aria-label={t("unclassified")} aria-busy={fetching}>
        {loading ? <p role="status" className="px-2 py-2 text-xs text-secondary">{zh ? "正在加载对话…" : "Loading conversations…"}</p> : null}
        {error ? <SidebarReadError
          message={conversations.length
            ? (zh ? "对话更新失败，仍显示上次内容。" : "Could not update conversations. Previously loaded items are shown.")
            : (zh ? "对话加载失败。" : "Could not load conversations.")}
          fetching={fetching}
          onRetry={onRetry}
        /> : null}
        {conversations.map((conversation, index) => <div key={conversation.id}><ConversationInsertSlot projectId={null} beforeConversationId={conversation.id} afterConversationId={conversations[index - 1]?.id ?? null} /><DraggableConversationRow sorting={sorting} conversation={conversation} projectId={null} beforeConversationId={conversation.id} afterConversationId={conversations[index - 1]?.id ?? null} active={pathname === `/conversations/${conversation.id}`} closeMobile={closeMobile} onChanged={onChanged} placement={placement} /></div>)}
        {conversations.length && !hasMore ? <ConversationInsertSlot projectId={null} beforeConversationId={null} afterConversationId={conversations[conversations.length - 1].id} /> : null}
        {hasMore ? <button type="button" disabled={fetching} onClick={onLoadMore} className="mx-2 my-1 min-h-10 rounded-md px-2 text-xs text-accent hover:bg-surface disabled:opacity-50">{loadingMore ? (zh ? "正在加载…" : "Loading…") : (zh ? `加载更多（已显示 ${conversations.length}）` : `Load more (${conversations.length} shown)`)}</button> : null}
        {!loading && !error && conversations.length === 0 ? <p className="px-2 py-2 text-xs leading-5 text-secondary">{t("noUnclassified")}</p> : null}
      </nav>
    </div>
  );
}

function isSidebarReadUnavailable(error: unknown) {
  return error instanceof ApiRequestError && [401, 403, 404].includes(error.status);
}

function SidebarReadError({ message, fetching, onRetry }: { message: string; fetching: boolean; onRetry: () => void }) {
  const zh = usePreferences().resolvedLocale === "zh-CN";
  return <div role="alert" className="mt-2 flex flex-wrap items-center gap-2 rounded-md border border-ui bg-surface p-2 text-xs text-secondary">
    <p className="min-w-0 flex-1">{message}</p>
    <button type="button" disabled={fetching} onClick={onRetry} className="btn-secondary min-h-11 shrink-0 px-3 text-xs disabled:opacity-60">{zh ? "重试" : "Retry"}</button>
  </div>;
}

function DraggableConversationRow({ sorting, conversation, projectId, beforeConversationId, afterConversationId, active, closeMobile, onChanged, placement }: { sorting: ReturnType<typeof useScopedSort>; conversation: ConversationListItem | ProjectConversationRead; projectId: string | null; beforeConversationId: string; afterConversationId: string | null; active: boolean; closeMobile: () => void; onChanged: () => Promise<void>; placement: ConversationPlacementController }) {
  const title = conversation.display_title || conversation.title;
  const { resolvedLocale } = usePreferences();
  const { conversationSortMode, orderVersion } = sorting;
  const holdListOrder = useContext(SidebarMenuOrder);
  const releaseRowOrder = useRef<(() => void) | undefined>(undefined);
  const releaseFocus = useCallback(() => {
    releaseRowOrder.current?.();
    releaseRowOrder.current = undefined;
  }, []);
  useEffect(() => releaseFocus, [releaseFocus]);
  const rowTime = conversationSortMode === "content_updated" ? conversation.content_updated_at ?? conversation.imported_at : conversationSortMode === "imported" ? conversation.imported_at : conversationSortMode === "updated" ? conversation.updated_at : conversationSortMode === "created" ? conversation.created_at : conversationSortMode === "recent_read" ? conversation.last_read_at : null;
  const [menuOpen, setMenuOpen] = useState(false);
  const projectPinned = isProjectConversation(conversation) ? conversation.project_relation.is_pinned : false;
  const draggable = useDraggable({ id: `conversation:${conversation.id}`, data: { activeType: "conversation", id: conversation.id, title, description: conversation.description_markdown || conversation.first_user_message || "无摘要", projectName: conversation.project_name, projectId, projectPinned, globalPinned: conversation.is_global_pinned, offlineRevision: conversation.offline_revision, orderVersion } satisfies DragConversation });
  const droppable = useDroppable({ id: `conversation-row:${conversation.id}`, data: { dropType: "conversation-row", projectId, conversationId: conversation.id, beforeConversationId, afterConversationId } satisfies ConversationRowDrop });
  const setRowRef = (node: HTMLDivElement | null) => {
    draggable.setNodeRef(node);
    droppable.setNodeRef(node);
  };
  return (
    <div ref={setRowRef} data-testid={`conversation-row-${conversation.id}`} data-project-id={projectId ?? "unclassified"} data-state={draggable.isDragging ? "dragging" : droppable.isOver ? "drop-target" : active ? "current" : "hover"} aria-current={active ? "page" : undefined} style={{ transform: CSS.Translate.toString(draggable.transform) }} {...draggable.attributes} {...rowDragListeners(draggable.listeners)}
      onFocus={event => { if (event.target === event.currentTarget) releaseRowOrder.current ??= holdListOrder?.(); }}
      onBlur={event => { if (event.target === event.currentTarget) releaseFocus(); }}
      className={`reader-interactive-row group flex min-h-12 touch-pan-y items-start gap-1 rounded-lg pl-1 pr-1 text-primary outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus)] ${draggable.isDragging ? "cursor-grabbing" : "cursor-pointer"}`}>
      <Link href={`/conversations/${conversation.id}${projectId ? `?projectId=${projectId}` : ""}`} draggable={false} onDragStart={(event) => event.preventDefault()} onClick={closeMobile} className="min-w-0 flex-1 py-2 text-primary"><span className="block truncate text-sm font-medium">{title}</span><span className="mt-0.5 line-clamp-2 text-[11px] leading-4 text-secondary">{conversation.description_markdown || conversation.first_user_message || "无摘要"}</span>{conversation.project_name ? <span className="mt-0.5 block truncate text-[10px] text-accent">{conversation.project_name}</span> : null}</Link>
      {rowTime ? <span className="max-w-24 shrink-0 text-[11px] text-secondary group-hover:hidden group-focus-within:hidden" title={`${sortTimeLabel(conversationSortMode, resolvedLocale, conversation.content_time_fallback)} · ${fullActivityTime(rowTime, resolvedLocale)}`}>{sortTimeLabel(conversationSortMode, resolvedLocale, conversation.content_time_fallback)}<br />{formatActivityTime(rowTime, resolvedLocale)}</span> : null}
      <div data-no-dnd onPointerDown={(event) => event.stopPropagation()} className={active || menuOpen ? "opacity-100" : "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100"}><ConversationActionMenu compact conversation={conversation} placement={placement} projectId={projectId ?? undefined} projectPinned={projectPinned} onChanged={onChanged} onOpenChange={setMenuOpen} holdListOrder={holdListOrder} /></div>
    </div>
  );
}

function ConversationInsertSlot({ projectId, beforeConversationId, afterConversationId }: { projectId: string | null; beforeConversationId: string | null; afterConversationId: string | null }) {
  const id = `conversation-insert:${projectId ?? "unclassified"}:${beforeConversationId ?? "end"}`;
  const { setNodeRef, isOver } = useDroppable({ id, data: { dropType: "conversation-insert-slot", projectId, beforeConversationId, afterConversationId } satisfies ConversationInsertDrop });
  return <div ref={setNodeRef} data-testid={id} aria-hidden="true" className={`h-1 rounded-full transition-colors ${isOver ? "bg-[var(--accent)]" : "bg-transparent"}`} />;
}

function DismissibleDragMessage({ kind, message, onClose }: { kind: "error" | "notice"; message: string; onClose: () => void }) {
  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [onClose]);
  return <div role={kind === "error" ? "alert" : "status"} className={`fixed bottom-4 left-1/2 z-[240] flex max-w-sm -translate-x-1/2 items-start gap-3 rounded-lg border bg-raised px-4 py-3 text-sm shadow-xl ${kind === "error" ? "border-[var(--danger)] text-[var(--danger)]" : "border-[var(--callout-tip-border)] text-[var(--callout-tip-text)]"}`}><span className="min-w-0 flex-1">{message}</span><button type="button" onClick={onClose} className="-mr-1 flex h-6 w-6 shrink-0 items-center justify-center rounded-md hover:bg-subtle" aria-label="关闭提示"><X className="h-3.5 w-3.5" /></button></div>;
}

function NavLink({ href, label, active, icon, onClick, className = "" }: { href: string; label: string; active: boolean; icon: React.ReactNode; onClick?: () => void; className?: string }) {
  return <Link href={href} onClick={onClick} className={`flex min-h-9 items-center gap-2 truncate rounded-lg px-3 py-2 text-sm ${active ? "bg-subtle" : "hover:bg-surface"} ${className}`}>{icon}{label}</Link>;
}

function toggleSet(current: Set<string>, value: string): Set<string> {
  const next = new Set(current);
  if (next.has(value)) next.delete(value); else next.add(value);
  return next;
}

function isProjectConversation(
  conversation: ConversationListItem | ProjectConversationRead,
): conversation is ProjectConversationRead {
  return "project_relation" in conversation;
}

function findConversationInSnapshots(
  conversationId: string,
  branchSnapshots: Array<[readonly unknown[], InfiniteData<ListPage<ProjectConversationRead>> | undefined]>,
  historySnapshots: Array<[readonly unknown[], InfiniteData<ListPage<ConversationListItem>> | undefined]>,
): ConversationListItem | ProjectConversationRead | null {
  for (const [, data] of branchSnapshots) {
    const match = data?.pages.flatMap((page) => page.items).find((item) => item.id === conversationId);
    if (match) return match;
  }
  for (const [, data] of historySnapshots) {
    const match = data?.pages.flatMap((page) => page.items).find((item) => item.id === conversationId);
    if (match) return match;
  }
  return null;
}

function patchPagedRows<T extends ConversationListItem>(
  data: InfiniteData<ListPage<T>>,
  conversationId: string,
  moved?: T,
  beforeId?: string,
  afterId?: string,
): InfiniteData<ListPage<T>> {
  const pages = data.pages.map((page) => ({ ...page, items: page.items.filter((item) => item.id !== conversationId) }));
  if (!moved || pages.length === 0) return { ...data, pages };
  const anchorPage = pages.findIndex((page) => page.items.some((item) => item.id === beforeId || item.id === afterId));
  const pageIndex = anchorPage >= 0 ? anchorPage : pages[pages.length - 1].hasMore ? -1 : pages.length - 1;
  if (pageIndex < 0) return { ...data, pages };
  const page = pages[pageIndex];
  pages[pageIndex] = {
    ...page,
    items: insertConversation(page.items, moved, beforeId, afterId),
  };
  return { ...data, pages };
}

function insertConversation<T extends ConversationListItem>(
  rows: T[],
  conversation: T,
  beforeId?: string,
  afterId?: string,
): T[] {
  const next = [...rows];
  const beforeIndex = beforeId ? next.findIndex((item) => item.id === beforeId) : -1;
  const afterIndex = afterId ? next.findIndex((item) => item.id === afterId) : -1;
  const index = beforeIndex >= 0 ? beforeIndex : afterIndex >= 0 ? afterIndex + 1 : next.length;
  next.splice(index, 0, conversation);
  return next;
}
