import { execFileSync } from "node:child_process";
import { exercise } from "./markdown-stress-interactions.mjs";
// Local browser performance gate; the supplied stress document is input, never a network source.
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { createServer } from "node:http";
import { createHash } from "node:crypto";
import assert from "node:assert/strict";
const [repo, file, out] = process.argv.slice(2),
  web = path.join(repo, "apps/web"),
  req = createRequire(path.resolve(web, "package.json"));
const baseTemp = fs.realpathSync(process.env.TEMP || process.env.TMP || "");
const within = (parent, child) => {
  const r = path.relative(parent, child);
  return (
    r && !path.isAbsolute(r) && r !== ".." && !r.startsWith(".." + path.sep)
  );
};
assert(
  within(baseTemp, path.resolve(out)),
  "Output must be a child of the task TEMP directory.",
);
if (process.platform === "win32")
  assert(
    ["C:/Users/86182/Desktop/wkkk", "E:/chat-reader-temp"].some((p) =>
      within(p, baseTemp),
    ),
    "Use an approved task temp directory.",
  );
fs.mkdirSync(out, { recursive: true });
assert(
  within(baseTemp, fs.realpathSync(out)),
  "Output resolves outside the task directory.",
);
const put = (n, s) => fs.writeFileSync(path.join(out, n), s);
const slash = (s) => s.replaceAll("\\", "/");
const input = fs.readFileSync(file, "utf8"),
  digest = createHash("sha256").update(input).digest("hex");
const blocks = JSON.parse(
  execFileSync(
    "python",
    [
      "-B",
      "-c",
      'import dataclasses,json,sys; from app.services.canonical.block_builder import iter_basic_render_blocks; print(json.dumps([dict(dataclasses.asdict(b),block_index=i,id="synthetic-"+str(i)) for i,b in enumerate(iter_basic_render_blocks(sys.stdin.buffer.read().decode("utf8")))]))',
    ],
    {
      cwd: path.join(repo, "apps/api"),
      input: Buffer.from(input),
      maxBuffer: 8 * 1024 * 1024,
    },
  ),
);
const components = slash(
  path.resolve(web, "features/conversations/markdown-renderer.tsx"),
);
put(
  "entry.tsx",
  `import React from 'react';import {createRoot} from 'react-dom/client';import {QueryClient,QueryClientProvider} from '@tanstack/react-query';const qc=new QueryClient({defaultOptions:{queries:{retry:false}}});import {MarkdownRenderer} from ${JSON.stringify(components)};import {AssistantMessageRenderer} from ${JSON.stringify(slash(path.resolve(web, "features/conversations/assistant-message-renderer.tsx")))};const root=createRoot(document.getElementById('root'));window.canonical=(md,blocks)=>root.render(<QueryClientProvider client={qc}><article key={++count} data-message-id="fixture"><AssistantMessageRenderer message={{id:'fixture',role:'assistant',current_version:{id:'qa-v',display_text:md},char_count:md.length,block_count:blocks.length}} blocks={blocks}/></article></QueryClientProvider>);let count=0;window.draw=(md,theme='light')=>{document.documentElement.dataset.theme=theme;document.documentElement.classList.toggle('dark',theme==='dark');window.gateTheme=theme;root.render(<QueryClientProvider client={qc}><article key={++count} data-message-id="fixture"><MarkdownRenderer text={md} isAssistant={false} scopeId="stress" /></article></QueryClientProvider>);};`,
);
put(
  "prefs.mjs",
  `export const usePreferences=()=>({resolvedLocale:'zh-CN',resolvedTheme:window.gateTheme??'light',t:k=>k});export const useTranslations=()=>k=>k;`,
);
put("mer.mjs", `export default window.mermaid;`);
put(
  "ts.cjs",
  `const ts=require(${JSON.stringify(req.resolve("typescript"))});module.exports=function(s){return ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext,jsx:ts.JsxEmit.ReactJSX}}).outputText};`,
);
const webpack = req("next/dist/compiled/webpack/webpack").webpack;
if (!process.env.GATE_REUSE)
  await new Promise((yes, no) =>
    webpack(
      {
        mode: "production",
        context: repo,
        entry: path.resolve(out, "entry.tsx"),
        output: { path: path.resolve(out), filename: "bundle.js" },
        optimization: { minimize: false },
        resolve: {
          extensions: [".tsx", ".ts", ".mjs", ".js"],
          modules: [
            "node_modules",
            path.resolve(web, "node_modules"),
            path.resolve(repo, "node_modules"),
          ],
          alias: {
            "word-extractor/lib/word-ole-extractor$": false,
            "word-extractor/lib/buffer-reader$": false,
            mermaid$: path.resolve(out, "mer.mjs"),
            "../../components/preferences-provider$": path.resolve(
              out,
              "prefs.mjs",
            ),
            "./preferences-provider$": path.resolve(out, "prefs.mjs"),
            react$: req.resolve("react"),
            "react-dom$": req.resolve("react-dom"),
            "react-dom/client$": req.resolve("react-dom/client"),
          },
        },
        module: {
          rules: [
            {
              test: /\.tsx?$/,
              exclude: /node_modules/,
              use: path.resolve(out, "ts.cjs"),
            },
          ],
        },
      },
      (e, s) =>
        e || s.hasErrors()
          ? no(e || Error(s.toString({ all: false, errors: true })))
          : yes(),
    ),
  );
const css = req("postcss"),
  tw = req("tailwindcss");
put(
  "styles.css",
  (
    await css([
      tw({
        content: [
          components,
          slash(path.resolve(web, "features/conversations/mermaid-*.tsx")),
        ],
        theme: { extend: {} },
        plugins: [],
      }),
    ]).process(fs.readFileSync(path.resolve(web, "app/globals.css"), "utf8"), {
      from: path.resolve(web, "app/globals.css"),
    })
  ).css,
);
const server = createServer((r, res) => {
  const pathname = new URL(r.url, "http://localhost").pathname;
  const f =
    pathname === "/mer.js"
      ? path.join(path.dirname(req.resolve("mermaid")), "mermaid.min.js")
      : /^\/[\w.-]+\.(?:js|css)$/.test(pathname)
        ? path.join(out, pathname.slice(1))
        : null;
  if (f && fs.existsSync(f)) {
    res.setHeader(
      "Content-Type",
      f.endsWith(".css") ? "text/css" : "text/javascript",
    );
    fs.createReadStream(f).pipe(res);
  } else if (pathname === "/") {
    res.setHeader("Content-Type", "text/html; charset=utf-8");
    res.end(
      '<meta name="viewport" content="width=device-width"><link rel="stylesheet" href="styles.css"><style>body{margin:0;background:var(--page);color:var(--text-primary);font:16px system-ui}main{height:96vh;overflow:auto;padding:0 12px}article{max-width:860px;margin:auto}</style><main data-reader-scroll-root="true" id="root"></main><script>window.process={env:{NODE_ENV:"production"}}</script><script src="mer.js"></script><script src="bundle.js"></script>',
    );
  } else {
    res.statusCode = 404;
    res.end();
  }
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = "http://127.0.0.1:" + server.address().port;
const browser = await req("@playwright/test").chromium.launch({
  channel: "chrome",
  headless: true,
});
const result = { documentSha256: digest, env: browser.version(), cases: [] };
try {
  for (const [width, theme] of [
    [1200, "light"],
    [375, "dark"],
    [375, "light"],
    [1200, "dark"],
  ].slice(0, Number(process.env.READER_STRESS_CASES || 4))) {
    const page = await browser.newPage({
      viewport: { width, height: 800 },
      deviceScaleFactor: 1,
    });
    await page.route("**/*", (r) =>
      r.request().url().startsWith(base) ||
      r.request().url().startsWith("data:")
        ? r.continue()
        : r.abort(),
    );
    page.on("pageerror", (e) => console.error("pageerror", e.message));
    await page.goto(base);
    await page.waitForFunction(() => !!window.draw);
    const cdp = await page.context().newCDPSession(page);
    await cdp.send("Performance.enable");
    await page.evaluate(() => {
      window.calls = [];
      window.longs = [];
      new PerformanceObserver((l) =>
        l
          .getEntries()
          .forEach((e) => window.longs.push(Math.round(e.duration))),
      ).observe({ type: "longtask", buffered: false });
      const m = window.mermaid,
        old = m.render.bind(m);
      m.render = async (id, code, ...args) => {
        const i = window.calls.push({ ms: 0, ok: false }) - 1,
          t = performance.now();
        try {
          const r = await old(id, code, ...args);
          window.calls[i].ok = true;
          return r;
        } finally {
          window.calls[i].ms = Math.round(performance.now() - t);
        }
      };
    });
    const section = (id, next) =>
      input.slice(
        input.indexOf("### " + id + " ·"),
        input.indexOf("### " + next + " ·"),
      );
    const focus = section("T09.3", "T09.4");
    const diagram = focus.match(/```mermaid\r?\n([\s\S]*?)\r?\n```/)[1];
    const stages = await page.evaluate(async (code) => {
      mermaid.initialize({
        securityLevel: "strict",
        startOnLoad: false,
        suppressErrorRendering: true,
      });
      const st = {};
      const variants = {
        raw: code,
        htmlOnly: 'flowchart TD\nA["A<br/>B"] --> B',
        cylinder: 'flowchart TD\n Init --> Data[("Trajectory<br/>dataset")]',
        end: "flowchart TD\nReport ==> End([结束 / End])",
        edge: 'flowchart TD\nCheck -->|否 / No| Invalid["记录 invalid entry"]',
      };
      for (const [k, v] of Object.entries(variants)) {
        try {
          await mermaid.parse(v);
          const { svg } = await mermaid.render("qa" + k, v);
          const doc = new DOMParser().parseFromString(svg, "image/svg+xml");
          const img = new Image();
          img.src =
            "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
          await img.decode();
          st[k] = {
            parsed: true,
            xml: !doc.querySelector("parsererror"),
            decode: [img.naturalWidth, img.naturalHeight],
          };
        } catch (e) {
          st[k] = { error: String(e.message || e).slice(0, 400) };
        }
      }
      return st;
    }, diagram);
    await page.evaluate(
      ({ s, t }) => {
        window.calls = [];
        window.longs = [];
        window.draw(s, t);
      },
      { s: focus, t: theme },
    );
    const chart = page.getByTestId("mermaid-diagram").first();
    await chart.waitFor({ timeout: 25000 });
    await page.waitForFunction(() =>
      document.querySelector(
        '[data-testid="mermaid-diagram"] img, .reader-mermaid-error',
      ),
    );
    await page.screenshot({
      path: path.join(out, `T09.3-${width}-${theme}.png`),
    });
    const initial = await page
      .locator('[data-testid="mermaid-diagram"] img')
      .evaluateAll((a) => a.map((n) => [n.naturalWidth, n.naturalHeight]));
    const workload =
      section("T09.1", "T09.4") +
      "\n\n" +
      section("T09.8", "T09.9") +
      "\n\n" +
      input.slice(input.indexOf("### T16.4"), input.indexOf('<a id="t17"'));
    await page.evaluate(
      ({ s, t }) => {
        window.calls = [];
        window.longs = [];
        window.draw(s, t);
      },
      { s: workload, t: theme },
    );
    await page.waitForTimeout(1200);
    const calls = () =>
      page.evaluate(() => ({
        layouts: window.calls.length,
        longTasks: window.longs.length,
        maxLong: Math.max(0, ...window.longs),
      }));
    const near = await calls();
    for (const d of await page.getByTestId("mermaid-diagram").all()) {
      await d.scrollIntoViewIfNeeded();
      await d
        .locator("img,.text-xs[role=status]")
        .first()
        .waitFor({ timeout: 3000 })
        .catch(() => {});
      await page.waitForTimeout(230);
    }
    await page.waitForTimeout(1400);
    const visited = await calls();
    await page.setViewportSize({ width: width - 15, height: 800 });
    await page.waitForTimeout(200);
    const resized = await calls();
    await page.evaluate(({ s, t }) => window.draw(s, t), {
      s: workload,
      t: theme,
    });
    for (const d of await page.getByTestId("mermaid-diagram").all()) {
      await d.scrollIntoViewIfNeeded();
      await page.waitForTimeout(180);
    }
    await page.waitForTimeout(800);
    const warm = await calls();
    const metric = Object.fromEntries(
      (await cdp.send("Performance.getMetrics")).metrics
        .filter((m) =>
          [
            "LayoutCount",
            "RecalcStyleCount",
            "TaskDuration",
            "LayoutDuration",
          ].includes(m.name),
        )
        .map((m) => [m.name, m.value]),
    );
    const documentSections =
      input.slice(input.indexOf("## T00"), input.indexOf('<a id="t03"')) +
      "\n\n" +
      input.slice(input.indexOf('<a id="t12"'), input.indexOf('<a id="t13"'));
    await page.evaluate(({ s, t }) => window.draw(s, t), {
      s: documentSections,
      t: theme,
    });
    const link = page.locator('a[href="#t02"]').first();
    await link.waitFor();
    await link.click();
    await page
      .waitForFunction(
        () => !!document.querySelector("[data-reader-fragment-focus]"),
        null,
        { timeout: 3500 },
      )
      .catch(() => {});
    const anchor = await page.evaluate(() => ({
      scroll: document.querySelector("main").scrollTop,
      hash: location.hash,
      highlight: !!document.querySelector("[data-reader-fragment-focus]"),
    }));
    const interactions = await exercise({
      page,
      input,
      blocks,
      theme,
      path,
      out,
      width,
    });
    result.cases.push({
      interactions,
      width,
      theme,
      stages,
      initial,
      near,
      visited,
      resized,
      warm,
      metric,
      anchor,
    });
    put("result.json", JSON.stringify(result, null, 2));
    await page.close();
  }
} finally {
  await browser.close();
  server.close();
}
console.log("Recorded", result.cases.length, "cases");

const failed = result.cases.flatMap((c) =>
  Object.entries(c.interactions)
    .filter(([, v]) => !v.ok)
    .map(([k, v]) => [c.width, c.theme, k, v.error]),
);
if (failed.length) {
  console.error(failed);
  process.exitCode = 1;
}
