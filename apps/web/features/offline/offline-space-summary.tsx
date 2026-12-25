"use client";

import { HardDrive } from "lucide-react";
import type { OfflineSpaceBucket, OfflineSpaceSummary as SpaceSummary } from "../../lib/offline-db";
import { inventoryBytes as formatBytes } from "../../lib/offline-inventory";
import { usePreferences } from "../../components/preferences-provider";

function BucketRow({ label, bucket, hint }: { label: string; bucket: OfflineSpaceBucket; hint?: string }) {
  return <li className="flex items-start justify-between gap-3">
    <span className="min-w-0">
      <span className="block text-primary">{label}</span>
      {hint ? <span className="block text-[11px] text-secondary">{hint}</span> : null}
    </span>
    <span className="shrink-0 text-right tabular-nums">{formatBytes(bucket.bytes)} · {bucket.records.toLocaleString()}</span>
  </li>;
}

export function OfflineSpaceSummary({ summary }: { summary: SpaceSummary }) {
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const { browserUsage, browserQuota } = summary;
  const indexedBytes = summary.content.bytes + summary.attachments.bytes + summary.searchIndex.bytes
    + summary.notes.bytes + summary.pending.bytes + summary.metadata.bytes;

  return <details className="mt-1 border-t border-ui">
    <summary className="min-h-10 cursor-pointer py-3 rounded-md px-1 text-xs font-medium text-primary">
      <HardDrive className="mr-2 inline h-4 w-4 shrink-0 text-accent" aria-hidden="true" />
      {zh ? "查看离线空间明细" : "View offline space details"}
    </summary>
    <div className="space-y-3 px-1 pb-1 pt-2 text-xs">
      <p className="leading-5 text-secondary">
        {zh
          ? "按本机记录估算大小和条数，包含待同步修改和设置。浏览器报告的站点用量还包括应用资源等。"
          : "Estimated sizes and record counts include pending edits and settings. Site usage also includes app resources."}
      </p>
      <ul className="space-y-2" aria-label={zh ? "离线空间组成" : "Offline space breakdown"}>
        <BucketRow label={zh ? "正文与渲染数据" : "Conversation content"} bucket={summary.content} />
        <BucketRow label={zh ? "附件" : "Attachments"} bucket={summary.attachments} hint={summary.cacheReadFailed ? (zh ? "附件缓存读取不完整" : "Attachment cache could not be fully read") : undefined} />
        <BucketRow label={zh ? "搜索索引" : "Search index"} bucket={summary.searchIndex} hint={zh ? "可重建" : "Rebuildable"} />
        <BucketRow label={zh ? "批注、笔记与阅读位置" : "Notes and reading positions"} bucket={summary.notes} />
        <BucketRow label={zh ? "待同步修改与草稿" : "Pending edits and drafts"} bucket={summary.pending} />
        <BucketRow label={zh ? "包元数据与本机设置" : "Package metadata and settings"} bucket={summary.metadata} />
      </ul>
      {!summary.cacheReadFailed && <p className="border-t border-ui pt-2 text-secondary">
        {zh ? `本机记录合计约 ${formatBytes(indexedBytes)}。` : `Measured local records total about ${formatBytes(indexedBytes)}.`}
      </p>}
      {browserUsage !== null ? <p className="text-secondary">
        {zh ? `浏览器报告的站点用量 ${formatBytes(browserUsage)}${browserQuota !== null ? ` / ${formatBytes(browserQuota)}` : ""}。` : `Browser-reported site usage ${formatBytes(browserUsage)}${browserQuota !== null ? ` / ${formatBytes(browserQuota)}` : ""}.`}
      </p> : null}
      {summary.calculatedAt ? <p className="text-[11px] text-secondary">{zh ? `统计时间 ${new Date(summary.calculatedAt).toLocaleString(resolvedLocale)}` : `Measured ${new Date(summary.calculatedAt).toLocaleString(resolvedLocale)}`}</p> : null}
    </div>
  </details>;
}
