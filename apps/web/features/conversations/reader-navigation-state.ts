import type { ReaderDataSource } from "../../lib/reader-data-source";
import type { ConversationDetail, LoadedMessageWindow, MessageListItem, NavigateTarget, ScrollDirection } from "../../lib/types";
import { loadCompleteTurnWindow as loadTurnNeighborhood, type CompleteTurnWindow } from "./reader-window";

async function loadCompleteTurnWindow(
  dataSource: ReaderDataSource,
  conversationId: string,
  anchorMessageId?: string,
  targetTurnCount?: number,
  options?: {
    initialTurn?: Awaited<ReturnType<ReaderDataSource["getReaderTurn"]>>;
    isCurrent?: () => boolean;
  },
): Promise<CompleteTurnWindow> {
  // Offline neighbours and the center must belong to one IndexedDB snapshot.
  // A prior target lookup may predate replacement of the downloaded copy.
  if (dataSource.getReaderWindow) {
    return dataSource.getReaderWindow(conversationId, anchorMessageId, targetTurnCount);
  }
  return loadTurnNeighborhood(
    (anchor) => {
      // A shared read may finish after a jump was retired. Leave its other
      // consumers alone and stop this window before starting another read.
      if (options?.isCurrent?.() === false) throw new DOMException("Reader window retired", "AbortError");
      return dataSource.getReaderTurn(conversationId, anchor);
    },
    anchorMessageId,
    targetTurnCount,
    options?.initialTurn,
  );
}

async function loadCompleteTurnWindowWithAnchorFallback(
  dataSource: ReaderDataSource,
  conversationId: string,
  anchorMessageId?: string,
  targetTurnCount?: number,
): Promise<CompleteTurnWindow> {
  try {
    return await loadCompleteTurnWindow(dataSource, conversationId, anchorMessageId, targetTurnCount);
  } catch (error) {
    // A delete/merge can legitimately invalidate the remembered message id.
    // The first turn is the safe compatibility fallback: it renders a usable
    // reader and lets the next user scroll persist a fresh anchor.
    if (!anchorMessageId || !isMissingReaderAnchorError(error)) throw error;
    return loadCompleteTurnWindow(dataSource, conversationId, undefined, targetTurnCount);
  }
}

function isMissingReaderAnchorError(error: unknown): boolean {
  return error instanceof Error && /anchor message not found|message not found/i.test(error.message);
}

function syncTurnAnchorRefs(
  window: LoadedMessageWindow,
  previousRef: { current: string | null },
  nextRef: { current: string | null },
): void {
  previousRef.current = window.turns[0]?.previous_anchor_message_id ?? null;
  nextRef.current = window.turns.at(-1)?.next_anchor_message_id ?? null;
}

function findBlockIndexById(message: MessageListItem | undefined, blockId: string | null): number | null {
  if (!message || !blockId) return null;
  const blocks = message.render_blocks ?? message.current_version?.blocks ?? [];
  return blocks.find((block) => block.id === blockId)?.block_index ?? null;
}

function numberOrNull(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (typeof value !== "string" || value.trim() === "") {
    return null;
  }
  const number = Number.parseInt(value, 10);
  return Number.isFinite(number) ? number : null;
}

function locallyResolvableMessage(items: MessageListItem[], target: NavigateTarget): MessageListItem | undefined {
  const message = items.find((item) => item.id === target.messageId);
  if (!message) return undefined;
  const currentVersionId = message.current_version?.id;
  if (!target.messageVersionId || target.messageVersionId !== currentVersionId) return undefined;
  const blocks = message.render_blocks ?? [];
  if (target.renderBlockId && !blocks.some((block) => block.id === target.renderBlockId)) return undefined;
  if (target.blockIndex !== undefined && !blocks.some((block) => block.block_index === target.blockIndex)) return undefined;
  // A stable block identity or index is required. Quote-only anchors still
  // need server remapping so duplicate text never picks an arbitrary match.
  if (target.renderBlockId || target.blockIndex !== undefined) return message;
  return undefined;
}

function navigationTargetIdentity(target: NavigateTarget): string {
  return JSON.stringify([
    target.source,
    target.annotationId,
    target.messageId,
    target.messageVersionId,
    target.renderBlockId,
    target.blockIndex,
    target.characterOffset,
    target.endCharacterOffset,
    target.quote,
    target.prefix,
    target.suffix,
  ]);
}

function readerCacheIdentity(dataSource: ReaderDataSource, conversation?: Pick<ConversationDetail, "offline_revision" | "render_version">): string {
  return `${dataSource.mode}:${conversation?.offline_revision ?? "unknown"}:${conversation?.render_version ?? "unknown"}`;
}

function setNavigationStage(root: HTMLElement | null, stage: string): void {
  if (root) root.dataset.navigationStage = stage;
}

function setReaderEdgeStage(root: HTMLElement | null, stage: string): void {
  if (root) root.dataset.readerEdgeStage = stage;
}

function edgeCancellationReason(
  current: LoadedMessageWindow,
  generation: number,
  owner: "previous" | "next" | null,
  direction: ScrollDirection,
  expectedOwner: "previous" | "next",
): string {
  if (current.generation !== generation) return "generation";
  if (owner !== expectedOwner) return "ownership";
  if (expectedOwner === "previous" && direction === "down") return "direction";
  if (expectedOwner === "next" && direction === "up") return "direction";
  return "timeout";
}

function buildReaderUrl(basePath: string, location: { conversationId: string; messageId?: string; blockIndex?: number; characterOffset?: number }): string {
  const params = new URLSearchParams();
  if (basePath === "/library") params.set("conversationId", location.conversationId);
  if (location.messageId) params.set("messageId", location.messageId);
  if (location.blockIndex !== undefined) params.set("blockIndex", String(location.blockIndex));
  if (location.characterOffset !== undefined) params.set("characterOffset", String(location.characterOffset));
  const query = params.toString();
  return query ? `${basePath}?${query}` : basePath;
}

export {
  loadCompleteTurnWindow,
  loadCompleteTurnWindowWithAnchorFallback,
  syncTurnAnchorRefs,
  findBlockIndexById,
  numberOrNull,
  locallyResolvableMessage,
  navigationTargetIdentity,
  readerCacheIdentity,
  setNavigationStage,
  setReaderEdgeStage,
  edgeCancellationReason,
  buildReaderUrl,
};
