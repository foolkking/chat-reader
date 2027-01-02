"use client";
import { useEffect, useRef, useState } from "react";

type Release = { version: string; sha256: string; origin: string; stale: boolean };
const base = "/api/extension-distribution/";
const post: RequestInit = { method: "POST", credentials: "same-origin", redirect: "error", cache: "no-store" };
const update = { "X-Reader-Extension-Update": "1" };
const maxBytes = 4 * 1024 ** 2;

function versionRank(version: string) {
  if (!/^(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){1,3}$/.test(version)) throw Error();
  const parts = version.split(".").map(Number);
  if (parts.some(n => n > 65535) || !parts.some(Boolean)) throw Error();
  // Compare fixed-width decimal segments, not lexical versions or a lossy 64-bit Number.
  return parts.map(n => String(n).padStart(5, "0")).join("").padEnd(20, "0");
}

function downloadSnapshot(headers: Headers, current: Release): Release {
  const version = headers.get("X-Reader-Extension-Version"), sha256 = headers.get("X-Reader-Extension-SHA256");
  const stale = headers.get("X-Reader-Extension-Stale");
  if (version === null && sha256 === null && stale === null) return current; // previous API: strict pin
  if (!version || !sha256 || !/^[0-9a-f]{64}$/.test(sha256) || (stale !== "0" && stale !== "1")) throw Error();
  if (version === current.version ? sha256 !== current.sha256 : versionRank(version) <= versionRank(current.version)) throw Error();
  return { origin: current.origin, version, sha256, stale: stale === "1" };
}

async function boundedBytes(response: Response) {
  if (Number(response.headers.get("content-length")) > maxBytes || !response.body) throw Error();
  const reader = response.body.getReader(), chunks: Uint8Array<ArrayBuffer>[] = [];
  let n = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      if ((n += value.byteLength) > maxBytes) { await reader.cancel(); throw Error(); }
      chunks.push(Uint8Array.from(value));
    }
  } finally { reader.releaseLock(); }
  if (n === 0) throw Error();
  const bytes = new Uint8Array(n);
  let at = 0;
  for (const chunk of chunks) { bytes.set(chunk, at); at += chunk.length; }
  return bytes.buffer;
}

export function ExtensionInstaller({ zh }: { zh: boolean }) {
  const [release, setRelease] = useState<Release | null>(null), [retry, setRetry] = useState(0);
  const [state, setState] = useState<"loading" | "ready" | "unavailable" | "building" | "failed">("loading");
  const [receipt, setReceipt] = useState(""), [changed, setChanged] = useState(false);
  const [localCache, setLocalCache] = useState(false);
  const life = useRef<AbortController | null>(null), active = useRef<Worker | null>(null), locked = useRef(false);
  useEffect(() => {
    const controller = new AbortController();
    life.current = controller;
    const init = async () => {
      try {
        const res = await fetch(base + "status", { ...post, headers: update, signal: controller.signal });
        if (!res.ok) throw Error();
        const data = await res.json();
        if (data.origin !== window.location.origin || typeof data.version !== "string" || typeof data.sha256 !== "string" ||
            !/^[0-9a-f]{64}$/.test(data.sha256) || typeof data.stale !== "boolean") throw Error();
        versionRank(data.version);
        const cached = res.headers.get("X-Reader-Extension-Status") === "local";
        if (cached) data.stale = false; // the cache is available; a download performs the live check
        if (!controller.signal.aborted) { setRelease(data); setLocalCache(cached); setState("ready"); }
      } catch { if (!controller.signal.aborted) setState("unavailable"); }
    };
    void init();
    return () => { controller.abort(); active.current?.terminate(); active.current = null; locked.current = false; };
  }, [retry]);

  const check = () => { setReceipt(""); setRelease(null); setLocalCache(false); setState("loading"); setRetry(n => n + 1); };
  async function download() {
    const signal = life.current?.signal;
    if (!release || !signal || signal.aborted || locked.current) return;
    locked.current = true; setState("building"); setReceipt(""); setChanged(false);
    function fail() {
      if (!signal?.aborted) { locked.current = false; setState("failed"); }
      active.current?.terminate(); active.current = null;
    }
    try {
      const response = await fetch(base + "template", { ...post, signal, headers: { ...update, "Content-Type": "application/json" },
        body: JSON.stringify({ version: release.version, sha256: release.sha256 }) });
      if (signal.aborted) return;
      if (response.status === 409) { locked.current = false; setChanged(true); check(); return; }
      if (!response.ok || response.headers.get("X-Reader-Install-Origin") !== window.location.origin) throw Error();
      const selected = downloadSnapshot(response.headers, release);
      const archive = await boundedBytes(response);
      if (signal.aborted) return;
      const worker = new Worker(new URL("./install-worker.ts", import.meta.url), { type: "module", name: "reader-extension-installer" });
      active.current = worker;
      worker.onerror = fail;
      worker.onmessageerror = fail;
      worker.onmessage = (event: MessageEvent<{ bytes?: ArrayBuffer; sha256?: string }>) => {
        if (signal.aborted) return;
        try {
          const { bytes, sha256 } = event.data;
          if (!(bytes instanceof ArrayBuffer) || !bytes.byteLength || !sha256 || !/^[0-9a-f]{64}$/.test(sha256)) throw Error();
          const href = URL.createObjectURL(new Blob([bytes], { type: "application/zip" }));
          const a = document.createElement("a");
          a.href = href; a.download = `chat-reader-${selected.version}-${location.host.replace(/[^a-z0-9.-]/gi, "_")}.zip`;
          document.body.appendChild(a);
          try { a.click(); } finally { a.remove(); window.setTimeout(() => URL.revokeObjectURL(href), 30_000); }
          setRelease(selected); setLocalCache(false); setReceipt(sha256); setState("ready");
          locked.current = false; worker.terminate(); active.current = null;
        } catch { fail(); }
      };
      worker.postMessage({ ...selected, archive }, [archive]);
    } catch { if (!signal.aborted) fail(); }
  }
  const t = (cn: string, en: string) => zh ? cn : en;
  return <section id="install" aria-label={t("本站插件安装包", "Extension for this Reader")} className="mb-3 border-b border-ui pb-3">
    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
      <div className="min-w-0 text-sm">
        <span className="font-medium">{t("本站插件", "Extension for this Reader")}{release ? ` · ${localCache ? t("缓存 ", "cached ") : ""}${release.version}` : ""}</span>
      </div>
      {release ? <button type="button" className="btn-secondary min-h-11 px-3" disabled={state === "building"} onClick={() => void download()}>
        {state === "building" ? t("正在检查更新并打包…", "Checking for updates and packaging…") : t("下载安装包", "Download ZIP")}
      </button> : null}
    </div>
    <div aria-live="polite" className="text-xs text-secondary">
      {state === "loading" ? t("正在检查可用版本…", "Checking available release…") : null}
      {state === "ready" && localCache ? <p>{t("显示的是本机缓存版本；点击下载会检查更新并打包最新已核验版本。", "Showing the local cache; downloading checks for updates and packages the latest verified release.")}</p> : null}
      {state === "unavailable" ? <>{t("暂时无法取得已验证的安装包。", "No verified installer is available right now.")}{" "}
        <button type="button" className="min-h-11 text-accent" onClick={check}>{t("重新检查", "Check again")}</button></> : null}
      {state === "ready" && !changed && release?.stale ? <p>{t("当前提供上次验证的版本，暂时无法确认是否最新。", "Last verified release; the latest version could not be confirmed.")}</p> : null}
      {state === "ready" && !receipt && changed && release ? <p>{t("可用版本已变化，请下载这里显示的版本。", "The release changed. Download the version now shown.")}</p> : null}
      {state === "failed" ? <p>{t("没有生成安装包。请重新检查版本后再试。", "No installer was created. Check the release and try again.")}{" "}
        <button type="button" className="min-h-11 text-accent" onClick={check}>{t("重新检查", "Check again")}</button></p> : null}
      {receipt ? <p>{t("安装包已交给浏览器下载，尚未安装。", "Download requested; the extension has not been installed.")}</p> : null}
    </div>
    {release ? <details className="text-xs text-secondary">
      <summary className="w-fit cursor-pointer py-2 text-accent">{t("如何安装或更新", "Installation and updates")}</summary>
      <p>{t("首次安装：解压 ZIP，在扩展管理页开启开发者模式，加载含 manifest.json 的目录，然后在本站配对。", "First install: extract the ZIP, enable developer mode on the extensions page, load the folder containing manifest.json, then pair with this Reader.")}</p>
      <p className="mt-1">{t("更新：用本站新版替换原目录，重新加载扩展并刷新 ChatGPT，不必卸载。换绑其他域名需重新配对。", "Update: replace the original folder with this site's new version, reload the extension and refresh ChatGPT. Do not uninstall. A different site requires pairing again.")}</p>
      {receipt ? <p className="mt-1 break-all">ZIP SHA-256: <code>{receipt}</code></p> : null}
    </details> : null}
  </section>;
}
