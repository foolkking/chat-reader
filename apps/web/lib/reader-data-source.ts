import {
  getConversation,
  getConversationDialogueIndex,
  getConversationReaderTurn,
  resolveConversationLocator,
  getConversationMessageWindow,
  getConversationToc,
  getMessageBlocks,
  recordRecentConversation,
  searchConversations,
} from "./api";
import { readSyncedReadingPosition, saveLocalReadingPosition } from "./reading-position-sync";
import { getOfflineAttachment, offlineDb, type OfflineMessageRecord, type OfflineSearchDocument } from "./offline-db";
import { assertOfflineAccess, authenticationGeneration, captureOfflineAccess } from "./offline-access";
import { withRequestDeadline } from "./request-deadline";
import { captureOfflineSearchIndex, searchOfflinePage } from "./offline-search";
import { findOpeningThinkingSummary } from "../features/conversations/thinking-summary";
import { findSearchTextMatches } from "./search-text-matches";
import type {
  ConversationDetail,
  ConversationListItem,
  DialogueIndexResponse,
  LocatorTargetRequest,
  MessageWindowResponse,
  ReaderTurnResponse,
  NavigateTarget,
  ReadingPositionInput,
  ReadingPositionResponse,
  RenderBlockRead,
  SearchMatch,
  SearchResultItem,
  SearchResponse,
  TocItem,
  TocResponse,
  ResolvedLocatorResponse,
} from "./types";

export type MessageWindowOptions = {
  includeBlocks?: boolean;
  limit?: number;
  offset?: number;
  anchorMessageId?: string;
  anchorOrderKey?: string;
  anchorBefore?: number;
  contentMode?: "full" | "preview";
};

export type ReaderSearchOptions = {
  query: string;
  documentType?: string;
  role?: string;
  limit?: number;
  offset?: number;
  /** Raw worker candidate for this logical offset in the same query. */
  candidateOffset?: number;
  matchOffset?: number;
  matchDocumentId?: string;
  signal?: AbortSignal;
};

export type TocOptions = {
  signal?: AbortSignal;
  messageId?: string;
  offset?: number;
  limit?: number;
  maxLevel?: number;
  role?: string;
  query?: string;
  startOrderKey?: string;
  endOrderKey?: string;
};

export type ReaderTargetContext = {
  readerTurn: ReaderTurnResponse;
  messageWindow: MessageWindowResponse;
  targetMessage: MessageWindowResponse["items"][number];
  targetBlocks: RenderBlockRead[];
  dialogueIndex: DialogueIndexResponse;
  toc: TocResponse;
  nearestHeading: TocItem | null;
  resolvedLocator?: ResolvedLocatorResponse;
};

// Concurrent navigation requests often ask for the same target turn (for
// example a citation click and the reader's initial restore). Deduplicate the
// network work without retaining user content beyond the request lifetime.
const readerTurnInflight = new Map<string, Promise<ReaderTurnResponse>>();
const targetContextInflight = new Map<string, Promise<ReaderTargetContext>>();
let requestGeneration: number | undefined;

function readerRequestGeneration(): number {
  const current = authenticationGeneration();
  if (current !== requestGeneration) {
    readerTurnInflight.clear();
    targetContextInflight.clear();
    requestGeneration = current;
  }
  return current;
}

function currentReaderResult<T>(generation: number, result: T): T {
  if (generation !== authenticationGeneration()) throw new Error("Reader authentication retired");
  return result;
}

function getRemoteReaderTurn(conversationId: string, anchorMessageId?: string): Promise<ReaderTurnResponse> {
  const generation = readerRequestGeneration();
  const key = JSON.stringify([generation, conversationId, anchorMessageId ?? null]);
  const existing = readerTurnInflight.get(key);
  if (existing) return existing;
  const request = withRequestDeadline(signal => getConversationReaderTurn(conversationId, anchorMessageId, signal))
    .then(result => currentReaderResult(generation, result)).finally(() => {
    if (readerTurnInflight.get(key) === request) readerTurnInflight.delete(key);
  });
  readerTurnInflight.set(key, request);
  return request;
}

export interface ReaderDataSource {
  readonly mode: "remote" | "offline";
  readonly capabilities: {
    canonicalManagement: boolean;
    attachments: "manage" | "read-only" | "none";
    share: boolean;
    export: boolean;
  };
  getConversation(conversationId: string): Promise<ConversationDetail>;
  getMessageWindow(conversationId: string, options?: MessageWindowOptions): Promise<MessageWindowResponse>;
  getReaderTurn(conversationId: string, anchorMessageId?: string): Promise<ReaderTurnResponse>;
  getDialogueIndex(conversationId: string, options?: { offset?: number; limit?: number; anchorMessageId?: string; signal?: AbortSignal }): Promise<DialogueIndexResponse>;
  getMessageBlocks(messageId: string, options?: { start?: number; limit?: number }): Promise<RenderBlockRead[]>;
  getToc(conversationId: string, options?: TocOptions): Promise<TocResponse>;
  getTargetContext(conversationId: string, target: NavigateTarget, options?: { includeNavigation?: boolean }): Promise<ReaderTargetContext>;
  searchConversation(conversationId: string, options: ReaderSearchOptions): Promise<SearchResponse & { nextCandidateOffset?: number }>;
  getReadingPosition(conversationId: string): Promise<ReadingPositionResponse>;
  saveReadingPosition(conversationId: string, input: ReadingPositionInput): Promise<void>;
  recordRecent(conversationId: string, projectId?: string | null): Promise<ConversationListItem | null>;
}

export const remoteReaderDataSource: ReaderDataSource = {
  mode: "remote",
  capabilities: { canonicalManagement: true, attachments: "manage", share: true, export: true },
  getConversation,
  getMessageWindow: getConversationMessageWindow,
  getReaderTurn: getRemoteReaderTurn,
  getDialogueIndex: getConversationDialogueIndex,
  getMessageBlocks,
  getToc: getConversationToc,
  getTargetContext(conversationId, target, options) {
    const generation = readerRequestGeneration();
    const key = JSON.stringify([generation, conversationId, toLocatorRequest(target),
      target.source ?? null, Boolean(target.preferTocPipeline), Boolean(options?.includeNavigation)]);
    const existing = targetContextInflight.get(key);
    if (existing) return existing;
    const request = withRequestDeadline(signal => loadTargetContext(
      remoteReaderDataSource, conversationId, target, { ...options, signal },
    )).then(result => currentReaderResult(generation, result)).finally(() => {
      if (targetContextInflight.get(key) === request) targetContextInflight.delete(key);
    });
    targetContextInflight.set(key, request);
    return request;
  },
  searchConversation(conversationId, options) {
    return searchConversations({
      q: options.query,
      conversationId,
      readerFind: true,
      matchOffset: options.matchOffset,
      matchDocumentId: options.matchDocumentId,
      statusScope: "all",
      documentType: options.documentType,
      role: options.role,
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
      signal: options.signal,
    });
  },
  getReadingPosition: (id) => readSyncedReadingPosition(id, true),
  saveReadingPosition: saveLocalReadingPosition,
  async recordRecent(conversationId, projectId) {
    const recent = await recordRecentConversation(conversationId, { project_id: projectId ?? null });
    return recent.conversation;
  },
};

export const offlineReaderDataSource: ReaderDataSource = {
  mode: "offline",
  capabilities: { canonicalManagement: false, attachments: "read-only", share: false, export: true },
  async getConversation(conversationId) {
    const conversation = await offlineDb.conversations.get(conversationId);
    if (!conversation) throw new Error("Conversation is not downloaded.");
    return conversation;
  },
  async getMessageWindow(conversationId, options = {}) {
    const all = await getOfflineConversationMessages(conversationId);
    const limit = options.limit ?? 50;
    let offset = options.offset ?? 0;
    if (options.anchorMessageId) {
      const anchor = all.findIndex((message) => message.id === options.anchorMessageId);
      if (anchor >= 0) offset = Math.max(0, Math.min(Math.max(all.length - limit, 0), anchor - (options.anchorBefore ?? 12)));
    } else if (options.anchorOrderKey) {
      const anchor = all.findIndex((message) => message.order_key === options.anchorOrderKey);
      if (anchor >= 0) offset = Math.max(0, Math.min(Math.max(all.length - limit, 0), anchor - (options.anchorBefore ?? 12)));
    }
    const page = await Promise.all(all.slice(offset, offset + limit).map(async (message) => ({
      ...message,
      render_blocks: options.includeBlocks
        ? await getOfflineMessageBlocks(message.id)
        : [],
    })));
    return { items: page, limit, offset, total: all.length, has_previous: offset > 0, has_more: offset + page.length < all.length };
  },
  async getReaderTurn(conversationId, anchorMessageId) {
    const all = await getOfflineConversationMessages(conversationId);
    if (all.length === 0) {
      return { conversation_id: conversationId, turn_key: "empty", start_offset: 0, end_offset: 0, total_messages: 0, items: [], previous_anchor_message_id: null, next_anchor_message_id: null };
    }
    const ranges = readerTurnRanges(all);
    const anchorIndex = anchorMessageId ? all.findIndex((message) => message.id === anchorMessageId) : 0;
    if (anchorIndex < 0) throw new Error("Anchor message not found.");
    const rangeIndex = ranges.findIndex((range) => range.start <= anchorIndex && anchorIndex < range.end);
    const range = ranges[rangeIndex];
    const items = await Promise.all(all.slice(range.start, range.end).map(async (message, index) => ({
      ...message,
      ordinal: range.start + index + 1,
      render_blocks: await getOfflineMessageBlocks(message.id),
      content_preview: null,
      content_truncated: false,
    })));
    return {
      conversation_id: conversationId,
      turn_key: `turn-${rangeIndex}`,
      start_offset: range.start,
      end_offset: range.end,
      total_messages: all.length,
      items,
      previous_anchor_message_id: rangeIndex > 0 ? all[ranges[rangeIndex - 1].start].id : null,
      next_anchor_message_id: rangeIndex + 1 < ranges.length ? all[ranges[rangeIndex + 1].start].id : null,
    };
  },
  async getDialogueIndex(conversationId, options = {}) {
    const all = await getOfflineConversationMessages(conversationId);
    const limit = options.limit ?? 80;
    let offset = options.offset ?? 0;
    if (options.anchorMessageId) {
      const anchor = all.findIndex((message) => message.id === options.anchorMessageId);
      if (anchor >= 0) offset = Math.max(0, Math.min(Math.max(all.length - limit, 0), anchor - Math.floor(limit / 2)));
    }
    const roleCounts = new Map<string, number>();
    const roleNumbers = all.map((message) => {
      const next = (roleCounts.get(message.role) ?? 0) + 1;
      roleCounts.set(message.role, next);
      return next;
    });
    const items = all.slice(offset, offset + limit).map((message, index) => ({
      message_id: message.id,
      role: message.role,
      role_number: roleNumbers[offset + index],
      ordinal: offset + index + 1,
      order_key: message.order_key,
      preview: previewText(message.content_preview ?? message.current_version?.display_text ?? message.current_version?.plain_text ?? "", message.role),
      turn_index: message.turn_index ?? null,
    }));
    const conversation = await offlineDb.conversations.get(conversationId);
    return { conversation_id: conversationId, items, message_count: all.length, turn_count: conversation?.turn_count ?? 0, limit, offset, total: all.length, has_previous: offset > 0, has_more: offset + items.length < all.length };
  },
  async getMessageBlocks(messageId, options = {}) {
    const blocks = await getOfflineMessageBlocks(messageId, false);
    const start = options.start ?? 0;
    return hydrateOfflineBlockAttachments(blocks.filter((block) => block.block_index >= start).slice(0, options.limit ?? 50));
  },
  async getToc(conversationId, options = {}) {
    let items = await offlineDb.headings.where("conversation_id").equals(conversationId).sortBy("heading_index");
    if (options.messageId) items = items.filter((item) => item.message_id === options.messageId);
    if (options.maxLevel) items = items.filter((item) => item.level <= options.maxLevel!);
    if (options.query) {
      const query = options.query.toLocaleLowerCase();
      items = items.filter((item) => item.text.toLocaleLowerCase().includes(query));
    }
    if (options.startOrderKey) items = items.filter((item) => item.message_order_key >= options.startOrderKey!);
    if (options.endOrderKey) items = items.filter((item) => item.message_order_key <= options.endOrderKey!);
    if (options.role) {
      const messages = await getOfflineConversationMessages(conversationId);
      const roles = new Map(messages.map((message) => [message.id, message.role]));
      items = items.filter((item) => roles.get(item.message_id) === options.role);
    }
    const offset = options.offset ?? 0;
    const limit = options.limit ?? 200;
    const page = items.slice(offset, offset + limit);
    return { conversation_id: conversationId, items: page, limit, offset, total: items.length, has_more: offset + page.length < items.length };
  },
  getTargetContext(conversationId, target, options) {
    return loadTargetContext(offlineReaderDataSource, conversationId, target, options);
  },
  async searchConversation(conversationId, options) {
    const access = captureOfflineAccess();
    const index = captureOfflineSearchIndex();
    const limit = options.limit ?? 50;
    const offset = options.offset ?? 0;
    const scope = { conversationId, documentType: options.documentType, role: options.role, contentOnly: true };
    const items: SearchResultItem[] = [];
    const base = { query: options.query, items, limit, offset };
    let candidate = options.candidateOffset ?? 0;
    let skip = options.candidateOffset == null ? offset : 0;
    const check = () => { options.signal?.throwIfAborted(); assertOfflineAccess(access); };
    check();
    // The worker's message index may join several render blocks. Page *valid
    // locations*, not those raw candidates. Keep only one bounded batch and
    // carry a raw cursor so the next UI page never re-reads earlier blocks.
    while (limit > 0) {
      const batch = items.length === limit ? 8 : Math.min(50, Math.max(16, limit));
      const page = await searchOfflinePage(options.query, batch, candidate, scope, index);
      check();
      if (options.matchOffset && candidate === options.candidateOffset
        && page.items[0]?.id !== options.matchDocumentId) throw new Error("The searched content changed. Restart search.");
      const projected = await Promise.all(page.items.map((doc, n) =>
        doc.conversation_id === conversationId && (!scope.role || doc.role === scope.role)
          && (!scope.documentType || doc.document_type === scope.documentType)
          ? resolveOfflineSearchResult(doc, options.query, 1, true,
            candidate === options.candidateOffset && n === 0 ? options.matchOffset ?? 0 : 0) : null));
      check();
      for (let n = 0; n < projected.length; n++) {
        const item = projected[n];
        if (!item) continue;
        if (skip > 0) { skip--; continue; }
        if (items.length === limit) return { ...base, has_more: true, total_is_exact: false,
          total: offset + items.length + 1, nextCandidateOffset: candidate + n };
        items.push(item);
        if (item.matches_truncated) return { ...base, has_more: true, total_is_exact: false,
          total: offset + items.length, next_offset: offset + items.length - 1,
          next_match_offset: (candidate === options.candidateOffset && n === 0 ? options.matchOffset ?? 0 : 0) + (item.matches?.length ?? 0),
          next_document_id: item.document_id, nextCandidateOffset: candidate + n };
      }
      if (!page.has_more || !page.items.length) break;
      candidate += page.items.length;
    }
    return { ...base, has_more: false, total_is_exact: true, total: offset - skip + items.length };
  },
  async getReadingPosition(conversationId) {
    return readSyncedReadingPosition(conversationId, navigator.onLine);
  },
  saveReadingPosition: saveLocalReadingPosition,
  async recordRecent(conversationId) {
    await offlineDb.conversations.update(conversationId, { last_read_at: new Date().toISOString() });
    return null;
  },
};

/** Project an indexed offline document into the shared, canonical search target. */
export function resolveOfflineSearchResult(item: OfflineSearchDocument, query: string, rank?: number): Promise<SearchResultItem>;
export function resolveOfflineSearchResult(item: OfflineSearchDocument, query: string, rank: number, literalOnly: true, matchOffset?: number): Promise<SearchResultItem | null>;
export async function resolveOfflineSearchResult(
  item: OfflineSearchDocument,
  query: string,
  rank = 1,
  literalOnly = false,
  matchOffset = 0,
): Promise<SearchResultItem | null> {
  const access = captureOfflineAccess();
  const storedMessage = item.message_id ? await offlineDb.messages.get(item.message_id) : null;
  const message = storedMessage?.conversation_id === item.conversation_id ? storedMessage : null;
  const requestedBlockIndex = metadataNumber(item.metadata, "block_index") ?? metadataNumber(item.metadata, "start_block_index");
  const bodyDocument = ["message", "heading", "code"].includes(item.document_type);
  const blocks = message && bodyDocument
    ? (await getOfflineMessageBlocks(message.id, false))
      .filter((block) => item.document_type === "message" || requestedBlockIndex === null || block.block_index === requestedBlockIndex)
    : [];
  const candidates = bodyDocument && (item.document_type === "message" || requestedBlockIndex !== null)
    ? blocks.map((block) => ({ blockIndex: block.block_index, renderBlockId: block.id ?? null, text: block.plain_text ?? "" }))
    : [];
  const matches: SearchMatch[] = [];
  const matchSkip = { remaining: matchOffset };
  for (const candidate of candidates) {
    const remaining = 101 - matches.length;
    if (remaining <= 0) break;
    matches.push(...findSearchTextMatches(candidate.text, query, candidate.blockIndex, candidate.renderBlockId, remaining, literalOnly, matchSkip));
  }
  const matchesTruncated = matches.length > 100;
  // Only a legacy record without canonical candidates can fall back to the
  // message. Don't send the reader to a "match" that exists only across blocks.
  if (literalOnly && candidates.length && !matches.length) {
    assertOfflineAccess(access);
    return null;
  }
  const visibleMatches = matches.slice(0, 100);
  const firstMatch = visibleMatches[0];
  const snippet = firstMatch
    ? `${firstMatch.context_before ? "..." : ""}${firstMatch.context_before}${firstMatch.quote}${firstMatch.context_after}${firstMatch.context_after ? "..." : ""}`
    : item.plain_text.slice(0, 320);
  const result: SearchResultItem = {
    document_id: item.id,
    document_type: item.document_type,
    conversation_id: item.conversation_id,
    conversation_title: item.title ?? "Conversation",
    message_id: item.message_id,
    // Preserve indexed identity; only older/private documents may lack it.
    message_version_id: item.message_version_id ?? message?.current_version?.id ?? null,
    role: item.role,
    order_key: item.order_key,
    // Comments/extracts are not body ranges. Annotations keep their saved anchor.
    block_index: firstMatch?.block_index ?? (item.document_type === "annotation" ? requestedBlockIndex : null),
    render_block_id: firstMatch?.render_block_id ?? (item.document_type === "annotation"
      && typeof item.metadata.render_block_id === "string" ? item.metadata.render_block_id : null),
    character_offset: firstMatch?.match_start ?? (item.document_type === "annotation"
      ? metadataNumber(item.metadata, "character_offset") ?? metadataNumber(item.metadata, "start_offset")
      : null),
    snippet,
    rank,
    source_profile: "offline",
    occurrence_count: 1,
    matches: visibleMatches,
    matches_truncated: matchesTruncated,
    attachment_id: item.document_type === "attachment"
      ? (typeof item.metadata.attachment_id === "string"
        ? item.metadata.attachment_id
        : typeof item.metadata.source_attachment_id === "string" ? item.metadata.source_attachment_id : null)
      : null,
    attachment_display_name: item.document_type === "attachment" ? item.title : null,
    annotation_id: typeof item.metadata.annotation_id === "string" ? item.metadata.annotation_id : null,
    annotation_type: typeof item.metadata.annotation_type === "string" ? item.metadata.annotation_type : null,
    annotation_color: typeof item.metadata.annotation_color === "string" ? item.metadata.annotation_color : null,
  };
  assertOfflineAccess(access);
  return result;
}

/**
 * Read the canonical message set for an offline conversation. The indexed
 * query is the fast path, but packages created with the pre-v2 Dexie schema
 * can contain records whose index was not rebuilt after an upgrade. Falling
 * back to a primary-table scan keeps those already-downloaded conversations
 * readable and is only used when the indexed result is unexpectedly empty.
 */
async function getOfflineConversationMessages(conversationId: string): Promise<OfflineMessageRecord[]> {
  const id = String(conversationId);
  const indexed = await offlineDb.messages.where("conversation_id").equals(id).sortBy("order_key");
  if (indexed.length > 0) return indexed;
  const fallback = (await offlineDb.messages.toArray())
    .filter((message) => String(message.conversation_id) === id)
    .sort((left, right) => left.order_key.localeCompare(right.order_key));
  return fallback;
}

async function getOfflineMessageBlocks(messageId: string, includeAttachments = true): Promise<RenderBlockRead[]> {
  const id = String(messageId);
  const indexed = await offlineDb.blocks.where("message_id").equals(id).sortBy("block_index");
  const blocks = indexed.length > 0
    ? indexed
    : (await offlineDb.blocks.toArray())
    .filter((block) => String(block.message_id) === id)
    .sort((left, right) => left.block_index - right.block_index);
  // Search and locator projection only need canonical text and coordinates.
  // Do not read media blobs or retain object URLs for these metadata paths.
  return includeAttachments ? hydrateOfflineBlockAttachments(blocks) : blocks;
}

async function hydrateOfflineBlockAttachments(blocks: RenderBlockRead[]): Promise<RenderBlockRead[]> {
  const attachmentIds = new Set<string>();
  for (const block of blocks) {
    const data = block.data ?? {};
    const attachmentId = typeof data.attachmentId === "string" ? data.attachmentId : null;
    if (attachmentId) attachmentIds.add(attachmentId);
    if (Array.isArray(data.attachmentOccurrences)) {
      for (const item of data.attachmentOccurrences) {
        if (!item || typeof item !== "object") continue;
        const value = (item as Record<string, unknown>).attachmentId;
        if (typeof value === "string") attachmentIds.add(value);
      }
    }
  }
  if (!attachmentIds.size) return blocks;
  const reads = await Promise.all(Array.from(attachmentIds, async (attachmentId) => {
    try {
      return [attachmentId, await getOfflineAttachment(attachmentId)] as const;
    } catch {
      return [attachmentId, null] as const;
    }
  }));
  const byId = new Map(reads);
  return blocks.map((block) => {
    const data = block.data ?? {};
    const occurrences = Array.isArray(data.attachmentOccurrences)
      ? data.attachmentOccurrences.map((item) => {
        if (!item || typeof item !== "object") return item;
        const raw = item as Record<string, unknown>;
        const attachmentId = typeof raw.attachmentId === "string" ? raw.attachmentId : null;
        const attachment = attachmentId ? byId.get(attachmentId) : null;
        if (!attachment) return item;
        return {
          ...raw,
          contentUrl: attachment.content_url,
          downloadUrl: attachment.download_url,
          mimeType: attachment.detected_mime_type,
          imageDisplay: attachment.metadata?.image_display_v1,
          imageGeometry: attachment.metadata?.image_geometry_v1,
          sourceSha256: attachment.asset_object?.sha256,
        };
      })
      : data.attachmentOccurrences;
    const attachmentId = typeof data.attachmentId === "string" ? data.attachmentId : null;
    const attachment = attachmentId ? byId.get(attachmentId) : null;
    if (!occurrences && !attachment) return block;
    return {
      ...block,
      data: {
        ...data,
        ...(occurrences ? { attachmentOccurrences: occurrences } : {}),
        ...(attachment ? { attachment } : {}),
      },
    };
  });
}

const LEADING_TIMESTAMP_RE = /^\s*\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?\s*$/;
const MARKDOWN_FENCE_RE = /^\s*(?:`{3,}|~{3,})/;
const MARKDOWN_BLOCK_PREFIX_RE = /^\s*(?:#{1,6}\s+|>+\s*|[-+*]\s+|\d+[.)]\s+)/;

function previewText(value: string, role: string): string {
  const summary = role === "assistant" ? findOpeningThinkingSummary(value) : null;
  if (summary && value.slice(summary.endOffset).trim()) value = value.slice(summary.endOffset);
  const lines = value.replace(/\r\n/g, "\n").split("\n");
  while (lines.length > 0 && !lines[0].trim()) lines.shift();

  const firstLine = lines[0]?.trim().replace(/^>+\s*/, "").trim();
  if (firstLine && LEADING_TIMESTAMP_RE.test(firstLine)) lines.shift();


  const plainLines: string[] = [];
  for (const line of lines) {
    let text = line.trim();
    if (!text || MARKDOWN_FENCE_RE.test(text) || /^[-*_]{3,}$/.test(text)) continue;
    let previous = "";
    while (previous !== text) {
      previous = text;
      text = text.replace(MARKDOWN_BLOCK_PREFIX_RE, "").trim();
    }
    text = text
      .replace(/^\[[ xX]\]\s+/, "")
      .replace(/\[!\[([^\]]*)\]\([^)]*\)\]\([^)]*\)/g, "$1")
      .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/`+([^`\n]+)`+/g, "$1")
      .replace(/(\*\*|__|~~)(.+?)\1/g, "$2")
      .replace(/(?<!\*)\*([^*\n]+)\*(?!\*)/g, "$1")
      .trim()
      .replace(/^\|+|\|+$/g, "")
      .trim();
    if (text) plainLines.push(text);
  }

  return plainLines.join(" ").replace(/\s+/g, " ").trim().slice(0, 160);
}

async function loadTargetContext(
  dataSource: ReaderDataSource,
  conversationId: string,
  target: NavigateTarget,
  options: { includeNavigation?: boolean; signal?: AbortSignal } = {},
): Promise<ReaderTargetContext> {
  const turnPromise = dataSource.getReaderTurn(conversationId, target.messageId);
  const locatorPromise = dataSource.mode === "remote"
    ? resolveConversationLocator(conversationId, toLocatorRequest(target), options.signal).catch(() => undefined)
    : resolveOfflineLocator(conversationId, target).catch(() => undefined);
  // A target only needs the auxiliary projection that owns its navigation
  // surface. Loading both the dialogue rail and the TOC for every annotation
  // or heading jump doubled request and parsing work on long conversations.
  const includeDialogueIndex = Boolean(options.includeNavigation && !target.preferTocPipeline);
  const includeToc = Boolean(options.includeNavigation && target.preferTocPipeline);
  const dialogueIndexPromise = includeDialogueIndex
    ? dataSource.getDialogueIndex(conversationId, { anchorMessageId: target.messageId, limit: 80, signal: options.signal }).catch(() => emptyDialogueIndex(conversationId))
    : Promise.resolve(emptyDialogueIndex(conversationId));
  const tocPromise = includeToc
    ? dataSource.getToc(conversationId, { messageId: target.messageId, limit: 200, signal: options.signal }).catch(() => emptyToc(conversationId))
    : Promise.resolve(emptyToc(conversationId));
  const [turn, dialogueIndex, toc, resolvedLocator] = await Promise.all([turnPromise, dialogueIndexPromise, tocPromise, locatorPromise]);
  // The dialogue index is an auxiliary projection and can legitimately lag
  // after merge/delete. The canonical turn response remains the authority;
  // do not fail an otherwise valid target just because the index is stale.
  const messageWindow: MessageWindowResponse = {
    items: turn.items,
    limit: turn.items.length,
    offset: turn.start_offset,
    total: turn.total_messages,
    has_previous: turn.previous_anchor_message_id !== null,
    has_more: turn.next_anchor_message_id !== null,
  };
  const resolvedMessageId = resolvedLocator?.message_id ?? target.messageId;
  const targetMessage = messageWindow.items.find((item) => item.id === resolvedMessageId);
  if (!targetMessage) throw new Error("The target message could not be loaded.");
  const resolvedBlockIndex = resolvedLocator?.block_index ?? target.blockIndex ?? (
    target.renderBlockId
      ? targetMessage.render_blocks?.find((block) => block.id === target.renderBlockId)?.block_index
      : undefined
  );
  const targetBlocks = targetMessage.render_blocks ?? [];
  const nearestHeading = resolvedBlockIndex === undefined
    ? null
    : toc.items.filter((item: TocItem) => item.block_index <= resolvedBlockIndex).at(-1) ?? null;
  return { readerTurn: turn, messageWindow, targetMessage, targetBlocks, dialogueIndex, toc, nearestHeading, resolvedLocator };
}

function toLocatorRequest(target: NavigateTarget): LocatorTargetRequest {
  return {
    message_id: target.messageId,
    message_version_id: target.messageVersionId ?? null,
    render_block_id: target.renderBlockId ?? null,
    block_index: target.blockIndex ?? null,
    occurrence_key: target.occurrenceKey ?? null,
    attachment_id: target.attachmentId ?? null,
    canonical_start: target.canonicalStart ?? target.characterOffset ?? null,
    canonical_end: target.canonicalEnd ?? target.endCharacterOffset ?? null,
    quote: target.quote ?? null,
    prefix: target.prefix ?? null,
    suffix: target.suffix ?? null,
  };
}

// Canonical offsets count Unicode code points, whereas indexOf uses UTF-16.
// Walk the block once without allocating a per-character offset table.
function offlineQuoteOffsets(text: string, target: NavigateTarget, remapped: boolean) {
  const quote = target.quote?.trim();
  const start = target.canonicalStart ?? target.characterOffset;
  const end = target.canonicalEnd ?? target.endCharacterOffset;
  if (!quote) return { start, end };
  const prefix = Array.from(target.prefix?.trim() ?? "").slice(-80).join("");
  const suffix = Array.from(target.suffix?.trim() ?? "").slice(0, 80).join("");
  const prefixSize = Array.from(prefix).length, suffixSize = Array.from(suffix).length;
  const size = Array.from(quote).length;
  let best: {start: number; end: number} | undefined;
  let rank = -1, tied = false, unit = 0, point = 0;
  for (let at = text.indexOf(quote); at >= 0; at = text.indexOf(quote, at + 1)) {
    while (unit < at) {
      unit += text.codePointAt(unit)! > 0xffff ? 2 : 1;
      point++;
    }
    const context = (text.endsWith(prefix, at) ? prefixSize : 0)
      + (text.startsWith(suffix, at + quote.length) ? suffixSize : 0);
    const exact = !remapped && point === start && (end === undefined || point + size === end);
    const score = context * 2 + Number(exact);
    if (score > rank) {
      best = {start: point, end: point + size};
      rank = score;
      tied = false;
    } else if (score === rank) tied = true;
  }
  if (tied) return "ambiguous";
  return best ?? {start: undefined, end: undefined};
}

async function resolveOfflineLocator(
  conversationId: string,
  target: NavigateTarget,
): Promise<ResolvedLocatorResponse | undefined> {
  const message = await offlineDb.messages.get(target.messageId);
  if (!message || message.conversation_id !== conversationId) {
    return { conversation_id: conversationId, status: "NOT_FOUND", reason: "message-not-found", fallback_kind: "none" };
  }
  const currentVersionId = message.current_version?.id ?? null;
  const remapped = Boolean(target.messageVersionId && target.messageVersionId !== currentVersionId);
  const versionId = currentVersionId ?? target.messageVersionId ?? null;
  const blocks = await getOfflineMessageBlocks(message.id, false);
  let block = target.renderBlockId ? blocks.find((item) => item.id === target.renderBlockId) : undefined;
  if (!block && target.blockIndex !== undefined) block = blocks.find((item) => item.block_index === target.blockIndex);
  if (target.occurrenceKey) {
    const attachments = await offlineDb.attachments.where("conversation_id").equals(conversationId).toArray();
    const occurrence = attachments.flatMap((attachment) => (attachment.occurrences ?? []).map((item) => ({ attachment, item })))
      .find(({ attachment, item }) => item.occurrence_key === target.occurrenceKey &&
        (!target.attachmentId || attachment.id === target.attachmentId) &&
        (!versionId || item.message_version_id === versionId) && item.message_id === message.id);
    if (!occurrence) {
      return { conversation_id: conversationId, status: remapped ? "STALE" : "NOT_FOUND", message_id: message.id, message_version_id: versionId, reason: "attachment-not-found", fallback_kind: "message" };
    }
    block = block ?? (occurrence.item.block_index === null ? undefined : blocks.find((item) => item.block_index === occurrence.item.block_index));
  }
  if (!block) {
    return { conversation_id: conversationId, status: remapped ? "REMAPPED_VERSION" : "MESSAGE_ONLY", message_id: message.id, message_version_id: versionId, reason: "block-not-found", fallback_kind: "message" };
  }
  const offsets = offlineQuoteOffsets(block.plain_text ?? "", target, remapped);
  if (offsets === "ambiguous") {
    return {
      conversation_id: conversationId, status: "AMBIGUOUS", message_id: message.id, message_version_id: versionId,
      render_block_id: block.id, block_index: block.block_index, reason: "multiple-quote-matches", fallback_kind: "choose-candidate",
    };
  }
  const { start, end } = offsets;
  return {
    conversation_id: conversationId,
    status: remapped ? "REMAPPED_VERSION" : "EXACT",
    message_id: message.id,
    message_version_id: versionId,
    render_block_id: block.id,
    block_index: block.block_index,
    start_offset: start !== undefined && start >= 0 ? start : null,
    end_offset: end ?? null,
    reason: remapped ? "version-remapped" : null,
    fallback_kind: remapped ? "version" : null,
  };
}

function emptyDialogueIndex(conversationId: string): DialogueIndexResponse {
  return {
    conversation_id: conversationId,
    items: [],
    message_count: 0,
    turn_count: 0,
    limit: 0,
    offset: 0,
    total: 0,
    has_previous: false,
    has_more: false,
  };
}

function emptyToc(conversationId: string): TocResponse {
  return { conversation_id: conversationId, items: [], limit: 0, offset: 0, total: 0, has_more: false };
}

function readerTurnRanges(messages: MessageWindowResponse["items"]): Array<{ start: number; end: number }> {
  const userRoles = new Set(["user", "prompt", "human"]);
  const ranges: Array<{ start: number; end: number }> = [];
  if (messages.some((message) => userRoles.has(message.role.toLowerCase()))) {
    let start = 0;
    messages.forEach((message, index) => {
      if (index > 0 && (userRoles.has(message.role.toLowerCase()) || message.standalone_answer || messages[index-1].standalone_answer)) {
        ranges.push({ start, end: index });
        start = index;
      }
    });
    ranges.push({ start, end: messages.length });
    return ranges;
  }
  if (messages.some((message) => message.turn_index !== null && message.turn_index !== undefined)) {
    let start = 0;
    let previous: number | string | null = messages[0].turn_index ?? "synthetic-0";
    messages.slice(1).forEach((message, relativeIndex) => {
      const index = relativeIndex + 1;
      const current = message.turn_index ?? `synthetic-${index}`;
      if (current !== previous || message.standalone_answer || messages[index-1].standalone_answer) {
        ranges.push({ start, end: index });
        start = index;
      }
      previous = current;
    });
    ranges.push({ start, end: messages.length });
    return ranges;
  }
  return messages.map((_, index) => ({ start: index, end: index + 1 }));
}

function metadataNumber(metadata: Record<string, unknown>, key: string): number | null {
  const value = metadata[key];
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value !== "string") return null;
  const parsed = Number.parseInt(value, 10);
  return Number.isFinite(parsed) ? parsed : null;
}
