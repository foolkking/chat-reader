"use client";

import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { defaultRangeExtractor, elementScroll, observeElementOffset, observeWindowOffset, useVirtualizer, useWindowVirtualizer, windowScroll } from "@tanstack/react-virtual";
import { imageFlowHeight, imageTargetSize } from "../../lib/image-display";
import type { MessageListItem, RenderBlockRead } from "../../lib/types";
import { BlockRenderer } from "./block-renderer";
import { registerMessageFragments } from "./markdown-fragment";
import { markdownHeadingLabel, extractMarkdownTaskItems, MarkdownRenderer, ThinkingDisclosure, type MarkdownTaskItem } from "./markdown-renderer";
import { useTranslations } from "../../components/preferences-provider";
import { notifyReaderWindowLayoutChanged, READER_WINDOW_LAYOUT_EVENT, registerVirtualMessage, revealReaderBlock, type ReaderBlockLease } from "./block-virtualization";
import { registerRenderedBlock } from "./rendered-block-registry";
import type { AttachmentViewerItem } from "../attachments/attachment-viewer";
import { embeddedAttachment } from "../attachments/attachment-block";
import { AttachmentInlineGroup, type AttachmentInlineGroupItem } from "../attachments/attachment-inline-layout";
import {
  DEFAULT_READER_BLOCK_LAYOUT_METRICS,
  estimateReaderBlockSize,
  readReaderBlockLayoutMetrics,
  readerBlockLayoutSignature,
  type ReaderBlockLayoutMetrics,
} from "./reader-block-layout";
import { inspectReaderViewportCoverage, inspectReaderViewportUnion, type ReaderVirtualItemGeometry } from "./reader-virtual-geometry";
import { extractChatGptBareBracketMath, isChatGptBareBracketMath, normalizeChatGptMathBody } from "../rich-markdown/remark-ai-math-compatibility";
import { detectChatGptRichText, withChatGptRichTextProfile } from "../rich-markdown/chatgpt-rich-text-compatibility";
import { findLeadingThinkingBlocks } from "./thinking-summary";
import { observeReadingViewport, reconcileReadingViewport } from "./reading-viewport";
import { VirtualImageLaneWidth } from "../attachments/image-presentation";
import { resolveAttachmentCapability } from "../attachments/preview-adapter-registry";
import { hasReaderMath, virtualizeReaderBlocks } from "./reader-render-policy";

export function AssistantMessageRenderer({
  message,
  blocks,
  highlightTargetId,
  scrollRootMode = "element",
  pendingTaskKeys,
  taskCheckedOverrides,
  onTaskToggle,
}: {
  message: MessageListItem;
  blocks: RenderBlockRead[];
  highlightTargetId?: string | null;
  scrollRootMode?: "element" | "window";
  pendingTaskKeys?: ReadonlySet<string>;
  taskCheckedOverrides?: ReadonlyMap<string, boolean>;
  onTaskToggle?: (taskKey: string, checked: boolean) => void;
}) {
  const t = useTranslations();
  const isAssistant = message.role === "assistant";
  const currentText = message.current_version?.display_text ?? message.current_version?.plain_text ?? "";
  const richTextProfile = useMemo(() => detectChatGptRichText(currentText), [currentText]);
  const allTasks = useMemo(() => extractMarkdownTaskItems(currentText), [currentText]);
  const tasksByBlock = useMemo(
    () => assignTasksToBlocks(blocks, allTasks, taskCheckedOverrides),
    [allTasks, blocks, taskCheckedOverrides],
  );

  const leadingThinking = useMemo(() => isAssistant ? findLeadingThinkingBlocks(blocks) : null, [blocks, isAssistant]);
  const thinkingBlocks = useMemo(
    () => withChatGptRichTextProfile(leadingThinking?.summaryBlocks ?? [], richTextProfile),
    [leadingThinking, richTextProfile],
  );
  const visibleBlocks = useMemo(() => leadingThinking
    ? [...(leadingThinking.remainder ? [leadingThinking.remainder] : []), ...blocks.slice(leadingThinking.endIndex + 1)]
    : blocks, [blocks, leadingThinking]);
  // Keep this projection outside the hook list. A message can transition from
  // an empty block window to hydrated blocks without changing hook order.
  const semanticBlocks = useMemo(
    () => withChatGptRichTextProfile(resolveCrossBlockFootnotes(resolveCrossBlockBareBracketMath(visibleBlocks, currentText)), richTextProfile),
    [currentText, richTextProfile, visibleBlocks],
  );
  const displayUnits = useMemo(() => groupAttachmentBlocks(semanticBlocks), [semanticBlocks]);
  const hasMath = useMemo(() => hasReaderMath(semanticBlocks), [semanticBlocks]);
  const shouldVirtualize = virtualizeReaderBlocks(message.block_count, message.char_count, displayUnits.length, hasMath);
  const flowRef = useRef<HTMLDivElement | null>(null);
  useLayoutEffect(() => {
    if (flowRef.current) return observeReadingViewport(flowRef.current);
  }, [message.id, message.current_version?.id, blocks.length === 0]);

  useEffect(()=>{if(flowRef.current&&semanticBlocks.length)return registerMessageFragments(flowRef.current,message.id,semanticBlocks,markdownHeadingLabel);},[message.id,semanticBlocks]);

  if (blocks.length === 0) {
    return currentText.trim() ? (
      <div ref={flowRef}><CopyableMarkdownBlock messageId={message.id} blockIndex={0} markdown={currentText}>
        <MarkdownRenderer text={currentText} isAssistant={isAssistant} taskItems={applyTaskOverrides(allTasks, taskCheckedOverrides)} pendingTaskKeys={pendingTaskKeys} onTaskToggle={onTaskToggle} scopeId={message.current_version?.id ?? message.id} />
      </CopyableMarkdownBlock></div>
    ) : (
      <p className="text-sm text-secondary">{t("noDisplayableContent")}</p>
    );
  }

  return (
    <div key={`${message.id}:${message.current_version?.id}`} ref={flowRef} className="reader-block-flow break-words">
      {leadingThinking ? (
        <div className="reader-block-slot">
          <ThinkingDisclosure label={leadingThinking.label} text={leadingThinking.text} richTextProfile={richTextProfile ?? undefined}>
            <div className="reader-thinking-content reader-block-flow text-[0.875em]">
              {thinkingBlocks.map((block, index) => leadingThinking.remainder && index === leadingThinking.endIndex
                ? <CopyableMarkdownBlock key={block.block_index} messageId={message.id} blockIndex={block.block_index} markdown={block.plain_text ?? ""}><MarkdownRenderer text={block.plain_text ?? ""} isAssistant={false} richTextProfile={richTextProfile ?? undefined} /></CopyableMarkdownBlock>
                : <BlockElement key={block.block_index} messageId={message.id} block={block} isAssistant={false} highlightTargetId={highlightTargetId} />)}
            </div>
          </ThinkingDisclosure>
        </div>
      ) : null}
      {shouldVirtualize ? (
        <div className="reader-block-slot" style={leadingThinking ? slotGapStyle(blockGapVariable(null, semanticBlocks[0])) : undefined}>
          {scrollRootMode === "window" ? (
            <WindowVirtualizedBlocks hasMath={hasMath} messageId={message.id} blocks={semanticBlocks} isAssistant={isAssistant} highlightTargetId={highlightTargetId} tasksByBlock={tasksByBlock} pendingTaskKeys={pendingTaskKeys} onTaskToggle={onTaskToggle} />
          ) : (
            <ElementVirtualizedBlocks hasMath={hasMath} messageId={message.id} blocks={semanticBlocks} isAssistant={isAssistant} highlightTargetId={highlightTargetId} tasksByBlock={tasksByBlock} pendingTaskKeys={pendingTaskKeys} onTaskToggle={onTaskToggle} />
          )}
        </div>
      ) : displayUnits.map((unit, index) => {
        const previousBlock = index > 0 ? displayUnits[index - 1].blocks.at(-1) ?? null : null;
        const firstBlock = unit.blocks[0];
        if (!firstBlock) return null;
        if (unit.kind === "attachment-group") {
          return (
            <AttachmentBlockGroup
              key={`attachment-group-${firstBlock.id ?? firstBlock.block_index}`}
              messageId={message.id}
              blocks={unit.blocks}
              previousBlock={previousBlock}
              hasLeadingContent={Boolean(leadingThinking) || index > 0}
            />
          );
        }
        return (
          <BlockSlot
            key={firstBlock.id ?? `${message.id}-${index}`}
            messageId={message.id}
            block={firstBlock}
            previousBlock={previousBlock}
            hasLeadingContent={Boolean(leadingThinking) || index > 0}
            isAssistant={isAssistant}
            highlightTargetId={highlightTargetId}
            taskItems={tasksByBlock.get(firstBlock.block_index)}
            pendingTaskKeys={pendingTaskKeys}
            onTaskToggle={onTaskToggle}
          />
        );
      })}
      {visibleBlocks.length === 0 ? null : null}
    </div>
  );
}

type DisplayUnit = {
  kind: "block" | "attachment-group";
  blocks: RenderBlockRead[];
};

function resolveCrossBlockBareBracketMath(blocks: RenderBlockRead[], source: string): RenderBlockRead[] {
  const resolved = blocks.slice();
  const sourceCandidates = extractChatGptBareBracketMath(source);
  let candidateIndex = 0;
  for (let start = 0; start < resolved.length; start += 1) {
    const first = resolved[start];
    if (first.block_type !== "paragraph" || !/^\s*\/?\[\s*(?:\r?\n|$)/.test(readBlockText(first))) continue;

    const parts = [readBlockText(first)];
    let end = start;
    while (end + 1 < resolved.length && end - start < 64) {
      if (/(?:^|\r?\n)\s*\]\/?\s*$/.test(parts[parts.length - 1])) break;
      const next = resolved[end + 1];
      if (next.block_type !== "paragraph" && next.block_type !== "heading") break;
      end += 1;
      parts.push(readBlockText(next));
    }
    const markdown = parts.join("\n\n");
    if (!isChatGptBareBracketMath(markdown)) continue;
    const sourceBody = sourceCandidates[candidateIndex]
      ?? normalizeChatGptMathBody(markdown.replace(/^\s*\/?\[\s*/, "").replace(/\s*\]\/?\s*$/, ""));
    candidateIndex += 1;
    const semanticMarkdown = `[\n${sourceBody}\n]`;

    resolved[start] = { ...first, plain_text: semanticMarkdown, data: { ...first.data, text: semanticMarkdown } };
    for (let index = start + 1; index <= end; index += 1) {
      resolved[index] = { ...resolved[index], plain_text: "", data: { ...resolved[index].data, text: "" } };
    }
    start = end;
  }
  return resolved;
}

function resolveCrossBlockFootnotes(blocks: RenderBlockRead[]): RenderBlockRead[] {
  const definitions = new Map<string, { blockIndex: number; markdown: string }>();
  for (let index = 0; index < blocks.length; index += 1) {
    const block = blocks[index];
    if (block.block_type !== "paragraph") continue;
    const markdown = readBlockText(block);
    const match = markdown.match(/^\s*\[\^([^\]]+)\]:\s+[\s\S]+$/);
    if (match) definitions.set(match[1].toLowerCase(), { blockIndex: index, markdown });
  }
  if (!definitions.size) return blocks;

  // Every reference must be parsed as a footnote, including a second paragraph
  // far from the first. Render exactly one body; other blocks point to its owner.
  const additions = new Map<number, {markdown:string;label:string;owner:number}[]>();
  const consumedDefinitions = new Set<number>();
  const definitionRows = new Set([...definitions.values()].map(d=>d.blockIndex));
  const primary=new Map<string,number>();
  blocks.forEach((block,index)=>{
    if(block.block_type!=="paragraph"||definitionRows.has(index))return;
    const labels=new Set(Array.from(readBlockText(block).matchAll(/(?<!\\)\[\^([^\]]+)\]/g),m=>m[1].toLowerCase()));
    for(const label of labels){const d=definitions.get(label);if(!d)continue;
      const owner=primary.get(label)??block.block_index;primary.set(label,owner);
      const notes=additions.get(index)??[];notes.push({markdown:d.markdown,label,owner});additions.set(index,notes);consumedDefinitions.add(d.blockIndex);
    }
  });
  if (!additions.size) return blocks;
  return blocks.map((block, index) => {
    if (consumedDefinitions.has(index)) {
      return { ...block, plain_text: "", data: { ...block.data, text: "" } };
    }
    const appended = additions.get(index);
    if (!appended?.length) return block;
    const text = readBlockText(block);
    const markdown = `${text}\n\n${appended.map(n=>n.markdown).join("\n\n")}`;
    return { ...block, plain_text: markdown, data: { ...block.data, text: markdown, readerNoteAliases: Object.fromEntries(appended.filter(n=>n.owner!==block.block_index).map(n=>[n.label,n.owner])), readerPrimaryNotes: appended.filter(n=>n.owner===block.block_index).map(n=>n.label) } };
  });
}


function groupAttachmentBlocks(blocks: RenderBlockRead[]): DisplayUnit[] {
  const units: DisplayUnit[] = [];
  for (let index = 0; index < blocks.length;) {
    const block = blocks[index];
    const isAttachment = block.block_type === "image" || block.block_type === "attachment";
    if (!isAttachment) {
      units.push({ kind: "block", blocks: [block] });
      index += 1;
      continue;
    }
    const grouped: RenderBlockRead[] = [];
    const imageRun = isImageAttachment(block);
    while (index < blocks.length && (blocks[index].block_type === "image" || blocks[index].block_type === "attachment")
      && isImageAttachment(blocks[index]) === imageRun) {
      grouped.push(blocks[index]);
      index += 1;
    }
    // A single attachment is still a one-item group: the group, never the
    // renderer, owns centring and track width.
    units.push({ kind: "attachment-group", blocks: grouped });
  }
  return units;
}

function isImageAttachment(block: RenderBlockRead): boolean {
  if (block.block_type === "image") return true;
  const attachment = embeddedAttachment(block.data.attachment, String(block.data.attachmentId ?? ""));
  return Boolean(attachment && resolveAttachmentCapability(attachment).viewerKind === "image");
}

function AttachmentBlockGroup({
  messageId,
  blocks,
  previousBlock,
  hasLeadingContent,
}: {
  messageId: string;
  blocks: RenderBlockRead[];
  previousBlock: RenderBlockRead | null;
  hasLeadingContent: boolean;
}) {
  const items = useMemo(() => blocks.map((block) => attachmentInlineItem(messageId, block)), [blocks, messageId]);
  return (
    <div
      className="reader-block-slot"
      data-testid="attachment-group"
      data-attachment-group="semantic"
      style={hasLeadingContent ? slotGapStyle(blockGapVariable(previousBlock, blocks[0] ?? null)) : undefined}
    >
      <AttachmentInlineGroup items={items} />
    </div>
  );
}

function estimateDisplayUnit(unit: DisplayUnit | undefined, metrics: ReaderBlockLayoutMetrics): number {
  if (!unit) return metrics.lineHeight * 3.5;
  if (unit.kind !== "attachment-group") return estimateReaderBlockSize(unit.blocks[0], metrics, unit.blocks[0]?.plain_text ?? "");
  if (unit.blocks.every(isImageAttachment)) {
    return imageFlowHeight(unit.blocks.map(block => {
      const attachment = embeddedAttachment(block.data.attachment, String(block.data.attachmentId ?? ""));
      const size = imageTargetSize(attachment?.metadata, attachment?.asset_object?.sha256);
      return size ? { ...size, caption: Boolean(block.data.caption && block.data.caption !== attachment?.display_name) } : undefined;
    }), metrics.contentWidth, typeof window === "undefined" ? 900 : window.innerHeight);
  }
  return unit.blocks.reduce((height, block) => height + estimateReaderBlockSize(block, metrics), 0);
}

function readerBlockRange(
  range: Parameters<typeof defaultRangeExtractor>[0],
  navigation: ReadonlySet<number>,
  selection: ReadonlySet<number>,
) {
  // Every mounted message sees the same scroll event, including offscreen
  // neighbours. Only expand beyond the base eight for a dense visible range.
  const visible = range.endIndex - range.startIndex + 1;
  const overscan = Math.min(range.overscan, Math.max(8, visible));
  const indexes = defaultRangeExtractor({ ...range, overscan });
  if (!navigation.size && !selection.size) return indexes;
  return [...new Set([...indexes, ...navigation, ...selection])].sort((a, b) => a - b);
}

function useVirtualBlockOptions(
  messageId: string,
  units: DisplayUnit[],
  metrics: ReaderBlockLayoutMetrics,
  navigation: ReadonlySet<number>,
  selection: ReadonlySet<number>,
) {
  // TanStack invalidates every measurement when the key function changes.
  // Keep it stable across scroll renders. Resizing a mounted row may still
  // request estimates for the entire suffix, so reuse text measurements.
  const layout = useMemo(() => {
    const heights: number[] = [];
    return {
      getItemKey: (index: number) => units[index]?.blocks[0]?.id ?? `${messageId}-${index}`,
      estimateSize: (index: number) => {
        const unit = units[index];
        if (unit?.kind !== "block") return estimateDisplayUnit(unit, metrics);
        return heights[index] ??= estimateDisplayUnit(unit, metrics);
      },
    };
  }, [messageId, units, metrics]);
  const rangeExtractor = useCallback((range: Parameters<typeof defaultRangeExtractor>[0]) =>
    readerBlockRange(range, navigation, selection), [navigation, selection]);
  return { ...layout, rangeExtractor };
}

function ElementVirtualizedBlocks({ messageId, blocks, isAssistant, highlightTargetId, tasksByBlock, pendingTaskKeys, onTaskToggle, hasMath }: VirtualizedBlocksProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [scrollMargin, setScrollMargin] = useState(0);
  const [layoutMetrics, setLayoutMetrics] = useState<ReaderBlockLayoutMetrics>(DEFAULT_READER_BLOCK_LAYOUT_METRICS);
  const [pinnedVirtualIndexes, setPinnedVirtualIndexes] = useState<Set<number>>(() => new Set());
  const [selectionPinnedIndexes, setSelectionPinnedIndexes] = useState<Set<number>>(() => new Set());
  const overscan = useAdaptiveReaderOverscan(containerRef, "element", hasMath);
  const units = useMemo(() => groupAttachmentBlocks(blocks), [blocks]);
  const indexByBlock = useMemo(() => new Map(units.flatMap((unit, index) => unit.blocks.map(block => [block.block_index, index] as const))), [units]);
  const options = useVirtualBlockOptions(messageId, units, layoutMetrics, pinnedVirtualIndexes, selectionPinnedIndexes);
  const virtualizer = useVirtualizer({
    ...options,
    count: units.length,
    getScrollElement: () => containerRef.current?.closest<HTMLElement>('[data-reader-scroll-root="true"]') ?? null,
    // Each message borrows the same physical reader. TanStack attaches its
    // offset listener, then writes its cached offset (initially zero). A list
    // appended halfway through a fling must adopt the reader's position, not
    // initialize it. The container ref isn't available during the first render.
    observeElementOffset: (instance, notify) => {
      if (instance.scrollElement) notify(instance.scrollElement.scrollTop, false);
      return observeElementOffset(instance, notify);
    },
    scrollToFn: (offset, options, instance) => {
      // Even a same-position scrollTo can stop native touch momentum.
      if (instance.scrollElement?.scrollTop !== offset + (options.adjustments ?? 0)) elementScroll(offset, options, instance);
    },
    measureElement: (element) => element?.getBoundingClientRect().height ?? 0,
    overscan,
    scrollMargin,
    useAnimationFrameWithResizeObserver: true,
  });

  virtualizer.shouldAdjustScrollPositionOnItemSizeChange = (item, _delta, instance) => {
    const root = containerRef.current?.closest<HTMLElement>('[data-reader-scroll-root="true"]');
    if ((root ?? document.documentElement).dataset.readerGeometryOwner === "viewport") return false;
    if (root?.dataset.navigationStage?.startsWith("aligning:")) return false;
    if (root?.dataset.readerLayoutCompensating === "true") return false;
    if (root?.dataset.readerSurfaceCompensating === "true") return false;
    if (root?.dataset.readerGeometryCompensating === "true") return false;

    return shouldAdjustMeasuredRow(item, instance);
  };
  const measureRow = useReaderVirtualRowMeasurement(virtualizer);

  useVirtualLayoutMeasurements(
    containerRef,
    messageId,
    "element",
    layoutMetrics,
    setScrollMargin,
    setLayoutMetrics,
    virtualizer.measure,
    measureRow,
  );
  useVirtualMessageRegistration(messageId, indexByBlock, setPinnedVirtualIndexes);
  useSelectionBlockPinning(containerRef, blocks, indexByBlock, setSelectionPinnedIndexes);
  const virtualItems = virtualizer.getVirtualItems();
  const virtualFlow = buildVirtualFlow(virtualItems, scrollMargin, virtualizer.getTotalSize());
  useLayoutEffect(() => {
    // A measured row can move the witness while a trailing spacer keeps the
    // observed outer height unchanged. Reconcile this commit before paint,
    // not in the next scroll RAF after the displacement was already visible.
    if (containerRef.current) reconcileReadingViewport(containerRef.current);
  }, [virtualItems, scrollMargin]);
  useVisibleVirtualGapRecovery(
    containerRef,
    virtualItems,
    "element",
    scrollMargin,
    setScrollMargin,
    measureRow,
  );
  useLayoutEffect(() => {
    if (virtualItems.length > 0 || blocks.length === 0) return;
    const frame = window.requestAnimationFrame(() => virtualizer.measure());
    return () => window.cancelAnimationFrame(frame);
  }, [blocks.length, virtualItems.length, virtualizer]);

  return (
    <div
      ref={containerRef}
      data-virtualized-block-list="true"
      data-virtualized-block-count={blocks.length}
      className="relative w-full"
    >
      <VirtualImageLaneWidth.Provider value={layoutMetrics.contentWidth}>
      {groupVirtualFlowRows(virtualFlow.rows, hasMath, units.length).map(group => <div key={group.key} data-reader-virtual-chunk>
      {group.slots.map((row, slot) => {
        if (!row) return <div key={slot} data-reader-virtual-slot />;
        const { item, gapBefore } = row;
        const unit = units[item.index];
        const block = unit?.blocks[0];
        if (!block) return null;
        return (
          <div key={hasMath ? slot : String(item.key)} data-reader-virtual-slot>
            {gapBefore > 0 ? <div data-reader-virtual-spacer="true" aria-hidden="true" style={{ height: `${gapBefore}px` }} /> : null}
            <VirtualBlockRow itemIndex={item.index} measureElement={measureRow} gapAfter={units[item.index + 1] ? blockGapVariable(unit.blocks.at(-1) ?? null, units[item.index + 1]?.blocks[0] ?? null) : null}>
              {unit.kind === "attachment-group" ? <AttachmentBlockGroup messageId={messageId} blocks={unit.blocks} previousBlock={null} hasLeadingContent={false} /> : <BlockSlot messageId={messageId} block={block} previousBlock={null} hasLeadingContent={false} isAssistant={isAssistant} highlightTargetId={highlightTargetId} taskItems={tasksByBlock.get(block.block_index)} pendingTaskKeys={pendingTaskKeys} onTaskToggle={onTaskToggle} />}
            </VirtualBlockRow>
          </div>
        );
      })}</div>)}
      </VirtualImageLaneWidth.Provider>
      {virtualFlow.gapAfter > 0 ? <div data-reader-virtual-spacer="true" aria-hidden="true" style={{ height: `${virtualFlow.gapAfter}px` }} /> : null}
      {virtualItems.length === 0 && blocks.length > 0 ? <div data-virtual-gap-recovery="true" className="flex min-h-[12rem] items-center justify-center px-6 py-12 text-sm text-secondary" role="status" aria-live="polite">正在恢复内容…</div> : null}
    </div>
  );
}

function WindowVirtualizedBlocks({ messageId, blocks, isAssistant, highlightTargetId, tasksByBlock, pendingTaskKeys, onTaskToggle, hasMath }: VirtualizedBlocksProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [scrollMargin, setScrollMargin] = useState(0);
  const [layoutMetrics, setLayoutMetrics] = useState<ReaderBlockLayoutMetrics>(DEFAULT_READER_BLOCK_LAYOUT_METRICS);
  const [pinnedVirtualIndexes, setPinnedVirtualIndexes] = useState<Set<number>>(() => new Set());
  const [selectionPinnedIndexes, setSelectionPinnedIndexes] = useState<Set<number>>(() => new Set());
  const overscan = useAdaptiveReaderOverscan(containerRef, "window", hasMath);
  const units = useMemo(() => groupAttachmentBlocks(blocks), [blocks]);
  const indexByBlock = useMemo(() => new Map(units.flatMap((unit, index) => unit.blocks.map(block => [block.block_index, index] as const))), [units]);
  const options = useVirtualBlockOptions(messageId, units, layoutMetrics, pinnedVirtualIndexes, selectionPinnedIndexes);
  const virtualizer = useWindowVirtualizer({
    ...options,
    observeElementOffset: (instance, notify) => {
      if (instance.scrollElement) notify(instance.scrollElement.scrollY, false);
      return observeWindowOffset(instance, notify);
    },
    scrollToFn: (offset, options, instance) => {
      if (instance.scrollElement?.scrollY !== offset + (options.adjustments ?? 0)) windowScroll(offset, options, instance);
    },
    count: units.length,
    measureElement: (element) => element?.getBoundingClientRect().height ?? 0,
    overscan,
    scrollMargin,
    useAnimationFrameWithResizeObserver: true,
  });

  virtualizer.shouldAdjustScrollPositionOnItemSizeChange = (item, _delta, instance) => {
    const root = containerRef.current?.closest<HTMLElement>('[data-reader-scroll-root="true"]');
    if ((root ?? document.documentElement).dataset.readerGeometryOwner === "viewport") return false;
    if (root?.dataset.navigationStage?.startsWith("aligning:")) return false;
    if (root?.dataset.readerLayoutCompensating === "true") return false;
    if (root?.dataset.readerSurfaceCompensating === "true") return false;
    if (root?.dataset.readerGeometryCompensating === "true") return false;
    return shouldAdjustMeasuredRow(item, instance);
  };
  const measureRow = useReaderVirtualRowMeasurement(virtualizer);

  useVirtualLayoutMeasurements(
    containerRef,
    messageId,
    "window",
    layoutMetrics,
    setScrollMargin,
    setLayoutMetrics,
    virtualizer.measure,
    measureRow,
  );
  useVirtualMessageRegistration(messageId, indexByBlock, setPinnedVirtualIndexes);
  useSelectionBlockPinning(containerRef, blocks, indexByBlock, setSelectionPinnedIndexes);
  const virtualItems = virtualizer.getVirtualItems();
  const virtualFlow = buildVirtualFlow(virtualItems, scrollMargin, virtualizer.getTotalSize());
  useLayoutEffect(() => {
    if (containerRef.current) reconcileReadingViewport(containerRef.current);
  }, [virtualItems, scrollMargin]);
  useVisibleVirtualGapRecovery(
    containerRef,
    virtualItems,
    "window",
    scrollMargin,
    setScrollMargin,
    measureRow,
  );
  useLayoutEffect(() => {
    if (virtualItems.length > 0 || blocks.length === 0) return;
    const frame = window.requestAnimationFrame(() => virtualizer.measure());
    return () => window.cancelAnimationFrame(frame);
  }, [blocks.length, virtualItems.length, virtualizer]);

  return (
    <div
      ref={containerRef}
      data-virtualized-block-list="true"
      data-virtualized-block-count={blocks.length}
      className="relative w-full"
    >
      <VirtualImageLaneWidth.Provider value={layoutMetrics.contentWidth}>
      {groupVirtualFlowRows(virtualFlow.rows, hasMath, units.length).map(group => <div key={group.key} data-reader-virtual-chunk>
      {group.slots.map((row, slot) => {
        if (!row) return <div key={slot} data-reader-virtual-slot />;
        const { item, gapBefore } = row;
        const unit = units[item.index];
        const block = unit?.blocks[0];
        if (!block) return null;
        return (
          <div key={hasMath ? slot : String(item.key)} data-reader-virtual-slot>
            {gapBefore > 0 ? <div data-reader-virtual-spacer="true" aria-hidden="true" style={{ height: `${gapBefore}px` }} /> : null}
            <VirtualBlockRow itemIndex={item.index} measureElement={measureRow} gapAfter={units[item.index + 1] ? blockGapVariable(unit.blocks.at(-1) ?? null, units[item.index + 1]?.blocks[0] ?? null) : null}>
              {unit.kind === "attachment-group" ? <AttachmentBlockGroup messageId={messageId} blocks={unit.blocks} previousBlock={null} hasLeadingContent={false} /> : <BlockSlot messageId={messageId} block={block} previousBlock={null} hasLeadingContent={false} isAssistant={isAssistant} highlightTargetId={highlightTargetId} taskItems={tasksByBlock.get(block.block_index)} pendingTaskKeys={pendingTaskKeys} onTaskToggle={onTaskToggle} />}
            </VirtualBlockRow>
          </div>
        );
      })}</div>)}
      </VirtualImageLaneWidth.Provider>
      {virtualFlow.gapAfter > 0 ? <div data-reader-virtual-spacer="true" aria-hidden="true" style={{ height: `${virtualFlow.gapAfter}px` }} /> : null}
      {virtualItems.length === 0 && blocks.length > 0 ? <div data-virtual-gap-recovery="true" className="flex min-h-[12rem] items-center justify-center px-6 py-12 text-sm text-secondary" role="status" aria-live="polite">正在恢复内容…</div> : null}
    </div>
  );
}

type VirtualizedBlocksProps = {
  hasMath: boolean;
  messageId: string;
  blocks: RenderBlockRead[];
  isAssistant: boolean;
  highlightTargetId?: string | null;
  tasksByBlock: Map<number, MarkdownTaskItem[]>;
  pendingTaskKeys?: ReadonlySet<string>;
  onTaskToggle?: (taskKey: string, checked: boolean) => void;
};

/**
 * A Reader window merge can mount or remeasure content before this message.
 * That changes the message's absolute offset without changing its own width or
 * height, so a cached TanStack `scrollMargin` can point at a completely wrong
 * block range after a large scrollbar-thumb jump. The message shell remains in
 * the viewport while every rendered virtual row is placed far above or below
 * it, which looks like an indefinitely blank Reader.
 *
 * Keep the normal wheel path measurement-free. When a virtual range changes,
 * reconcile the message's absolute offset against the real scroll root rather
 * than waiting for a pointer-down or a mounted row to become fully invisible.
 * This covers partial blank bands as well as the all-rows-outside-viewport case
 * without clearing measured row heights or writing scrollTop.
 */
function useVisibleVirtualGapRecovery(
  containerRef: React.RefObject<HTMLDivElement | null>,
  virtualItems: VirtualFlowItem[],
  mode: "element" | "window",
  scrollMargin: number,
  setScrollMargin: React.Dispatch<React.SetStateAction<number>>,
  measureElement: (element: Element | null) => void,
) {
  const firstIndex = virtualItems[0]?.index ?? -1;
  const lastIndex = virtualItems.at(-1)?.index ?? -1;
  const lastRecoveryRef = useRef<{ signature: string; at: number } | null>(null);

  useLayoutEffect(() => {
    const container = containerRef.current;
    const root = container?.closest<HTMLElement>('[data-reader-scroll-root="true"]');
    if (!container) return;

    const rootRect = root?.getBoundingClientRect();
    const containerRect = container.getBoundingClientRect();
    const viewportTop = mode === "window" ? 0 : rootRect?.top ?? 0;
    const viewportBottom = mode === "window" ? window.innerHeight : rootRect?.bottom ?? 0;
    if (containerRect.bottom <= viewportTop || containerRect.top >= viewportBottom) return;

    const actualScrollMargin = mode === "window"
      ? containerRect.top + window.scrollY
      : root
        ? root.scrollTop + containerRect.top - (rootRect?.top ?? 0)
        : Number.NaN;
    if (!Number.isFinite(actualScrollMargin)) return;
    // Range coordinates still belong to the previous render. Let the margin
    // update settle before interpreting that old range as missing content.
    if (Math.abs(scrollMargin - actualScrollMargin) > 0.5) {
      setScrollMargin(actualScrollMargin);
      return;
    }

    const scrollOffset = mode === "window" ? window.scrollY : root?.scrollTop ?? 0;
    const viewportSize = mode === "window" ? window.innerHeight : root?.clientHeight ?? 0;
    if (!Number.isFinite(viewportSize) || viewportSize <= 0) return;
    const visibleTop = Math.max(viewportTop, containerRect.top);
    const visibleBottom = Math.min(viewportBottom, containerRect.bottom);
    const mountedRows = Array.from(container.querySelectorAll<HTMLElement>("[data-reader-virtual-slot] > [data-index]"));
    const mountedIndexes = new Set(mountedRows.map(row => row.dataset.index));
    const geometries: ReaderVirtualItemGeometry[] = virtualItems.map((item) => ({
      index: item.index,
      start: item.start,
      end: item.end,
      mounted: mountedIndexes.has(String(item.index)),
    }));
    const coverage = inspectReaderViewportCoverage(
      geometries,
      scrollOffset + visibleTop - viewportTop,
      scrollOffset + visibleBottom - viewportTop,
      Math.max(12, Math.min(24, viewportSize * 0.02)),
    );

    const mountedIntervals = mountedRows.map((element) => {
      const rect = element.getBoundingClientRect();
      return { start: rect.top, end: rect.bottom };
    });
    const union = inspectReaderViewportUnion(
      mountedIntervals,
      visibleTop,
      visibleBottom,
      Math.max(32, Math.min(96, viewportSize * 0.12)),
    );
    const needsRecovery = coverage.needsRecovery || union.needsRecovery;
    if (!needsRecovery) {
      delete container.dataset.readerVirtualRecovery;
      return;
    }

    container.dataset.readerVirtualRecovery = coverage.missingIndexes.length > 0
      ? "missing-range"
      : union.needsRecovery
        ? "internal-gap"
        : "viewport-coverage";
    const now = window.performance.now();
    const signature = [
      firstIndex,
      lastIndex,
      Math.round(scrollOffset / 16),
      coverage.missingIndexes.join(","),
      Math.round(Math.max(coverage.internalGap, union.internalGap)),
    ].join(":");
    const previous = lastRecoveryRef.current;
    if (previous && now - previous.at < 240) return;
    lastRecoveryRef.current = { signature, at: now };

    // Re-measure only mounted rows. TanStack's measure() clears all known row
    // sizes, so it must not be used for a coordinate/coverage repair. The
    // margin update and changed row measurements already recompute the range.
    mountedRows.forEach((row) => measureElement(row));
  }, [
    containerRef,
    firstIndex,
    lastIndex,
    measureElement,
    mode,
    scrollMargin,
    setScrollMargin,
    virtualItems,
    virtualItems.length,
  ]);
}

function useAdaptiveReaderOverscan(
  containerRef: React.RefObject<HTMLDivElement | null>,
  mode: "element" | "window",
  hasMath: boolean,
): number {
  const [overscan, setOverscan] = useState(8);
  useEffect(() => {
    if (hasMath) return;
    const container = containerRef.current;
    const root = mode === "window"
      ? window
      : container?.closest<HTMLElement>('[data-reader-scroll-root="true"]');
    if (!root) return;
    let previous = mode === "window" ? window.scrollY : (root as HTMLElement).scrollTop;
    let previousAt = window.performance.now();
    let settleTimer: number | null = null;
    const onScroll = () => {
      const now = window.performance.now();
      const position = mode === "window" ? window.scrollY : (root as HTMLElement).scrollTop;
      const velocity = Math.abs(position - previous) / Math.max(1, now - previousAt);
      previous = position;
      previousAt = now;
      if (velocity > 1.2 || settleTimer !== null) {
        if (settleTimer === null) setOverscan(24);
        if (settleTimer !== null) window.clearTimeout(settleTimer);
        settleTimer = window.setTimeout(() => {
          settleTimer = null;
          setOverscan(8);
        }, 180);
      }
    };
    root.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      root.removeEventListener("scroll", onScroll);
      if (settleTimer !== null) window.clearTimeout(settleTimer);
    };
  }, [containerRef, mode, hasMath]);
  return hasMath ? 8 : overscan;
}

function useVirtualMessageRegistration(
  messageId: string,
  indexByBlock: Map<number, number>,
  setPinnedVirtualIndexes: React.Dispatch<React.SetStateAction<Set<number>>>,
) {
  const leaseCountsRef = useRef<Map<number, number>>(new Map());
  const acquireBlockLease = useCallback(async (blockIndex: number): Promise<ReaderBlockLease | null> => {
    const index = indexByBlock.get(blockIndex);
    if (index === undefined) return null;
    leaseCountsRef.current.set(index, (leaseCountsRef.current.get(index) ?? 0) + 1);
    setPinnedVirtualIndexes((current) => {
      if (current.has(index)) return current;
      const next = new Set(current);
      next.add(index);
      return next;
    });
    const targetId = `block-${messageId}-${blockIndex}`;
    let released = false;
    const release = () => {
      if (released) return;
      released = true;
      const remaining = Math.max(0, (leaseCountsRef.current.get(index) ?? 1) - 1);
      if (remaining > 0) {
        leaseCountsRef.current.set(index, remaining);
        return;
      }
      leaseCountsRef.current.delete(index);
      setPinnedVirtualIndexes((current) => {
        if (!current.has(index)) return current;
        const next = new Set(current);
        next.delete(index);
        return next;
      });
    };
    let previousHeight: number | null = null;
    let measuredFrames = 0;
    for (let frame = 0; frame < 24; frame += 1) {
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
      revealReaderBlock(targetId);
      const target = document.getElementById(targetId);
      const row = target?.closest<HTMLElement>("[data-index]");
      if (!target || !row) {
        previousHeight = null;
        measuredFrames = 0;
        continue;
      }
      const height = row.getBoundingClientRect().height;
      if (!Number.isFinite(height) || height <= 0) {
        previousHeight = null;
        measuredFrames = 0;
        continue;
      }
      measuredFrames = previousHeight !== null && Math.abs(previousHeight - height) <= 0.5
        ? measuredFrames + 1
        : 1;
      previousHeight = height;
      if (measuredFrames >= 2) return { targetId, release };
    }
    release();
    return null;
  }, [indexByBlock, messageId, setPinnedVirtualIndexes]);

  useEffect(() => registerVirtualMessage(messageId, acquireBlockLease), [acquireBlockLease, messageId]);
}

function useSelectionBlockPinning(
  containerRef: React.RefObject<HTMLDivElement | null>,
  blocks: RenderBlockRead[],
  indexByBlock: Map<number, number>,
  setPinnedIndexes: React.Dispatch<React.SetStateAction<Set<number>>>,
) {
  useEffect(() => {
    function updateSelectionPins() {
      const container = containerRef.current;
      const article = container?.closest<HTMLElement>('article[data-message-id]');
      const selection = window.getSelection();
      if (!container || !article || !selection || selection.rangeCount !== 1 || selection.isCollapsed) {
        setPinnedIndexes((current) => current.size === 0 ? current : new Set());
        return;
      }
      const range = selection.getRangeAt(0);
      try {
        if (!range.intersectsNode(article)) {
          setPinnedIndexes((current) => current.size === 0 ? current : new Set());
          return;
        }
      } catch {
        return;
      }

      const startArticle = elementForSelectionNode(range.startContainer)?.closest<HTMLElement>('article[data-message-id]');
      const endArticle = elementForSelectionNode(range.endContainer)?.closest<HTMLElement>('article[data-message-id]');
      let lastIndex = 0;
      for (const index of indexByBlock.values()) lastIndex = Math.max(lastIndex, index);
      let first = 0;
      let last = lastIndex;
      if (startArticle === article) first = selectionBlockIndex(range.startContainer, indexByBlock) ?? 0;
      if (endArticle === article) last = selectionBlockIndex(range.endContainer, indexByBlock) ?? lastIndex;
      const next = new Set<number>();
      for (let index = Math.max(0, Math.min(first, last)); index <= Math.min(lastIndex, Math.max(first, last)); index += 1) next.add(index);
      setPinnedIndexes((current) => sameIndexes(current, next) ? current : next);
    }

    document.addEventListener("selectionchange", updateSelectionPins);
    return () => document.removeEventListener("selectionchange", updateSelectionPins);
  }, [blocks.length, containerRef, indexByBlock, setPinnedIndexes]);
}

function elementForSelectionNode(node: Node): HTMLElement | null {
  return node instanceof HTMLElement ? node : node.parentElement;
}

function selectionBlockIndex(node: Node, indexByBlock: Map<number, number>): number | null {
  const value = elementForSelectionNode(node)?.closest<HTMLElement>("[data-block-index]")?.dataset.blockIndex;
  if (value === undefined) return null;
  const blockIndex = Number.parseInt(value, 10);
  return Number.isFinite(blockIndex) ? indexByBlock.get(blockIndex) ?? null : null;
}

function sameIndexes(left: Set<number>, right: Set<number>): boolean {
  return left.size === right.size && Array.from(left).every((index) => right.has(index));
}

/**
 * Keep the virtualizer's coordinate system in sync without throwing away its
 * measured row heights on every content resize. The old implementation
 * observed the entire reader body and called `measure()` whenever its height
 * changed. Measuring one virtual row changes that height, so the freshly
 * measured cache was immediately cleared and rows fell back to estimates.
 * Tall Markdown blocks then overlapped the following absolutely positioned
 * rows.
 *
 * A full reset is only needed when typography or available width changes.
 * Ordinary row growth (images, Mermaid, KaTeX, highlighting) continues to be
 * handled by TanStack Virtual's per-row ResizeObserver.
 */
function useVirtualLayoutMeasurements(
  containerRef: React.RefObject<HTMLDivElement | null>,
  messageId: string,
  mode: "element" | "window",
  committedLayoutMetrics: ReaderBlockLayoutMetrics,
  setScrollMargin: React.Dispatch<React.SetStateAction<number>>,
  setLayoutMetrics: React.Dispatch<React.SetStateAction<ReaderBlockLayoutMetrics>>,
  resetMeasurements: () => void,
  measureElement: (element: Element | null) => void,
) {
  const appliedMetricsSignatureRef = useRef(readerBlockLayoutSignature(committedLayoutMetrics));
  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) return undefined;
    let active = true;
    let frame = 0;
    let remeasureFrame = 0;
    let settleFrame = 0;
    let layoutMetrics = readReaderBlockLayoutMetrics(container);
    let layoutSignature = readerBlockLayoutSignature(layoutMetrics);
    let pendingForceReset = false;
    let observedWidth = layoutMetrics.contentWidth;
    let observedHeight = container.getBoundingClientRect().height;

    const measureMountedRows = () => {
      remeasureFrame = 0;
      container.querySelectorAll<HTMLElement>("[data-reader-virtual-slot] > [data-index]").forEach((row) => measureElement(row));
    };
    const resetForLayoutChange = () => {
      resetMeasurements();
      if (remeasureFrame) window.cancelAnimationFrame(remeasureFrame);
      if (settleFrame) window.cancelAnimationFrame(settleFrame);
      // `measure()` deliberately clears TanStack's item-size cache. React can
      // reuse the same row nodes, so explicitly feed their real geometry back
      // after layout has committed instead of waiting for a future
      // ResizeObserver tick. A second frame catches late line wrapping caused
      // by width/font/density changes before the browser can leave adjacent
      // absolutely positioned rows on stale offsets.
      remeasureFrame = window.requestAnimationFrame(() => {
        measureMountedRows();
        settleFrame = window.requestAnimationFrame(() => {
          settleFrame = 0;
          measureMountedRows();
        });
      });
    };
    const committedSignature = readerBlockLayoutSignature(committedLayoutMetrics);
    if (appliedMetricsSignatureRef.current !== committedSignature) {
      appliedMetricsSignatureRef.current = committedSignature;
      resetForLayoutChange();
    }
    if (layoutSignature !== committedSignature) {
      setLayoutMetrics(layoutMetrics);
    }
    const update = (forceReset = false) => {
      frame = 0;
      const next = mode === "window"
        ? container.getBoundingClientRect().top + window.scrollY
        : (() => {
            const root = container.closest<HTMLElement>('[data-reader-scroll-root="true"]');
            if (!root) return 0;
            return root.scrollTop + container.getBoundingClientRect().top - root.getBoundingClientRect().top;
          })();
      setScrollMargin((current) => Math.abs(current - next) > 0.5 ? next : current);

      const nextMetrics = readReaderBlockLayoutMetrics(container);
      const nextSignature = readerBlockLayoutSignature(nextMetrics);
      if (nextSignature !== layoutSignature) {
        layoutMetrics = nextMetrics;
        layoutSignature = nextSignature;
        setLayoutMetrics((current) => readerBlockLayoutSignature(current) === nextSignature ? current : nextMetrics);
      } else if (forceReset) {
        resetForLayoutChange();
      }
    };
    const schedule = (forceReset = false) => {
      pendingForceReset ||= forceReset;
      if (frame) return;
      frame = window.requestAnimationFrame(() => {
        const shouldReset = pendingForceReset;
        pendingForceReset = false;
        update(shouldReset);
      });
    };

    const frameElement = container.closest<HTMLElement>(".reader-frame");
    const widthTarget = container.closest<HTMLElement>(".reader-content-inner") ?? frameElement ?? container;
    const resizeObserver = new ResizeObserver((entries) => {
      const widthEntry = entries.find((entry) => entry.target === widthTarget);
      const heightEntry = entries.find((entry) => entry.target === container);
      const width = widthEntry?.contentRect.width ?? widthTarget.getBoundingClientRect().width;
      const height = heightEntry?.contentRect.height ?? container.getBoundingClientRect().height;
      const widthChanged = Math.abs(width - observedWidth) > 0.5;
      const heightChanged = Math.abs(height - observedHeight) > 0.5;
      if (!widthChanged && !heightChanged) return;
      observedWidth = width;
      observedHeight = height;
      if (heightChanged) {
        // A late image, details block, or media fallback can move every
        // following message in document space. Rebase all mounted message
        // virtualizers on the next frame; TanStack still owns row-height
        // measurement and no scrollTop is written here.
        notifyReaderWindowLayoutChanged();
      }
      schedule(widthChanged);
    });
    resizeObserver.observe(widthTarget);
    if (widthTarget !== container) resizeObserver.observe(container);
    const preferenceObserver = new MutationObserver(() => schedule());
    if (frameElement) {
      preferenceObserver.observe(frameElement, {
        attributes: true,
        attributeFilter: ["data-reader-density", "data-reader-width", "style"],
      });
    }
    const onWindowResize = () => schedule(true);
    const onReaderWindowLayout = (event: Event) => {
      const targetMessageId = (event as CustomEvent<{ messageId?: string }>).detail?.messageId;
      schedule(targetMessageId === messageId);
    };
    window.addEventListener("resize", onWindowResize);
    window.addEventListener(READER_WINDOW_LAYOUT_EVENT, onReaderWindowLayout);
    void document.fonts?.ready.then(() => {
      if (active) schedule(true);
    });
    schedule();
    return () => {
      active = false;
      if (frame) window.cancelAnimationFrame(frame);
      if (remeasureFrame) window.cancelAnimationFrame(remeasureFrame);
      if (settleFrame) window.cancelAnimationFrame(settleFrame);
      resizeObserver.disconnect();
      preferenceObserver.disconnect();
      window.removeEventListener("resize", onWindowResize);
      window.removeEventListener(READER_WINDOW_LAYOUT_EVENT, onReaderWindowLayout);
    };
  }, [committedLayoutMetrics, containerRef, measureElement, messageId, mode, resetMeasurements, setLayoutMetrics, setScrollMargin]);
}

type VirtualFlowItem = {
  index: number;
  key: string | number | bigint;
  start: number;
  end: number;
};

function buildVirtualFlow(items: VirtualFlowItem[], scrollMargin: number, totalSize: number) {
  const sorted = [...items].sort((left, right) => left.start - right.start);
  let cursor = 0;
  const rows = sorted.map((item) => {
    const localStart = Math.max(0, item.start - scrollMargin);
    const gapBefore = Math.max(0, localStart - cursor);
    cursor = Math.max(cursor, item.end - scrollMargin);
    return { item, gapBefore };
  });
  return {
    rows,
    gapAfter: Math.max(0, totalSize - cursor),
  };
}

function groupVirtualFlowRows(rows: ReturnType<typeof buildVirtualFlow>["rows"], hasMath: boolean, count = 0) {
  const groups: Array<{ key: number; slots: Array<(typeof rows)[number] | null> }> = [];
  // Newly virtualized medium-size math replies can keep tiny empty shells
  // stable. Never allocate this skeleton for unbounded historical block lists.
  if (hasMath && count > 0 && count <= 160) {
    for (let key = 0; key < Math.ceil(count / 8); key++) groups.push({ key, slots: Array(8).fill(null) });
    for (const row of rows) groups[Math.floor(row.item.index / 8)].slots[row.item.index % 8] = row;
    return groups;
  }
  for (const row of rows) {
    const key = hasMath ? Math.floor(row.item.index / 8) : 0;
    let group = groups.at(-1);
    if (group?.key !== key) { group = { key, slots: hasMath ? Array(8).fill(null) : [] }; groups.push(group); }
    if (hasMath) group.slots[row.item.index % 8] = row;
    else group.slots.push(row);
  }
  // Stable small sibling groups bound Blink's subtree style invalidation when
  // a virtual row mounts. They do not add rows, alter gaps/keys or hide MathML.
  return groups;
}

function useReaderVirtualRowMeasurement(virtualizer: {
  isScrolling: boolean;
  measureElement: (element: Element | null) => void;
  resizeItem: (index: number, size: number) => void;
}) {
  return useCallback((element: Element | null) => {
    virtualizer.measureElement(element);
    // TanStack defers ref measurements while scrolling. These rows use
    // natural flow, so an unmeasured newly mounted row already contributes
    // its real height. If it leaves the range before the deferred RO callback,
    // its spacer still uses the estimate: compensation toggles it in/out and
    // repeatedly adds/removes that same height error. Cache the real mounted
    // geometry in this commit; do not reset other rows or write scroll here.
    if (!element?.isConnected || !virtualizer.isScrolling) return;
    const index = Number(element.getAttribute("data-index"));
    if (!Number.isInteger(index) || index < 0 || !element.hasAttribute("data-index")) return;
    const height = element.getBoundingClientRect().height;
    if (Number.isFinite(height) && height > 0) virtualizer.resizeItem(index, height);
  }, [virtualizer]);
}

function VirtualBlockRow({ itemIndex, measureElement, gapAfter, children }: {
  itemIndex: number;
  measureElement: (element: Element | null) => void;
  gapAfter: string | null;
  children: React.ReactNode;
}) {
  return (
    <div
      ref={measureElement}
      data-index={itemIndex}
      // The measured box owns its children's vertical margins. Without a
      // formatting context KaTeX margins escape the row: its real flow pitch
      // and cached height differ every time it enters/leaves the overscan.
      className="flow-root w-full"
      style={gapAfter ? { paddingBlockEnd: `var(${gapAfter})` } : undefined}
    >
      {children}
    </div>
  );
}

const BlockSlot = memo(function BlockSlot({ messageId, block, previousBlock, hasLeadingContent, isAssistant, highlightTargetId, taskItems, pendingTaskKeys, onTaskToggle }: {
  messageId: string;
  block: RenderBlockRead;
  previousBlock: RenderBlockRead | null;
  hasLeadingContent: boolean;
  isAssistant: boolean;
  highlightTargetId?: string | null;
  taskItems?: MarkdownTaskItem[];
  pendingTaskKeys?: ReadonlySet<string>;
  onTaskToggle?: (taskKey: string, checked: boolean) => void;
}) {
  // A parent render can replace task handlers without changing this block.
  // Non-task prose must not invalidate its Markdown subtree for controls it
  // does not render. Task-bearing blocks still receive every live update.
  const interactiveTasks = Boolean(taskItems?.length);
  return (
    <div className="reader-block-slot" style={hasLeadingContent ? slotGapStyle(blockGapVariable(previousBlock, block)) : undefined}>
      <BlockElement messageId={messageId} block={block} isAssistant={isAssistant} highlightTargetId={highlightTargetId} taskItems={taskItems} pendingTaskKeys={interactiveTasks ? pendingTaskKeys : undefined} onTaskToggle={interactiveTasks ? onTaskToggle : undefined} />
    </div>
  );
}, (previous, next) => previous.messageId === next.messageId
  && previous.block === next.block
  && previous.previousBlock === next.previousBlock
  && previous.hasLeadingContent === next.hasLeadingContent
  && previous.isAssistant === next.isAssistant
  && previous.highlightTargetId === next.highlightTargetId
  && previous.taskItems === next.taskItems
  && previous.pendingTaskKeys === next.pendingTaskKeys
  && previous.onTaskToggle === next.onTaskToggle);

function slotGapStyle(variable: string): React.CSSProperties {
  return { marginBlockStart: `var(${variable})` };
}

function blockGapVariable(previous: RenderBlockRead | null, current: RenderBlockRead | null): string {
  if (!current) return "--reader-block-gap";
  if (isDividerBlock(previous) || isDividerBlock(current)) return "--reader-divider-gap";
  if (current.block_type === "heading") return "--reader-heading-before";
  if (previous?.block_type === "heading") return "--reader-heading-after";
  if (isRichBlock(previous) || isRichBlock(current)) return "--reader-rich-block-gap";
  return "--reader-block-gap";
}

function isDividerBlock(block: RenderBlockRead | null): boolean {
  return block?.block_type === "thematic_break" || block?.block_type === "horizontal_rule";
}

function isRichBlock(block: RenderBlockRead | null): boolean {
  return Boolean(block && ["blockquote", "code", "table", "image", "attachment", "mermaid", "math"].includes(block.block_type));
}

const BlockElement = memo(function BlockElement({ messageId, block, isAssistant, highlightTargetId, taskItems, pendingTaskKeys, onTaskToggle, galleryItems }: {
  messageId: string;
  block: RenderBlockRead;
  isAssistant: boolean;
  highlightTargetId?: string | null;
  taskItems?: MarkdownTaskItem[];
  pendingTaskKeys?: ReadonlySet<string>;
  onTaskToggle?: (taskKey: string, checked: boolean) => void;
  galleryItems?: AttachmentViewerItem[];
}) {
  const domId = `block-${messageId}-${block.block_index}`;
  const unregisterRef = useRef<(() => void) | null>(null);
  const registerRef = useCallback((element: HTMLDivElement | null) => {
    unregisterRef.current?.();
    unregisterRef.current = element
      ? registerRenderedBlock(messageId, block.block_index, element, markdownForBlock(block))
      : null;
  }, [block, messageId]);

  return (
    <div
      ref={registerRef}
      id={domId}
      data-block-id={block.id}
      data-block-index={block.block_index}
      data-block-type={block.block_type}
      data-attachment-id={typeof block.data.attachmentId === "string" ? block.data.attachmentId : undefined}
      data-occurrence-key={typeof block.data.occurrenceKey === "string" ? block.data.occurrenceKey : undefined}
      data-copy-language={typeof block.data.language === "string" ? block.data.language : undefined}
      data-reader-copy-block="true"
      className={`reader-markdown-block max-w-full scroll-mt-3 rounded-xl transition ${
        highlightTargetId === domId
          ? "ring-2 ring-[var(--mark-border)] ring-offset-4 ring-offset-[var(--page)]"
          : ""
      }`}
    >
      <BlockRenderer block={block} messageId={messageId} galleryItems={galleryItems} isAssistant={isAssistant} taskItems={taskItems} pendingTaskKeys={pendingTaskKeys} onTaskToggle={onTaskToggle} />
    </div>
  );
}, (previous, next) => previous.messageId === next.messageId
  && previous.block === next.block
  && previous.isAssistant === next.isAssistant
  && previous.highlightTargetId === next.highlightTargetId
  && previous.taskItems === next.taskItems
  && previous.pendingTaskKeys === next.pendingTaskKeys
  && previous.onTaskToggle === next.onTaskToggle
  && previous.galleryItems === next.galleryItems);

function attachmentViewerItem(messageId: string, block: RenderBlockRead): AttachmentViewerItem {
  const attachmentId = typeof block.data.attachmentId === "string" ? block.data.attachmentId : "";
  const messageVersionId = typeof block.data.messageVersionId === "string" ? block.data.messageVersionId : undefined;
  const occurrenceKey = typeof block.data.occurrenceKey === "string" ? block.data.occurrenceKey : undefined;
  return {
    itemKey: messageVersionId && occurrenceKey ? `${messageVersionId}:${occurrenceKey}` : `${messageId}:block:${block.block_index}`,
    attachmentId,
    messageId,
    messageVersionId,
    occurrenceKey,
    blockIndex: block.block_index,
    displayOrder: typeof block.data.displayOrder === "number" ? block.data.displayOrder : undefined,
    displayMode: typeof block.data.displayMode === "string" && ["auto", "small", "medium", "large"].includes(block.data.displayMode) ? block.data.displayMode as AttachmentViewerItem["displayMode"] : "auto",
    alt: typeof block.data.alt === "string" ? block.data.alt : undefined,
    caption: typeof block.data.caption === "string" ? block.data.caption : undefined,
  };
}

function attachmentInlineItem(messageId: string, block: RenderBlockRead): AttachmentInlineGroupItem {
  const viewerItem = attachmentViewerItem(messageId, block);
  return {
    itemKey: viewerItem.itemKey,
    attachmentId: viewerItem.attachmentId,
    imageHint: block.block_type === "image",
    blockId: block.id,
    markdown: markdownForBlock(block),
    attachment: embeddedAttachment(block.data.attachment, viewerItem.attachmentId),
    displayMode: viewerItem.displayMode,
    alt: viewerItem.alt,
    caption: viewerItem.caption,
    messageId: viewerItem.messageId,
    messageVersionId: viewerItem.messageVersionId,
    occurrenceKey: viewerItem.occurrenceKey,
    blockIndex: viewerItem.blockIndex,
    displayOrder: viewerItem.displayOrder,
  };
}

function assignTasksToBlocks(
  blocks: RenderBlockRead[],
  allTasks: MarkdownTaskItem[],
  overrides?: ReadonlyMap<string, boolean>,
): Map<number, MarkdownTaskItem[]> {
  const output = new Map<number, MarkdownTaskItem[]>();
  let cursor = 0;
  for (const block of blocks) {
    const localTasks = extractMarkdownTaskItems(readBlockText(block));
    const localCount = localTasks.length;
    const stored = readStoredTaskItems(block.data.tasks);
    const selected = stored.length > 0
      ? stored
      : allTasks.slice(cursor, cursor + localCount).map((task, index) => ({
          ...task,
          checkedOffset: localTasks[index]?.checkedOffset ?? task.checkedOffset,
        }));
    if (selected.length > 0) output.set(block.block_index, applyTaskOverrides(selected, overrides));
    cursor += localCount;
  }
  return output;
}

function readStoredTaskItems(value: unknown): MarkdownTaskItem[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const task = item as Record<string, unknown>;
    const taskKey = typeof task.task_key === "string" ? task.task_key : null;
    if (!taskKey) return [];
    return [{
      taskKey,
      checked: Boolean(task.checked),
      checkedOffset: Number(task.local_checked_offset ?? task.checked_offset ?? 0),
      label: typeof task.label === "string" ? task.label : "",
      ordinal: Number(task.ordinal ?? 0),
    }];
  });
}

function CopyableMarkdownBlock({ messageId, blockIndex, markdown, children }: { messageId: string; blockIndex: number; markdown: string; children: React.ReactNode }) {
  const unregisterRef = useRef<(() => void) | null>(null);
  const registerRef = useCallback((element: HTMLDivElement | null) => {
    unregisterRef.current?.();
    unregisterRef.current = element ? registerRenderedBlock(messageId, blockIndex, element, markdown) : null;
  }, [blockIndex, markdown, messageId]);
  return <div ref={registerRef} data-block-index={blockIndex} data-reader-copy-block="true">{children}</div>;
}

function markdownForBlock(block: RenderBlockRead): string {
  const text = readBlockText(block);
  if (block.block_type === "heading") {
    const rawLevel = typeof block.data.level === "number" ? block.data.level : Number(block.data.level);
    const level = rawLevel >= 1 && rawLevel <= 6 ? rawLevel : 3;
    const title = typeof block.data.title === "string" ? block.data.title : text;
    return `${"#".repeat(level)} ${title}`;
  }
  if (block.block_type === "code") {
    const code = typeof block.data.code === "string" ? block.data.code : text;
    const language = typeof block.data.language === "string" ? block.data.language : "";
    return `\`\`\`${language}\n${code}\n\`\`\``;
  }
  return text;
}

function applyTaskOverrides(items: MarkdownTaskItem[], overrides?: ReadonlyMap<string, boolean>): MarkdownTaskItem[] {
  if (!overrides || overrides.size === 0) return items;
  return items.map((item) => overrides.has(item.taskKey) ? { ...item, checked: Boolean(overrides.get(item.taskKey)) } : item);
}

function shouldAdjustMeasuredRow(
  item: { key: string | number | bigint; end: number },
  instance: {
    scrollOffset: number | null;
    scrollAdjustments: number;
    itemSizeCache: Map<unknown, number>;
    scrollDirection: "forward" | "backward" | null;
  },
): boolean {
  const scrollOffset = (instance.scrollOffset ?? 0) + instance.scrollAdjustments;
  const aboveReadingLine = item.end <= scrollOffset + 120;
  if (!aboveReadingLine) return false;
  const isFirstMeasurement = !instance.itemSizeCache.has(item.key);
  return isFirstMeasurement || instance.scrollDirection !== "backward";
}

function readBlockText(block: RenderBlockRead | null): string {
  if (!block) {
    return "";
  }
  if (typeof block.plain_text === "string") {
    return block.plain_text;
  }
  const value = block.data.text ?? block.data.title ?? block.data.code;
  return typeof value === "string" ? value : "";
}
