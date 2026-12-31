"use client";

import { useRef, useState } from "react";
import { useInteractionDialog } from "../../components/interaction-dialog-provider";
import { assertOfflineAccess, captureOfflineAccess } from "../../lib/offline-access";
import { clearOfflineAttachmentCache, OfflineDownloadInProgressError, OfflinePendingChangesError, removeOfflineConversations } from "../../lib/offline-db";
import { enqueueCopySelection, offlineDownloadFailureMessage, reviewCopySelection, type OfflineAssetMode, type OfflineDownload } from "../../lib/offline-downloads";
import { inventoryBytes, type InventoryRow } from "../../lib/offline-inventory";
import { OfflinePendingChangedError, readOfflinePending } from "../../lib/offline-pending";

export type CopyAction = "download" | "update" | "clear" | "remove";

type CopyNotice = { message: string; error: boolean; jobs?: Set<string>; manageStorage?: boolean };

function batchFeedback(notice: CopyNotice | null, downloads: OfflineDownload[], zh: boolean) {
  if (!notice?.jobs) return notice;
  const ids = notice.jobs;
  const records = downloads.filter(row => ids.has(row.id));
  if (!records.length) return notice;
  const done = records.filter(row => row.state === "completed").length;
  const failed = records.filter(row => row.state === "failed");
  const cancelled = records.filter(row => row.state === "cancelled").length;
  const current = records.find(row => ["generating", "downloading", "writing"].includes(row.state));
  const parts = [zh ? `已完成 ${done}/${ids.size}` : `${done}/${ids.size} completed`];
  if (current) parts.push(`${current.label} ${current.progress}%`);
  if (cancelled) parts.push(zh ? `已取消 ${cancelled}` : `${cancelled} cancelled`);
  if (failed.length) {
    const first = failed.find(row => row.error === "QUOTA") ?? failed[0];
    parts.push(zh ? `${failed.length} 项未完成` : `${failed.length} failed`);
    parts.push(`${first.label}: ${offlineDownloadFailureMessage(first.error, zh, false)}`);
    if (first.error !== "QUOTA") parts.push(zh ? "请在「离线与同步」查看任务。" : "Review tasks in Offline & sync.");
    else return { jobs: ids, message: parts.join(" · "), error: true, manageStorage: true };
  }
  return { jobs: ids, message: parts.join(" · "), error: !!failed.length };
}

export function useCopyActions(zh: boolean, downloads: OfflineDownload[]) {
  const { confirm } = useInteractionDialog();
  const locked = useRef(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<CopyNotice | null>(null);
  const t = (cn: string, en: string) => zh ? cn : en;
  const clearNotice = () => setNotice(null);

  // Only the copies actually queued or changed should leave a multi-selection.
  async function run(kind: CopyAction, rows: InventoryRow[], mode: OfflineAssetMode, fileBytes?: number): Promise<string[]> {
    if (!rows.length || locked.current) return [];
    locked.current = true;
    setBusy(true);
    clearNotice();
    const unchanged = (message: string, error = true): string[] => { setNotice({ message, error }); return []; };
    try {
      const access = captureOfflineAccess();
      const selection = rows.map(({ id, copy }) => ({
        id, downloadedAt: copy?.downloaded_at ?? null, revision: copy?.offline_revision ?? null,
      }));
      if (kind === "download" || kind === "update") {
        const review = await reviewCopySelection(selection, mode);
        const n = review.targets.length;
        if (!n) return review.unavailable
          ? unchanged(t(`${review.unavailable} 个对话在线不可用。本机副本已保留。`, `${review.unavailable} unavailable online. Local copies were kept.`))
          : unchanged(t("所选对话已满足当前下载范围。", "The selection is already up to date."), false);
        const files = mode === "none" ? t("正文及附件信息", "Text and file details")
          : mode === "small" ? t("含 10 MiB 以内的附件", "With files up to 10 MiB") : t("含全部可用附件", "With all available files");
        const estimate = inventoryBytes(review.targets.reduce((sum, row) => sum + row.remote.estimated_bytes, 0));
        const skipped = rows.length - n;
        const verb = kind === "download" ? t("下载", "Download") : t("更新", "Update");
        if (!await confirm({
          title: n === 1 ? `${verb}「${review.targets[0].remote.display_title}」？` : t(`${verb}所选的 ${n} 个对话？`, `${verb} ${n} conversations?`),
          description: `${files} · ${t(`完整内容估算 ${estimate}，实际流量可能更小。`, `Full content estimate ${estimate}. Actual transfer may be smaller.`)}`
            + (skipped ? t(` 跳过 ${skipped} 个，其中 ${review.unavailable} 个在线不可用。`, ` Skipping ${skipped}, including ${review.unavailable} unavailable.`) : ""),
          confirmLabel: verb,
        })) return [];
        const queued = await enqueueCopySelection(review);
        setNotice({ message: t(`已加入下载队列 ${queued.length} 个。`, `${queued.length} queued.`), error: false, jobs: new Set(queued) });
        return review.targets.map(({ item }) => item.id);
      }

      const ids = rows.map(item => item.id);
      const before = await readOfflinePending(ids);
      if (before.count) throw new OfflinePendingChangesError(before.count);
      const filesOnly = kind === "clear";
      const name = rows.length === 1 ? `「${rows[0].title}」` : t(`选中的 ${rows.length} 个对话`, `the ${rows.length} selected conversations`);
      if (!await confirm({
        title: filesOnly ? t(`仅清除${name}的附件？`, `Clear cached files for ${name}?`) : t(`移除${name}的本机副本？`, `Remove local copies of ${name}?`),
        description: (filesOnly ? t("保留正文、笔记和阅读位置。", "Text, notes and reading positions will be kept.")
          : t("本机正文、附件、笔记和阅读位置将移除。服务器资料不变。", "Local text, files, notes and reading positions will be removed. Server data is unchanged."))
          + (fileBytes !== undefined ? t(` 涉及已缓存附件 ${inventoryBytes(fileBytes)}。`, ` Cached files: ${inventoryBytes(fileBytes)}.`) : "")
          + (rows.some(item => !item.remote) ? t(" 部分原件在线状态未知，可能无法重新下载。", "Some originals may not be available for download again.") : ""),
        confirmLabel: filesOnly ? t("仅清附件", "Clear files") : t("移除本机副本", "Remove local copies"), danger: true,
      })) return [];
      assertOfflineAccess(access);
      if (filesOnly) await clearOfflineAttachmentCache(ids, before.fingerprint, selection);
      else await removeOfflineConversations(ids, before.fingerprint, selection);
      setNotice({ error: false, message: filesOnly ? t(`已清除 ${ids.length} 个对话的附件缓存。`, `Cleared files for ${ids.length} conversations.`)
        : t(`已移除 ${ids.length} 个本机副本。`, `Removed ${ids.length} local copies.`) });
      return ids;
    } catch (cause) {
      if (cause instanceof OfflinePendingChangesError) return unchanged(t(
        `仍有 ${cause.count} 项未同步修改。请在「离线与同步」处理或取消选择相关对话，本机副本已保留。`,
        `${cause.count} unsynced changes remain. Resolve them in Offline & sync or deselect those conversations. Copies were kept.`));
      if (cause instanceof OfflineDownloadInProgressError || (cause instanceof Error && cause.message === "OFFLINE_SELECTION_BUSY")) {
        return unchanged(t("下载任务尚未结束，请先等待完成或在「离线与同步」处理。", "Wait for downloads to finish or review them in Offline & sync."));
      }
      if (cause instanceof OfflinePendingChangedError || (cause instanceof Error && cause.message === "OFFLINE_TARGET_SCOPE_CHANGED")) {
        return unchanged(t("所选范围已变化，请刷新后重新选择。", "The selection changed. Refresh and review it again."));
      }
      return unchanged(t("操作未完成，请核对本机副本和网络后重试。", "Operation incomplete. Check local copies and your connection, then retry."));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  return { run, busy, notice: batchFeedback(notice, downloads, zh), clearNotice };
}
