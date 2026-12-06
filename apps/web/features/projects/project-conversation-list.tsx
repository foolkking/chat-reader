"use client";

import { useScopedSort } from "../../components/use-scoped-sort";

import { useInfiniteQuery, useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { DndContext, DragOverlay, KeyboardSensor, PointerSensor, TouchSensor, type DragEndEvent, type DragStartEvent, useSensor, useSensors } from "@dnd-kit/core";
import { arrayMove, SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import {
  ApiRequestError,
  archiveConversation,
  getProjectConversations,
  getProjects,
  mergeConversations,
  moveConversationToProject,
  removeConversationFromProject,
  recordRecentProject,
} from "../../lib/api";
import type { ConversationCreateResponse, ProjectConversationRead, ProjectRead } from "../../lib/types";
import { ConversationActionMenu } from "../conversations/conversation-action-menu";
import { useConversationDeletion } from "../conversations/conversation-deletion-provider";
import { ConversationPlacementSurface, useConversationPlacement } from "../conversations/conversation-placement";
import { ConversationUndoNotice, createConversationUndo, type UndoAction } from "../conversations/conversation-undo";
import { MergeAdmissionNotice, MergeConversationsDialog } from "../conversations/merge-conversations-dialog";
import { ProjectSymbol } from "./project-symbol";
import { ProjectSidebar } from "./project-sidebar";
import { ConversationSortMenu } from "../../components/sort-menu";
import { usePreferences } from "../../components/preferences-provider";
import { formatActivityTime, fullActivityTime, sortTimeLabel } from "../../lib/activity-time";
import { useBatchExport } from "../conversations/use-batch-export";
import { SelectionModeButton, SelectionToolbar } from "../../components/selection-toolbar";
import { useLinearSelection } from "../../components/use-linear-selection";
import { rowDragListeners } from "../../components/list-row-gestures";
import { ExportSelected, ExportContents } from "../../components/export-selected";
import { selectionOrder } from "../../lib/export-selection";
import { runBatchSelection, type BatchSelectionProgress, type BatchSelectionResult } from "../../lib/batch-selection";
import { MobilePageHeader } from "../../components/mobile-page-header";
import { useWorkspaceShell } from "../../components/workspace-shell";
import { HoverPreviewLink } from "../../components/hover-preview-link";
import { BatchOperationFeedback } from "../../components/batch-operation-feedback";
import { BulkMoveReview } from "../../components/bulk-move-review";
import { flattenPages, type ListPage } from "../../lib/list-pagination";
import { useRouter } from "next/navigation";
import { NewConversationDialog } from "../conversations/new-conversation-dialog";
import { useImportDialog } from "../../components/import-dialog-provider";
import { AUTH_GENERATION_CHANGED_EVENT, authenticationGeneration } from "../../lib/offline-access";
import { useBatchResultCheck } from "../conversations/use-batch-result-check";

export function ProjectConversationList({ projectId }: { projectId: string }) {
  const queryClient = useQueryClient();
  const router = useRouter();
  const { openImportDialog } = useImportDialog();
  const { resolvedLocale, projectSortMode = "custom", projectSortDirection = "asc" } = usePreferences();
  const sorting = useScopedSort(`project:${projectId}`);
  const { place: placeInOrder, orderVersion, setSort, ready = true } = sorting;
  const batchCheck = useBatchResultCheck(resolvedLocale === "zh-CN", "project:" + projectId);
  const deletion = useConversationDeletion();
  const deleteFlight = useRef(false);
  const batchStop = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  const viewRef = useRef({ projectId });
  if (viewRef.current.projectId !== projectId) viewRef.current = { projectId };
  const currentView = viewRef.current;
  const viewGeneration = authenticationGeneration();
  type PressOrder = { projectId: string; generation: number; mode: typeof sorting.conversationSortMode; direction: typeof sorting.conversationSortDirection };
  const [pressedOrder, setPressedOrder] = useState<PressOrder | null>(null);
  const samePress = pressedOrder?.projectId === projectId && pressedOrder.generation === viewGeneration ? pressedOrder : null;
  const conversationSortMode = samePress?.mode ?? sorting.conversationSortMode;
  const conversationSortDirection = samePress?.direction ?? sorting.conversationSortDirection;
  function holdSelectionOrder() {
    const order = { projectId, generation: viewGeneration, mode: conversationSortMode, direction: conversationSortDirection };
    setPressedOrder(order);
    return () => setPressedOrder(current => current === order ? null : current);
  }
  function isCurrentView() {
    return mounted.current && viewRef.current === currentView && viewGeneration === authenticationGeneration();
  }
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; batchStop.current?.abort(); }; }, []);
  useEffect(() => {
    const clearForIdentityChange = () => {
      batchStop.current?.abort();
      batchStop.current = null;
      setBatchProgress(null);
      setBatchNotice(null);
      setBulkBusy(null);
      setUndo(null);
      setNewConversationOpen(false);
      setSelectedConversationIds(new Set());
      setMergeOrderIds([]);
      setSelectionMode(false);
    };
    window.addEventListener(AUTH_GENERATION_CHANGED_EVENT, clearForIdentityChange);
    return () => window.removeEventListener(AUTH_GENERATION_CHANGED_EVENT, clearForIdentityChange);
  }, []);
  const workspace = useWorkspaceShell();
  const [selectedConversationIds, setSelectedConversationIds] = useState<Set<string>>(new Set());
  const [selectionMode, setSelectionMode] = useState(false);
  const [bulkBusy, setBulkBusy] = useState<string | null>(null);
  const [undo, setUndo] = useState<UndoAction | null>(null);
  const [mergeTitle, setMergeTitle] = useState("Merged conversation");
  const [mergeOrderIds, setMergeOrderIds] = useState<string[]>([]);
  const batchExport = useBatchExport(resolvedLocale === "zh-CN", `project:${projectId}`, mergeOrderIds);
  const [batchNotice, setBatchNotice] = useState<ReactNode>(null);
  const [batchProgress, setBatchProgress] = useState<BatchSelectionProgress | null>(null);
  const [newConversationOpen, setNewConversationOpen] = useState(false);
  const [mergeOpenScope, setMergeOpenScope] = useState<string | null>(null);
  const mergeResultRef = useRef<HTMLDivElement>(null);
  const sortBusy = useRef(false);
  const sortScope = useRef<{ projectId: string; mode: string; direction: string; updatedAt: number; generation: number; version?: string } | null>(null);
  const sortView = useRef({ projectId, mode: conversationSortMode, direction: conversationSortDirection, generation: 0 });
  if (sortView.current.projectId !== projectId || sortView.current.mode !== conversationSortMode
    || sortView.current.direction !== conversationSortDirection) {
    sortView.current = {
      projectId, mode: conversationSortMode, direction: conversationSortDirection,
      generation: sortView.current.generation + 1,
    };
  }
  const [sortError, setSortError] = useState(false);
  const [activeSortId, setActiveSortId] = useState<string | null>(null);
  const [activeSortSize, setActiveSortSize] = useState<{ width: number; height: number } | null>(null);
  const [mobileSidebarOpenSignal, setMobileSidebarOpenSignal] = useState(0);
  const sortSensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 250, tolerance: 8 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const projectsQuery = useQuery({
    queryKey: ["projects", projectSortMode, projectSortDirection],
    queryFn: () => getProjects({ sort: projectSortMode, direction: projectSortDirection }),
    placeholderData: (previous) => previous,
    staleTime: 10_000,
  });
  const pageSize = 100;
  const conversationsQuery = useInfiniteQuery({
    enabled: ready,
    queryKey: ["project-conversations", projectId, conversationSortMode, conversationSortDirection],
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }): Promise<ListPage<ProjectConversationRead>> => {
      const rows = await getProjectConversations(projectId, {
        sort: conversationSortMode, direction: conversationSortDirection,
        limit: pageSize + 1, offset: pageParam, signal,
      });
      return { items: rows.slice(0, pageSize), offset: pageParam, hasMore: rows.length > pageSize };
    },
    getNextPageParam: (lastPage) => lastPage.hasMore ? lastPage.offset + pageSize : undefined,
    staleTime: 10_000,
  });
  const projectUnavailable = conversationsQuery.isError
    && conversationsQuery.error instanceof ApiRequestError
    && [401, 403, 404].includes(conversationsQuery.error.status)
    || projectsQuery.isError && projectsQuery.error instanceof ApiRequestError
      && [401, 403, 404].includes(projectsQuery.error.status);
  const project = projectUnavailable ? undefined : projectsQuery.data?.find((item) => item.id === projectId);
  const zh = resolvedLocale === "zh-CN";
  const conversations = projectUnavailable ? [] : flattenPages(conversationsQuery.data?.pages);
  const canAddToProject = Boolean(project && !project.is_archived && !projectsQuery.isError && !projectsQuery.isLoading);
  const customOrderUnavailable = !project || projectsQuery.isLoading || projectsQuery.isError;
  const placement = useConversationPlacement({ scope: "project-list:" + projectId, unavailable: projectUnavailable, onChanged: refreshProject });
  const displayedById = new Map(conversations.map(row => [row.id, row]));
  const selectedMergeConversations = mergeOrderIds
    .map((id) => displayedById.get(id))
    .filter((conversation): conversation is ProjectConversationRead => Boolean(conversation));
  const linearSelection = useLinearSelection({
    ids: conversations.map((conversation) => conversation.id),
    selectedIds: selectedConversationIds,
    onChange: applySelection,
    keepOutsideWindow: true,
    disabled: bulkBusy !== null,
    selectionMode,
    onActivate: () => setSelectionMode(true),
    onExit: exitSelectionMode,
  });

  function clearSelection() {
    setSelectedConversationIds(new Set());
    setMergeOrderIds([]);
  }

  function exitSelectionMode() {
    if (bulkBusy !== null) return;
    clearSelection();
    setSelectionMode(false);
  }

  function applySelection(ids: Iterable<string>) {
    const requested = new Set(ids);
    const orderedIds = selectionOrder(mergeOrderIds, requested, conversations.map(c => c.id));
    setSelectedConversationIds(new Set(orderedIds));
    setMergeOrderIds(orderedIds);
  }

  function applyBatchResult(result: BatchSelectionResult) {
    batchCheck.record(result);
    const remaining = [...result.failedIds, ...result.unconfirmedIds, ...result.notStartedIds];
    setSelectedConversationIds(new Set(remaining));
    setMergeOrderIds(remaining);
    setBatchNotice(zh
      ? `已确认完成 ${result.succeededIds.length} 项，明确失败 ${result.failedIds.length} 项，结果未确认 ${result.unconfirmedIds.length} 项，未开始 ${result.notStartedIds.length} 项。未确认项请先刷新并核对当前状态，不要盲目重复提交。`
      : `${result.succeededIds.length} confirmed complete, ${result.failedIds.length} definite failures, ${result.unconfirmedIds.length} unconfirmed, ${result.notStartedIds.length} not started. Refresh and check current state before retrying unconfirmed items.`);
  }

  async function runBatch(ids: string[], operation: (id: string) => Promise<unknown>) {
    if (!isCurrentView() || projectUnavailable || ids.some((id) => batchCheck.blockedIds.has(id)) || batchStop.current) return null;
    const controller = new AbortController();
    const generation = authenticationGeneration();
    const abortOnIdentityChange = () => controller.abort();
    batchStop.current = controller;
    window.addEventListener(AUTH_GENERATION_CHANGED_EVENT, abortOnIdentityChange);
    setBatchProgress({ total: ids.length, succeeded: 0, failed: 0, unconfirmed: 0, inFlight: 0, notStarted: ids.length });
    try {
      const result = await runBatchSelection(ids, operation, 4, {
        signal: controller.signal,
        onProgress: (progress) => {
          if (isCurrentView() && generation === authenticationGeneration()) setBatchProgress(progress);
          else controller.abort();
        },
      });
      return isCurrentView() && generation === authenticationGeneration() ? result : null;
    } finally {
      window.removeEventListener(AUTH_GENERATION_CHANGED_EVENT, abortOnIdentityChange);
      if (batchStop.current === controller) batchStop.current = null;
      if (isCurrentView() && generation === authenticationGeneration()) setBatchProgress(null);
    }
  }

  function toggleConversationSelection(conversationId: string, selected: boolean) {
    const next = new Set(selectedConversationIds);
    if (selected) next.add(conversationId);
    else next.delete(conversationId);
    applySelection(next);
  }

  async function handleSortEnd(event: DragEndEvent) {
    const origin = sortScope.current;
    sortScope.current = null;
    if (projectUnavailable || customOrderUnavailable || conversationsQuery.isFetching || conversationsQuery.isError
      || !origin || origin.projectId !== projectId || origin.mode !== conversationSortMode
      || origin.direction !== conversationSortDirection || origin.generation !== sortView.current.generation
      || origin.updatedAt !== conversationsQuery.dataUpdatedAt || sortBusy.current
      || conversationSortMode !== "custom" || !event.over || event.active.id === event.over.id) return;
    const oldIndex = conversations.findIndex((item) => item.id === event.active.id);
    const newIndex = conversations.findIndex((item) => item.id === event.over?.id);
    if (oldIndex < 0 || newIndex < 0) return;
    sortBusy.current = true; setSortError(false);
    const currentGeneration = sortView.current.generation;
    try {
      if (conversations[oldIndex].project_relation.is_pinned !== conversations[newIndex].project_relation.is_pinned) throw new Error("Pin groups cannot be crossed by reordering.");
      const group = arrayMove(conversations, oldIndex, newIndex).filter(item => item.project_relation.is_pinned === conversations[oldIndex].project_relation.is_pinned);
      const position = group.findIndex(item => item.id === event.active.id);
      await placeInOrder(String(event.active.id), group[position + 1]?.id ?? null, group[position - 1]?.id ?? null, origin.version);
      await queryClient.invalidateQueries({ queryKey: ["project-conversations", projectId] });
    } catch {
      if (sortView.current.generation === currentGeneration && sortView.current.projectId === projectId) setSortError(true);
    }
    finally { sortBusy.current = false; }
  }

  function handleSortStart(event: DragStartEvent) {
    sortScope.current = null;
    if (projectUnavailable || customOrderUnavailable || conversationsQuery.isFetching || conversationsQuery.isError
      || conversationSortMode !== "custom") {
      setSortError(true);
      void conversationsQuery.refetch();
      return;
    }
    sortScope.current = {
      projectId, mode: conversationSortMode, direction: conversationSortDirection,
      updatedAt: conversationsQuery.dataUpdatedAt, generation: sortView.current.generation, version: orderVersion,
    };
    const id = String(event.active.id);
    setActiveSortId(id);
    window.dispatchEvent(new Event("reader:dnd-start"));
    const initial = event.active.rect.current.initial
      ?? event.active.rect.current.translated
      ?? document.querySelector<HTMLElement>(`[data-testid="project-conversation-sortable-row-${id}"]`)?.getBoundingClientRect();
    setActiveSortSize(initial ? { width: initial.width, height: initial.height } : null);
  }

  useEffect(() => {
    void recordRecentProject(projectId).then(() => {
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    }).catch(() => undefined);
  }, [projectId, queryClient]);

  useEffect(() => {
    batchStop.current?.abort();
    batchStop.current = null;
    setBulkBusy(null);
    setBatchProgress(null);
    setBatchNotice(null);
    setUndo(null);
    setNewConversationOpen(false);
    sortScope.current = null;
    setSortError(false);
    setSelectedConversationIds(new Set());
    setMergeOrderIds([]);
    setSelectionMode(false);
    setMergeOpenScope(null);
  }, [projectId]);

  useEffect(() => {
    if (selectedConversationIds.size > 0) setSelectionMode(true);
  }, [selectedConversationIds.size]);

  useEffect(() => {
    const handleDeleteProgress = (event: Event) => {
      const detail = (event as CustomEvent<{ deletedIds?: string[] }>).detail;
      const deletedIds = new Set(detail?.deletedIds ?? []);
      if (!deletedIds.size) return;
      queryClient.setQueryData<InfiniteData<ListPage<ProjectConversationRead>> | undefined>(
        ["project-conversations", projectId, conversationSortMode, conversationSortDirection],
        (current) => current ? { ...current, pages: current.pages.map((page) => ({ ...page, items: page.items.filter((conversation) => !deletedIds.has(conversation.id)) })) } : current,
      );
    };
    window.addEventListener("chat-reader:conversation-delete-progress", handleDeleteProgress);
    return () => window.removeEventListener("chat-reader:conversation-delete-progress", handleDeleteProgress);
  }, [conversationSortDirection, conversationSortMode, projectId, queryClient]);

  async function refreshProject() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["project-conversations", projectId] }),
      queryClient.invalidateQueries({ queryKey: ["projects"] }),
      queryClient.invalidateQueries({ queryKey: ["conversations"] }),
      queryClient.invalidateQueries({ queryKey: ["sidebar-conversations"] }),
    ]);
  }

  const content = (
      <section className="flex min-h-0 min-w-0 flex-1 flex-col">
        <MobilePageHeader
          title={project?.name ?? (zh ? "项目" : "Project")}
          description={zh ? `${project?.conversation_count ?? 0} 个对话 · ${project?.pinned_count ?? 0} 个置顶` : `${project?.conversation_count ?? 0} conversations · ${project?.pinned_count ?? 0} pinned`}
          onOpenSidebar={() => workspace.embedded ? workspace.openMobileSidebar() : setMobileSidebarOpenSignal((value) => value + 1)}
          className="md:px-6"
          actions={
            <div className="flex items-center gap-2 md:hidden">
              <ConversationSortMenu scope={`project:${projectId}`} compact hideCustomDirection />
              <SelectionModeButton active={selectionMode} locale={resolvedLocale} onClick={selectionMode ? exitSelectionMode : () => setSelectionMode(true)} />
            </div>
          }
        />

        <div className="relative min-h-0 flex-1 overflow-y-auto overflow-x-hidden" aria-busy={conversationsQuery.isFetching || projectsQuery.isFetching}>
          <div data-project-drop-target={projectId} className="pointer-events-none absolute inset-0 z-20" />
          <div className="mx-auto max-w-6xl space-y-6 px-4 py-6 md:px-8 md:py-10">
            <header className="hidden items-end justify-between gap-6 border-b border-ui pb-6 md:flex">
              {conversationsQuery.isFetching || projectsQuery.isFetching ? <span role="status" className="sr-only">{zh ? "正在更新" : "Updating"}</span> : null}
              <div className="min-w-0">
                <p className="text-xs font-semibold uppercase tracking-[0.1em] text-accent">{zh ? "项目工作区" : "Project workspace"}</p>
                <h1 className="mt-2 flex items-center gap-2 truncate text-2xl font-semibold text-primary"><ProjectSymbol project={project} className="h-6 w-6 shrink-0" />{project?.name ?? (zh ? "项目" : "Project")}</h1>
                <p className="mt-2 text-sm text-secondary">{zh ? `${project?.conversation_count ?? 0} 个对话，${project?.pinned_count ?? 0} 个置顶` : `${project?.conversation_count ?? 0} conversations · ${project?.pinned_count ?? 0} pinned`}</p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <ConversationSortMenu scope={`project:${projectId}`} hideCustomDirection />
                <SelectionModeButton active={selectionMode} locale={resolvedLocale} onClick={selectionMode ? exitSelectionMode : () => setSelectionMode(true)} />
              </div>
            </header>
            {undo ? (
              <ConversationUndoNotice
                key={undo.id}
                undo={undo}
                disabled={bulkBusy !== null}
                onDone={() => setUndo((current) => current === undo ? null : current)}
              />
            ) : null}
            {sortError ? <p role="alert" className="text-sm text-[var(--danger)]">{zh ? "排序结果未确认，请先刷新并核对当前顺序。" : "The order result is unconfirmed. Refresh and check the current order before trying again."}</p> : null}
            {!projectUnavailable ? <MergeConversationsDialog key={`merge:${projectId}`} open={mergeOpenScope === projectId}
              conversations={selectedMergeConversations.length === selectedConversationIds.size ? selectedMergeConversations : []} title={mergeTitle} busy={bulkBusy === "merge"}
              recoveryDisabled={bulkBusy !== null} projectId={projectId}
              onTitleChange={setMergeTitle} onReorder={setMergeOrderIds}
              onOpen={() => setMergeOpenScope(projectId)} onClose={() => { if (bulkBusy !== "merge") setMergeOpenScope(null); }}
              resultFocus={() => mergeResultRef.current}
              onMerge={async (request, signal) => {
                setBulkBusy("merge");
                try {
                  return await mergeConversations({ conversationIds: request.conversationIds, title: request.title,
                    projectId, idempotencyKey: request.idempotencyKey }, signal);
                } finally { setBulkBusy(null); }
              }}
              onAccepted={(task) => {
                setMergeOpenScope(null);
                setSelectedConversationIds(new Set());
                setMergeOrderIds([]);
                setMergeTitle(`${project?.name ?? "Project"} merged`);
                setBatchNotice(<MergeAdmissionNotice task={task} zh={zh} />);
              }} /> : null}
            {!projectUnavailable && batchNotice ? <div ref={mergeResultRef} tabIndex={-1} className="rounded-md border border-ui bg-subtle px-3 py-2 text-xs text-secondary" role="status">{batchNotice}</div> : null}
            <BatchOperationFeedback progress={batchProgress} zh={zh} onStop={() => batchStop.current?.abort()} />
            {!projectUnavailable ? batchCheck.surface : null}
            <ConversationPlacementSurface placement={placement} />
            <NewConversationDialog
              key={`new:${projectId}`}
              open={newConversationOpen && canAddToProject}
              projects={projectsQuery.data ?? []}
              initialProjectId={projectId}
              onClose={() => setNewConversationOpen(false)}
              onCreated={(result: ConversationCreateResponse) => {
                if (!isCurrentView()) return;
                setNewConversationOpen(false);
                void refreshProject();
                queryClient.setQueryData(["conversation", "remote", result.conversation.id], result.conversation);
                router.push(`/conversations/${result.conversation.id}?projectId=${projectId}`);
              }}
            />

            {batchExport.feedback}
            {selectionMode && !projectUnavailable ? <SelectionToolbar
              key={`selection:${projectId}:${viewGeneration}`}
              selectedCount={selectedConversationIds.size}
              selectedInView={selectedMergeConversations.length}
              primaryAction={<ExportSelected zh={zh} count={selectedConversationIds.size} busy={batchExport.busy}
                disabled={bulkBusy !== null || batchExport.overLimit(selectedConversationIds.size) || mergeOrderIds.some(id=>batchCheck.blockedIds.has(id))}
                onClick={()=>{if(isCurrentView()) void batchExport.submit(mergeOrderIds,{project_id:projectId,mode:"selected"});}} />}
              totalCount={conversations.length}
              loadedOnly={conversationsQuery.hasNextPage}
              busy={bulkBusy !== null}
              locale={resolvedLocale}
              onSelectAll={linearSelection.selectAll}
              holdSelectionOrder={holdSelectionOrder}
              onInvert={linearSelection.invert}
              onClear={clearSelection}
              onDone={exitSelectionMode}
            >
              <ProjectBulkActions
                selectedConversations={selectedMergeConversations}
                busy={bulkBusy}
                projects={(projectsQuery.data ?? []).filter((item) => !item.is_default && !item.is_archived && item.id !== projectId)}
                unresolvedSelection={batchExport.busy || selectedMergeConversations.length !== selectedConversationIds.size || [...selectedConversationIds].some((id) => batchCheck.blockedIds.has(id))}
                onOpenMerge={() => setMergeOpenScope(projectId)}
                onMove={async (ids, targetProjectId) => {
                  if (bulkBusy !== null || batchStop.current || !isCurrentView()) return;
                  setBulkBusy("move");
                  try {
                    const result = await runBatch(ids, (id) => moveConversationToProject(id, targetProjectId));
                    if (!result) return;
                    applyBatchResult(result);
                    await refreshProject();
                  } finally {
                    if (isCurrentView()) setBulkBusy(null);
                  }
                }}
                onRemove={async (ids) => {
                  if (bulkBusy !== null || batchStop.current || !isCurrentView()) return;
                  setBulkBusy("remove");
                  try {
                    const result = await runBatch(ids, (id) => removeConversationFromProject(projectId, id));
                    if (!result) return;
                    applyBatchResult(result);
                    await refreshProject();
                  } finally {
                    if (isCurrentView()) setBulkBusy(null);
                  }
                }}
                onArchive={async (ids) => {
                  if (bulkBusy !== null || batchStop.current || !isCurrentView()) return;
                  setBulkBusy("archive");
                  try {
                    const result = await runBatch(ids, archiveConversation);
                    if (!result) return;
                    applyBatchResult(result);
                    if (result.succeededIds.length) setUndo(createConversationUndo(result.succeededIds, "active",
                      zh ? `已归档 ${result.succeededIds.length} 个会话` : `${result.succeededIds.length} ${result.succeededIds.length === 1 ? "conversation" : "conversations"} archived`, refreshProject));
                    await refreshProject();
                  } finally {
                    if (isCurrentView()) setBulkBusy(null);
                  }
                }}
                onDelete={async (ids) => {
                  if (deleteFlight.current || bulkBusy !== null || batchStop.current || !isCurrentView()
                    || ids.some((id) => batchCheck.blockedIds.has(id))) return;
                  deleteFlight.current = true;
                  const requested = new Set(ids);
                  const orderedIds = conversations.map(item => item.id).filter(id => requested.has(id));
                  setBulkBusy("delete");
                  try {
                    const task = await deletion.submit(orderedIds);
                    if (!task || !isCurrentView()) return;
                    clearSelection();
                    setSelectionMode(false);
                    setBatchNotice(zh
                      ? `已开始按顺序删除 ${orderedIds.length} 个对话；可在任务区域查看进度并停止后续删除`
                      : `Deletion started for ${orderedIds.length} conversations in order. Track progress or stop pending items in the task area.`);
                  } finally {
                    deleteFlight.current = false;
                    if (isCurrentView()) setBulkBusy(null);
                  }
                }}
              />
            </SelectionToolbar> : null}
            {selectionMode && !projectUnavailable ? <>
              {batchExport.overLimit(selectedConversationIds.size) ? <p role="status" className="text-sm text-secondary">{zh?`单次最多导出 ${batchExport.selectionLimit} 条，请缩小选择。`:`Select at most ${batchExport.selectionLimit} conversations per export.`}</p> : null}
              {selectedMergeConversations.length < selectedConversationIds.size ? <p className="text-xs text-secondary">{zh?"翻页或排序不会取消勾选；其他批量修改需先加载所有选中的对话。":"Items outside this view stay selected. Load all selected items before making bulk edits."}</p> : null}
              <div className="flex flex-wrap items-start gap-x-4"><ExportContents zh={zh}/>
                <a className="inline-flex min-h-11 items-center text-xs font-medium text-accent underline underline-offset-4" href={`/projects/${projectId}/export`}>{zh?"导出整个项目的对话…":"Export the whole project’s conversations…"}</a></div>
            </> : null}

            {conversationsQuery.isLoading ? <StateBlock label={resolvedLocale === "zh-CN" ? "正在加载项目对话…" : "Loading project conversations…"} /> : null}
            {conversationsQuery.isError ? <StateBlock error
              label={projectUnavailable
                ? (zh ? "项目不存在或当前账户无法访问。" : "This project is unavailable or your account cannot access it.")
                : conversations.length
                  ? (zh ? "项目对话更新失败，仍显示上次内容。" : "Could not update project conversations. Previously loaded items are shown.")
                  : (zh ? "项目对话加载失败，请重试。" : "Could not load project conversations. Try again.")}
              retry={() => void conversationsQuery.refetch()} retryLabel={zh ? "重试" : "Retry"} busy={conversationsQuery.isFetching} /> : null}
            {projectsQuery.isError && !conversationsQuery.isError ? <StateBlock error
              label={projectUnavailable
                ? (zh ? "项目不存在或当前账户无法访问。" : "This project is unavailable or your account cannot access it.")
                : (zh ? "无法读取项目信息；已加载的项目对话仍保留。重试前不能添加内容。" : "Project details could not be read. Loaded conversations are retained; retry before adding content.")}
              retry={() => void projectsQuery.refetch()} retryLabel={zh ? "重试项目" : "Retry project"} busy={projectsQuery.isFetching} /> : null}
            {conversationsQuery.isSuccess && conversations.length === 0 && project ? (
              <div className="rounded-xl border border-ui bg-surface p-6">
                <h2 className="text-base font-semibold text-primary">{zh ? "这个项目还没有对话" : "No conversations in this project"}</h2>
                <p className="mt-1 text-sm text-secondary">{canAddToProject
                  ? (zh ? "直接新建一段对话，或把已有记录导入这个项目。" : "Create a conversation here, or import existing records into this project.")
                  : (zh ? "请先恢复项目或重试项目信息，再添加内容。" : "Restore this project or retry its details before adding content.")}</p>
                {canAddToProject ? <div className="mt-4 flex flex-wrap gap-2">
                  <button type="button" onClick={() => setNewConversationOpen(true)} className="min-h-11 rounded-lg bg-[var(--text)] px-4 text-sm font-medium text-[var(--surface)]">{zh ? "新建对话" : "New conversation"}</button>
                  <button type="button" onClick={() => openImportDialog({ projectId })} className="min-h-11 rounded-lg border border-ui bg-raised px-4 text-sm font-medium text-primary">{zh ? "导入对话" : "Import conversations"}</button>
                </div> : null}
              </div>
            ) : null}
            {conversationSortMode === "custom" && customOrderUnavailable && conversations.length > 0 ? <p role="status" className="text-sm text-secondary">
              {zh ? "项目状态未确认，请刷新后调整顺序。已加载部分也能安全使用相邻位置排序。" : "Project state is unconfirmed. Refresh before ordering; loaded pages support safe anchored moves."}
            </p> : null}
            {conversations.length > 0 ? <p className="text-sm text-secondary">{zh
              ? `已加载 ${conversations.length} 个对话${conversationsQuery.hasNextPage ? "，仍有更多" : ""}`
              : `${conversations.length} conversations loaded${conversationsQuery.hasNextPage ? ", more available" : ""}`}</p> : null}

            {conversations.length > 0 ? (
              <DndContext sensors={sortSensors} onDragStart={handleSortStart} onDragCancel={() => { sortScope.current = null; setActiveSortId(null); setActiveSortSize(null); }} onDragEnd={(event) => { setActiveSortId(null); setActiveSortSize(null); void handleSortEnd(event); }}><SortableContext items={conversations.map((item) => item.id)} strategy={verticalListSortingStrategy}><div className="overflow-hidden rounded-xl border border-ui bg-surface shadow-[var(--shadow-subtle)]">
                {conversations.map((conversation, index) => (
                  <SortableProjectConversationRow key={conversation.id} id={conversation.id} enabled={conversationSortMode === "custom" && !customOrderUnavailable && !selectionMode && !conversationsQuery.isFetching && !conversationsQuery.isError}><article {...linearSelection.itemHandlers(conversation.id)} data-state={selectedConversationIds.has(conversation.id) ? "selected" : undefined} aria-selected={selectionMode ? selectedConversationIds.has(conversation.id) : undefined} className="reader-interactive-row group border-b border-ui px-5 py-4 last:border-b-0">
                    <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_190px] md:items-start">
                      <div className="flex min-w-0 gap-3">
                        <label className={`mt-1 h-7 w-7 shrink-0 items-center justify-center rounded-md border border-ui bg-surface transition-opacity ${linearSelection.checkboxClass(conversation.id)}`}>
                          <input
                            type="checkbox"
                            checked={selectedConversationIds.has(conversation.id)}
                            onClick={(event) => linearSelection.toggle(conversation.id, { selected: !selectedConversationIds.has(conversation.id), range: event.shiftKey })}
                            onChange={() => undefined}
                            aria-label={`${zh ? "选择" : "Select"} ${conversation.display_title || conversation.title}`}
                          />
                        </label>
                        <div className="min-w-0">
                          {selectionMode ? <button type="button" className="block w-full text-left" onClick={() => toggleConversationSelection(conversation.id, !selectedConversationIds.has(conversation.id))}>
                            <h2 className="truncate text-base font-semibold text-primary">
                              {conversation.project_relation.is_pinned ? (resolvedLocale === "zh-CN" ? "置顶 · " : "Pinned · ") : ""}
                              {conversation.display_title || conversation.title}
                            </h2>
                            <p className="mt-1 line-clamp-2 text-sm leading-6 text-secondary">
                              {conversation.description_markdown || previewConversationText(conversation.first_user_message)}
                            </p>
                          </button> : <HoverPreviewLink href={`/conversations/${conversation.id}?projectId=${projectId}`} title={conversation.display_title || conversation.title} description={conversation.description_markdown || previewConversationText(conversation.first_user_message)} className="block rounded-md text-left focus:outline-none focus:ring-2 focus:ring-[var(--focus)]">
                              <h2 className="truncate text-base font-semibold text-primary">
                                {conversation.project_relation.is_pinned ? (resolvedLocale === "zh-CN" ? "置顶 · " : "Pinned · ") : ""}
                                {conversation.display_title || conversation.title}
                              </h2>
                            <p data-hover-preview-copy className="mt-1 line-clamp-2 text-sm leading-6 text-secondary">
                              {conversation.description_markdown || previewConversationText(conversation.first_user_message)}
                            </p>
                            {typeof conversation.reading_progress === "number" ? <ReadingProgress value={conversation.reading_progress} zh={zh} /> : null}
                          </HoverPreviewLink>}
                        </div>
                      </div>
                      <div className="flex items-start justify-between gap-3 md:justify-end md:text-right">
                        <div className="min-w-0">
                          {sortTimeLabel(conversationSortMode, resolvedLocale, conversation.content_time_fallback) ? <p className="text-xs text-secondary" title={fullActivityTime(projectConversationActivity(conversation, conversationSortMode), resolvedLocale, conversationSortMode)}>{sortTimeLabel(conversationSortMode, resolvedLocale, conversation.content_time_fallback)} · {formatActivityTime(projectConversationActivity(conversation, conversationSortMode), resolvedLocale, undefined, conversationSortMode)}</p> : null}
                          <p className="text-sm text-secondary">{resolvedLocale === "zh-CN" ? `${conversation.message_count} 条消息` : `${conversation.message_count} messages`}</p>
                        </div>
                        {!selectionMode ? <ConversationActionMenu conversation={conversation} placement={placement} projectId={projectId} projectPinned={conversation.project_relation.is_pinned} onChanged={refreshProject} onUndo={setUndo} ordering={{
                          manual: conversationSortMode === "custom", enableManual: () => setSort("custom", "asc"),
                          up: index > 0 && conversation.project_relation.is_pinned === conversations[index - 1].project_relation.is_pinned && orderVersion ? () => placeInOrder(conversation.id, conversations[index - 1].id, null, orderVersion) : undefined,
                          down: index + 1 < conversations.length && conversation.project_relation.is_pinned === conversations[index + 1].project_relation.is_pinned && orderVersion ? () => placeInOrder(conversation.id, null, conversations[index + 1].id, orderVersion) : undefined,
                        }} /> : null}
                      </div>
                    </div>
                  </article></SortableProjectConversationRow>
                ))}
              </div></SortableContext><DragOverlay adjustScale={false}>{activeSortId ? <div data-testid="project-conversation-drag-overlay" className="reader-drag-overlay px-4 py-3 text-sm font-semibold text-primary" style={activeSortSize ? { width: activeSortSize.width, height: activeSortSize.height } : undefined} aria-hidden="true"><p className="truncate">{conversations.find((item) => item.id === activeSortId)?.display_title || conversations.find((item) => item.id === activeSortId)?.title}</p><p className="mt-1 line-clamp-2 text-xs font-normal text-secondary">{conversations.find((item) => item.id === activeSortId)?.description_markdown || conversations.find((item) => item.id === activeSortId)?.first_user_message || ""}</p></div> : null}</DragOverlay></DndContext>
            ) : null}
            {conversationsQuery.hasNextPage ? <div className="flex justify-center"><button type="button" disabled={conversationsQuery.isFetching || bulkBusy !== null} onClick={() => void conversationsQuery.fetchNextPage()} className="btn-secondary min-h-11 px-4">{conversationsQuery.isFetchingNextPage ? (zh ? "正在加载更多…" : "Loading more…") : conversationsQuery.isFetchNextPageError ? (zh ? "重试加载更多" : "Retry loading more") : (zh ? "加载更多对话" : "Load more conversations")}</button></div> : null}
          </div>
        </div>
      </section>
  );
  if (workspace.embedded) return content;
  return <main className="flex h-screen w-screen overflow-hidden bg-page text-primary"><ProjectSidebar currentProjectId={projectId} currentProjectDropTargetId={projectId} mobileOpenSignal={mobileSidebarOpenSignal} showMobileTrigger={false} />{content}</main>;
}

function ReadingProgress({ value, zh }: { value: number; zh: boolean }) {
  const normalized = Math.max(0, Math.min(100, value));
  return <div className="mt-2 flex items-center gap-2"><div className="h-1.5 min-w-20 flex-1 overflow-hidden rounded-full bg-subtle" role="progressbar" aria-label={zh ? "阅读进度" : "Reading progress"} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(normalized)}><span className="block h-full rounded-full bg-accent" style={{ width: `${normalized}%` }} /></div><span className="text-[11px] text-secondary">{Math.round(normalized)}%</span></div>;
}

function SortableProjectConversationRow({ id, enabled, children }: { id: string; enabled: boolean; children: ReactNode }) {
  const sortable = useSortable({ id, disabled: !enabled });
  const dragProps = enabled ? { ...sortable.attributes, ...rowDragListeners(sortable.listeners) } : {};
  return <div ref={sortable.setNodeRef} data-testid={`project-conversation-sortable-row-${id}`} style={{ transform: CSS.Transform.toString(sortable.transform), transition: sortable.transition }} data-state={sortable.isDragging ? "dragging" : "hover"} {...dragProps} className={`reader-interactive-row relative outline-none ${sortable.isDragging ? "cursor-grabbing" : "cursor-pointer"}`}>{children}</div>;
}

function projectConversationActivity(conversation: ProjectConversationRead, mode: string): string | null {
  if (mode === "content_updated") return conversation.content_updated_at ?? conversation.imported_at;
  if (mode === "updated") return conversation.updated_at;
  if (mode === "created") return conversation.created_at;
  if (mode === "imported") return conversation.imported_at;
  return conversation.last_read_at;
}

function ProjectBulkActions({
  selectedConversations,
  busy,
  projects,
  onMove,
  onRemove,
  onOpenMerge,
  onArchive,
  onDelete,
  unresolvedSelection,
}: {
  selectedConversations: ProjectConversationRead[];
  busy: string | null;
  projects: ProjectRead[];
  onMove: (ids: string[], projectId: string | null) => Promise<void>;
  onRemove: (ids: string[]) => Promise<void>;
  onOpenMerge: () => void;
  onArchive: (ids: string[]) => Promise<void>;
  onDelete: (ids: string[]) => Promise<void>;
  unresolvedSelection: boolean;
}) {
  const selectedIds = selectedConversations.map((conversation) => conversation.id);
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  return (
    <>
      <div className="selection-toolbar-action-group flex flex-wrap justify-end gap-1.5">
        <BulkMoveReview label="project-conversation" selectedIds={selectedIds} projects={projects} busy={busy !== null || unresolvedSelection} onMove={onMove} />
        <button
          type="button"
          disabled={busy !== null || selectedIds.length === 0 || unresolvedSelection}
          onClick={() => void onRemove(selectedIds)}
          className="min-h-9 rounded-lg border border-ui bg-surface px-3 text-sm font-medium text-primary disabled:cursor-wait disabled:opacity-60"
        >
          {zh ? "移出项目" : "Remove"}
        </button>
        <button
          type="button"
          disabled={busy !== null || selectedIds.length === 0 || unresolvedSelection}
          onClick={() => void onArchive(selectedIds)}
          className="min-h-9 rounded-lg border border-ui bg-surface px-3 text-sm font-medium text-primary disabled:cursor-wait disabled:opacity-60"
        >
          {zh ? "归档" : "Archive"}
        </button>
        <button type="button" disabled={busy !== null || selectedIds.length < 2 || unresolvedSelection} onClick={onOpenMerge} className="min-h-9 rounded-lg border border-ui bg-surface px-3 text-sm font-medium text-primary disabled:opacity-40">{zh ? "合并对话" : "Merge"}</button>
        <button type="button" disabled={busy !== null || selectedIds.length === 0 || unresolvedSelection} onClick={() => void onDelete(selectedIds)} className="min-h-9 rounded-lg border border-ui bg-surface px-3 text-sm font-medium text-[var(--danger)] hover:bg-[var(--danger-soft)] disabled:opacity-40">{zh ? "删除所选" : "Delete selected"}</button>
      </div>
    </>
  );
}

function StateBlock({ label, error = false, retry, retryLabel = "Retry", busy = false }: { label: string; error?: boolean; retry?: () => void; retryLabel?: string; busy?: boolean }) {
  return <div className="rounded-xl border border-ui bg-surface p-5 text-sm text-secondary" role={error ? "alert" : undefined}>{label}{retry ? <button type="button" onClick={retry} disabled={busy} className="btn-secondary ml-3 min-h-11 px-3 py-1 text-xs disabled:opacity-60">{retryLabel}</button> : null}</div>;
}

function previewConversationText(text?: string | null): string {
  const cleaned = (text ?? "").replace(/\s+/g, " ").trim();
  return cleaned || "No first user message.";
}
