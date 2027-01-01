import type { NavigationResult, ScrollAnchorSnapshot } from "../../lib/types";
import { firstVisibleRangeRect, resolveTextAnchorRange } from "./text-anchor";
import { acquireReaderBlockLease, type ReaderBlockLease } from "./block-virtualization";

type NavigateMountedTargetOptions = {
  /** Already verified inside the originating message/pane; do not resolve an application-wide id. */
  elementTarget?: HTMLElement;
  root: HTMLElement | null;
  targetId: string;
  fallbackId?: string;
  tokenIsCurrent?: () => boolean;
  offset?: number;
  alignmentTolerance?: number;
  /** Search can resize the mobile toolbar while the text target is settling. */
  keepBelowHeader?: boolean;
  characterOffset?: number;
  endCharacterOffset?: number;
  quote?: string | null;
  prefix?: string | null;
  suffix?: string | null;
  timeoutMs?: number;
  allowFallback?: boolean;
  /** Retain the real virtual row before a discrete layout change can remove it. */
  virtualBlock?: { messageId: string; blockIndex: number };
  /** Runs synchronously after ownership/pinning starts, before any await. */
  commitLayout?: () => void;
};

type RestoreScrollAnchorOptions = {
  root: HTMLElement | null;
  anchor: ScrollAnchorSnapshot;
  tokenIsCurrent?: () => boolean;
  /** Edge loads must not reclaim native motion before passive intent arrives. */
  scrollOffsetAtCapture?: number;
  /** Only idle, synchronous removal of loaded turns can shrink the available scroll range. */
  allowWindowTrimClamp?: boolean;
  /** Returning to a saved pixel is not successful at an unrelated clamped endpoint. */
  requireExact?: boolean;
  minimumMs?: number;
  settleMs?: number;
  timeoutMs?: number;
  /** Optional discrete commit: measure and reconcile synchronously before paint. */
  commitLayout?: () => void;
};

const positionOwners = new WeakMap<object, object>();
function positionRoot(root: HTMLElement | null): object { return root ?? document.scrollingElement ?? document; }
export function cancelReaderPosition(root: HTMLElement | null): void { positionOwners.delete(positionRoot(root)); }
export function readerPositionBusy(root: HTMLElement | null): boolean { return positionOwners.has(positionRoot(root)); }
function claimReaderPosition(root: HTMLElement | null) {
  const key = positionRoot(root), owner = {};
  positionOwners.set(key, owner);
  const element = root ?? document.documentElement;
  if (element?.dataset) element.dataset.readerLastScrollWriter = "navigation";
  return {
    current: () => positionOwners.get(key) === owner,
    release: () => {
      if (positionOwners.get(key) !== owner) return;
      positionOwners.delete(key);
      element?.dispatchEvent?.(new CustomEvent("chat-reader:position-released"));
    },
  };
}

export function resolveActiveBlockDomId(
  root: HTMLElement | null,
  messageId: string,
  readingOffset: number,
): string | null {
  const article = document.getElementById(`message-${messageId}`);
  if (!article) return null;
  const readingLine = (root?.getBoundingClientRect().top ?? 0) + readingOffset;
  const blocks = Array.from(article.querySelectorAll<HTMLElement>("[data-block-index]"));
  let nearest: { id: string; distance: number } | null = null;

  for (const block of blocks) {
    if (!block.id) continue;
    const rect = block.getBoundingClientRect();
    if (rect.top <= readingLine && rect.bottom >= readingLine) return block.id;
    const distance = rect.bottom < readingLine
      ? readingLine - rect.bottom
      : rect.top - readingLine;
    if (!nearest || distance < nearest.distance) nearest = { id: block.id, distance };
  }

  return nearest?.id ?? null;
}

export async function navigateMountedTarget(options: NavigateMountedTargetOptions): Promise<NavigationResult> {
  const owner = claimReaderPosition(options.root);
  const current = () => owner.current() && (options.tokenIsCurrent?.() ?? true);
  let pendingLease: Promise<ReaderBlockLease | null> | null = null;
  try {
    if (options.virtualBlock) {
      pendingLease = acquireReaderBlockLease(options.virtualBlock.messageId, options.virtualBlock.blockIndex, current);
    }
    // Callers can flush the pin and layout change in the same React commit.
    // The click still changes layout if later input cancels only its alignment.
    options.commitLayout?.();
    if (pendingLease) {
      const lease = await pendingLease;
      if (!current()) return { ok: false, targetId: options.targetId, reason: "cancelled" };
      if (!lease) return { ok: false, targetId: options.targetId, reason: "target-not-mounted" };
    }
    return await navigateMountedTargetImpl({ ...options, tokenIsCurrent: current });
  } finally {
    // Hand the final anchor back before releasing its virtual row, also on
    // cancellation or a failed layout callback. Never leave a permanent pin.
    owner.release();
    if (pendingLease) (await pendingLease)?.release();
  }
}

async function navigateMountedTargetImpl({
  root, elementTarget,
  targetId,
  fallbackId,
  tokenIsCurrent = () => true,
  offset = 12,
  alignmentTolerance = 24,
  keepBelowHeader,
  characterOffset,
  endCharacterOffset,
  quote,
  prefix,
  suffix,
  timeoutMs = 6000,
  allowFallback = false,
}: NavigateMountedTargetOptions): Promise<NavigationResult> {
  const target = elementTarget ?? await waitForTarget(targetId, timeoutMs, tokenIsCurrent);
  if (!tokenIsCurrent()) {
    return { ok: false, targetId, reason: "cancelled" };
  }
  if (!target?.isConnected || (root && !root.contains(target))) {
    if (allowFallback && fallbackId) {
      const fallback = document.getElementById(fallbackId);
      if (fallback?.isConnected && (!root || root.contains(fallback))) {
        const fallbackAlignment = await stabilizeTargetAlignment({
          root,
          target: fallback,
          offset,
          alignmentTolerance,
          keepBelowHeader,
          tokenIsCurrent,
          timeoutMs,
        });
        return fallbackAlignment.stable
          ? { ok: true, targetId: fallback.id, fallback: true, reason: "stale-anchor" }
          : { ok: false, targetId: fallback.id, reason: "target-not-aligned" };
      }
    }
    return { ok: false, targetId, reason: "target-not-mounted" };
  }
  // A folded summary keeps real block anchors. An explicit navigation target
  // must reveal its ancestors before measuring; this is not a user scroll.
  revealReaderDisclosures(target);
  // Exact mounted targets can align before every remote image in the message
  // has decoded. Waiting up to five seconds here made ordinary attachment and
  // citation jumps feel stalled; keep a short guard for local targets and a
  // more forgiving window only for the fallback/network path.
  const mediaSettleTimeout = target.id === targetId ? 900 : 1800;
  // An author fragment has a precise mounted target. Do not promote every image in the document to eager loading.
  if (!elementTarget) await settleTargetMedia(target, Math.min(timeoutMs, mediaSettleTimeout), tokenIsCurrent);
  if (!tokenIsCurrent()) {
    return { ok: false, targetId, reason: "cancelled" };
  }
  const resolvedCharacterOffset = target.id === targetId ? characterOffset : undefined;
  const resolvedEndCharacterOffset = target.id === targetId ? endCharacterOffset : undefined;
  const resolvedQuote = target.id === targetId ? quote : null;
  const alignment = await stabilizeTargetAlignment({
    root,
    target,
    offset,
    alignmentTolerance,
    keepBelowHeader,
    characterOffset: resolvedCharacterOffset,
    endCharacterOffset: resolvedEndCharacterOffset,
    quote: resolvedQuote,
    prefix,
    suffix,
    tokenIsCurrent,
    timeoutMs,
  });
  if (!alignment.stable) {
    return {
      ok: false,
      targetId: target.id,
      reason: tokenIsCurrent() ? "target-not-aligned" : "cancelled",
    };
  }
  return {
    ok: true,
    targetId: target.id,
    fallback: alignment.textAnchorMissing,
    reason: alignment.textAnchorMissing ? "stale-anchor" : undefined,
  };
}

async function settleTargetMedia(target: HTMLElement, timeoutMs: number, tokenIsCurrent: () => boolean): Promise<void> {
  const scope = target.closest<HTMLElement>("article[data-message-id]") ?? target;
  const images = Array.from(scope.querySelectorAll<HTMLImageElement>("img"));
  if (images.length === 0) return;
  const pendingImages = images.filter((image) => !(image.complete && image.naturalWidth > 0));
  if (pendingImages.length === 0) return;
  for (const image of pendingImages) image.loading = "eager";
  const deadline = window.performance.now() + timeoutMs;
  await Promise.all(pendingImages.map(async (image) => {
    if (!tokenIsCurrent()) return;
    const remaining = Math.max(0, deadline - window.performance.now());
    if (remaining === 0) return;
    await Promise.race([
      image.decode?.().catch(() => undefined) ?? Promise.resolve(),
      new Promise<void>((resolve) => window.setTimeout(resolve, remaining)),
    ]);
  }));
}

export function captureScrollAnchor(
  root: HTMLElement | null,
  readingLineOffset: number,
  bounds = new Map<HTMLElement, DOMRect>(),
): ScrollAnchorSnapshot | null {
  // A synchronous sample only: never retain rectangles across a scroll/write.
  const measure = (element: HTMLElement) => {
    let rect = bounds.get(element);
    if (!rect) { rect = element.getBoundingClientRect(); bounds.set(element, rect); }
    return rect;
  };
  const rootTop = root ? measure(root).top : 0;
  const readingLine = rootTop + readingLineOffset;
  const scope: ParentNode = root ?? document;
  const articles = Array.from(scope.querySelectorAll<HTMLElement>("article[data-message-id]"));
  const article = articles.find((item) => {
    const rect = measure(item);
    return rect.top <= readingLine && rect.bottom >= readingLine;
  }) ?? articles.find((item) => measure(item).bottom > readingLine) ?? articles.at(-1);
  if (!article) return null;
  const blocks = Array.from(article.querySelectorAll<HTMLElement>("[data-block-index]"));
  const block = blocks.find((item) => {
    const rect = measure(item);
    return rect.top <= readingLine && rect.bottom >= readingLine;
  }) ?? blocks.reduce<HTMLElement | null>((nearest, item) => {
    if (!nearest) return item;
    const itemRect = measure(item);
    const nearestRect = measure(nearest);
    const itemDistance = itemRect.bottom < readingLine
      ? readingLine - itemRect.bottom
      : itemRect.top - readingLine;
    const nearestDistance = nearestRect.bottom < readingLine
      ? readingLine - nearestRect.bottom
      : nearestRect.top - readingLine;
    return itemDistance < nearestDistance ? item : nearest;
  }, null);
  const target = block ?? article;
  if (!target.id) return null;
  return {
    targetId: target.id,
    offset: measure(target).top - rootTop,
    messageId: article.dataset.messageId ?? null,
    messageVersionId: article.dataset.messageVersionId ?? null,
    blockId: target.dataset.blockId ?? null,
    blockIndex: target.dataset.blockIndex ? Number(target.dataset.blockIndex) : null,
  };
}

export async function restoreScrollAnchor({
  root,
  anchor,
  tokenIsCurrent = () => true,
  scrollOffsetAtCapture,
  allowWindowTrimClamp = false,
  requireExact = false,
  minimumMs = 320,
  settleMs = 120,
  timeoutMs = 1500,
  commitLayout,
}: RestoreScrollAnchorOptions): Promise<boolean> {
  const target = document.getElementById(anchor.targetId)
    ?? (anchor.blockId ? document.querySelector<HTMLElement>(`[data-block-id="${anchor.blockId}"]`) : null)
    ?? (anchor.messageId ? document.querySelector<HTMLElement>(`article[data-message-id="${anchor.messageId}"]`) : null);
  const scrollOffset = () => root ? root.scrollTop : window.scrollY;
  let ownedScrollOffset = scrollOffsetAtCapture;
  const scrollIsCurrent = () => ownedScrollOffset === undefined
    || (Number.isFinite(ownedScrollOffset) && scrollOffset() === ownedScrollOffset);
  if (!target?.isConnected || (root && !root.contains(target)) || !tokenIsCurrent() || !scrollIsCurrent()) return false;
  const owner = claimReaderPosition(root);
  const startedAt = window.performance.now();
  let lastChangeAt = startedAt;
  let frame = 0;
  let stopped = false;
  const observedLayout = target.closest<HTMLElement>(".reader-content-inner") ?? target.parentElement;

  return new Promise((resolve, reject) => {
    const cleanup = () => {
      if (stopped) return;
      stopped = true;
      if (frame) window.cancelAnimationFrame(frame);
      observer.disconnect();
      owner.release();
    };
    const finish = (restored: boolean) => {
      cleanup();
      resolve(restored);
    };
    const check = () => {
      frame = 0;
      if (!owner.current() || !tokenIsCurrent() || !target.isConnected || (root && !root.contains(target)) || !scrollIsCurrent()) {
        finish(false);
        return;
      }
      const rootTop = root?.getBoundingClientRect().top ?? 0;
      const rect = target.getBoundingClientRect();
      const delta = rect.top - (rootTop + anchor.offset);
      // A short window may be at its real endpoint after a toolbar resizes.
      // Rewriting the same clamped scrollTop every frame prevents settling.
      // Never relax exact returns or count an obscured/offscreen row as stable.
      const atVisibleEdge = !requireExact && root && Math.abs(delta) > 0.5 &&
        (delta < 0 ? root.scrollTop === 0 : root.scrollTop === root.scrollHeight - root.clientHeight) &&
        rect.bottom > rootTop + (Number.parseFloat(getComputedStyle(root).scrollPaddingTop) || 0) &&
        rect.top < rootTop + root.clientHeight;
      // Native compositor motion can precede the passive wheel/touch token.
      // Check the physical fence again after geometry reads, before writing.
      if (!scrollIsCurrent()) {
        finish(false);
        return;
      }
      if (Math.abs(delta) > 0.5 && !atVisibleEdge) {
        if (root) root.scrollTop += delta;
        else window.scrollBy({ top: delta, behavior: "auto" });
        // Only our own actual (possibly clamped) correction advances this
        // edge fence. Other motion retires it, without inventing user intent.
        if (ownedScrollOffset !== undefined) ownedScrollOffset = scrollOffset();
        lastChangeAt = window.performance.now();
      }
      const now = window.performance.now();
      const exactEnough = () => !requireExact || Math.abs(target.getBoundingClientRect().top - (rootTop + anchor.offset)) <= 1;
      if (now - startedAt >= minimumMs && now - lastChangeAt >= settleMs && exactEnough()) {
        finish(true);
        return;
      }
      if (now - startedAt >= timeoutMs) {
        finish(exactEnough());
        return;
      }
      frame = window.requestAnimationFrame(check);
    };
    const observer = new ResizeObserver(() => {
      lastChangeAt = window.performance.now();
      if (!frame) frame = window.requestAnimationFrame(check);
    });
    if (observedLayout) observer.observe(observedLayout);
    if (commitLayout) {
      try {
        const beforeMax = allowWindowTrimClamp && root && ownedScrollOffset !== undefined
          ? Math.max(0, root.scrollHeight - root.clientHeight) : undefined;
        if (!owner.current() || !tokenIsCurrent() || !scrollIsCurrent()) { finish(false); return; }
        commitLayout();
        if (beforeMax !== undefined && root && ownedScrollOffset !== undefined) {
          // Removing both ends can put the old coordinate outside the entire
          // new scroll range. Layout clamps it even with overflow-anchor:none.
          // Accept only that exact physical boundary during OUR flush, never
          // rebase the fence to arbitrary compositor motion or a later frame.
          const afterMax = Math.max(0, root.scrollHeight - root.clientHeight);
          if (ownedScrollOffset <= beforeMax && ownedScrollOffset > afterMax && root.scrollTop === afterMax) {
            ownedScrollOffset = afterMax;
          }
        }
        check();
      } catch (error) {
        cleanup();
        reject(error);
      }
    } else frame = window.requestAnimationFrame(check);
  });
}

export function estimateCharacterOffsetAtReadingLine(
  root: HTMLElement | null,
  messageId: string,
  blockIndex: number,
  readingLineOffset: number,
): number | undefined {
  const block = document.getElementById(`block-${messageId}-${blockIndex}`);
  if (!block) return undefined;
  const rootTop = root?.getBoundingClientRect().top ?? 0;
  const readingLine = rootTop + readingLineOffset;
  const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
  let total = 0;
  let closest: { offset: number; distance: number } | null = null;
  while (walker.nextNode()) {
    const node = walker.currentNode as Text;
    const text = node.textContent ?? "";
    const length = text.length;
    if (length === 0) continue;
    const range = document.createRange();
    range.setStart(node, 0);
    range.setEnd(node, Math.min(1, length));
    const firstRect = range.getBoundingClientRect();
    range.setStart(node, Math.max(0, length - 1));
    range.setEnd(node, length);
    const lastRect = range.getBoundingClientRect();
    for (const candidate of [
      { offset: total, rect: firstRect },
      { offset: total + length - 1, rect: lastRect },
    ]) {
      if (!candidate.rect.width && !candidate.rect.height) continue;
      const distance = Math.abs(candidate.rect.top - readingLine);
      if (!closest || distance < closest.distance) closest = { offset: candidate.offset, distance };
    }
    total += length;
  }
  return closest?.offset;
}

async function waitForTarget(
  targetId: string,
  timeoutMs: number,
  tokenIsCurrent: () => boolean,
): Promise<HTMLElement | null> {
  const existing = document.getElementById(targetId);
  if (existing) {
    return existing;
  }

  return new Promise((resolve) => {
    let settled = false;
    const finish = (target: HTMLElement | null) => {
      if (settled) return;
      settled = true;
      observer.disconnect();
      window.clearTimeout(timeoutId);
      window.cancelAnimationFrame(frameId);
      resolve(target);
    };
    const check = () => {
      if (!tokenIsCurrent()) {
        finish(null);
        return;
      }
      const target = document.getElementById(targetId);
      if (target) {
        finish(target);
      }
    };
    const observer = new MutationObserver(check);
    observer.observe(document.body, { childList: true, subtree: true });
    const timeoutId = window.setTimeout(() => finish(null), timeoutMs);
    const frameId = window.requestAnimationFrame(check);
  });
}

function scrollToAlignedPosition(root: HTMLElement | null, target: HTMLElement, offset: number, textRect?: DOMRect | null) {
  const targetRect = textRect ?? target.getBoundingClientRect();
  if (root) {
    const rootRect = root.getBoundingClientRect();
    root.scrollTop = Math.max(0, root.scrollTop + targetRect.top - rootRect.top - offset);
    return;
  }
  window.scrollTo({
    top: window.scrollY + targetRect.top - offset,
    behavior: "auto",
  });
}

type TargetAlignmentResult = {
  stable: boolean;
  usedTextAnchor: boolean;
  textAnchorMissing: boolean;
};

function isAligned(root: HTMLElement | null, target: HTMLElement, offset: number, tolerance: number, textRect?: DOMRect | null): boolean {
  const rootTop = root?.getBoundingClientRect().top ?? 0;
  const expectedTop = rootTop + offset;
  const targetRect = textRect ?? target.getBoundingClientRect();
  const delta = targetRect.top - expectedTop;
  if (Math.abs(delta) <= tolerance) return true;

  // A short mounted window cannot always put its first/last anchor on the
  // reading line. Accept only the actual clamped endpoint, with the anchor
  // still visible; a stuck scroll or an offscreen virtual row is not success.
  const scroller = root ?? document.scrollingElement;
  const viewportHeight = root?.clientHeight ?? window.innerHeight;
  if (!scroller || viewportHeight <= 0) return false;
  const scrollTop = root?.scrollTop ?? window.scrollY;
  const maximum = Math.max(0, scroller.scrollHeight - viewportHeight);
  const requested = scrollTop + delta;
  const reachable = Math.min(maximum, Math.max(0, requested));
  if (requested === reachable || Math.abs(scrollTop - reachable) > 1) return false;
  const paddingTop = Math.max(0, Number.parseFloat(getComputedStyle(scroller).scrollPaddingTop) || 0);
  const viewportTop = rootTop + (root?.clientTop ?? 0);
  return targetRect.top >= viewportTop + paddingTop - 1
    && targetRect.top < viewportTop + viewportHeight
    && targetRect.bottom > viewportTop + paddingTop;
}

async function stabilizeTargetAlignment({
  root,
  target,
  offset,
  alignmentTolerance,
  keepBelowHeader,
  characterOffset,
  endCharacterOffset,
  quote,
  prefix,
  suffix,
  tokenIsCurrent,
  timeoutMs,
}: {
  root: HTMLElement | null;
  target: HTMLElement;
  offset: number;
  alignmentTolerance: number;
  keepBelowHeader?: boolean;
  characterOffset?: number;
  endCharacterOffset?: number;
  quote?: string | null;
  prefix?: string | null;
  suffix?: string | null;
  tokenIsCurrent: () => boolean;
  timeoutMs: number;
}): Promise<TargetAlignmentResult> {
  const startedAt = window.performance.now();
  let lastResizeAt = startedAt;
  let alignedSince: number | null = null;
  let alignedFrames = 0;
  let usedTextAnchor = false;
  const wantsTextAnchor = Boolean(characterOffset !== undefined || quote);
  const observedLayout = target.closest<HTMLElement>(".reader-content-inner") ?? target.parentElement;
  const observer = new ResizeObserver(() => {
    lastResizeAt = window.performance.now();
    alignedSince = null;
    alignedFrames = 0;
  });
  if (observedLayout) observer.observe(observedLayout);

  return new Promise((resolve) => {
    let frame = 0;
    let finished = false;
    const finish = (result: TargetAlignmentResult) => {
      if (finished) return;
      finished = true;
      if (frame) window.cancelAnimationFrame(frame);
      observer.disconnect();
      resolve(result);
    };
    const check = () => {
      frame = 0;
      const now = window.performance.now();
      if (!tokenIsCurrent()) {
        finish({ stable: false, usedTextAnchor, textAnchorMissing: wantsTextAnchor && !usedTextAnchor });
        return;
      }
      if (!target.isConnected || (root && !root.contains(target))) {
        finish({ stable: false, usedTextAnchor, textAnchorMissing: wantsTextAnchor && !usedTextAnchor });
        return;
      }

      const textRect = textAnchorRect(target, { characterOffset, endCharacterOffset, quote, prefix, suffix });
      if (textRect) usedTextAnchor = true;
      const alignmentRect = textRect ?? undefined;
      const targetRect = target.getBoundingClientRect();
      const measured = Number.isFinite(targetRect.height) && targetRect.height > 0 &&
        (!wantsTextAnchor || !textRect || Boolean(textRect.width || textRect.height));
      const header = keepBelowHeader && root ? Number.parseFloat(getComputedStyle(root).scrollPaddingTop) || 0 : 0;
      // Padding is the visible boundary, not an extra tolerance-sized margin.
      // Check it separately so a growing toolbar cannot cover an otherwise
      // in-tolerance hit. Round upward for fractional CSS pixels.
      const readingOffset = header > 0 ? Math.max(offset, Math.ceil(header)) : offset;
      const clearsHeader = !header || !root || (header < root.clientHeight &&
        (alignmentRect ?? targetRect).top >= root.getBoundingClientRect().top + header - 0.5);
      const aligned = measured && clearsHeader &&
        isAligned(root, target, readingOffset, alignmentTolerance, alignmentRect);
      if (aligned) {
        if (alignedSince === null) alignedSince = now;
        alignedFrames += 1;
        // Alignment (the caller's reading-line tolerance or a visible endpoint)
        // must hold for three consecutive frames and at least 240ms. The
        // latter filters out the first frame before virtual rows/images
        // finish changing their geometry.
        if (alignedFrames >= 3 && now - alignedSince >= 240 && now - lastResizeAt >= 240) {
          finish({ stable: true, usedTextAnchor, textAnchorMissing: wantsTextAnchor && !usedTextAnchor });
          return;
        }
      } else {
        alignedSince = null;
        alignedFrames = 0;
        if (measured) {
          scrollToAlignedPosition(root, target, readingOffset, alignmentRect);
        }
      }

      if (now - startedAt >= timeoutMs) {
        finish({ stable: false, usedTextAnchor, textAnchorMissing: wantsTextAnchor && !usedTextAnchor });
        return;
      }
      frame = window.requestAnimationFrame(check);
    };
    frame = window.requestAnimationFrame(check);
  });
}

function textAnchorRect(target: HTMLElement, options: { characterOffset?: number; endCharacterOffset?: number; quote?: string | null; prefix?: string | null; suffix?: string | null }): DOMRect | null {
  const range = resolveTextAnchorRange(target, {
    quote: options.quote,
    prefix: options.prefix,
    suffix: options.suffix,
    startOffset: options.characterOffset,
    endOffset: options.endCharacterOffset,
  });
  if (!range) return null;
  // A block anchor may contain several disclosures. Reveal only those owning
  // the actual quote/offset range, not every folded card in the whole block.
  revealReaderDisclosures(range.startContainer);
  revealReaderDisclosures(range.endContainer);
  return firstVisibleRangeRect(range);
}

function revealReaderDisclosures(node: Node | null | undefined): void {
  const selector = "details.reader-thinking, details.reader-rich-callout, details.reader-rich-details";
  const element = node && "closest" in node ? node as Element : node?.parentElement;
  let disclosure = element?.closest<HTMLDetailsElement>(selector);
  while (disclosure) {
    if (!disclosure.open) disclosure.open = true;
    disclosure = disclosure.parentElement?.closest<HTMLDetailsElement>(selector) ?? null;
  }
}
