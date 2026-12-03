import { markdownLanguage } from "@codemirror/lang-markdown";
import { inspectMarkdownTableDraft, MARKDOWN_TABLE_LIMITS, renderMarkdownTable, type MarkdownTableModel } from "./markdown-table-tools";

export type Delimiter = "," | "\t";
export type DelimitedError = { code: string; row?: number; column?: number; offset?: number };
export type DelimitedResult = { ok: true; delimiter: Delimiter; rows: string[][]; consumed: number }
  | { ok: false; error: DelimitedError };
const bytes = (text: string) => new TextEncoder().encode(text).length;
const fail = (code: string, row?: number, column?: number, offset?: number): DelimitedResult =>
  ({ ok: false, error: { code, row, column, offset } });

/** Full-input parser. Unlike attachment previews this never returns a prefix.
 * Quotes may only open at field start and close before a separator/newline/EOF. */
export function parseDelimitedImport(text: string, delimiter: Delimiter): DelimitedResult {
  if (text.length > MARKDOWN_TABLE_LIMITS.bytes || bytes(text) > MARKDOWN_TABLE_LIMITS.bytes) return fail("budget");
  const rows: string[][] = [];
  let row: string[] = [], field = "", state: "start" | "plain" | "quoted" | "closed" = "start", cells = 0, separators = 0;
  const fieldEnd = () => { row.push(field); field = ""; state = "start"; cells++; };
  const rowEnd = () => { fieldEnd(); rows.push(row); row = []; };
  for (let i = text.charCodeAt(0) === 0xfeff ? 1 : 0; i < text.length; i++) {
    const c = text[i];
    if (state === "quoted") {
      if (c === '"') {
        if (text[i + 1] === '"') { field += '"'; i++; }
        else state = "closed";
      } else field += c;
      continue;
    }
    if (c === delimiter) { separators++; fieldEnd(); }
    else if (c === "\r" || c === "\n") { rowEnd(); if (c === "\r" && text[i + 1] === "\n") i++; }
    else if (c === '"' && state === "start") state = "quoted";
    else if (c === '"' || state === "closed") return fail("invalid-quote", rows.length + 1, row.length + 1, i);
    else { state = "plain"; field += c; }
    if (row.length > MARKDOWN_TABLE_LIMITS.columns || rows.length >= MARKDOWN_TABLE_LIMITS.lines || cells > MARKDOWN_TABLE_LIMITS.cells) return fail("budget");
  }
  if (state === "quoted") return fail("unclosed-quote", rows.length + 1, row.length + 1, text.length);
  if (row.length || state !== "start" || field) rowEnd();
  if (!separators || rows.length < 2 || rows[0].length < 2) return fail("not-table");
  const ragged = rows.findIndex(r => r.length !== rows[0].length);
  if (ragged >= 0) return fail("ragged", ragged + 1);
  // The separator row also consumes the existing editor's structure budget.
  if (rows.length + 1 > MARKDOWN_TABLE_LIMITS.lines || rows[0].length > MARKDOWN_TABLE_LIMITS.columns
    || (rows.length + 1) * rows[0].length > MARKDOWN_TABLE_LIMITS.cells) return fail("budget");
  return { ok: true, delimiter, rows, consumed: text.length };
}

export function detectDelimitedImport(text: string, delimiter: Delimiter | "auto"): DelimitedResult {
  if (delimiter !== "auto") return parseDelimitedImport(text, delimiter);
  const tsv = parseDelimitedImport(text, "\t"), csv = parseDelimitedImport(text, ",");
  if (tsv.ok && csv.ok && JSON.stringify(tsv.rows) !== JSON.stringify(csv.rows)) return fail("ambiguous");
  if (tsv.ok) return tsv;
  if (csv.ok) return csv;
  return text.includes("\t") ? tsv : text.includes(",") ? csv : fail("not-table");
}

export type ImportedTable = { ok: true; model: MarkdownTableModel; markdown: string; values: string[][] }
  | { ok: false; error: DelimitedError };
// Encode punctuation before the Markdown parser. Entity text is never reparsed
// as formatting/HTML/math, and literal entity strings have their '&' encoded.
const encodeLiteral = (value: string) => value.replace(/[!-/:-@[-`{-~]/g, c => `&#${c.charCodeAt(0)};`);
export function encodeImportedCell(value: string): string | null {
  const unsupported = Array.from(value).some(c => {
    const point = c.codePointAt(0)!;
    return point < 32 || point === 127 || (point >= 0xd800 && point <= 0xdfff);
  });
  return unsupported || /^ | $| {2}/.test(value) ? null : encodeLiteral(value);
}
export const decodeImportedCell = (value: string) => value.replace(/&#(\d+);/g, (_, n: string) => String.fromCodePoint(Number(n)));
export function buildImportedTable(result: DelimitedResult, firstRowHeader: boolean): ImportedTable {
  if (!result.ok) return result;
  const values = firstRowHeader ? result.rows : [result.rows[0].map(() => ""), ...result.rows];
  for (const [r, row] of values.entries()) for (const [c, value] of row.entries()) {
    // No silent <br>, trimming, NBSP substitution, controls, or surrogate loss.
    if (encodeImportedCell(value) === null)
      return { ok: false, error: { code: "unrepresentable", row: r + 1, column: c + 1 } };
  }
  const cells = values.map(row => row.map(value => ({ value: encodeLiteral(value), raw: encodeLiteral(value) })));
  const markdown = renderMarkdownTable(cells[0], cells.slice(1), []);
  const model = inspectMarkdownTableDraft(markdown);
  if (!model || bytes(markdown) > MARKDOWN_TABLE_LIMITS.bytes) return { ok: false, error: { code: "budget" } };
  if (model.headers.length !== values[0].length || model.rows.length + 1 !== values.length)
    return { ok: false, error: { code: "unrepresentable" } };
  return { ok: true, model, markdown, values };
}

type Node = { type?: string; value?: string; children?: Node[] };
/** Called by the actual shared remark pipeline, before it is cleared. */
export function verifyImportedTableTree(tree: Node, expected: readonly (readonly string[])[]): boolean {
  const table = tree.children?.[0];
  if (tree.children?.length !== 1 || table?.type !== "table" || table.children?.length !== expected.length) return false;
  return table.children.every((row, r) => row.type === "tableRow" && row.children?.length === expected[r].length
    && row.children.every((cell, c) => cell.type === "tableCell" && cell.children?.every(n => n.type === "text")
      && cell.children.map(n => n.value ?? "").join("") === expected[r][c]));
}

/** Separate insertion/replacement contract: only a complete top-level line block
 * or a blank block boundary. It never repurposes create/replace-table semantics. */
export function applyDelimitedTableImport(source: string, from: number, to: number, markdown: string) {
  if (!Number.isInteger(from) || !Number.isInteger(to) || from < 0 || to < from || to > source.length) return null;
  const start = source.lastIndexOf("\n", Math.max(0, from - 1)) + 1;
  if (from !== start && from !== 0) return null;
  if (to > from && to < source.length && source[to - 1] !== "\n" && source[to] !== "\n" && source[to] !== "\r") return null;
  if (to === from && source.slice(from, source.indexOf("\n", from) < 0 ? source.length : source.indexOf("\n", from)).trim()) return null;
  const tree = markdownLanguage.parser.parse(source);
  let unsafe = false;
  tree.iterate({ enter(node) {
    if (/Code|HTML|Blockquote|List/.test(node.name) && node.from <= to && node.to >= from) unsafe = true;
  } });
  if (unsafe) return null;
  const model = inspectMarkdownTableDraft(markdown);
  if (!model || model.prefix || model.continuationPrefix) return null;
  const newline = source.includes("\r\n") ? "\r\n" : "\n";
  const body = renderMarkdownTable(model.headers, model.rows, model.alignments, newline);
  if (bytes(body) > MARKDOWN_TABLE_LIMITS.bytes) return null;
  const before = from > 0 && !source.slice(0, from).endsWith(newline + newline) ? newline : "";
  const after = to < source.length ? (source[to] === "\r" || source[to] === "\n" ? newline : newline + newline) : "";
  return { from, to, insert: before + body + after, selection: { anchor: from + before.length + 2 } };
}
