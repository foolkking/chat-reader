import type { BackgroundTaskRead } from "./types";

export type ArchiveUploadRecovery = "choose" | "upload";

// The same policy is checked while exporting and when reading an upload.
// A changed limit can be retried against the original, still-live upload.
const limitLabels = new Map<string, [string, string]>();
for (const [setting, reason, zh, en] of [
  ["BUNDLE_MAX_COMPRESSED_BYTES", "exceeds the upload size limit.", "归档压缩文件大小", "compressed archive size"],
  ["BUNDLE_MAX_ENTRIES", "contains too many files.", "归档文件与目录条目数", "number of archive entries"],
  ["BUNDLE_MAX_OBJECTS", "exceeds the object count limit.", "归档附件对象数", "number of archived objects"],
  ["BUNDLE_MAX_OBJECT_BYTES", "exceeds the object size limit.", "归档内单个文件大小", "size of an archived file"],
  ["BUNDLE_MAX_EXPANDED_BYTES", "exceeds the expanded size limit.", "归档解压后总量", "expanded archive size"],
  ["CANJSON_MAX_LINE_BYTES", "contains an oversized JSONL record.", "单条记录大小（Canonical 单行）", "size of a single record (Canonical line)"],
] as const) {
  limitLabels.set(`Archive ${reason}`, [zh, en]);
  limitLabels.set(`Backup exceeds the configured restore limit (${setting}). Ask an administrator to review archive capacity before retrying.`, [zh, en]);
}
limitLabels.set("Archive manifest is too large.", ["归档清单大小（Canonical 单行）", "manifest size (Canonical line)"]);

export function archiveLimitLabel(message: string, zh: boolean) {
  return limitLabels.get(message.replace(/^System archive /, "Archive "))?.[zh ? 0 : 1];
}

/** Only known upload failures change the action; unknown/server failures keep retry. */
export function archiveUploadRecovery(task?: BackgroundTaskRead): ArchiveUploadRecovery | null {
  if (!task || !["personal_archive_preflight", "system_archive_preflight"].includes(task.job_type)
      || !["failed", "committed", "cancelled"].includes(task.status)) return null;
  const expires = Date.parse(String(task.result.expires_at));
  if (task.result.artifact_available === false || Number.isFinite(expires) && expires <= Date.now()) return "upload";
  if (task.status === "cancelled") return "upload";
  if (task.status !== "failed") return null;
  const message = task.error_message ?? "";
  if (/^The uploaded archive (?:has expired|is no longer available|is unavailable|changed)\./.test(message)
      || message === "Archive changed since preview. Preview it again.") return "upload";
  if (archiveLimitLabel(message, false)) return null;
  // These prefixes belong to archive input validation, not export creation,
  // storage errors, account ownership review or server configuration failures.
  if (/^(?:Personal archive|System archive|Archive) (?:is malformed|contains |is missing |manifest |canonical entry |attachment (?:checksum|size)|exceeds |does not cover )/.test(message)
      || message === "Select a personal data archive for additive restore."
      || /^Unsupported system archive (?:format|configuration version)\.$/.test(message)
      || message === "A personal archive cannot mix account ownership.") return "choose";
  return null;
}

export function archiveUploadRecoveryLabel(action: ArchiveUploadRecovery, zh: boolean) {
  return action === "upload" ? (zh ? "重新上传归档" : "Upload archive again") : (zh ? "选择其他归档" : "Choose another archive");
}
