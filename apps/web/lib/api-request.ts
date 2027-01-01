import { authenticationGeneration, notifyAuthenticationFailure } from "./offline-access";
import { observeSessionResponse, serverSession } from "./server-session";

// Browser requests stay on the current Next.js origin. next.config.mjs proxies
// /api/* to FastAPI over the server-side API_INTERNAL_URL.
export const API_BASE_URL = "";

export class ApiRequestError extends Error {
  readonly status: number;
  readonly path: string;
  readonly code?: string;
  readonly details?: Record<string, unknown>;

  constructor(message: string, status: number, path: string, code?: string, details?: Record<string, unknown>) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
    this.path = path;
    this.code = code;
    this.details = details;
  }
}

export function jsonRequest(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  };
}

export async function fetchJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const requestGeneration = authenticationGeneration();
  const session = serverSession();
  const privatePath = !path.startsWith("/api/shared/") && !path.startsWith("/api/auth/") && path !== "/api/health";
  if (privatePath && (session.status === "sign-in-required" || session.status === "unavailable")) {
    throw new ApiRequestError("Server access is paused. Your local data is retained.", session.status === "sign-in-required" ? 401 : 503, path);
  }
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      // Conversation and task reads are mutable canonical data.  Letting the
      // browser HTTP cache satisfy a repeated GET can leave an editor showing
      // the pre-mutation version until the whole page is refreshed.
      cache: init.cache ?? "no-store",
      headers: {
        Accept: "application/json",
        ...init.headers,
    },
    });
  } catch {
    throw new Error("CONNECTION_FAILED");
  }
  if (requestGeneration === authenticationGeneration()) observeSessionResponse(response, session.userId);

  if (!response.ok) {
    if (
      response.status === 401 &&
      typeof window !== "undefined" &&
      !path.startsWith("/api/shared/") &&
      !path.startsWith("/api/auth/")
    ) {
      notifyAuthenticationFailure(requestGeneration, response.headers.get("X-Chat-Reader-Auth-Reason"));
    }
    throw await getApiRequestError(response, path);
  }
  if (response.status === 204) {
    return undefined as T;
  }

  return response.json() as Promise<T>;
}

export async function getApiRequestError(response: Response, path: string): Promise<ApiRequestError> {
  const error = (message: string, code?: string) => new ApiRequestError(message, response.status, path, code, detail);
  let payload: { detail?: unknown; error?: { message?: string } } | undefined;
  try {
    payload = (await response.json()) as { detail?: unknown; error?: { message?: string } };
  } catch {
    // The response body is not guaranteed to be JSON.
  }

  const detail = payload?.detail && typeof payload.detail === "object" ? payload.detail as { code?: unknown; message?: unknown } : undefined;
  const code = typeof detail?.code === "string" ? detail.code : undefined;
  const localized = code ? localizedImportError(code) : null;
  if (localized) return error(localized, code);
  if (response.status >= 500) return error("服务暂时不可用，请稍后重试。", code);
  if (typeof payload?.error?.message === "string") {
    return error(payload.error.message, code);
  }
  if (typeof payload?.detail === "string") {
    if (response.status === 409 && /conversation changed|base version|revision|stale/i.test(payload.detail)) {
      return error("对话已在其他操作中更新。你的内容仍然保留，请加载最新状态后重试。", code);
    }
    return error(payload.detail, code);
  }
  if (code?.startsWith("CONTEXT_")) return error(code, code);
  if (typeof detail?.message === "string") return error(detail.message, code);

  return error(`${path} returned ${response.status}`, code);
}

function localizedImportError(code: string): string | null {
  const messages: Record<string, string> = {
    unsupported_source_profile: "文件不是受支持的对话导出格式。请选择标准化 JSON，并可同时选择对应的 Markdown。",
    json_required: "导入需要一个标准化 JSON 文件；Markdown 只能作为可选的正文配对文件。",
    invalid_import_form: "请选择一个 JSON 文件，并且最多选择一个对应的 Markdown 文件。",
    invalid_exporter_json: "JSON 无法解析为受支持的对话导出，请检查文件是否完整。",
    pairing_candidate_limit: "Markdown 中可疑的消息边界过多，无法在安全范围内完成配对。",
    pairing_complexity_limit: "JSON 与 Markdown 的差异过于复杂，无法在安全范围内完成配对。",
    pairing_timeout: "JSON 与 Markdown 配对超时，请检查是否选择了同一段对话的文件。",
    pairing_ambiguous: "JSON 与 Markdown 存在多个同等可靠的配对结果，无法确定消息对应关系。",
    alignment_failed: "无法建立可靠的 JSON 与 Markdown 消息对应关系。",
    JSON_INVALID: "JSON 文件不完整、编码错误或语法无效。请修正后替换文件。",
    NO_MESSAGE_STRUCTURE: "文件中没有找到可确认的消息结构。请替换文件或调整文件组合。",
    MARKDOWN_ENCODING_INVALID: "Markdown 不是有效的 UTF-8 文本。请转换编码后替换文件。",
    MARKDOWN_EMPTY: "Markdown 文件没有可导入内容。请替换文件或不导入这一项。",
    MARKDOWN_FENCE_UNCLOSED: "Markdown 中有未闭合的代码块。请修正后替换文件。",
    GROUP_AMBIGUOUS: "当前文件不能安全组成一个对话，请调整文件组合。",
    GROUPING_INCOMPLETE: "每个文件必须且只能属于一个对话组合。",
    SESSION_WOULD_BE_EMPTY: "最后一项不能排除，请替换它的源文件或重新选择文件。",
    SOURCE_UNSUPPORTED: "只支持 JSON、JSONL、GZip JSON 与 Markdown 文件。",
    FILE_EMPTY: "所选文件为空，请选择包含对话内容的文件。",
    FILE_TOO_LARGE: "所选文件超过当前单文件大小限制。",
    UPLOAD_STAGING_BUSY: "服务器正在处理另一个大文件，请稍后重试。",
    UPLOAD_MEMORY_PRESSURE: "服务器当前可用内存不足以安全分析所选文件。请减小单个文件或拆分批次后重试。",
    UPLOAD_QUEUE_FULL: "服务器的导入分析队列已满，请稍后重试。",
    UPLOAD_QUEUE_TIMEOUT: "服务器仍在分析其他大文件，本次尚未开始。请稍后重试。",
    SESSION_TOO_LARGE: "本批文件合计超过当前导入总容量限制，请分批导入。",
    SESSION_STATE_INVALID: "当前导入状态已经变化，请返回概览后重试。",
  };
  return messages[code] ?? null;
}
