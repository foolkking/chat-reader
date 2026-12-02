import {
  authenticationGeneration,
  AUTH_GENERATION_CHANGED_EVENT,
} from "../../lib/offline-access";

export type Drawing = {
  uri: string;
  width: number;
  height: number;
  title?: string;
  description?: string;
  font: number;
  start: { x: number; y: number };
};
export type DiagramResult = { drawing: Drawing } | { error: string };
type Subscriber = (result: DiagramResult) => void;
const cache = new Map<string, DiagramResult>();
const pending = new Map<string, Set<Subscriber>>();
let cost = 0,
  queue = Promise.resolve(),
  epoch = -1,
  sequence = 0;
const weight = (key: string, v: DiagramResult) =>
  2 * (key.length + ("drawing" in v ? v.drawing.uri.length : v.error.length));
function clear() {
  cache.clear();
  pending.clear();
  cost = 0;
  epoch = authenticationGeneration();
}
if (typeof window !== "undefined")
  window.addEventListener(AUTH_GENERATION_CHANGED_EVENT, clear);
function store(key: string, v: DiagramResult) {
  const n = weight(key, v);
  if (n > 8 * 1024 * 1024) return;
  cache.set(key, v);
  cost += n;
  while (cache.size > 24 || cost > 8 * 1024 * 1024) {
    const [k, old] = cache.entries().next().value!;
    cost -= weight(k, old);
    cache.delete(k);
  }
}
async function layout(code: string, theme: string): Promise<Drawing> {
  const mermaid = (await import("mermaid")).default;
  // Mermaid's HTML serializer emits unclosed XHTML <br> inside foreignObject.
  // Select SVG text labels for that case; never parse/render user HTML into the app.
  // Fixed HTML label boxes measured with Reader styles may clip the final
  // glyph in the standalone image. SVG text has no foreignObject viewport.
  const svgText = /<br\s*\/?\s*>/i.test(code) || /^\s*(?:graph|flowchart)(?:\s|;|$)/im.test(code);
  await document.fonts?.ready;
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    suppressErrorRendering: true,
    theme: "base",
    ...(svgText ? { htmlLabels: false, flowchart: { htmlLabels: false } } : {}),
    themeVariables: {
      primaryColor: theme === "dark" ? "#292c2a" : "#f6f8fa",
      primaryTextColor: theme === "dark" ? "#ecedeb" : "#202123",
      primaryBorderColor: theme === "dark" ? "#667069" : "#b9c2cb",
      lineColor: theme === "dark" ? "#a7aaa5" : "#57606a",
      background: theme === "dark" ? "#202120" : "#ffffff",
    },
  });
  const id = `mermaid-reader-${++sequence}`;
  const { svg } = await mermaid.render(id, code);
  const doc = new DOMParser().parseFromString(svg, "image/svg+xml"),
    root = doc.documentElement;
  if (root.localName !== "svg" || doc.querySelector("parsererror"))
    throw Error("SVG: invalid XML");
  const box = (root as unknown as SVGSVGElement).viewBox.baseVal;
  if (!(box?.width > 0 && box.height > 0))
    throw Error("SVG: missing dimensions");
  // Give the standalone image its real intrinsic geometry rather than the browser 300×150 fallback.
  root.setAttribute("width", String(Math.ceil(box.width)));
  root.setAttribute("height", String(Math.ceil(box.height)));
  (root as unknown as SVGSVGElement).style.removeProperty("max-width");
  const uri = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(root))}`;
  const img = new Image();
  img.src = uri;
  await img.decode();
  const fonts = Array.from(
    svg.matchAll(/font-size\s*[:=]\s*["']?(\d+(?:\.\d+)?)px/gi),
    (m) => Number(m[1]),
  ).filter((n) => n >= 6 && n <= 72);
  // Coordinates come only from generated SVG; no SVG DOM is injected into the Reader.
  const xy = root
    .querySelector("g.node[transform]")
    ?.getAttribute("transform")
    ?.match(/translate\(\s*(-?[\d.]+)[ ,]+(-?[\d.]+)/);
  const start = {
    x: xy
      ? Math.max(0, Math.min(box.width, Number(xy[1]) - box.x))
      : Math.min(box.width / 2, 160),
    y: xy
      ? Math.max(0, Math.min(box.height, Number(xy[2]) - box.y))
      : Math.min(box.height / 2, 60),
  };
  return {
    start,
    uri,
    width: Math.ceil(box.width),
    height: Math.ceil(box.height),
    font: fonts.length ? Math.min(...fonts) : 16,
    title: doc.querySelector("title")?.textContent?.trim() || undefined,
    description: doc.querySelector("desc")?.textContent?.trim() || undefined,
  };
}
/** Single layout at a time. Identical visible requests share work; stale queued work never initializes Mermaid. */
export function requestDiagram(
  code: string,
  theme: string,
  receive: Subscriber,
  retry = false,
) {
  if (epoch !== authenticationGeneration()) clear();
  const generation = epoch,
    key = theme + "\0" + code,
    hit = cache.get(key);
  if (hit && !(retry && "error" in hit)) {
    cache.delete(key);
    cache.set(key, hit);
    receive(hit);
    return () => {};
  }
  if (hit) {
    cache.delete(key);
    cost -= weight(key, hit);
  }
  let listeners = pending.get(key);
  if (!listeners) {
    const group = new Set<Subscriber>();
    listeners = group;
    pending.set(key, group);
    const run = async () => {
      await new Promise<void>((r) => setTimeout(r, 0));
      try {
        if (!group.size || generation !== authenticationGeneration()) return;
        let result: DiagramResult;
        try {
          result = { drawing: await layout(code, theme) };
        } catch (e) {
          result = {
            error: (e instanceof Error ? e.message : "Rendering failed").slice(
              0,
              500,
            ),
          };
        }
        if (generation !== authenticationGeneration()) return;
        store(key, result);
        group.forEach((fn) => fn(result));
      } finally {
        if (pending.get(key) === group) pending.delete(key);
      }
    };
    queue = queue.then(run, run);
  }
  listeners.add(receive);
  return () => {
    listeners.delete(receive);
  };
}
