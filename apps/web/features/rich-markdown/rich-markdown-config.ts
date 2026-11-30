import rehypeSanitize, { defaultSchema } from "rehype-sanitize";
import { fragmentSlug, uniqueFragment, noteFragment } from "./fragment-key";
import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import type { Options } from "react-markdown";
import { remarkAiMathCompatibility } from "./remark-ai-math-compatibility";
import { remarkReaderHighlight } from "./remark-reader-highlight";
import { remarkReaderCallouts } from "./remark-reader-callouts";
import rehypeKatex from "rehype-katex";
import { remarkSafeHtml } from "./remark-safe-html";

type HastNode = {
  type?: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: HastNode[];
};

export const RICH_MARKDOWN_RENDERER_VERSION = "ai-rich-markdown-v15";

const BASE_REMARK_PLUGINS: NonNullable<Options["remarkPlugins"]> = [
  remarkGfm,
  // Preserve source coordinates before soft-break/highlight transforms split
  // text nodes. The extracted callout body still receives every later plugin.
  remarkReaderCallouts,
  // Existing Chat Reader conversations intentionally preserve a single source
  // newline as a visual break. This is the frozen AI soft-break profile.
  remarkBreaks,
  [remarkMath, { singleDollarTextMath: true }],
  remarkAiMathCompatibility,
  remarkReaderHighlight,
  remarkSafeHtml,
  remarkParseProbe,
];

/** Opt-in synthetic test instrumentation at the real Markdown pipeline. */
function remarkParseProbe() {
  return () => {
    if (typeof window === "undefined") return;
    const probe = (window as typeof window & { __chatReaderPerfProbe?: { markdownParseTotal?: number } }).__chatReaderPerfProbe;
    if (probe) probe.markdownParseTotal = (probe.markdownParseTotal ?? 0) + 1;
  };
}

const RICH_MARKDOWN_SANITIZE_SCHEMA = {
  ...defaultSchema,
  tagNames: [...(defaultSchema.tagNames ?? []), "audio", "dd", "dl", "dt", "figcaption", "figure", "mark", "small", "u", "video"],
  attributes: {
    ...defaultSchema.attributes,
    mark: [["dataReaderHighlight", "red", "orange", "yellow", "green", "blue", "purple"]],
    div: [
      ...(defaultSchema.attributes?.div ?? []),
      "dataReaderDisplay", "dataReaderGap", "dataReaderAlign", "dataReaderJustify", "dataReaderMargin",
      "dataReaderRadius", "dataReaderFlex", "dataReaderWidth", "dataReaderMaxWidth", "dataReaderHtmlFragment",
      "dataReaderCallout",
    ],
    span: [
      ...(defaultSchema.attributes?.span ?? []),
      "dataReaderDisplay", "dataReaderGap", "dataReaderAlign", "dataReaderJustify", "dataReaderMargin",
      "dataReaderRadius", "dataReaderFlex", "dataReaderWidth", "dataReaderMaxWidth",
    ],
    section: [
      ...(defaultSchema.attributes?.section ?? []),
      "dataReaderDisplay", "dataReaderGap", "dataReaderAlign", "dataReaderJustify", "dataReaderMargin",
      "dataReaderRadius", "dataReaderFlex", "dataReaderWidth", "dataReaderMaxWidth",
    ],
    audio: [...(defaultSchema.attributes?.audio ?? []), "src", "controls", "preload", "dataAttachmentId", "dataOccurrenceKey"],
    details: [...(defaultSchema.attributes?.details ?? []), "open", "dataReaderCallout"],
    p: [...(defaultSchema.attributes?.p ?? []), "dataReaderCalloutTitle"],
    a: [...(defaultSchema.attributes?.a ?? []), "dataReaderFragment", "dataAttachmentId", "dataOccurrenceKey"],
    img: [
      ...(defaultSchema.attributes?.img ?? []),
      "alt", "width", "height",
      "dataAttachmentId", "dataOccurrenceKey",
      "dataReaderDisplay", "dataReaderGap", "dataReaderAlign", "dataReaderJustify", "dataReaderMargin",
      "dataReaderRadius", "dataReaderFlex", "dataReaderWidth", "dataReaderMaxWidth",
    ],
    video: [
      ...(defaultSchema.attributes?.video ?? []),
      "src", "controls", "preload", "playsInline", "width", "height",
      "dataAttachmentId", "dataOccurrenceKey",
      "dataReaderDisplay", "dataReaderGap", "dataReaderAlign", "dataReaderJustify", "dataReaderMargin",
      "dataReaderRadius", "dataReaderFlex", "dataReaderWidth", "dataReaderMaxWidth",
    ],
  },
};

const BASE_REHYPE_PLUGINS: NonNullable<Options["rehypePlugins"]> = [
  [rehypeSanitize, RICH_MARKDOWN_SANITIZE_SCHEMA],
  rehypeDocumentHeadings,
  [rehypeKatex, {
    output: "htmlAndMathml",
    trust: false,
    throwOnError: false,
    strict: "warn",
    maxExpand: 1000,
    maxSize: 20,
  }],
  rehypeMathErrorFallback,
];

export function richMarkdownRemarkPlugins(
  extra: NonNullable<Options["remarkPlugins"]> = [],
): NonNullable<Options["remarkPlugins"]> {
  return extra.length ? [...BASE_REMARK_PLUGINS, ...extra] : BASE_REMARK_PLUGINS;
}

export function richMarkdownRehypePlugins(): NonNullable<Options["rehypePlugins"]> {
  return BASE_REHYPE_PLUGINS;
}

export function scopedRichMarkdownRehypePlugins(scopeId: string, aliases?: Readonly<Record<string,number>>): NonNullable<Options["rehypePlugins"]> {
  return [...BASE_REHYPE_PLUGINS, [rehypeNamespaceFootnotes, { scopeId, aliases }]];
}

export function richMarkdownRehypeOptions(scopeId: string) {
  return { clobberPrefix: `cr-md-${safeScope(scopeId)}-` };
}

function rehypeMathErrorFallback() {
  return (tree: HastNode) => {
    walk(tree, (node) => {
      if (node.type !== "element" || node.tagName !== "span") return;
      const className = node.properties?.className;
      const classes = Array.isArray(className) ? className.map(String) : typeof className === "string" ? className.split(/\s+/) : [];
      if (!classes.includes("katex-error")) return;
      const latex = textContent(node);
      node.properties = {
        ...node.properties,
        role: "note",
        "aria-label": `无法渲染公式：${latex}`,
        "data-math-error": "true",
      };
      node.children = [
        { type: "element", tagName: "span", properties: { className: ["sr-only"] }, children: [{ type: "text", value: "无法渲染公式：" }] },
        { type: "text", value: latex },
      ];
    });
  };
}

function rehypeDocumentHeadings() {
  return (tree:HastNode) => {const used=new Set<string>();walk(tree,node=>{
    if(node.type!=="element"||!/^h[1-6]$/.test(node.tagName??"")||node.properties?.id)return;
    const base=fragmentSlug(textContent(node));if(base)(node.properties??={}).dataReaderFragment=uniqueFragment(base,used);
  });};
}

function rehypeNamespaceFootnotes(options: { scopeId?: string; aliases?: Readonly<Record<string,number>> } = {}) {
  const labelId = `cr-md-${safeScope(options.scopeId ?? "content")}-footnote-label`;
  return (tree: HastNode) => {
    walk(tree, (node) => {
      if (node.type !== "element") return;
      const props=node.properties;
      if(props && typeof props.dataReaderFragment==="string") props.id=`cr-md-${safeScope(options.scopeId ?? "content")}-anchor-${props.dataReaderFragment}`;
      if (props && typeof props.id === "string" && props.id.startsWith(`user-content-cr-md-${safeScope(options.scopeId ?? "content")}-fn`)) props.id=props.id.slice("user-content-".length);
      const prefix=labelId.slice(0,-"footnote-label".length)+"fn-";
      if(node.tagName==="li"&&typeof props?.id==="string"&&props.id.startsWith(prefix))props.dataReaderNote=decodeLabel(props.id.slice(prefix.length));
      if(typeof props?.href==="string"&&props.href.startsWith("#"+prefix)&&props.dataFootnoteRef!==undefined){
        const label=decodeLabel(props.href.slice(prefix.length+1)), index=options.aliases&&Object.hasOwn(options.aliases,label)?options.aliases[label]:undefined;
        if(index!==undefined&&Number.isSafeInteger(index))props.href="#"+encodeURIComponent(noteFragment(index,label));
      }
      if (node.properties?.id === "user-content-footnote-label" || node.properties?.id === "footnote-label") node.properties.id = labelId;
      const describedBy = node.properties?.ariaDescribedBy;
      if (Array.isArray(describedBy)) {
        node.properties!.ariaDescribedBy = describedBy.map((value) => value === "footnote-label" ? labelId : value);
      } else if (describedBy === "footnote-label") {
        node.properties!.ariaDescribedBy = [labelId];
      }
    });
    if(options.aliases&&Object.keys(options.aliases).length){
      // Keep the local ref but not a duplicate of a remote footnote or an empty Footnotes heading.
      const prune=(node:HastNode)=>{if(!node.children)return;node.children.forEach(prune);
        node.children=node.children.filter(child=>!(child.tagName==="li"&&typeof child.properties?.dataReaderNote==="string"&&Object.hasOwn(options.aliases!,child.properties.dataReaderNote))&&!(child.tagName==="section"&&child.properties?.dataFootnotes!==undefined&&!child.children?.some(c=>c.tagName==="ol"&&c.children?.some(i=>i.tagName==="li"))));};prune(tree);
    }

  };
}

function walk(node: HastNode, visitor: (node: HastNode) => void): void {
  visitor(node);
  node.children?.forEach((child) => walk(child, visitor));
}

function textContent(node: HastNode): string {
  if (node.type === "text") return node.value ?? "";
  return node.children?.map(textContent).join("") ?? "";
}

function safeScope(value: string): string {
  const prefix = value.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "");
  if (prefix === value && value.length <= 80) return value;
  let hash = 2166136261;
  for (let i=0; i<value.length; i++) hash = Math.imul(hash ^ value.charCodeAt(i), 16777619);
  return `${prefix.slice(0,60) || "content"}-${(hash>>>0).toString(36)}`;
}

function decodeLabel(value:string){try{return decodeURIComponent(value).normalize("NFC");}catch{return value;}}
