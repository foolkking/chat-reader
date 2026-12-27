"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  FileJson,
  FileText,
  FolderInput,
  History,
  MessageSquareText,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  RotateCcw,
  StickyNote,
  Trash2,
} from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { createPortal } from "react-dom";
import { useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useInteractionDialog } from "../../components/interaction-dialog-provider";
import { usePreferences } from "../../components/preferences-provider";
import {
  archiveConversation,
  getConversationExportUrl,
  setConversationGlobalPin,
  setProjectConversationPin,
  unarchiveConversation,
} from "../../lib/api";
import type { ConversationListItem, ProjectConversationRead } from "../../lib/types";
import { createConversationUndo, type UndoAction } from "./conversation-undo";
import { ConversationMetadataDialog, SidebarMetadataContext } from "./conversation-metadata-dialog";
import { useConversationDeletion } from "./conversation-deletion-provider";
import type { ConversationPlacementController } from "./conversation-placement";

export function ConversationActionMenu({
  conversation,
  projectId,
  projectPinned,
  compact = false,
  closeSignal = 0,
  onChanged,
  onUndo,
  onOpenChange,
  holdListOrder,
  placement,
  ordering,
}: {
  conversation: ConversationListItem | ProjectConversationRead;
  projectId?: string;
  projectPinned?: boolean;
  compact?: boolean;
  closeSignal?: number;
  onChanged?: () => Promise<void> | void;
  onUndo?: (undo: UndoAction) => void;
  onOpenChange?: (open: boolean) => void;
  holdListOrder?: () => () => void;
  placement?: ConversationPlacementController;
  ordering?: { manual: boolean; enableManual: () => Promise<void>; up?: () => Promise<void>; down?: () => Promise<void> };
}) {
  const queryClient = useQueryClient();
  const pathname = usePathname();
  const router = useRouter();
  const dialog = useInteractionDialog();
  const deletion = useConversationDeletion();
  const deleteFlight = useRef(false);
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const sidebarEditor = useContext(SidebarMetadataContext);
  const [localField, setLocalField] = useState<"title" | "description" | null>(null);
  const metadataField = sidebarEditor?.active?.conversation.id === conversation.id ? sidebarEditor.active.field : localField;
  function editMetadata(field: "title" | "description") {
    if (sidebarEditor) sidebarEditor.edit({ conversation, field });
    else setLocalField(field);
    setOpen(false);
  }
  const [metadataNotice, setMetadataNotice] = useState("");
  const [orderError, setOrderError] = useState(false);
  const [menuPosition, setMenuPosition] = useState({ top: 0, left: 0, width: 288, maxHeight: 620 });
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const wasOpenRef = useRef(false);
  const title = conversation.display_title || conversation.title;
  const previousCloseSignal = useRef(closeSignal);
  const releaseOrder = useRef<(() => void) | null>(null);
  const press = useRef<AbortController | null>(null);
  const interacting = useRef(false);

  function releaseListOrder() {
    releaseOrder.current?.();
    releaseOrder.current = null;
  }

  useLayoutEffect(() => {
    // The sidebar editor outlives its row. Once it owns the draft the
    // directory can pick up a pending sort, even if that removes this row.
    interacting.current = open || localField !== null;
    if (!interacting.current && !press.current) releaseListOrder();
  }, [open, localField]);

  useLayoutEffect(() => () => {
    press.current?.abort();
    press.current = null;
    releaseListOrder();
  }, []);

  useEffect(() => {
    if (previousCloseSignal.current !== closeSignal) setOpen(false);
    previousCloseSignal.current = closeSignal;
  }, [closeSignal]);

  function beginPress() {
    if (!holdListOrder) return;
    releaseOrder.current ??= holdListOrder();
    press.current?.abort();
    const controller = new AbortController();
    press.current = controller;
    // A release outside the button may never produce a click. Finish the native
    // gesture before deciding whether the menu or editor still owns the order.
    const finish = () => {
      controller.abort();
      requestAnimationFrame(() => {
        if (press.current !== controller) return;
        press.current = null;
        if (!interacting.current) releaseListOrder();
      });
    };
    for (const type of ["pointerup", "pointercancel", "blur"]) {
      window.addEventListener(type, finish, { capture: type !== "blur", signal: controller.signal });
    }
  }

  useEffect(() => {
    onOpenChange?.(open);
    if (wasOpenRef.current && !open && !metadataField && !placement?.state?.open) buttonRef.current?.focus({ preventScroll: true });
    wasOpenRef.current = open;
  }, [metadataField, onOpenChange, open, placement?.state?.open]);

  useLayoutEffect(() => {
    if (!open) return;

    const syncPosition = () => {
      const rect = buttonRef.current?.getBoundingClientRect();
      if (!rect) return;
      const viewportPadding = 12;
      const width = Math.min(288, Math.max(0, window.innerWidth - viewportPadding * 2));
      const left = Math.min(
        Math.max(viewportPadding, rect.right - width),
        Math.max(viewportPadding, window.innerWidth - width - viewportPadding),
      );
      const estimatedHeight = Math.min(620, window.innerHeight - viewportPadding * 2);
      const preferredTop = rect.bottom > window.innerHeight * 0.58
        ? rect.top - estimatedHeight - 8
        : rect.bottom + 8;
      const top = Math.min(
        Math.max(viewportPadding, preferredTop),
        Math.max(viewportPadding, window.innerHeight - 160),
      );
      setMenuPosition({
        top,
        left,
        width,
        maxHeight: Math.max(120, window.innerHeight - top - viewportPadding),
      });
    };
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!buttonRef.current?.contains(target) && !menuRef.current?.contains(target)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };

    syncPosition();
    window.addEventListener("resize", syncPosition);
    window.addEventListener("scroll", syncPosition, true);
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("resize", syncPosition);
      window.removeEventListener("scroll", syncPosition, true);
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  async function finish() {
    // Always refresh the detail that was edited. The owning list already knows
    // its smallest safe refresh scope and handles it through onChanged; avoid
    // invalidating the same list queries twice after every menu action.
    await queryClient.invalidateQueries({ queryKey: ["conversation", conversation.id] });
    if (onChanged) {
      await onChanged();
      return;
    }
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["conversations"] }),
      queryClient.invalidateQueries({ queryKey: ["sidebar-conversations"] }),
      queryClient.invalidateQueries({ queryKey: ["projects"] }),
      projectId
        ? queryClient.invalidateQueries({ queryKey: ["project-conversations", projectId] })
        : Promise.resolve(),
    ]);
  }

  async function run(label: string, action: () => Promise<void>) {
    setBusy(label);
    try {
      await action();
      await finish();
      setOpen(false);
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        data-conversation-actions={conversation.id}
        disabled={metadataField !== null}
        data-no-dnd
        onPointerDown={(event) => {
          event.stopPropagation();
          if (event.isPrimary && event.button === 0) beginPress();
        }}
        onClick={(event) => {
          event.preventDefault();
          event.stopPropagation();
          if (metadataField !== null) return;
          if (holdListOrder) releaseOrder.current ??= holdListOrder();
          setMetadataNotice("");
          setOpen((current) => !current);
        }}
        className={`inline-flex items-center justify-center border text-sm font-semibold text-secondary transition hover:bg-subtle focus:outline-none focus:ring-2 focus:ring-[var(--focus)] ${
          compact
            ? "h-7 w-7 rounded-md border-transparent bg-transparent shadow-none hover:border-ui hover:bg-surface"
            : "h-9 w-9 rounded-lg border-ui bg-surface shadow-sm"
        }`}
        aria-label={`${zh ? "管理" : "Manage"} ${title}`}
        aria-haspopup="menu"
        aria-expanded={open}
      >
        <MoreHorizontal className="h-4 w-4" />
      </button>
      <span role="status" className="sr-only">{metadataNotice}</span>
      {localField ? <ConversationMetadataDialog key={conversation.id + ":" + localField}
        conversation={conversation} field={localField} onClose={() => setLocalField(null)}
        onAccepted={setMetadataNotice} onChanged={onChanged} restoreFocus={() => buttonRef.current} /> : null}

      {open
        ? createPortal(
            <div
              ref={menuRef}
              role="menu"
              aria-label={`${zh ? "对话操作" : "Conversation actions"} ${title}`}
              onPointerDown={(event) => event.stopPropagation()}
              onKeyDown={(event) => {
                // This portal still has a draggable row as its React ancestor.
                event.stopPropagation();
                if (event.key === "Escape") { event.preventDefault(); setOpen(false); return; }
                const items = Array.from(
                  menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? [],
                );
                const current = items.indexOf(document.activeElement as HTMLButtonElement);
                if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                  event.preventDefault();
                  const delta = event.key === "ArrowDown" ? 1 : -1;
                  items[(current + delta + items.length) % items.length]?.focus();
                } else if (event.key === "Home") {
                  event.preventDefault();
                  items[0]?.focus();
                } else if (event.key === "End") {
                  event.preventDefault();
                  items.at(-1)?.focus();
                }
              }}
              className="fixed z-[220] overflow-y-auto rounded-xl border border-ui bg-raised p-2 text-sm shadow-2xl"
              style={menuPosition}
            >
              <div className="grid gap-1 py-1">
                <MenuButton
                  icon={<Pencil className="h-4 w-4" />}
                  disabled={busy !== null}
                  onClick={() => editMetadata("title")}
                >
                  {zh ? "重命名对话" : "Rename conversation"}
                </MenuButton>

                <MenuButton
                  icon={<StickyNote className="h-4 w-4" />}
                  disabled={busy !== null}
                  onClick={() => editMetadata("description")}
                >
                  {zh ? "编辑简介" : "Edit description"}
                </MenuButton>

                <MenuButton
                  icon={<MessageSquareText className="h-4 w-4" />}
                  disabled={busy !== null}
                  onClick={() => {
                    setOpen(false);
                    router.push(`/conversations/${conversation.id}?annotations=open`);
                  }}
                >
                  {zh ? "打开批注" : "Open annotations"}
                </MenuButton>

                <MenuButton
                  icon={conversation.is_global_pinned ? <PinOff className="h-4 w-4" /> : <Pin className="h-4 w-4" />}
                  disabled={busy !== null}
                  onClick={() => void run("pin", async () => {
                    await setConversationGlobalPin(conversation.id, !conversation.is_global_pinned);
                  })}
                >
                  {conversation.is_global_pinned ? (zh ? "取消全局置顶" : "Unpin globally") : (zh ? "全局置顶" : "Pin globally")}
                </MenuButton>

                {ordering ? <div className="my-1 border-y border-ui py-1">
                  {ordering.manual ? (["up", "down"] as const).map(direction => <MenuButton key={direction} disabled={busy !== null || !ordering[direction]}
                    onClick={() => { setOrderError(false); void run("order", ordering[direction]!).catch(() => setOrderError(true)); }}>
                    {direction === "up" ? (zh ? "在当前分组上移" : "Move up in this group") : (zh ? "在当前分组下移" : "Move down in this group")}
                  </MenuButton>) : <MenuButton disabled={busy !== null} onClick={() => void (async () => {
                    if (await dialog.confirm({ title: zh ? "切换为手动排序？" : "Switch to manual order?",
                      description: zh ? "恢复本范围保存的顺序；首次使用按当前完整顺序建立。切换后再移动，不影响其他范围。" : "Restore this scope's saved order, or initialize its complete current order. Move after switching; other scopes stay unchanged." })) {
                      setOrderError(false); await run("order", ordering.enableManual);
                    }
                  })().catch(() => setOrderError(true))}>{zh ? "切换为手动排序…" : "Switch to manual order…"}</MenuButton>}
                  {orderError ? <p role="alert" className="px-3 text-xs text-[var(--danger)]">{zh ? "顺序未确认，请刷新后核对。未覆盖整个列表。" : "Order unconfirmed. Refresh to check; the full list was not replaced."}</p> : null}
                </div> : null}

                {projectId ? (
                  <MenuButton
                    icon={projectPinned ? <PinOff className="h-4 w-4" /> : <Pin className="h-4 w-4" />}
                    disabled={busy !== null}
                    onClick={() => void run("project-pin", async () => {
                      await setProjectConversationPin(projectId, conversation.id, !projectPinned);
                    })}
                  >
                    {projectPinned
                      ? (zh ? "取消项目内置顶" : "Unpin in project")
                      : (zh ? "在项目内置顶" : "Pin in project")}
                  </MenuButton>
                ) : null}

                {conversation.status !== "archived" ? (
                  <div className="my-1 border-t border-ui pt-1">
                    <MenuButton
                      icon={<FolderInput className="h-4 w-4" />}
                      disabled={busy !== null || !placement || placement.blocked}
                      onClick={() => {
                        if (!placement || placement.blocked) return;
                        setOpen(false);
                        placement.start(conversation, () => buttonRef.current);
                      }}
                    >
                      {zh ? "移动到项目" : "Move to project"}
                    </MenuButton>
                  </div>
                ) : null}

                {projectId && conversation.status !== "archived" ? (
                  <MenuButton
                    icon={<History className="h-4 w-4" />}
                    disabled={busy !== null || !placement || placement.blocked}
                    onClick={() => {
                      if (!placement || placement.blocked) return;
                      setOpen(false);
                      placement.start(conversation, () => buttonRef.current, true);
                    }}
                  >
                    {zh ? "移到未分类" : "Move to unclassified"}
                  </MenuButton>
                ) : null}

                <div className="my-1 border-t border-ui pt-1">
                  <MenuButton
                    icon={<FileText className="h-4 w-4" />}
                    disabled={busy !== null}
                    onClick={() => {
                      triggerConversationDownload(getConversationExportUrl(conversation.id, {
                        format: "markdown_v2",
                        tocMode: "none",
                      }));
                      setOpen(false);
                    }}
                  >
                    {zh ? "导出 Markdown" : "Export Markdown"}
                  </MenuButton>
                  <MenuButton
                    icon={<FileJson className="h-4 w-4" />}
                    disabled={busy !== null}
                    onClick={() => {
                      triggerConversationDownload(getConversationExportUrl(conversation.id, { format: "canjson_v2" }));
                      setOpen(false);
                    }}
                  >
                    {zh ? "导出 CanJSON" : "Export CanJSON"}
                  </MenuButton>
                </div>

                {conversation.status === "archived" ? (
                  <MenuButton
                    icon={<RotateCcw className="h-4 w-4" />}
                    disabled={busy !== null}
                    onClick={() => void run("unarchive", async () => {
                      await unarchiveConversation(conversation.id);
                      onUndo?.(createConversationUndo([conversation.id], "archived", zh ? "对话已取消归档" : "Conversation unarchived", finish));
                    })}
                  >
                    {zh ? "取消归档" : "Unarchive"}
                  </MenuButton>
                ) : (
                  <MenuButton
                    icon={<Archive className="h-4 w-4" />}
                    disabled={busy !== null}
                    onClick={() => void (async () => {
                      const confirmed = await dialog.confirm({
                        title: zh ? `归档“${title}”？` : `Archive “${title}”?`,
                        description: zh
                          ? "归档后会从常规列表隐藏，可以从归档列表恢复。"
                          : "It will be hidden from regular lists and can be restored from the archive.",
                        confirmLabel: zh ? "归档" : "Archive",
                      });
                      if (!confirmed) return;
                      await run("archive", async () => {
                        await archiveConversation(conversation.id);
                        onUndo?.(createConversationUndo([conversation.id], "active", zh ? "对话已归档" : "Conversation archived", finish));
                      });
                      if (pathname === `/conversations/${conversation.id}`) router.replace("/archived");
                    })()}
                  >
                    {zh ? "归档对话" : "Archive conversation"}
                  </MenuButton>
                )}

                <MenuButton
                  icon={<Trash2 className="h-4 w-4" />}
                  danger
                  disabled={busy !== null || deletion.busy}
                  onClick={() => void (async () => {
                    if (deleteFlight.current) return;
                    deleteFlight.current = true;
                    setBusy("delete");
                    try {
                      const task = await deletion.submit([conversation.id], title);
                      if (task && buttonRef.current?.isConnected && pathname === `/conversations/${conversation.id}`) router.replace("/");
                    } finally {
                      deleteFlight.current = false;
                      if (buttonRef.current?.isConnected) { setBusy(null); setOpen(false); }
                    }
                  })()}
                >
                  {zh ? "永久删除对话" : "Delete permanently"}
                </MenuButton>
              </div>
              {busy ? (
                <p role="status" className="px-2 pb-1 text-xs text-secondary">
                  {zh ? "正在处理…" : "Working…"}
                </p>
              ) : null}
            </div>,
            document.body,
          )
        : null}
    </>
  );
}

function triggerConversationDownload(url: string): void {
  const link = document.createElement("a");
  link.href = url;
  link.download = "";
  link.rel = "noopener";
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

function MenuButton({
  children,
  icon,
  danger = false,
  disabled,
  onClick,
}: {
  children: ReactNode;
  icon?: ReactNode;
  danger?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      disabled={disabled}
      onClick={onClick}
      className={`flex min-h-9 w-full items-center gap-2 rounded-lg px-3 text-left text-sm transition disabled:cursor-wait disabled:opacity-45 ${
        danger ? "text-[var(--danger)] hover:bg-[var(--danger-soft)]" : "text-primary hover:bg-subtle"
      }`}
    >
      <span className="flex h-5 w-5 shrink-0 items-center justify-center">{icon}</span>
      <span className="min-w-0 flex-1">{children}</span>
    </button>
  );
}
