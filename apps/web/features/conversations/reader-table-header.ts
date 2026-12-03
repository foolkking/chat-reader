"use client";

import { useEffect, type RefObject } from "react";

type Entry = { host: HTMLElement; table: HTMLTableElement; header: HTMLTableSectionElement; y: number };
type RootState = { add: (entry: Entry) => () => void };
const roots = new WeakMap<HTMLElement, RootState>();

/** One scroll owner, one frame, and the original semantic thead. This does not
 * change table height, column sizing, Reader positions or virtualizer state. */
function registerRoot(root: HTMLElement): RootState {
  const entries = new Set<Entry>(), near = new Set<Entry>();
  let frame = 0, lastScroll = root.scrollTop;
  const schedule = () => { if (!frame) frame = requestAnimationFrame(update); };
  const io = typeof IntersectionObserver === "undefined" ? null : new IntersectionObserver(records => {
    for (const record of records) for (const entry of entries) {
      if (entry.table === record.target) {
        if (record.isIntersecting) near.add(entry);
        else near.delete(entry);
      }
    }
    schedule();
  }, { root, rootMargin: "320px 0px" });
  const resize = new ResizeObserver(schedule);
  resize.observe(root);
  function update() {
    frame = 0;
    const bounds = root.getBoundingClientRect();
    const padding = parseFloat(getComputedStyle(root).scrollPaddingTop) || 0;
    const line = bounds.top + root.clientTop + padding;
    const jump = Math.abs(root.scrollTop - lastScroll) > root.clientHeight / 2;
    lastScroll = root.scrollTop;
    const writes: { entry: Entry; y: number }[] = [];
    for (const entry of entries) {
      // Previously shifted headers must also be cleared after a fast exit.
      if (!jump && io && !near.has(entry) && !entry.y) continue;
      const table = entry.table.getBoundingClientRect();
      const header = entry.header.getBoundingClientRect();
      const top = header.top - entry.y;
      const max = Math.max(0, table.bottom - top - header.height);
      const y = table.bottom < bounds.top || table.top > bounds.bottom || !header.height
        ? 0 : Math.max(0, Math.min(max, line - top));
      if (Number.isFinite(y) && Math.abs(y - entry.y) > 0.1) writes.push({ entry, y });
    }
    // Read all geometry before any style writes; never set React state here.
    for (const { entry, y } of writes) {
      entry.y = y;
      entry.header.style.transform = y ? `translateY(${y}px)` : "";
    }
  }
  root.addEventListener("scroll", schedule, { passive: true });
  window.addEventListener("resize", schedule, { passive: true });
  const state: RootState = {
    add(entry) {
      entries.add(entry); near.add(entry);
      entry.host.classList.add("reader-table-pinned");
      resize.observe(entry.table); resize.observe(entry.header);
      io?.observe(entry.table);
      schedule();
      return () => {
        entries.delete(entry); near.delete(entry);
        resize.unobserve(entry.table); resize.unobserve(entry.header);
        io?.unobserve(entry.table);
        entry.header.style.transform = "";
        entry.host.classList.remove("reader-table-pinned");
        if (!entries.size) {
          cancelAnimationFrame(frame); resize.disconnect(); io?.disconnect();
          root.removeEventListener("scroll", schedule);
          window.removeEventListener("resize", schedule);
          roots.delete(root);
        }
      };
    },
  };
  roots.set(root, state);
  return state;
}

export function useReaderTableHeader(ref: RefObject<HTMLDivElement | null>, identity: unknown) {
  useEffect(() => {
    const host = ref.current, table = host?.querySelector("table"), header = table?.tHead;
    const root = host?.closest<HTMLElement>('[data-reader-scroll-root="true"]');
    if (!host || !table || !header || !root || typeof ResizeObserver === "undefined") return;
    return (roots.get(root) ?? registerRoot(root)).add({ host, table, header, y: 0 });
  }, [ref, identity]);
}
