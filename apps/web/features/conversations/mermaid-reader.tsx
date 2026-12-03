"use client";
import { useEffect, useId, useRef, useState } from "react";
import { usePreferences } from "../../components/preferences-provider";
import {
  requestDiagram,
  type Drawing,
  type DiagramResult,
} from "./mermaid-layout";

export function DiagramReader({ code }: { code: string }) {
  // Loading/error state belongs to each source, but an explicit reader choice
  // to inspect the source must survive an edit. Never expand it on a late error.
  const [sourceOpen, setSourceOpen] = useState(false);
  return <DiagramInstance key={code} code={code} sourceOpen={sourceOpen} setSourceOpen={setSourceOpen} />;
}
function DiagramInstance({ code, sourceOpen, setSourceOpen }: {
  code: string;
  sourceOpen: boolean;
  setSourceOpen: (open: boolean) => void;
}) {
  const { resolvedTheme: theme, resolvedLocale } = usePreferences(),
    zh = resolvedLocale === "zh-CN";
  const root = useRef<HTMLDivElement>(null),
    descId = useId(),
    trigger = useRef<HTMLButtonElement>(null);
  const [attempt, retry] = useState(0),
    [expanded, expand] = useState(false),
    [size, setSize] = useState({ w: 0, h: 0 });
  const [entry, setEntry] = useState<{
    code: string;
    theme: string;
    value: DiagramResult;
  } | null>(null);
  const value =
    entry?.code === code && entry.theme === theme ? entry.value : null;
  const drawing = value && "drawing" in value ? value.drawing : null,
    error = value && "error" in value ? value.error : null;
  useEffect(() => {
    const el = root.current;
    if (!el) return;
    let stop: (() => void) | undefined;
    const load = () => {
      stop = requestDiagram(
        code,
        theme,
        (result) => setEntry({ code, theme, value: result }),
        attempt > 0,
      );
    };
    if (typeof IntersectionObserver === "undefined") {
      load();
      return () => stop?.();
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          observer.disconnect();
          load();
        }
      },
      {
        root: el.closest('[data-reader-scroll-root="true"]'),
        rootMargin: "320px 0px",
      },
    );
    observer.observe(el);
    return () => {
      observer.disconnect();
      stop?.();
    };
  }, [code, theme, attempt]);
  useEffect(() => {
    const el = root.current?.querySelector(".reader-diagram-preview");
    if (!el) return;
    const observer = new ResizeObserver(([e]) => {
      const w = Math.round(e.contentRect.width),
        h = Math.round(e.contentRect.height);
      setSize((s) => (s.w === w && s.h === h ? s : { w, h }));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const smallText =
    !!drawing &&
    size.w > 0 &&
    Math.min(1, size.w / drawing.width, size.h / drawing.height) *
      drawing.font <
      12;
  const close = () => {
    expand(false);
    requestAnimationFrame(() =>
      trigger.current?.focus({ preventScroll: true }),
    );
  };
  return (
    <div
      ref={root}
      data-testid="mermaid-diagram"
      className={`rounded-b-md border border-t-0 border-ui bg-surface p-3 ${error ? "reader-mermaid-error" : ""}`}
    >
      <div
        className="reader-diagram-preview"
        data-overview={(smallText && !expanded) || undefined}
        aria-label={
          smallText ? (zh ? "图表概览" : "Diagram overview") : undefined
        }
      >
        {drawing && !expanded ? (
          <img
            src={drawing.uri}
            width={drawing.width}
            height={drawing.height}
            alt={
              drawing.title ||
              (zh
                ? "Mermaid 图表；可展开下方源码"
                : "Mermaid diagram; source available below")
            }
            aria-describedby={drawing.description ? descId : undefined}
          />
        ) : !drawing ? (
          <p className="text-xs text-secondary" role="status">
            {error
              ? zh
                ? "图表暂时无法渲染，已保留源码。"
                : "The diagram could not be rendered; the source is preserved."
              : zh
                ? "正在渲染 Mermaid 图表…"
                : "Rendering Mermaid diagram…"}
          </p>
        ) : null}
        {smallText && drawing && !expanded ? (
          <button
            type="button"
            className="reader-diagram-detail"
            aria-label={zh ? "在画布中阅读图表" : "Read diagram in canvas"}
            onClick={() => expand(true)}
          >
            <span
              aria-hidden="true"
              className="reader-diagram-sample"
              style={{
                backgroundImage: `url("${drawing.uri}")`,
                width: drawing.width,
                height: drawing.height,
                transform: `translate(${-drawing.start.x}px, ${-Math.max(0, drawing.start.y - 45)}px)`,
              }}
            />
            <span className="reader-diagram-caption">
              {zh ? "原尺寸局部" : "Detail at 100%"}
            </span>
          </button>
        ) : null}
      </div>
      {drawing?.description ? (
        <p id={descId} className="break-words text-xs text-secondary">
          {drawing.description}
        </p>
      ) : null}
      <div className="relative mt-1 min-h-11">
        {drawing ? (
          <button
            type="button"
            className="absolute right-0 top-0 min-h-11 px-2 text-xs text-accent"
            ref={trigger}
            onClick={() => expand(true)}
            aria-expanded={expanded}
            aria-haspopup="dialog"
          >
            {smallText
              ? zh
                ? "打开图表 · 原尺寸"
                : "View full size"
              : zh
                ? "查看原尺寸"
                : "View full size"}
          </button>
        ) : null}
        {error ? (
          <button
            type="button"
            className="absolute right-0 top-0 min-h-11 px-2 text-xs text-accent"
            onClick={() => {
              setEntry(null);
              retry((n) => n + 1);
            }}
          >
            {zh ? "重新渲染" : "Retry rendering"}
          </button>
        ) : null}
        <details className="text-xs text-secondary" open={sourceOpen}
          onToggle={(event) => setSourceOpen(event.currentTarget.open)}>
          <summary className="min-h-11 w-fit max-w-[55%] cursor-pointer content-center">
            {zh ? "图表源码" : "Diagram source"}
          </summary>
          <pre
            tabIndex={0}
            role="region"
            aria-label={zh ? "Mermaid 图表源码" : "Mermaid diagram source"}
            className="max-h-96 overflow-auto rounded border border-ui bg-subtle p-3"
          >
            <code>{code}</code>
          </pre>
          {error ? <details className="mt-2 text-xs text-secondary">
            <summary className="w-fit cursor-pointer">
              {zh ? "错误详情" : "Error details"}
            </summary>
            <pre className="whitespace-pre-wrap break-words">{error}</pre>
          </details> : null}
        </details>
      </div>
      {drawing && expanded ? (
        <DiagramCanvas drawing={drawing} zh={zh} close={close} />
      ) : null}
    </div>
  );
}
function DiagramCanvas({
  drawing: d,
  zh,
  close,
}: {
  drawing: Drawing;
  zh: boolean;
  close: () => void;
}) {
  const modal = useRef<HTMLDialogElement>(null),
    canvas = useRef<HTMLDivElement>(null),
    exit = useRef<HTMLButtonElement>(null);
  const [mode, setMode] = useState<"width" | "fit" | number>(1),
    [box, setBox] = useState({ w: 1, h: 1 }),
    [full, setFull] = useState(false);
  const ownsFullscreen = useRef(false);
  const drag = useRef<{
    id: number;
    x: number;
    y: number;
    left: number;
    top: number;
  } | null>(null);
  useEffect(() => {
    const el = modal.current!,
      area = canvas.current!;
    el.showModal();
    area.scrollTo(
      Math.max(0, d.start.x - area.clientWidth / 2),
      Math.max(0, d.start.y - Math.min(area.clientHeight / 2, 96)),
    );
    exit.current?.focus({ preventScroll: true });
    const ro = new ResizeObserver(([e]) =>
      setBox({ w: e.contentRect.width, h: e.contentRect.height }),
    );
    ro.observe(area);
    const changed = () => {
      if (!document.fullscreenElement) ownsFullscreen.current = false;
      setFull(ownsFullscreen.current && !!document.fullscreenElement);
    };
    document.addEventListener("fullscreenchange", changed);
    return () => {
      ro.disconnect();
      document.removeEventListener("fullscreenchange", changed);
      if (ownsFullscreen.current && document.fullscreenElement)
        void document.exitFullscreen().catch(() => {});
      el.close();
    };
  }, [d]);
  const scale =
    typeof mode === "number"
      ? mode
      : mode === "width"
        ? box.w / d.width
        : Math.min(box.w / d.width, box.h / d.height);
  const button = (label: string, fn: () => void, pressed?: boolean) => (
    <button
      type="button"
      className="min-h-11 px-2 text-sm"
      onClick={fn}
      aria-pressed={pressed}
    >
      {label}
    </button>
  );
  return (
    <dialog
      ref={modal}
      aria-label={zh ? "图表阅读" : "Diagram reader"}
      className="reader-diagram-dialog"
      data-canvas-full={full || undefined}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <div
        role="toolbar"
        aria-label={zh ? "图表工具" : "Diagram tools"}
        className="flex flex-wrap items-center gap-x-1 border-b border-ui px-2"
      >
        {button(
          zh ? "适应宽度" : "Fit width",
          () => setMode("width"),
          mode === "width",
        )}
        {button(
          zh ? "适应画布" : "Fit canvas",
          () => setMode("fit"),
          mode === "fit",
        )}
        {button("100%", () => setMode(1), mode === 1)}
        {button(zh ? "缩小" : "Zoom out", () =>
          setMode(Math.max(0.05, scale / 1.25)),
        )}
        {button(zh ? "放大" : "Zoom in", () =>
          setMode(Math.min(8, scale * 1.25)),
        )}
        {button(zh ? "重置" : "Reset", () => {
          setMode("fit");
          canvas.current?.scrollTo(0, 0);
        })}
        {typeof document !== "undefined" && document.fullscreenEnabled
          ? button(
              full
                ? zh
                  ? "退出全屏"
                  : "Exit fullscreen"
                : zh
                  ? "全屏"
                  : "Fullscreen",
              () => {
                if (full) {
                  void document.exitFullscreen().catch(() => {});
                } else if (!document.fullscreenElement) {
                  ownsFullscreen.current = true;
                  void document.documentElement
                    .requestFullscreen()
                    .catch(() => {
                      ownsFullscreen.current = false;
                    });
                }
              },
            )
          : null}
        <button
          type="button"
          ref={exit}
          aria-expanded="true"
          onClick={close}
          className="ml-auto min-h-11 px-2 text-accent"
        >
          {zh ? "收起图表" : "Collapse diagram"}
        </button>
      </div>
      <div
        className="reader-diagram-canvas"
        ref={canvas}
        tabIndex={0}
        role="region"
        aria-label={
          zh
            ? "图表画布，可用方向键滚动"
            : "Diagram canvas, use arrow keys to scroll"
        }
        onPointerDown={(e) => {
          if (e.pointerType !== "mouse" || e.button !== 0) return;
          const n = e.currentTarget;
          n.setPointerCapture(e.pointerId);
          drag.current = {
            id: e.pointerId,
            x: e.clientX,
            y: e.clientY,
            left: n.scrollLeft,
            top: n.scrollTop,
          };
        }}
        onPointerMove={(e) => {
          const p = drag.current;
          if (p?.id === e.pointerId)
            e.currentTarget.scrollTo(
              p.left + p.x - e.clientX,
              p.top + p.y - e.clientY,
            );
        }}
        onPointerUp={() => {
          drag.current = null;
        }}
        onLostPointerCapture={() => {
          drag.current = null;
        }}
      >
        <img
          draggable={false}
          src={d.uri}
          alt={d.title || (zh ? "图表" : "Diagram")}
          width={d.width}
          height={d.height}
          style={{
            width: Math.max(1, d.width * scale),
            height: Math.max(1, d.height * scale),
            maxWidth: "none",
          }}
        />
      </div>
    </dialog>
  );
}
