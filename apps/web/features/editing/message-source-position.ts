import type { MessageListItem, RenderBlockRead } from "../../lib/types";

export type ResolvedSourcePosition = {
  block: RenderBlockRead;
  blockIndex: number;
  renderBlockId?: string;
  canonicalOffset: number;
  sourceOffset: number;
};

type SourceBlockSpan = {
  block: RenderBlockRead;
  startCodeUnit: number;
  endCodeUnit: number;
};

type SourceProjection = {
  text: string;
  // Each hidden run ends at this pair of Unicode offsets. Visible runs are 1:1.
  gaps: Array<{ projected: number; rawEnd: number }>;
};

/** Resolve a CodeMirror code-point offset to a canonical block-local offset. */
export function resolveSourcePosition(
  text: string,
  blocks: RenderBlockRead[],
  sourceCodePointOffset: number,
): ResolvedSourcePosition | null {
  const spans = sourceBlockSpans(text, blocks);
  if (!spans.length) return null;
  const sourceCodeUnitOffset = codePointToCodeUnit(text, sourceCodePointOffset);
  const span = spans.find((item) => sourceCodeUnitOffset < item.endCodeUnit) ?? spans.at(-1);
  if (!span) return null;
  const raw = text.slice(span.startCodeUnit, span.endCodeUnit);
  const localCodePointOffset = codeUnitToCodePoint(raw, sourceCodeUnitOffset - span.startCodeUnit);
  const plain = blockText(span.block);
  const projection = raw === plain ? { text: raw, gaps: [] } : projectMarkdownSource(raw, span.block.block_type);
  let projectedOffset = localCodePointOffset;
  for (const gap of projection.gaps) {
    if (projectedOffset <= gap.projected) break;
    projectedOffset = gap.projected + Math.max(0, localCodePointOffset - gap.rawEnd);
  }
  const canonicalOffset = alignOffset(projection.text, projectedOffset, plain);
  return {
    block: span.block,
    blockIndex: span.block.block_index,
    renderBlockId: span.block.id,
    canonicalOffset,
    sourceOffset: span.startCodeUnit === 0 ? localCodePointOffset : codeUnitToCodePoint(text, sourceCodeUnitOffset),
  };
}

/** Convert a canonical block-local offset back to a CodeMirror code-point offset. */
export function sourceOffsetForBlock(
  text: string,
  blocks: RenderBlockRead[],
  blockId?: string | null,
  canonicalOffset = 0,
): number {
  const targetIndex = blockIndexFromDomId(blockId);
  const targetBlockId = blockId && blocks.some((block) => block.id === blockId) ? blockId : null;
  const span = sourceBlockSpans(text, blocks).find(({ block }) => (
    (targetIndex !== null && block.block_index === targetIndex) || block.id === targetBlockId
  ));
  if (!span) {
    if (targetIndex === null && !targetBlockId) return 0;
    return Math.round(((targetIndex ?? 0) / Math.max(blocks.length - 1, 1)) * codeUnitToCodePoint(text, text.length));
  }
  const raw = text.slice(span.startCodeUnit, span.endCodeUnit);
  const plain = blockText(span.block);
  const projection = raw === plain ? { text: raw, gaps: [] } : projectMarkdownSource(raw, span.block.block_type);
  const projectedOffset = alignOffset(plain, canonicalOffset, projection.text);
  let rawOffset = projectedOffset;
  for (const gap of projection.gaps) {
    if (gap.projected > projectedOffset) break;
    rawOffset = gap.rawEnd + projectedOffset - gap.projected;
  }
  return codeUnitToCodePoint(text, span.startCodeUnit) + rawOffset;
}

export function blockIndexForSourceOffset(text: string, blocks: RenderBlockRead[], offset: number): number {
  return resolveSourcePosition(text, blocks, offset)?.blockIndex ?? blocks[0]?.block_index ?? 0;
}

export function normalizedMessageBlocks(message: MessageListItem): RenderBlockRead[] {
  const renderBlocks = message.render_blocks ?? [];
  if (renderBlocks.length > 0) return renderBlocks;
  const versionBlocks = message.current_version?.blocks ?? [];
  if (versionBlocks.length > 0) return versionBlocks.map((block, index) => normalizeVersionBlock(block, index));
  const displayText = message.current_version?.display_text ?? message.current_version?.plain_text ?? "";
  if (!displayText) return [];
  return [{ block_index: 0, block_type: "paragraph", plain_text: displayText, data: { text: displayText } }];
}

function sourceBlockSpans(source: string, blocks: RenderBlockRead[]): SourceBlockSpan[] {
  const starts: Array<{ block: RenderBlockRead; startCodeUnit: number }> = [];
  let cursor = 0;
  for (const block of blocks) {
    const found = findBlockStart(source, block, cursor);
    const startCodeUnit = found >= 0 ? found : cursor;
    starts.push({ block, startCodeUnit });
    cursor = Math.max(startCodeUnit + blockText(block).length, cursor);
  }
  return starts.map((item, index) => ({
    ...item,
    endCodeUnit: Math.max(item.startCodeUnit, starts[index + 1]?.startCodeUnit ?? source.length),
  }));
}

function blockIndexFromDomId(blockId?: string | null): number | null {
  if (!blockId) return null;
  const match = blockId.match(/-(\d+)$/);
  return match ? Number.parseInt(match[1], 10) : null;
}

function normalizeVersionBlock(block: RenderBlockRead | Record<string, unknown>, fallbackIndex: number): RenderBlockRead {
  const data = readRecord(block.data) ?? {};
  const blockIndex = typeof block.block_index === "number" ? block.block_index : fallbackIndex;
  const blockType = typeof block.block_type === "string" ? block.block_type : "paragraph";
  const plainText = typeof block.plain_text === "string" ? block.plain_text : readTextFromData(data);
  return { id: typeof block.id === "string" ? block.id : undefined, block_index: blockIndex, block_type: blockType, plain_text: plainText, data, char_count: typeof block.char_count === "number" ? block.char_count : codeUnitToCodePoint(plainText, plainText.length), collapsed_by_default: Boolean(block.collapsed_by_default), render_priority: typeof block.render_priority === "number" ? block.render_priority : 0 };
}

function readRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

function readTextFromData(data: Record<string, unknown>): string {
  const value = data.text ?? data.title ?? data.code;
  return typeof value === "string" ? value : "";
}

function blockText(block: RenderBlockRead): string {
  return block.plain_text ?? readTextFromData(block.data);
}

function findBlockStart(source: string, block: RenderBlockRead, cursor: number): number {
  const plainText = blockText(block);
  if (!plainText) return cursor;
  if (cursor === 0 && source === plainText) return 0;
  const direct = source.indexOf(plainText, cursor);
  if (direct >= 0) {
    if (block.block_type === "code") {
      const before = source.slice(cursor, direct);
      const fence = /(?:^|\n)[ \t]{0,3}(?:```|~~~)[^\n]*\n[^]*$/.exec(before);
      if (fence) return cursor + fence.index + (fence[0].startsWith("\n") ? 1 : 0);
    }
    const lineStart = source.lastIndexOf("\n", Math.max(cursor, direct - 1)) + 1;
    const lineEnd = source.indexOf("\n", direct);
    const rawLine = source.slice(lineStart, lineEnd === -1 ? source.length : lineEnd);
    const firstPlainLine = plainText.split(/\r?\n/, 1)[0] ?? plainText;
    if (normalizeSourceText(rawLine).includes(normalizeSourceText(firstPlainLine))) return lineStart;
    return direct;
  }
  const normalized = normalizeSourceText(plainText);
  if (!normalized) return -1;
  let offset = cursor;
  for (const rawLine of source.slice(cursor).split(/\r?\n/)) {
    const line = normalizeSourceText(rawLine);
    if (line && (line === normalized || line.includes(normalized) || normalized.includes(line))) return offset;
    offset += rawLine.length + 1;
  }
  return -1;
}

function projectMarkdownSource(raw: string, blockType: string): SourceProjection {
  const output: string[] = [];
  const gaps: SourceProjection["gaps"] = [];
  let visibleStart = 0;
  let projected = 0;
  let rawEnd = 0;
  let lineStart = 0;
  let skipThrough = 0;
  let linkDestinationDepth = 0;
  let htmlTag = false;

  for (let index = 0; index < raw.length;) {
    if (index === lineStart) {
      const lineEnd = raw.indexOf("\n", lineStart);
      const line = raw.slice(lineStart, lineEnd === -1 ? raw.length : lineEnd);
      skipThrough = Math.max(skipThrough, lineStart + structuralPrefixLength(line, blockType));
      if (/^[ \t]{0,3}(?:```|~~~)/.test(line)) skipThrough = lineEnd === -1 ? raw.length : lineEnd + 1;
    }

    const character = raw[index];
    const next = raw[index + 1] ?? "";
    let skip = index < skipThrough;
    if (!skip && htmlTag) {
      skip = true;
      if (character === ">") htmlTag = false;
    } else if (!skip && character === "<" && /[A-Za-z/]/.test(next)) {
      htmlTag = true;
      skip = true;
    } else if (!skip && linkDestinationDepth > 0) {
      skip = true;
      if (character === "(") linkDestinationDepth += 1;
      if (character === ")") linkDestinationDepth -= 1;
    } else if (!skip && character === "]" && next === "(") {
      skip = true;
      skipThrough = index + 2;
      linkDestinationDepth = 1;
    } else if (!skip && (character === "[" || character === "]" || (character === "!" && next === "["))) {
      skip = true;
    } else if (!skip && (character === "`" || character === "*" || character === "~" || character === "_")) {
      skip = true;
    }

    const end = index + (raw.codePointAt(index)! > 0xffff ? 2 : 1);
    rawEnd++;
    if (skip) {
      if (index > visibleStart) output.push(raw.slice(visibleStart, index));
      visibleStart = end;
      const last = gaps.at(-1);
      if (last?.projected === projected) last.rawEnd = rawEnd;
      else gaps.push({ projected, rawEnd });
    } else {
      projected++;
    }
    index = end;
    if (character === "\n") lineStart = end;
  }
  output.push(raw.slice(visibleStart));
  return { text: output.join(""), gaps };
}

function structuralPrefixLength(line: string, blockType: string): number {
  if (blockType === "code") return 0;
  let remaining = line;
  let consumed = 0;
  for (let depth = 0; depth < 3; depth += 1) {
    const match = remaining.match(/^[ \t]{0,3}(?:#{1,6}\s+|>\s?|(?:[-+*]|\d+[.)])\s+(?:\[[ xX]\]\s+)?)/);
    if (!match?.[0]) break;
    consumed += match[0].length;
    remaining = remaining.slice(match[0].length);
  }
  return consumed;
}

function alignOffset(source: string, offset: number, target: string): number {
  if (!target.length) return 0;
  const length = codeUnitToCodePoint(source, source.length);
  const point = clamp(offset, 0, length);
  if (source === target) return point;
  const targetLength = codeUnitToCodePoint(target, target.length);
  const expected = Math.round(point * targetLength / Math.max(length, 1));
  const unit = codePointToCodeUnit(source, point);
  // At most 32 Unicode characters on either side, even for very long lines.
  const before = Array.from(source.slice(Math.max(0, unit - 64), unit)).slice(-32);
  for (let length = Math.min(32, before.length); length >= 3; length -= 1) {
    const sample = before.slice(-length).join("");
    const match = closestOccurrence(target, sample, expected - length);
    if (match >= 0) return match + length;
  }
  const after = Array.from(source.slice(unit, unit + 64)).slice(0, 32);
  for (let length = Math.min(32, after.length); length >= 3; length -= 1) {
    const sample = after.slice(0, length).join("");
    const match = closestOccurrence(target, sample, expected);
    if (match >= 0) return match;
  }
  return expected;
}

function closestOccurrence(source: string, sample: string, expectedCodePointOffset: number): number {
  let cursor = 0;
  let units = 0;
  let points = 0;
  let best = -1;
  let bestDistance = Number.POSITIVE_INFINITY;
  while (cursor <= source.length - sample.length) {
    const match = source.indexOf(sample, cursor);
    if (match < 0) break;
    // Count each prefix once rather than rescanning from zero for every hit.
    while (units < match) {
      units += source.codePointAt(units)! > 0xffff ? 2 : 1;
      points++;
    }
    const distance = Math.abs(points - expectedCodePointOffset);
    if (distance < bestDistance) {
      best = points;
      bestDistance = distance;
    }
    if (points >= expectedCodePointOffset) break;
    cursor = match + 1;
  }
  return best;
}

function normalizeSourceText(value: string): string {
  return value
    .replace(/^\s{0,3}#{1,6}\s+/, "")
    .replace(/^\s*>\s?/, "")
    .replace(/^\s*(?:[-+*]|\d+[.)])\s+(?:\[[ xX]\]\s+)?/, "")
    .replace(/[`*_~]/g, "")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/<[^>]+>/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .toLocaleLowerCase();
}

export function codePointToCodeUnit(value: string, offset: number): number {
  const target = Math.trunc(offset);
  let unit = 0;
  for (let point = 0; point < target && unit < value.length; point++) {
    unit += value.codePointAt(unit)! > 0xffff ? 2 : 1;
  }
  return unit;
}

export function codeUnitToCodePoint(value: string, offset: number): number {
  const end = Math.min(value.length, Math.trunc(offset));
  let points = 0;
  for (let unit = 0; unit < end; points++) {
    unit += value.codePointAt(unit)! > 0xffff ? 2 : 1;
  }
  return points;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(Math.trunc(value), min), max);
}
