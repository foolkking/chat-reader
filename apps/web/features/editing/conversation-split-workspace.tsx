"use client";

import { CheckSquare2, LoaderCircle, Scissors, Square, X } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { ApiRequestError, executeConversationSplit, previewConversationSplit } from "../../lib/api";
import type { BackgroundTaskRead, ConversationSplitMode, ConversationSplitWorkspaceInput, ConversationSplitWorkspacePreview, ConversationSplitWorkspaceResponse, DialogueIndexItem } from "../../lib/types";
import { SplitIndex, timelineSize } from "./split-index";
import { usePreferences } from "../../components/preferences-provider";
import { useDialogFocus } from "../../components/use-dialog-focus";
import { AUTH_GENERATION_CHANGED_EVENT, authenticationGeneration } from "../../lib/offline-access";

const modes: Array<{ id: ConversationSplitMode; zh: string; en: string }> = [
  { id: "range_copy", zh: "连续区间", en: "Range" },
  { id: "boundary_copy", zh: "边界双份", en: "Boundary" },
  { id: "discrete_copy", zh: "离散消息", en: "Discrete" },
];

type SplitAttempt = {
  conversationId: string;
  key: string;
  request: ConversationSplitWorkspaceInput;
  preview: ConversationSplitWorkspacePreview;
};

export function ConversationSplitWorkspace({ open, conversationId, conversationTitle, selectedMessageIds, onClose, onCompleted, restoreFocus }: {
  open: boolean;
  conversationId: string;
  conversationTitle: string;
  selectedMessageIds: string[];
  onClose: () => void;
  onCompleted: (response: ConversationSplitWorkspaceResponse) => Promise<void> | void;
  restoreFocus?: () => HTMLElement | null;
}) {
  const { resolvedLocale } = usePreferences();
  const queryClient = useQueryClient();
  const zh = resolvedLocale === "zh-CN";
  const [items, setItems] = useState<DialogueIndexItem[]>([]);
  const [endpoints, setEndpoints] = useState<DialogueIndexItem[]>([]);
  const index = useRef<SplitIndex | null>(null);
  const [total, setTotal] = useState(0);
  const [reviewed, setReviewed] = useState<ConversationSplitWorkspaceInput | null>(null);
  const [page, setPage] = useState(0);
  const timeline = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<ConversationSplitMode>("range_copy");
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(0);
  const [boundary, setBoundary] = useState(0);
  const [discreteIds, setDiscreteIds] = useState<Set<string>>(new Set());
  const [preview, setPreview] = useState<ConversationSplitWorkspacePreview | null>(null);
  const [titles, setTitles] = useState<string[]>([]);
  const [result, setResult] = useState<ConversationSplitWorkspaceResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const mounted = useRef(true);
  const scope = useRef(0);
  const operation = useRef(0);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const selectedIdsRef = useRef(selectedMessageIds);
  selectedIdsRef.current = selectedMessageIds;
  const localeRef = useRef(zh);
  localeRef.current = zh;
  const generation = useRef(authenticationGeneration());
  const pendingAttemptsRef = useRef(new Map<string, SplitAttempt>());
  const [pendingAttempt, setPendingAttempt] = useState<SplitAttempt | null>(null);
  useDialogFocus({ open, rootRef, initialFocusRef: closeButtonRef, onClose: close, restoreFocus });

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      scope.current += 1;
      operation.current += 1;
    };
  }, []);
  useEffect(() => {
    const retireForIdentityChange = () => {
      scope.current++;
      operation.current++;
      pendingAttemptsRef.current.clear();
      setPendingAttempt(null);
      setResult(null);
      setBusy(false);
      onClose();
    };
    window.addEventListener(AUTH_GENERATION_CHANGED_EVENT, retireForIdentityChange);
    return () => window.removeEventListener(AUTH_GENERATION_CHANGED_EVENT, retireForIdentityChange);
  }, [onClose]);

  useEffect(() => {
    const currentScope = ++scope.current;
    generation.current = authenticationGeneration();
    operation.current += 1;
    setLoading(false);
    setBusy(false);
    setItems([]);
    setEndpoints([]);
    setPage(0);
    index.current = null;
    setTotal(0);
    setReviewed(null);
    setStart(0);
    setEnd(0);
    setBoundary(0);
    setDiscreteIds(new Set());
    setPreview(null);
    setResult(null);
    setTitles([]);
    const currentAttempt = pendingAttemptsRef.current.get(conversationId) ?? null;
    setPendingAttempt(currentAttempt);
    if (currentAttempt) {
      setMode(currentAttempt.request.mode);
      setDiscreteIds(new Set(currentAttempt.request.messageIds ?? []));
      setTitles(currentAttempt.request.titles ?? []);
      setPreview(currentAttempt.preview);
    }
    setError(currentAttempt
      ? (localeRef.current ? "上次拆分结果未确认。可以安全重试同一请求；不要改计划或新建另一笔拆分。" : "The previous split is unconfirmed. Safely retry the same request; do not change the plan or start another split.")
      : null);
    setLoadError(false);
    if (!open) return;
    const pending = currentAttempt?.request;
    const selectedOnOpen = new Set(pending
      ? [...(pending.messageIds ?? []), pending.startMessageId, pending.endMessageId, pending.boundaryMessageId]
          .filter((id): id is string => Boolean(id))
      : selectedIdsRef.current);
    const controller = new AbortController();
    const directory = new SplitIndex(conversationId, controller.signal);
    index.current = directory;
    setLoading(true);
    const retainedBoundary = pending?.mode === "boundary_copy";
    function unavailableBoundary() {
      setLoadError(true);
      setError(localeRef.current
        ? "原拆分边界已不可用。已保留原请求，请重新读取对话。"
        : "The original boundary is unavailable. The request is retained. Reload the conversation.");
    }
    void directory.open(selectedOnOpen).then(({ items, page, chosen }) => {
      if (!isCurrentScope(currentScope)) return;
      const original = retainedBoundary ? chosen.find(item => item.message_id === pending.boundaryMessageId) : undefined;
      // A retained request cannot move its boundary, even when the selected
      // message still exists but now has no messages after it.
      if (retainedBoundary && (!original || original.ordinal < 1 || original.ordinal >= directory.total)) {
        unavailableBoundary();
        return;
      }
      setItems(items);
      setTotal(directory.total);
      setPage(page);
      setStart(chosen[0]?.ordinal ?? 1);
      setEnd(chosen.at(-1)?.ordinal ?? directory.total);
      const preferred = chosen.at(-1)?.ordinal ?? Math.floor(directory.total / 2);
      setBoundary(original?.ordinal ?? Math.max(0, Math.min(directory.total - 1, preferred)));
      if (!pending) setDiscreteIds(new Set(chosen.map(item => item.message_id)));
    }).catch((reason) => {
      if (isCurrentScope(currentScope)) {
        if (retainedBoundary && reason instanceof ApiRequestError && reason.code === "SPLIT_ANCHOR_MISSING") {
          unavailableBoundary();
          return;
        }
        setLoadError(true);
        setError(splitErrorMessage(reason, localeRef.current, "load"));
      }
    }).finally(() => {
      if (isCurrentScope(currentScope)) setLoading(false);
    });
    return () => {
      controller.abort();
      if (scope.current === currentScope) {
        scope.current += 1;
        operation.current += 1;
      }
    };
  }, [conversationId, loadAttempt, open]);

  useEffect(() => {
    if (timeline.current) timeline.current.scrollTop = 0;
  }, [page]);

  function isCurrentScope(currentScope: number, currentOperation?: number) {
    return mounted.current && generation.current === authenticationGeneration()
      && scope.current === currentScope && (currentOperation === undefined || operation.current === currentOperation);
  }

  function retireOperation() {
    operation.current += 1;
    setBusy(false);
  }

  function close() {
    scope.current += 1;
    operation.current += 1;
    setBusy(false);
    onClose();
  }

  function retryLoad() {
    if (loading || busy) return;
    setLoadAttempt((attempt) => attempt + 1);
  }

  if (!open) return null;

  async function goToPage(next: number) {
    if (loading || busy || !index.current || next === page) return;
    const currentScope = scope.current;
    setLoading(true);
    try {
      const nextItems = await index.current.page(next);
      if (!isCurrentScope(currentScope)) return;
      setItems(nextItems);
      setPage(next);
    } catch (reason) {
      if (!isCurrentScope(currentScope)) return;
      setLoadError(true);
      setError(splitErrorMessage(reason, zh, "load"));
      if (!activePendingAttempt) setPreview(null);
    } finally {
      if (isCurrentScope(currentScope)) setLoading(false);
    }
  }

  async function input(directory: SplitIndex): Promise<ConversationSplitWorkspaceInput> {
    const sourceRevision = directory.revision;
    if (mode === "range_copy") {
      const startMessageId = await directory.resolve(start, items);
      const endMessageId = start === end ? startMessageId : await directory.resolve(end, items);
      return { mode, sourceRevision, startMessageId, endMessageId, titles };
    }
    if (mode === "boundary_copy") {
      return { mode, sourceRevision, boundaryMessageId: await directory.resolve(boundary, items), titles };
    }
    // The server resolves discrete IDs in canonical order, independently of
    // the order in which the user visited pages or checked the messages.
    return { mode, sourceRevision, messageIds: [...discreteIds], titles };
  }

  function changeMode(nextMode: ConversationSplitMode) {
    if (busy || loading || activePendingAttempt) return;
    retireOperation();
    setMode(nextMode);
    setPreview(null);
    setResult(null);
    setTitles([]);
    setError(null);
  }

  async function requestPreview() {
    if (busy || loading || loadError || invalid || activePendingAttempt || !index.current) return;
    const currentScope = scope.current;
    const currentOperation = ++operation.current;
    setBusy(true);
    setError(null);
    try {
      const directory = index.current;
      const request = await input(directory);
      if (!isCurrentScope(currentScope, currentOperation)) return;
      const next = await previewConversationSplit(conversationId, request);
      if (!isCurrentScope(currentScope, currentOperation)) return;
      setReviewed(request);
      setEndpoints(directory.previews());
      setPreview(next);
      setTitles(next.groups.map((group) => group.suggested_title));
    } catch (reason) {
      if (!isCurrentScope(currentScope, currentOperation)) return;
      if (reason instanceof ApiRequestError && reason.code === "SPLIT_SOURCE_CHANGED") {
        setLoadError(true);
        setPreview(null);
      }
      setError(splitErrorMessage(reason, zh, "preview"));
    } finally {
      if (isCurrentScope(currentScope, currentOperation)) setBusy(false);
    }
  }

  async function execute() {
    if (busy || loading || result !== null) return;
    const existing = pendingAttemptsRef.current.get(conversationId);
    if (existing ? retryBlocked : loadError) return;
    if (!existing && (!preview || !reviewed || invalid)) return;
    const currentScope = scope.current;
    const currentOperation = ++operation.current;
    const attempt = existing?.conversationId === conversationId
      ? existing
      : { conversationId, key: crypto.randomUUID(), request: { ...reviewed!, titles, sourceRevision: preview!.source_revision }, preview: preview! };
    pendingAttemptsRef.current.set(conversationId, attempt);
    setPendingAttempt(attempt);
    setBusy(true);
    setError(null);
    try {
      const response = await executeConversationSplit(conversationId, attempt.request, attempt.key);
      if (!isCurrentScope(currentScope, currentOperation)) return;
      pendingAttemptsRef.current.delete(conversationId);
      setPendingAttempt(null);
      if ("job_id" in response) {
        queryClient.setQueryData<BackgroundTaskRead[]>(["active-tasks"], (current = []) =>
          [response, ...current.filter(task => task.job_id !== response.job_id)]);
        void queryClient.invalidateQueries({ queryKey: ["active-tasks"] });
        close();
        window.dispatchEvent(new Event("chat-reader:open-task-center"));
        return;
      }
      setResult(response);
      try {
        await onCompleted(response);
        if (!isCurrentScope(currentScope, currentOperation)) return;
      } catch {
        if (isCurrentScope(currentScope, currentOperation)) {
          setError(zh
            ? "拆分已完成，但对话列表未能刷新。新对话链接仍然有效，请稍后刷新列表。"
            : "The split completed, but the conversation list could not refresh. The new links are still valid; refresh the list later.");
        }
      }
    } catch (reason) {
      if (isCurrentScope(currentScope, currentOperation)) {
        const definiteRejection = reason instanceof ApiRequestError
          && reason.status >= 400 && reason.status < 500 && reason.status !== 408
          && reason.code !== "SPLIT_IDEMPOTENCY_CONFLICT";
        if (definiteRejection && reason.code === "SPLIT_SOURCE_CHANGED") {
          // The server checks for a receipt and admitted job before revision.
          pendingAttemptsRef.current.delete(conversationId);
          setPendingAttempt(null);
          setPreview(null);
          setLoadError(true);
          setError(splitErrorMessage(reason, zh, "execute"));
        } else if (definiteRejection && !existing) {
          pendingAttemptsRef.current.delete(conversationId);
          setPendingAttempt(null);
          setError(splitErrorMessage(reason, zh, "execute"));
        } else if (definiteRejection) {
          // A rejection of a later retry cannot prove the original request
          // failed (access or API version may have changed after its commit).
          setError(zh
            ? "本次重试未被接受，但原拆分结果仍未确认。原计划和回执键已保留；请恢复访问或服务后安全重试，不要新建另一笔。"
            : "This retry was rejected, but the original split is still unconfirmed. Its plan and receipt key are retained. Restore access or service compatibility before safely retrying; do not start another split.");
        } else {
          setError(zh
            ? "拆分结果尚未确认。使用下面的“安全重试同一次拆分”会复用同一回执键和完全相同的请求，不会重复创建。"
            : "The split result is unconfirmed. “Retry the same split safely” reuses the same receipt key and exact request, preventing duplicate creation.");
        }
      }
    } finally {
      if (isCurrentScope(currentScope, currentOperation)) setBusy(false);
    }
  }

  const invalidBoundary = mode === "boundary_copy" && (boundary < 1 || boundary >= total);
  const reversedRange = mode === "range_copy" && start > 0 && end > 0 && end < start;
  const invalid = mode === "range_copy" ? start < 1 || end < 1 || end > total || reversedRange
    : mode === "boundary_copy" ? invalidBoundary : discreteIds.size === 0;
  const includedCount = invalid ? 0 : mode === "range_copy" ? end - start + 1
    : mode === "boundary_copy" ? total : discreteIds.size;
  const activePendingAttempt = pendingAttempt?.conversationId === conversationId ? pendingAttempt : null;
  const retryBlocked = activePendingAttempt?.request.mode === "boundary_copy" && (loadError || invalidBoundary);
  const pageStart = page * timelineSize;

  return (
    <div ref={rootRef} tabIndex={-1} className="fixed inset-0 z-[230] flex items-end justify-center bg-[var(--overlay)] p-0 outline-none md:items-center md:p-6" role="dialog" aria-modal="true" aria-labelledby="conversation-split-title">
      <div aria-hidden="true" data-dialog-backdrop className="absolute inset-0" onPointerDown={close} />
      <section className="relative flex max-h-[94dvh] w-full flex-col overflow-hidden rounded-t-2xl border border-ui bg-raised shadow-2xl md:max-w-5xl md:rounded-xl">
        <header className="flex min-h-14 items-center gap-3 border-b border-ui px-4">
          <Scissors className="h-5 w-5 shrink-0 text-accent" />
          <div className="min-w-0 flex-1"><h2 id="conversation-split-title" className="text-base font-semibold text-primary">{zh ? "拆分对话" : "Split conversation"}</h2><p className="truncate text-xs text-secondary">{conversationTitle}</p></div>
          <button ref={closeButtonRef} type="button" onClick={close} className="inline-flex h-11 w-11 items-center justify-center rounded-lg text-secondary hover:bg-subtle" aria-label={zh ? "关闭" : "Close"}><X className="h-5 w-5" /></button>
        </header>

        <div className="grid min-h-0 flex-1 overflow-y-auto max-md:grid-rows-[auto_auto] md:grid-cols-[minmax(0,1fr)_20rem]">
          <div className="flex min-h-0 flex-col border-b border-ui md:border-b-0 md:border-r">
            <div className="grid grid-cols-3 gap-1 border-b border-ui p-2" aria-label={zh ? "拆分模式" : "Split mode"}>
              {modes.map((option) => <button key={option.id} type="button" disabled={busy || loading || Boolean(activePendingAttempt)} onClick={() => changeMode(option.id)} className={`min-h-10 rounded-lg px-2 text-sm font-medium ${mode === option.id ? "bg-[var(--text)] text-[var(--surface)]" : "text-secondary hover:bg-subtle"} disabled:cursor-wait disabled:opacity-50`}>{zh ? option.zh : option.en}</button>)}
            </div>

            <div className="space-y-3 border-b border-ui p-3">
              {mode === "range_copy" ? <div className="grid gap-2 sm:grid-cols-2">
                <MessageSelect disabled={busy || loading || Boolean(activePendingAttempt)} label={zh ? "起始消息" : "Start"}
                  value={start} total={total} items={items} endpoints={endpoints}
                  onChange={(value) => { retireOperation(); setStart(value); setPreview(null); }} />
                <MessageSelect disabled={busy || loading || Boolean(activePendingAttempt)} label={zh ? "结束消息" : "End"}
                  value={end} total={total} items={items} endpoints={endpoints}
                  onChange={(value) => { retireOperation(); setEnd(value); setPreview(null); }} />
              </div> : null}
              {reversedRange ? <p role="alert" className="text-sm text-[var(--danger)]">{zh ? "结束消息不能早于起始消息。" : "End must not precede start."}</p> : null}
              {mode === "boundary_copy" && total > 1 ? <MessageSelect disabled={busy || loading || Boolean(activePendingAttempt)}
                label={zh ? "前半段结束于" : "First result ends at"} value={boundary} total={total - 1} items={items}
                endpoints={endpoints} onChange={(value) => { retireOperation(); setBoundary(value); setPreview(null); }} /> : null}
              {invalidBoundary && !loading && !loadError && !activePendingAttempt ? <p role="status" className="text-sm text-secondary">
                {total > 1 ? (zh ? "请选择前半段最后一条消息。" : "Choose the last message of the first part.")
                  : (zh ? "边界拆分至少需要两条消息。" : "Boundary splitting requires at least two messages.")}
              </p> : null}
              <p className="text-xs leading-5 text-secondary">{mode === "range_copy" ? (zh ? "包含起止消息，原对话保持不变。" : "Both endpoints are included. The original stays unchanged.") : mode === "boundary_copy" ? (zh ? "生成前、后两个新对话，原对话保持不变。" : "Creates two new conversations. The original stays unchanged.") : (zh ? "只复制勾选的消息，不自动补齐问答轮次。" : "Copies only checked messages without completing turns.")}</p>
            </div>

            {total > timelineSize && !loadError ? <nav className="flex items-center justify-between gap-2 border-b border-ui px-3 text-xs" aria-label={zh ? "消息分页" : "Message pages"}>
              <button type="button" className="min-h-11 text-accent disabled:opacity-50" disabled={!page || loading || busy} onClick={() => void goToPage(page - 1)}>{zh ? "上一页" : "Previous"}</button>
              <select className="min-h-10 min-w-0 rounded-lg bg-raised px-2 tabular-nums" aria-label={zh ? "跳至消息范围" : "Go to messages"} disabled={loading || busy} value={page} onChange={event => void goToPage(Number(event.target.value))}>
                {Array.from({ length: Math.ceil(total / timelineSize) }, (_, i) => <option key={i} value={i}>{i * timelineSize + 1}–{Math.min((i + 1) * timelineSize, total)} / {total}</option>)}
              </select>
              <button type="button" className="min-h-11 text-accent disabled:opacity-50" disabled={loading || busy || pageStart + timelineSize >= total} onClick={() => void goToPage(page + 1)}>{zh ? "下一页" : "Next"}</button>
            </nav> : null}
            <div ref={timeline} className="min-h-32 flex-1 overflow-y-auto p-2 max-md:max-h-[30dvh]" aria-label={zh ? "消息时间线" : "Message timeline"}>
              {loading ? <div className="flex min-h-32 items-center justify-center gap-2 text-sm text-secondary"><LoaderCircle className="h-4 w-4 animate-spin" />{zh ? "正在读取消息目录…" : "Loading message list…"}</div> : loadError ? <div role="alert" className="flex min-h-32 flex-col items-center justify-center gap-3 p-4 text-center text-sm text-secondary"><p>{error ?? (zh ? "无法读取完整对话。" : "Unable to load the complete conversation.")}</p><button type="button" disabled={loading || busy} onClick={retryLoad} className="min-h-10 rounded-lg border border-ui bg-raised px-4 font-medium text-primary hover:bg-subtle disabled:opacity-50">{zh ? "重试读取" : "Retry reading"}</button></div> : items.map((item) => {
                const included = mode === "discrete_copy" ? discreteIds.has(item.message_id)
                  : mode === "boundary_copy" || (start > 0 && item.ordinal >= start && item.ordinal <= end);
                const lastInBoundaryMode = mode === "boundary_copy" && item.ordinal === total;
                const atBoundary = mode === "boundary_copy" && !invalidBoundary && item.ordinal === boundary;
                return <button key={item.message_id} type="button" aria-pressed={mode === "discrete_copy" ? included : mode === "boundary_copy" ? atBoundary : undefined} disabled={mode === "range_copy" || busy || loading || Boolean(activePendingAttempt) || lastInBoundaryMode} onClick={() => {
                  if (mode === "discrete_copy") { retireOperation(); setDiscreteIds((current) => { const next = new Set(current); if (next.has(item.message_id)) next.delete(item.message_id); else next.add(item.message_id); return next; }); setPreview(null); }
                  if (mode === "boundary_copy" && !lastInBoundaryMode) { retireOperation(); setBoundary(item.ordinal); setPreview(null); }
                }} className={`mb-1 grid w-full grid-cols-[2.75rem_2rem_minmax(0,1fr)] items-start gap-2 rounded-lg px-2 py-2 text-left ${mode === "range_copy" ? "disabled:cursor-default disabled:opacity-100" : ""} ${included ? "bg-[var(--accent-soft)]" : "enabled:hover:bg-subtle"}`}>
                  <span className={`inline-flex min-h-8 items-center justify-center rounded-lg ${included ? "text-accent" : "text-secondary"}`}>{mode === "discrete_copy" ? (included ? <CheckSquare2 className="h-4 w-4" /> : <Square className="h-4 w-4" />) : <span className="text-xs font-semibold tabular-nums">{item.ordinal}</span>}</span>
                  <span className="pt-1.5 text-[11px] font-semibold uppercase text-secondary">{item.role === "user" ? (zh ? "你" : "You") : "AI"}</span>
                  <span className="min-w-0 pt-1 text-sm leading-5 text-primary"><span className="line-clamp-2">{item.preview || (zh ? "空消息" : "Empty message")}</span>{atBoundary ? <span className="mt-1 inline-block text-[11px] font-semibold text-accent">{zh ? "边界：此消息属于前半段" : "Boundary: included in first result"}</span> : null}</span>
                </button>;
              })}
            </div>
          </div>

          <aside className="flex min-h-0 flex-col bg-surface p-4 md:overflow-y-auto">
            <h3 className="text-sm font-semibold text-primary">{activePendingAttempt ? (zh ? "上次拆分预览" : "Previous split preview") : (zh ? "结果预览" : "Result preview")}</h3>
            {!preview && !loading && !loadError ? <p className="mt-1 text-xs leading-5 text-secondary" role="status">
              {zh ? `已选 ${includedCount} 条消息` : `${includedCount} messages selected`}
            </p> : null}
            {preview ? <div className="mt-4 space-y-3">{preview.groups.map((group, index) => <label key={`${index}-${group.message_count}`} className="block rounded-lg border border-ui bg-raised p-3 text-xs text-secondary"><span className="font-semibold text-primary">{zh ? `结果 ${index + 1}` : `Result ${index + 1}`} · {group.message_count} {zh ? "条消息" : "messages"}</span><input disabled={busy || Boolean(activePendingAttempt)} value={titles[index] ?? ""} onChange={(event) => setTitles((current) => current.map((value, position) => position === index ? event.target.value : value))} className="mt-2 min-h-10 w-full rounded-lg border border-ui bg-surface px-3 text-sm text-primary outline-none focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--focus)] disabled:opacity-60" /></label>)}</div> : <div className="mt-4 rounded-lg border border-dashed border-ui p-4 text-sm leading-6 text-secondary">{zh ? "选择范围后生成预览，这里会显示最终创建的一个或两个对话。" : "Preview the selection to see the one or two conversations that will be created."}</div>}
            {result ? <div className="mt-4 space-y-2" role="status">{result.conversations.map((conversation) => <a key={conversation.conversation_id} href={`/conversations/${conversation.conversation_id}`} className="block rounded-lg border border-ui bg-raised p-3 text-sm font-medium text-accent hover:bg-subtle">{conversation.display_title} · {conversation.message_count}</a>)}</div> : null}
            {error && !loadError ? <p className="mt-3 text-sm text-[var(--danger)]" role="alert">{error}</p> : null}
            <div className="mt-auto flex flex-wrap justify-end gap-2 pt-5">
              {activePendingAttempt ? <button type="button" disabled={busy || loading || retryBlocked} onClick={() => void execute()} className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-[var(--text)] px-4 text-sm font-medium text-[var(--surface)] disabled:opacity-50">{busy ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Scissors className="h-4 w-4" />}{zh ? "安全重试同一次拆分" : "Retry the same split safely"}</button> : <>
                <button type="button" disabled={busy || loading || loadError || invalid} onClick={() => void requestPreview()} className="min-h-10 rounded-lg border border-ui bg-raised px-4 text-sm font-medium text-primary hover:bg-subtle disabled:opacity-50">{zh ? "生成预览" : "Preview"}</button>
                <button type="button" disabled={busy || loading || loadError || invalid || !preview || result !== null || titles.some((title) => !title.trim())} onClick={() => void execute()} className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-[var(--text)] px-4 text-sm font-medium text-[var(--surface)] disabled:opacity-50">{busy ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Scissors className="h-4 w-4" />}{zh ? "创建新对话" : "Create"}</button>
              </>}
            </div>
          </aside>
        </div>
      </section>
    </div>
  );
}

function MessageSelect({ disabled, label, value, items, total, endpoints, onChange }: {
  disabled: boolean; label: string; value: number; items: DialogueIndexItem[]; total: number;
  endpoints: DialogueIndexItem[]; onChange: (value: number) => void;
}) {
  const current = items.find(item => item.ordinal === value);
  if (total > timelineSize || items[0]?.ordinal > 1 || items.length < total) {
    return <label className="min-w-0 text-xs font-medium text-primary">{label}
      <input type="number" inputMode="numeric" aria-label={label} min={1} max={total} step={1} disabled={disabled}
        value={value || ""} aria-invalid={value < 1 || value > total}
        onChange={event => onChange(Number.isInteger(event.target.valueAsNumber) ? event.target.valueAsNumber : 0)}
        className="mt-1 min-h-10 w-full rounded-lg border border-ui bg-raised px-3 text-sm tabular-nums" />
      <span className="mt-1 block truncate text-secondary">{current?.preview ||
        endpoints.find(item => item.ordinal === value)?.preview || `1–${total}`}</span>
    </label>;
  }
  return <label className="text-xs font-medium text-primary">{label}<select disabled={disabled}
    value={current?.message_id ?? ""} onChange={event => onChange(items.find(item => item.message_id === event.target.value)?.ordinal ?? 0)}
    className="mt-1 min-h-10 w-full rounded-lg border border-ui bg-surface px-3 text-sm text-primary outline-none focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--focus)] disabled:opacity-60">
    {items.filter(item => item.ordinal <= total).map(item => <option key={item.message_id} value={item.message_id}>#{item.ordinal} · {item.role} · {item.preview.slice(0, 70)}</option>)}
  </select></label>;
}

function splitErrorMessage(error: unknown, zh: boolean, operation: "load" | "preview" | "execute"): string {
  const status = error instanceof ApiRequestError ? error.status : undefined;
  if (status === 401) return zh ? "登录状态已过期，请重新登录后继续。" : "Your session expired. Sign in again to continue.";
  if (status === 403) return zh ? "当前权限不允许拆分此对话。" : "Your current permissions do not allow splitting this conversation.";
  if (status === 404) return zh ? "对话已不存在或已被移除，请重新打开列表。" : "This conversation is no longer available. Reopen it from the list.";
  if (status === 409) return zh ? "对话已发生变化，请重新加载后再拆分。" : "The conversation changed. Reload it before splitting.";
  if (status === 422) return zh ? "拆分范围或标题无效，请检查后重试。" : "The split range or title is invalid. Check it and try again.";
  if (status === 429) return zh ? "请求过于频繁，请稍后再试。" : "Too many requests. Try again shortly.";
  if (operation === "load") return zh ? "无法读取完整对话，请重试。" : "Unable to load the complete conversation. Try again.";
  if (operation === "preview") return zh ? "无法生成拆分预览，请检查选择后重试。" : "Unable to create the split preview. Check the selection and try again.";
  return zh ? "拆分结果尚未确认，请先检查对话列表后再决定是否重试。" : "The split result is unconfirmed. Check the conversation list before deciding whether to retry.";
}
