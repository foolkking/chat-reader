import type { LoadedMessageWindow, ScrollAnchorSnapshot } from "../../lib/types";
import { acquireReaderBlockLease, type ReaderBlockLease } from "./block-virtualization";
import { captureScrollAnchor, restoreScrollAnchor } from "./reader-navigation";

export const ACTIVE_READING_OFFSET = 120;

async function waitForMountedMessage(
  root: HTMLElement | null,
  messageId: string,
  tokenIsCurrent: () => boolean,
  timeoutMs = 2000,
): Promise<boolean> {
  if (!root) return false;
  const targetId = `message-${messageId}`;
  const startedAt = window.performance.now();
  while (window.performance.now() - startedAt < timeoutMs) {
    if (!tokenIsCurrent()) return false;
    const target = document.getElementById(targetId);
    if (target?.isConnected && root.contains(target)) {
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
      return tokenIsCurrent() && target.isConnected && root.contains(target);
    }
    await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
  }
  return false;
}

function messageIdForScrollAnchor(root: HTMLElement | null, anchor: ScrollAnchorSnapshot): string | null {
  const target = document.getElementById(anchor.targetId);
  if (!target || !root?.contains(target)) return null;
  return target.closest<HTMLElement>("article[data-message-id]")
    ?.dataset.messageId ?? null;
}

function captureMutationScrollAnchor(
  root: HTMLElement | null,
  current: LoadedMessageWindow,
  removedMessageIds: Set<string>,
  unstableMessageIds: Set<string>,
  preferredAnchorMessageId?: string,
): ScrollAnchorSnapshot | null {
  if (!root) return null;
  const readingAnchor = captureScrollAnchor(root, ACTIVE_READING_OFFSET);
  const readingMessageId = readingAnchor ? messageIdForScrollAnchor(root, readingAnchor) : null;
  if (readingAnchor && readingMessageId && !unstableMessageIds.has(readingMessageId)) {
    return readingAnchor;
  }

  const readingIndex = readingMessageId
    ? current.items.findIndex((message) => message.id === readingMessageId)
    : -1;
  const candidates = readingIndex >= 0
    ? [
        ...current.items.slice(readingIndex + 1),
        ...current.items.slice(0, readingIndex).reverse(),
      ]
    : current.items;
  const fallbackMessageId = candidates.find((message) => (
    !removedMessageIds.has(message.id) && !unstableMessageIds.has(message.id)
  ))?.id
    ?? (preferredAnchorMessageId && !removedMessageIds.has(preferredAnchorMessageId)
      ? preferredAnchorMessageId
      : current.items.find((message) => !removedMessageIds.has(message.id))?.id);
  if (!fallbackMessageId) return null;
  const target = document.getElementById(`message-${fallbackMessageId}`);
  if (!target || !root.contains(target)) return null;
  return {
    targetId: target.id,
    offset: target.getBoundingClientRect().top - root.getBoundingClientRect().top,
  };
}

function checkpointFitsWindow(root: HTMLElement | null, anchor: ScrollAnchorSnapshot): boolean {
  const target = document.getElementById(anchor.targetId);
  if (!root || !target || !root.contains(target)) return false;
  const needed = root.scrollTop + target.getBoundingClientRect().top - root.getBoundingClientRect().top - anchor.offset;
  return needed >= -1 && needed <= root.scrollHeight - root.clientHeight + 1;
}

async function acquireScrollAnchorLease(
  root: HTMLElement | null,
  anchor: ScrollAnchorSnapshot,
  tokenIsCurrent: () => boolean,
): Promise<ReaderBlockLease | null> {
  const target = document.getElementById(anchor.targetId);
  if (!target || !root?.contains(target)) return null;
  const article = target.closest<HTMLElement>("article[data-message-id]");
  const block = target.closest<HTMLElement>("[data-block-index]");
  const messageId = article?.dataset.messageId;
  const blockIndex = block?.dataset.blockIndex === undefined
    ? Number.NaN
    : Number.parseInt(block.dataset.blockIndex, 10);
  if (!messageId || !Number.isFinite(blockIndex)) {
    return tokenIsCurrent()
      ? { targetId: anchor.targetId, release: () => undefined }
      : null;
  }
  return acquireReaderBlockLease(messageId, blockIndex, tokenIsCurrent);
}


async function restoreFocusTransitionAnchor({
  root,
  anchor,
  tokenIsCurrent,
}: {
  root: HTMLElement | null;
  anchor: ScrollAnchorSnapshot;
  tokenIsCurrent: () => boolean;
}): Promise<boolean> {
  if (!root) return false;
  const blockTarget = parseBlockTargetId(anchor.targetId);
  const deadline = window.performance.now() + 3600;
  let alignedPasses = 0;
  let blockLease: ReaderBlockLease | null = null;

  try {
    if (blockTarget) {
      blockLease = await acquireReaderBlockLease(
        blockTarget.messageId,
        blockTarget.blockIndex,
        tokenIsCurrent,
        Math.min(1600, Math.max(100, deadline - window.performance.now())),
      );
      if (!blockLease) return false;
    }
    while (tokenIsCurrent() && window.performance.now() < deadline) {
      await restoreScrollAnchor({
        root,
        anchor,
        tokenIsCurrent,
        minimumMs: 320,
        settleMs: 160,
        timeoutMs: 900,
      });
      if (!tokenIsCurrent()) return false;

      const aligned = await focusAnchorAlignedAcrossFrames(root, anchor, tokenIsCurrent);
      alignedPasses = aligned ? alignedPasses + 1 : 0;
      // Two independently measured restore passes prevent the first width-change
      // frame from ending the transition before virtual row sizes settle.
      if (alignedPasses >= 2) return true;
      await focusTransitionDelay(120);
    }
    return tokenIsCurrent() && focusAnchorError(root, anchor) <= 24;
  } finally {
    blockLease?.release();
  }
}

async function settlePreferenceLayoutAnchor({
  root,
  anchor,
  tokenIsCurrent,
}: {
  root: HTMLElement | null;
  anchor: ScrollAnchorSnapshot;
  tokenIsCurrent: () => boolean;
}): Promise<boolean> {
  if (!root) return false;
  const startedAt = window.performance.now();
  const deadline = startedAt + 2400;
  let stableFrames = 0;
  while (tokenIsCurrent() && window.performance.now() < deadline) {
    await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
    if (!tokenIsCurrent()) return false;
    // The transition's single RAF writer owns correction. This waiter only
    // observes it; an older suspended waiter must never write after takeover.
    stableFrames = focusAnchorError(root, anchor) <= 1 ? stableFrames + 1 : 0;
    // Width/font changes update the estimator first and commit TanStack's
    // rebuilt measurement cache on the following layout pass. Keep the
    // anchor lease through that second phase instead of declaring success on
    // the first three visually stable frames.
    if (window.performance.now() - startedAt >= 1000 && stableFrames >= 8) return true;
  }
  return tokenIsCurrent() && focusAnchorError(root, anchor) <= 24;
}

function parseBlockTargetId(targetId: string): { messageId: string; blockIndex: number } | null {
  const match = /^block-(.+)-(\d+)$/.exec(targetId);
  if (!match) return null;
  const blockIndex = Number(match[2]);
  return Number.isSafeInteger(blockIndex) ? { messageId: match[1], blockIndex } : null;
}

async function focusAnchorAlignedAcrossFrames(
  root: HTMLElement,
  anchor: ScrollAnchorSnapshot,
  tokenIsCurrent: () => boolean,
): Promise<boolean> {
  for (let frame = 0; frame < 3; frame += 1) {
    await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
    if (!tokenIsCurrent() || focusAnchorError(root, anchor) > 24) return false;
  }
  return true;
}

function focusAnchorError(root: HTMLElement, anchor: ScrollAnchorSnapshot): number {
  const target = document.getElementById(anchor.targetId);
  if (!target?.isConnected || !root.contains(target)) return Number.POSITIVE_INFINITY;
  const expectedTop = root.getBoundingClientRect().top + anchor.offset;
  return Math.abs(target.getBoundingClientRect().top - expectedTop);
}

function compensateScrollAnchorFrame(root: HTMLElement | null, anchor: ScrollAnchorSnapshot): void {
  if (!root) return;
  const target = document.getElementById(anchor.targetId);
  if (!target?.isConnected || !root.contains(target)) return;
  const expectedTop = root.getBoundingClientRect().top + anchor.offset;
  const delta = target.getBoundingClientRect().top - expectedTop;
  if (Math.abs(delta) > 0.5) {
    root.dataset.readerLastScrollWriter = "layout";
    root.scrollTop += delta;
  }
}

function focusTransitionDelay(timeoutMs: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, timeoutMs));
}

export {
  waitForMountedMessage,
  messageIdForScrollAnchor,
  captureMutationScrollAnchor,
  checkpointFitsWindow,
  acquireScrollAnchorLease,
  restoreFocusTransitionAnchor,
  settlePreferenceLayoutAnchor,
  parseBlockTargetId,
  focusAnchorError,
  compensateScrollAnchorFrame,
};
