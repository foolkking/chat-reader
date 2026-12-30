import { ApiRequestError } from "./api";

export function exportNeedsAdjustment(code: string | null | undefined): boolean {
  return Boolean(code?.startsWith("CONTEXT_SPLIT_")) || ["PLAIN_EXPORT_LIMIT", "ATTACHMENT_EXPORT_LIMIT", "CONTEXT_EXPORT_LIMIT", "BATCH_EXPORT_LIMIT"].includes(code ?? "");
}

export function batchExportFailureCode(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.code?.startsWith("BATCH_EXPORT_")) return error.code;
    if (error.status === 401 || error.status === 403) return "BATCH_EXPORT_ACCOUNT_UNAVAILABLE";
    if (error.status === 404) return "BATCH_EXPORT_SOURCE_UNAVAILABLE";
    if (error.status === 409) return "BATCH_EXPORT_REQUEST_CONFLICT";
    // Older and current FastAPI submissions can return a string detail.
    if ((error.status === 413 || error.status === 422) && error.message === "BATCH_EXPORT_LIMIT") return "BATCH_EXPORT_LIMIT";
    if (error.status >= 400 && error.status < 500) return "BATCH_EXPORT_REQUEST_REJECTED";
  }
  return "BATCH_EXPORT_UNCONFIRMED";
}

export function batchExportError(code: string | null | undefined, zh: boolean): string {
  if (code?.startsWith("CONTEXT_SPLIT_")) return zh ? "有文件或目录无法放入单包，未删减内容。请检查大附件并明确排除，或关闭分包后重新生成。" : "A file or index cannot fit one part. Nothing was removed. Review large attachments and exclude explicitly, or turn splitting off.";
  switch (code) {
    case "EXPORT_MESSAGE_INCOMPLETE": return zh
      ? "部分消息的当前版本不可用，未生成文件。请刷新对话后重试。若仍失败，请联系管理员检查消息版本。"
      : "Some current message versions are unavailable. No file was created. Refresh the conversation and retry. If this continues, ask an administrator to check the message versions.";
    case "PLAIN_EXPORT_SOURCE_UNAVAILABLE": return zh ? "对话已删除或不可访问，请返回列表确认。" : "This conversation is no longer available. Check your list.";
    case "PLAIN_EXPORT_ACCOUNT_UNAVAILABLE": return zh ? "账户不可用，请重新登录。" : "Your account is unavailable. Sign in again.";
    case "PLAIN_EXPORT_LIMIT": return zh ? "内容超过服务器大小限制。原选项已保留，请减少附加内容或选择更小的范围；后台导出不会绕过上限。" : "The content exceeds the server limit. Your options are retained; reduce secondary content or select a smaller scope. Background export cannot bypass the limit.";
    case "PLAIN_EXPORT_STORAGE_UNAVAILABLE": return zh ? "导出存储暂时不可用，未发布不完整文件。可稍后重试。" : "Export storage is temporarily unavailable. No incomplete file was published; try again later.";
    case "BATCH_EXPORT_SOURCE_UNAVAILABLE": return zh ? "部分对话已删除或不可访问，请刷新列表后重新选择。" : "Some conversations are unavailable. Refresh the list and select again.";
    case "BATCH_EXPORT_ACCOUNT_UNAVAILABLE": return zh ? "账户不可用，请重新登录。" : "Your account is unavailable. Sign in again.";
    case "BATCH_EXPORT_LIMIT": return zh ? "导出超过数量或大小上限。请减少所选对话，或联系管理员调整上限。" : "This export exceeds a count or size limit. Select fewer conversations or ask an administrator to adjust the limit.";
    case "BATCH_EXPORT_STORAGE_UNAVAILABLE": return zh ? "导出空间暂时不可用，请稍后重试。" : "Export storage is temporarily unavailable. Retry later.";
    case "BATCH_EXPORT_REQUEST_CONFLICT": return zh ? "导出请求状态发生冲突。当前选择已保留，请刷新列表后重新选择。" : "The export request conflicted with another request. Your selection is retained; refresh the list and select again.";
    case "BATCH_EXPORT_REQUEST_REJECTED": return zh ? "导出请求未被接受。当前选择已保留，请刷新列表后重试。" : "The export request was not accepted. Your selection is retained; refresh the list and retry.";
    case "BATCH_EXPORT_UNCONFIRMED": return zh ? "未确认提交结果。所选对话已保留，再次点击导出可安全重试。" : "Submission was not confirmed. Your selection is retained; click Export to retry safely.";
    case "ATTACHMENT_EXPORT_SOURCE_UNAVAILABLE": return zh ? "对话已删除或不可访问，请返回列表确认。" : "This conversation is no longer available. Check your conversation list.";
    case "ATTACHMENT_EXPORT_ACCOUNT_UNAVAILABLE": return zh ? "账户不可用，请重新登录。" : "Your account is unavailable. Sign in again.";
    case "ATTACHMENT_EXPORT_ASSET_UNAVAILABLE": return zh ? "附件已不可用，请检查附件后重新导出。" : "An attachment is no longer available. Check attachments and export again.";
    case "ATTACHMENT_EXPORT_INTEGRITY": return zh ? "附件内容校验失败，未生成下载包。请重新上传该附件或联系管理员。" : "Attachment integrity check failed; no download was created. Re-upload the attachment or contact your administrator.";
    case "ATTACHMENT_EXPORT_LIMIT": return zh ? "附件导出超过大小或数量限制，可先导出不含附件的内容。" : "This attachment export exceeds size or count limits. Export without attachments first.";
    case "ATTACHMENT_EXPORT_STORAGE_UNAVAILABLE": return zh ? "导出存储暂时不可用，请稍后重试。" : "Export storage is temporarily unavailable. Retry later.";
    case "CONTEXT_EXPORT_SOURCE_UNAVAILABLE": return zh ? "对话已删除或不可访问，请返回列表确认。" : "This conversation is no longer available. Check your conversation list.";
    case "CONTEXT_EXPORT_ACCOUNT_UNAVAILABLE": return zh ? "账户不可用，请重新登录。" : "Your account is unavailable. Sign in again.";
    case "CONTEXT_EXPORT_ASSET_UNAVAILABLE": return zh ? "打包期间附件已变为不可用，请检查附件后重新导出。" : "An attachment became unavailable while packaging. Check attachments and export again.";
    case "CONTEXT_EXPORT_INTEGRITY": return zh ? "附件内容校验失败，未生成上下文包。请重新上传附件，或先导出不含附件的上下文。" : "Attachment integrity check failed; no Context Package was created. Re-upload the attachment or export without attachments.";
    case "CONTEXT_EXPORT_STORAGE_UNAVAILABLE": return zh ? "上下文包写入失败，请稍后重试。" : "Could not write the Context Package. Retry later.";
    case "CONTEXT_EXPORT_LIMIT": return zh ? "上下文包超过大小或数量限制，可先关闭附件或缩小导出范围。" : "The Context Package exceeds size or count limits. Omit attachments or export a smaller scope.";
    case "CONTEXT_EXPORT_SOURCE_CHANGED": return zh ? "导出期间对话或接续文件已更新，请重新生成以使用当前内容。" : "The conversation or continuation files changed during export. Generate again for current content.";
    default: return zh ? "未能完成导出，可在任务中心查看并重试。" : "Export could not finish. Check Tasks and retry.";
  }
}
