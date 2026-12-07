"use client";

import { useCallback } from "react";
import { getOfflineCatalog } from "../lib/api";
import { captureOfflineAccess, assertOfflineAccess } from "../lib/offline-access";
import { enqueueOfflineDownload, usableOfflineRevisions, type OfflineAssetMode, type OfflineDownload } from "../lib/offline-downloads";
import { planOfflineConversationDownloads } from "../lib/offline-download-plan";
import { withRequestDeadline } from "../lib/request-deadline";
import { useInteractionDialog } from "./interaction-dialog-provider";

/** Only explicit multi-conversation requests need a volume/scope decision.
 * Reading, reconnecting and cancelling this dialog never admit a download. */
export function useOfflineDownloadRequest(zh: boolean) {
  const { confirm } = useInteractionDialog();
  return useCallback(async (scope: OfflineDownload["scope"], scopeId: string | undefined, assetMode: OfflineAssetMode) => {
    if (scope === "conversation") return enqueueOfflineDownload({ scope, scopeId, assetMode });
    const access = captureOfflineAccess();
    const catalog = await withRequestDeadline(() => getOfflineCatalog());
    const known = await usableOfflineRevisions(assetMode);
    assertOfflineAccess(access);
    const ids = planOfflineConversationDownloads(catalog, scope, scopeId, known);
    if (!ids.length) throw new Error("OFFLINE_TARGET_SCOPE_EMPTY");
    const selected = new Set(ids);
    const bytes = catalog.conversations.filter(item => selected.has(item.id)).reduce((sum, item) => sum + item.estimated_bytes, 0);
    const size = `${(bytes / 1024 / 1024).toFixed(1)} MiB`;
    const label = scope === "project" ? catalog.projects.find(item => item.id === scopeId)?.name : (zh ? "全部对话" : "All conversations");
    const assets = assetMode === "none" ? (zh ? "正文及附件信息，不下载附件原件" : "text and attachment information, without file originals")
      : assetMode === "small" ? (zh ? "正文及不超过 10 MiB 的附件" : "text and files up to 10 MiB")
        : (zh ? "正文及全部附件" : "text and all attachments");
    if (!await confirm({
      title: zh ? `下载／更新 ${ids.length} 个对话？` : `Download / update ${ids.length} conversations?`,
      description: zh ? `${label} · ${assets}。完整内容估算 ${size}，不是本次精确流量。将逐条下载，可随时停止；也可取消后缩小范围。`
        : `${label} · ${assets}. Full-content estimate: ${size}, not exact transfer size. Downloads run one at a time and can be stopped. Cancel to choose a smaller scope.`,
      confirmLabel: zh ? "开始下载" : "Start download",
    })) return null;
    assertOfflineAccess(access);
    return enqueueOfflineDownload({ scope, scopeId, assetMode }, ids);
  }, [confirm, zh]);
}
