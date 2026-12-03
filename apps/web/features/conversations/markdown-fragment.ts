import type { RenderBlockRead } from "../../lib/types";
import { acquireReaderBlockLease } from "./block-virtualization";
import { navigateMountedTarget } from "./reader-navigation";
import {
  fragmentSlug,
  uniqueFragment,
  validFragment,
  noteFragment,
} from "../rich-markdown/fragment-key";

type Address = {
  index: number;
  heading: boolean;
  key: string;
  following?: number;
  note?: string;
  localHeading?: number;
};
export const MARKDOWN_FRAGMENT_NAVIGATION_EVENT = "chat-reader:markdown-fragment-navigation";
export type MarkdownFragmentNavigationDetail = {
  phase: "start" | "complete" | "cancel";
  navigationId: number;
  isCurrent?: () => boolean;
  /** A window-scrolling host can reserve its own fixed reading toolbar. */
  alignmentOffset?: number;
};
let nextNavigationId = 0;
const owners = new WeakMap<
  HTMLElement,
  { message: string; find: (key: string) => Address | undefined }
>();
/** Compute the small metadata index only on the first author-link click in this message version. */
export function registerMessageFragments(
  flow: HTMLElement,
  message: string,
  blocks: RenderBlockRead[],
  label: (s: string) => string,
) {
  let index: Map<string, Address> | undefined;
  owners.set(flow, {
    message,
    find: (key) => {
      if (!index) {
        index = new Map();
        const used = new Set<string>();
        blocks.forEach((b, i) => {
          const text = b.plain_text ?? "",
            n = b.block_index;
          if (Array.isArray(b.data.readerPrimaryNotes))
            for (const note of b.data.readerPrimaryNotes) {
              if (typeof note !== "string") continue;
              const key = noteFragment(n, note);
              index!.set(key, { key, index: n, heading: false, note });
            }
          if (b.block_type === "heading") {
            const base = fragmentSlug(label(String(b.data.title ?? text)));
            if (base) {
              const slug = uniqueFragment(base, used);
              if (!index!.has(slug))
                index!.set(slug, { index: n, heading: true, key: slug });
            }
            return;
          }
          if (b.block_type === "code" || b.block_type === "mermaid") return;
          // Historical canonical formats kept H5/H6 inside paragraph blocks.
          let localHeading = 0;
          for (const m of text.matchAll(/^ {0,3}#{1,6}[ \t]+(.+?)\s*$/gm)) {
            const base = fragmentSlug(label(m[1]));
            if (!base) continue;
            const slug = uniqueFragment(base, used);
            if (!index!.has(slug))
              index!.set(slug, {
                key: slug,
                index: n,
                heading: true,
                localHeading,
              });
            localHeading++;
          }
          for (const m of text.matchAll(
            /<a\s+(?:id|name)\s*=\s*(["'])([^"'<>\s]+)\1\s*>\s*<\/a>/gi,
          )) {
            const k = m[2].normalize("NFC");
            if (validFragment(k) && !index!.has(k))
              index!.set(k, {
                index: n,
                heading: false,
                key: k,
                following:
                  text.trim() === m[0] &&
                  blocks[i + 1]?.block_type === "heading"
                    ? blocks[i + 1].block_index
                    : undefined,
              });
          }
        });
      }
      return index.get(key);
    },
  });
  return () => {
    owners.delete(flow);
  };
}
const lastNote = new WeakMap<
  HTMLElement,
  { definition: string; address: Address }
>();
const flights = new WeakMap<HTMLElement, AbortController>();
function match(scope: HTMLElement, key: string) {
  return Array.from(
    scope.querySelectorAll<HTMLElement>(
      "[data-reader-fragment],li[id],a[data-footnote-ref][id]",
    ),
  ).find(
    (n) =>
      n.dataset.readerFragment === key ||
      (key.startsWith("cr-md-") && n.id === key),
  );
}
export async function jumpMarkdownFragment(link: HTMLElement, href: string) {
  let flow = link.closest<HTMLElement>(".reader-block-flow");
  while (flow && !owners.has(flow))
    flow =
      flow.parentElement?.closest<HTMLElement>(".reader-block-flow") ?? null;
  const doc =
    link.closest<HTMLElement>("article[data-message-id]") ??
    link.closest<HTMLElement>("[data-rich-markdown-version]");
  if (!doc) return false;
  const root = link.closest<HTMLElement>('[data-reader-scroll-root="true"]'),
    area = root ?? doc;
  let k: string;
  try {
    k = decodeURIComponent(href.slice(1)).normalize("NFC");
  } catch {
    return false;
  }
  if (!validFragment(k)) return false;
  flights.get(area)?.abort();
  const ctl = new AbortController();
  flights.set(area, ctl);
  const footnoteNavigation = link.hasAttribute("data-footnote-ref")
    || link.hasAttribute("data-footnote-backref");
  const navigationId = ++nextNavigationId;
  const navigationDetail: MarkdownFragmentNavigationDetail = { phase: "start", navigationId };
  let returnCheckpointStarted = false;
  let returnCheckpointCompleted = false;
  if (!footnoteNavigation) {
    (root ?? doc).dispatchEvent(new CustomEvent<MarkdownFragmentNavigationDetail>(
      MARKDOWN_FRAGMENT_NAVIGATION_EVENT,
      { bubbles: true, detail: navigationDetail },
    ));
    returnCheckpointStarted = true;
  }
  const cancel = () => ctl.abort();
  const returnTo = lastNote.get(doc);
  const back =
    link.hasAttribute("data-footnote-backref") &&
    returnTo?.definition === link.closest("li")?.id
      ? returnTo?.address
      : undefined;
  const current = () => !ctl.signal.aborted && doc.isConnected && navigationDetail.isCurrent?.() !== false;
  const owner = flow && owners.get(flow),
    addr = back ?? owner?.find(k);
  let lease: Awaited<ReturnType<typeof acquireReaderBlockLease>> = null;
  const input = root ?? window;
  for (const name of ["wheel", "touchstart", "pointerdown", "keydown"])
    input.addEventListener(name, cancel, { capture: true, passive: true });
  try {
    let target: HTMLElement | undefined;
    if (addr && owner) {
      const ix = addr.following ?? addr.index;
      lease = await acquireReaderBlockLease(owner.message, ix, current, 1800);
      if (!current() || !lease) return false;
      const block = Array.from(
        doc.querySelectorAll<HTMLElement>(
          "[data-block-type][data-block-index]",
        ),
      ).find((b) => Number(b.dataset.blockIndex) === ix);
      if (block)
        target = addr.note
          ? Array.from(
              block.querySelectorAll<HTMLElement>("li[data-reader-note]"),
            ).find((n) => n.dataset.readerNote === addr.note)
          : addr.heading || addr.following !== undefined
            ? block.querySelectorAll<HTMLElement>("h1,h2,h3,h4,h5,h6")[
                addr.localHeading ?? 0
              ]
            : match(block, addr.key);
    } else target = match(doc, k);
    if (!target || !current()) return false;
    if (!target.textContent?.trim() && target.dataset.readerFragment) {
      let n: Element | null = target;
      while (n && !n.nextElementSibling && n.parentElement !== doc)
        n = n.parentElement;
      const next = n?.nextElementSibling;
      if (next instanceof HTMLElement && doc.contains(next))
        target = next.matches("h1,h2,h3,h4,h5,h6")
          ? next
          : (next.querySelector<HTMLElement>(
              "h1,h2,h3,h4,h5,h6,p,.katex-display",
            ) ?? next);
    }
    const offset = navigationDetail.alignmentOffset ??
      12 +
      (Number.parseFloat(
        getComputedStyle(root ?? document.documentElement).scrollPaddingTop,
      ) || 0);
    const result = await navigateMountedTarget({
      root,
      targetId: target.id,
      elementTarget: target,
      tokenIsCurrent: current,
      offset,
      timeoutMs: 1500,
    });
    if (!result.ok || !current()) return false;
    if (returnCheckpointStarted) {
      (root ?? doc).dispatchEvent(new CustomEvent<MarkdownFragmentNavigationDetail>(
        MARKDOWN_FRAGMENT_NAVIGATION_EVENT,
        { bubbles: true, detail: { phase: "complete", navigationId } },
      ));
      returnCheckpointCompleted = true;
    }
    if (link.hasAttribute("data-footnote-ref")) {
      const ix =
        link.closest<HTMLElement>("[data-block-type]")?.dataset.blockIndex;
      if (addr?.note && ix !== undefined && link.id)
        lastNote.set(doc, {
          definition: target.id,
          address: { index: Number(ix), heading: false, key: link.id },
        });
      else lastNote.delete(doc);
    }
    const focus = target;
    focus.dataset.readerFragmentFocus = "true";
    if (!focus.hasAttribute("tabindex")) focus.tabIndex = -1;
    focus.focus({ preventScroll: true });
    const stamp = String(performance.now());
    focus.dataset.readerFragmentFocus = stamp;
    setTimeout(() => {
      if (focus.dataset.readerFragmentFocus === stamp)
        delete focus.dataset.readerFragmentFocus;
    }, 1400);
    return true;
  } finally {
    if (returnCheckpointStarted && !returnCheckpointCompleted) {
      (root ?? doc).dispatchEvent(new CustomEvent<MarkdownFragmentNavigationDetail>(
        MARKDOWN_FRAGMENT_NAVIGATION_EVENT,
        { bubbles: true, detail: { phase: "cancel", navigationId } },
      ));
    }
    lease?.release();
    for (const name of ["wheel", "touchstart", "pointerdown", "keydown"])
      input.removeEventListener(name, cancel, true);
    if (flights.get(area) === ctl) flights.delete(area);
  }
}
