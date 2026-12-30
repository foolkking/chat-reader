"use client";

import { CheckSquare2, ListChecks, RefreshCcw, Square, X } from "lucide-react";
import { useEffect, useRef } from "react";

export function SelectionModeButton({
  active,
  locale,
  context = "conversation",
  onClick,
}: {
  active: boolean;
  locale: "zh-CN" | "en-US";
  context?: "conversation" | "project";
  onClick: () => void;
}) {
  const zh = locale === "zh-CN";
  const label = active ? (zh ? "完成批量操作" : "Done") : (zh ? "批量操作" : `Manage ${context === "project" ? "projects" : "conversations"}`);
  const compactLabel = active ? (zh ? "完成" : "Done") : (zh ? "批量" : "Batch");
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      aria-label={label}
      className="inline-flex min-h-9 w-[7.5rem] shrink-0 items-center justify-center gap-2 rounded-lg border border-ui bg-surface px-3 text-sm font-medium text-primary shadow-sm transition hover:bg-subtle focus:outline-none focus:ring-2 focus:ring-[var(--focus)]"
    >
      {active ? <X className="h-4 w-4" /> : <ListChecks className="h-4 w-4" />}
      <span className="sm:hidden">{compactLabel}</span>
      <span className="hidden sm:inline">{label}</span>
    </button>
  );
}

export function SelectionToolbar({
  selectedCount,
  totalCount,
  loadedOnly = false,
  selectedInView,
  primaryAction,
  feedback,
  busy = false,
  className = "",
  context = "conversation",
  locale,
  onSelectAll,
  holdSelectionOrder,
  onInvert,
  onClear,
  onDone,
  children,
}: {
  selectedCount: number;
  totalCount: number;
  loadedOnly?: boolean;
  selectedInView?: number;
  primaryAction?: React.ReactNode;
  feedback?: React.ReactNode;
  busy?: boolean;
  className?: string;
  context?: "conversation" | "project";
  locale: "zh-CN" | "en-US";
  onSelectAll: () => void;
  /** Hold only the live query's order across a native activation, not its data or authorization. */
  holdSelectionOrder?: () => () => void;
  onInvert: () => void;
  onClear: () => void;
  onDone: () => void;
  children?: React.ReactNode;
}) {
  const zh = locale === "zh-CN";
  const allSelected = totalCount > 0 && (selectedInView ?? selectedCount) === totalCount;
  const buttonClass = "selection-toolbar-button inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium text-secondary transition hover:bg-subtle disabled:cursor-not-allowed disabled:opacity-40";
  const toolbarRef = useRef<HTMLDivElement | null>(null);
  const press = useRef<null | { end: () => void; afterClick: () => void }>(null);
  function beginOrderHold(pointerId?: number) {
    if (!holdSelectionOrder || busy) return;
    press.current?.end();
    const release = holdSelectionOrder(), listeners = new AbortController();
    let frame = 0;
    const end = () => {
      if (press.current?.end !== end) return;
      press.current = null;
      listeners.abort();
      cancelAnimationFrame(frame);
      release();
    };
    const afterClick = () => { if (!frame) frame = requestAnimationFrame(end); };
    press.current = { end, afterClick };
    const opts = { capture: true, signal: listeners.signal };
    if (pointerId !== undefined) {
      window.addEventListener("pointerup", e => { if (e.pointerId === pointerId) afterClick(); }, opts);
      window.addEventListener("pointercancel", e => { if (e.pointerId === pointerId) end(); }, opts);
    } else window.addEventListener("keyup", afterClick, opts);
    // The focused Manage button blurs when Select all receives pointer focus.
    // Capturing that descendant blur cancels the press before mouseup.
    window.addEventListener("blur", end, { signal: listeners.signal });
  }
  useEffect(() => () => press.current?.end(), []);

  useEffect(() => {
    if (window.innerWidth >= 768) return;
    const frame = window.requestAnimationFrame(() => {
      toolbarRef.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, []);

  return (
    <div
      ref={toolbarRef}
      role="toolbar"
      data-testid="selection-toolbar"
      data-state="selection"
      data-primary-action={primaryAction ? "true" : undefined}
      aria-label={zh ? `${context === "project" ? "项目" : "对话"}批量选择工具` : `${context === "project" ? "Project" : "Conversation"} bulk selection tools`}
      className={`selection-toolbar sticky top-0 z-20 flex w-full flex-wrap items-center gap-3 rounded-xl border border-ui bg-raised/95 p-3 shadow-lg backdrop-blur ${className}`}
    >
      <div className="selection-toolbar-summary flex min-w-0 flex-1 basis-[14rem] items-center gap-2">
        <span className="selection-toolbar-icon flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-accent text-[var(--surface)]" aria-hidden="true">
          <ListChecks className="h-4 w-4" />
        </span>
        <span className="min-w-0 flex-1" aria-live="polite">
          <span className="selection-toolbar-caption block text-xs font-semibold uppercase tracking-wide text-secondary">{zh ? "批量操作" : "Bulk actions"}</span>
          <span className="block text-sm font-semibold text-primary">{selectedInView !== undefined && selectedInView < selectedCount
            ? (zh ? `已选择 ${selectedCount} 条 · 当前列表 ${selectedInView} 条` : `${selectedCount} selected · ${selectedInView} in view`)
            : (zh ? `已选择 ${selectedCount} / ${totalCount}${loadedOnly ? "（已加载）" : ""}` : `${selectedCount} of ${totalCount}${loadedOnly ? " loaded" : ""} selected`)}</span>
        </span>
        {primaryAction}
        <button type="button" disabled={busy} onClick={onDone} className={`${buttonClass} selection-toolbar-done text-primary`} aria-label={zh ? "完成" : "Done"} title={zh ? "退出选择模式" : "Exit selection mode"}>
          <X aria-hidden="true" className="h-4 w-4" /> <span>{zh ? "完成" : "Done"}</span>
        </button>
      </div>
      <div className="selection-toolbar-actions relative flex min-w-0 max-w-full flex-1 basis-[44rem] items-center gap-1.5 overflow-x-auto pb-0.5">
        <div className="selection-toolbar-group flex shrink-0 items-center gap-1 rounded-lg border border-ui bg-surface p-0.5">
          <button type="button" disabled={busy || allSelected || totalCount === 0}
            onPointerDown={e => {
              if (!holdSelectionOrder || !e.isPrimary || e.button !== 0) return;
              const button: HTMLButtonElement = e.currentTarget;
              const id = e.pointerId, x = e.clientX, y = e.clientY;
              beginOrderHold(id);
              // A real press keeps its native click target if late project data
              // moves the toolbar, not if the reader deliberately drags away.
              // Never select on pointerdown or synthesize a click.
              button.setPointerCapture(id);
              const listeners = new AbortController();
              const stop = (event: PointerEvent) => { if (event.pointerId === id) listeners.abort(); };
              button.addEventListener("lostpointercapture", stop, { signal: listeners.signal });
              button.addEventListener("pointercancel", stop, { signal: listeners.signal });
              button.addEventListener("pointerup", stop, { signal: listeners.signal });
              button.addEventListener("pointermove", event => {
                if (event.pointerId !== id || Math.hypot(event.clientX - x, event.clientY - y) < 4) return;
                if (!button.contains(document.elementFromPoint(event.clientX, event.clientY)) && button.hasPointerCapture(id)) {
                  button.releasePointerCapture(id);
                  listeners.abort();
                }
              }, { signal: listeners.signal });
            }}
            onKeyDown={e => { if (!e.repeat && (e.key === "Enter" || e.key === " ")) beginOrderHold(); }}
            onBlur={() => press.current?.end()}
            onClick={() => { onSelectAll(); press.current?.afterClick(); }} className={buttonClass} title={zh ? "选择当前列表中的全部项目" : "Select every item in this list"}>
            <CheckSquare2 className="h-4 w-4" /> {loadedOnly ? (zh ? "全选已加载" : "Select loaded") : (zh ? "全选" : "Select all")}
          </button>
          <button type="button" disabled={busy || totalCount === 0} onClick={onInvert} className={buttonClass} title={zh ? "反转当前列表中的选择" : "Invert the current selection"}>
            <RefreshCcw className="h-4 w-4" /> {zh ? "反选" : "Invert"}
          </button>
          <button type="button" disabled={busy || selectedCount === 0} onClick={onClear} className={buttonClass} title={zh ? "清空当前选择" : "Clear the current selection"}>
            <Square className="h-4 w-4" /> {zh ? "清空" : "Clear"}
          </button>
        </div>
        <span className="selection-toolbar-divider mx-0.5 h-6 w-px shrink-0 bg-[var(--border)]" aria-hidden="true" />
        <div className="selection-toolbar-group flex min-w-0 shrink-0 items-center gap-1">
          {children}
        </div>
      </div>
      {feedback && <div className="max-h-[35dvh] min-w-0 basis-full overflow-y-auto overscroll-contain [overflow-wrap:anywhere]">{feedback}</div>}
    </div>
  );
}
