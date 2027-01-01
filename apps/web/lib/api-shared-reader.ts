import { fetchJson, jsonRequest } from "./api-request";
import type {
  DialogueIndexResponse,
  LocatorTargetRequest,
  MessageWindowResponse,
  ReaderTurnResponse,
  ResolvedLocatorResponse,
  RenderBlockRead,
  SearchResponse,
  TocResponse,
} from "./types";

export async function unlockSharedConversation(token: string, password: string): Promise<void> {
  await fetchJson(`/api/shared/${encodeURIComponent(token)}/unlock`, jsonRequest("POST", { password }));
}

export async function getSharedMessageWindow(
  token: string,
  options: { offset?: number; limit?: number; anchorMessageId?: string; anchorBefore?: number } = {},
): Promise<MessageWindowResponse> {
  const params = new URLSearchParams({
    offset: String(options.offset ?? 0),
    limit: String(options.limit ?? 30),
  });
  if (options.anchorMessageId) params.set("anchor_message_id", options.anchorMessageId);
  if (options.anchorBefore !== undefined) params.set("anchor_before", String(options.anchorBefore));
  return fetchJson<MessageWindowResponse>(
    `/api/shared/${encodeURIComponent(token)}/message-window?${params.toString()}`,
  );
}

export async function getSharedReaderTurn(
  token: string,
  anchorMessageId?: string,
): Promise<ReaderTurnResponse> {
  const params = new URLSearchParams();
  if (anchorMessageId) params.set("anchor_message_id", anchorMessageId);
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return fetchJson<ReaderTurnResponse>(`/api/shared/${encodeURIComponent(token)}/reader-turn${suffix}`);
}

export async function resolveSharedLocator(
  token: string,
  input: LocatorTargetRequest,
): Promise<ResolvedLocatorResponse> {
  return fetchJson<ResolvedLocatorResponse>(
    `/api/shared/${encodeURIComponent(token)}/resolve-locator`,
    jsonRequest("POST", input),
  );
}

export function findSharedConversation(token: string, options: {
  query: string; documentType?: string; role?: string; limit?: number; offset?: number;
  matchOffset?: number; matchDocumentId?: string; signal?: AbortSignal;
}): Promise<SearchResponse> {
  return fetchJson<SearchResponse>(`/api/shared/${encodeURIComponent(token)}/find`, {
    ...jsonRequest("POST", { q: options.query, document_type: options.documentType ?? "message",
      role: options.role, limit: options.limit ?? 50, offset: options.offset ?? 0,
      match_offset: options.matchOffset ?? 0, match_document_id: options.matchDocumentId }),
    signal: options.signal, cache: "no-store",
  });
}

export async function getSharedDialogueIndex(
  token: string,
  options: { offset?: number; limit?: number; anchorMessageId?: string } = {},
): Promise<DialogueIndexResponse> {
  const params = new URLSearchParams({
    offset: String(options.offset ?? 0),
    limit: String(options.limit ?? 80),
  });
  if (options.anchorMessageId) params.set("anchor_message_id", options.anchorMessageId);
  return fetchJson<DialogueIndexResponse>(
    `/api/shared/${encodeURIComponent(token)}/dialogue-index?${params.toString()}`,
  );
}

export async function getSharedToc(
  token: string,
  options: { messageId?: string; offset?: number; limit?: number; maxLevel?: number } = {},
): Promise<TocResponse> {
  const params = new URLSearchParams({
    offset: String(options.offset ?? 0),
    limit: String(options.limit ?? 200),
  });
  if (options.messageId) params.set("message_id", options.messageId);
  if (options.maxLevel) params.set("max_level", String(options.maxLevel));
  return fetchJson<TocResponse>(`/api/shared/${encodeURIComponent(token)}/toc?${params.toString()}`);
}

export async function getSharedMessageBlocks(
  token: string,
  messageId: string,
  options: { start?: number; limit?: number } = {},
): Promise<RenderBlockRead[]> {
  const params = new URLSearchParams({
    start: String(options.start ?? 0),
    limit: String(options.limit ?? 200),
  });
  return fetchJson<RenderBlockRead[]>(
    `/api/shared/${encodeURIComponent(token)}/messages/${messageId}/blocks?${params.toString()}`,
  );
}
