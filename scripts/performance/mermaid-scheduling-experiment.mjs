// No production scheduling changes. Real installed Mermaid + current layout
// module in Chromium; an explicit four-job burst models work already admitted
// near the viewport before a fast scroll. Not the full Reader virtualizer/IO.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { createServer } from "node:http";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = require("typescript");
const source = readFileSync("apps/web/features/conversations/mermaid-layout.ts", "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const mermaidFile = join(dirname(require.resolve("mermaid")), "mermaid.min.js");
const server = createServer((req, res) => {
  if (req.url === "/mermaid.js") { res.setHeader("Content-Type", "text/javascript"); res.end(readFileSync(mermaidFile)); return; }
  res.end('<!doctype html><style>body{margin:0;font:16px system-ui}#scroll{height:700px;overflow:auto}article{height:700px}</style><div id="scroll"><article>First</article><article>Second</article><article>Third</article><article>Fourth</article><article>End</article></div><script src="/mermaid.js"></script>');
});
await new Promise(r => server.listen(0, "127.0.0.1", r));
const browser = await require("@playwright/test").chromium.launch({ channel: "chrome", headless: true });
const results = [], shapes = new Map();
try {
  for (const wanted of [1, 3]) for (let round = 0; round < 3; round++) for (const policy of round % 2 ? ["idle", "priority", "fifo"] : ["fifo", "priority", "idle"]) {
    const page = await browser.newPage({ viewport: { width: 1100, height: 800 } });
    await page.goto(`http://127.0.0.1:${server.address().port}`); await page.waitForFunction(() => !!window.mermaid);
    await page.evaluate(({ compiled, policy, wanted }) => {
      const exports = {}, mermaid = window.mermaid;
      new Function("exports", "require", compiled)(exports, name => name === "mermaid" ? { default: mermaid } :
        { authenticationGeneration: () => 1, AUTH_GENERATION_CHANGED_EVENT: "synthetic-auth-change" });
      const longs = [], frames = [], inputs = [], calls = [], completions = [], drawings = [];
      const scroll = document.querySelector("#scroll"), slots = [...scroll.querySelectorAll("article")];
      let enteredAt;
      const observer = new PerformanceObserver(list => longs.push(...list.getEntries().map(e => e.duration)));
      observer.observe({ type: "longtask", buffered: false });
      let running = true, lastFrame = performance.now(), lastInput = performance.now();
      const frame = now => { frames.push(now - lastFrame); lastFrame = now; if (running) requestAnimationFrame(frame); };
      requestAnimationFrame(frame);
      scroll.addEventListener("wheel", event => {
        lastInput = performance.now(); inputs.push(Math.max(0, lastInput - event.timeStamp));
      }, { passive: true });
      const old = mermaid.render.bind(mermaid);
      mermaid.render = async (...args) => {
        const start = performance.now();
        try { return await old(...args); } finally { calls.push(performance.now() - start); }
      };
      const codes = Array.from({ length: 4 }, (_, graph) => "flowchart TB\n" + Array.from({ length: 60 }, (_, i) =>
        `n${i}["${graph} · 节点 ${i} mixed label"]${i < 59 ? ` --> n${i + 1}` : ""}`).join("\n"));
      const start = performance.now();
      const read = i => new Promise((resolve, reject) => exports.requestDiagram(codes[i], "light", result => {
        if ("error" in result) { reject(Error(result.error)); return; }
        completions.push({ i, ms: performance.now() - start, width: result.drawing.width, height: result.drawing.height });
        drawings.push(result.drawing);
        if (i === 0) { slots[wanted].scrollIntoView({ block: "start" }); enteredAt = performance.now() - start; }
        resolve(result);
      }));
      window.finished = (async () => {
        // The same scroll after the first drawing models ordinary progression
        // or a jump to the last diagram. Only check geometry when a slot frees.
        if (policy === "fifo") await Promise.all([0, 1, 2, 3].map(read));
        else {
          await read(0);
          const waiting = [1, 2, 3];
          while (waiting.length) {
            const top = scroll.getBoundingClientRect().top, distance = i => Math.abs(slots[i].getBoundingClientRect().top - top);
            waiting.sort((a, b) => distance(a) - distance(b));
            if (policy === "idle" && distance(waiting[0]) >= scroll.clientHeight) {
              const until = performance.now() + 400;
              while (performance.now() - lastInput < 120 && performance.now() < until) await new Promise(r => setTimeout(r, 25));
              await new Promise(r => requestIdleCallback(r, { timeout: 250 }));
              waiting.sort((a, b) => distance(a) - distance(b));
            }
            await read(waiting.shift());
          }
        }
        const before = calls.length, cacheStart = performance.now();
        await read(3);
        const cacheMs = performance.now() - cacheStart;
        await new Promise(r => setTimeout(r, 80)); running = false; observer.disconnect();
        // Structural equivalence checks are outside every timed sample.
        for (let i = 0; i < completions.length; i++) {
          const doc = new DOMParser().parseFromString(decodeURIComponent(drawings[i].uri.split(",").slice(1).join(",")), "image/svg+xml");
          completions[i].labels = [...doc.querySelectorAll("text")].map(n => n.textContent);
        }
        window.result = { policy, wanted, enteredAt, calls, completions, cacheMs, cachedRenderCalls: calls.length - before,
          maxLongMs: Math.max(0, ...longs), longCount: longs.length, maxFrameMs: Math.max(0, ...frames),
          maxWheelHandlerDelayMs: Math.max(0, ...inputs), wheelEvents: inputs.length };
      })().catch(error => { window.error = error.message; });
    }, { compiled, policy, wanted });
    await page.mouse.move(500, 350);
    for (let i = 0; i < 12; i++) { await page.mouse.wheel(0, i % 2 ? -120 : 160); await page.waitForTimeout(50); }
    await page.waitForFunction(() => window.result || window.error, undefined, { timeout: 90000 });
    const { result, error } = await page.evaluate(() => ({ result: window.result, error: window.error }));
    assert.equal(error, undefined); assert.equal(result.calls.length, 4); assert.equal(result.cachedRenderCalls, 0);
    for (const item of result.completions) {
      const shape = { width: item.width, height: item.height, labels: item.labels };
      if (!shapes.has(item.i)) shapes.set(item.i, shape); else assert.deepEqual(shape, shapes.get(item.i));
    }
    results.push({ round, ...result }); await page.close();
  }
  writeFileSync(join(process.env.TEMP, "mermaid-scheduling-viewport.json"), JSON.stringify({
    at: new Date().toISOString(), browser: browser.version(), results,
    boundary: "Current production layout, synthetic admission/prioritization wrapper, not a production queue candidate or full-reader acceptance.",
  }, null, 2));
  for (const wanted of [1, 3]) for (const policy of ["fifo", "priority", "idle"]) {
    const samples = results.filter(x => x.policy === policy && x.wanted === wanted), median = values => values.sort((a, b) => a - b)[1];
    console.log({ policy, wanted, wantedReadyMs: median(samples.map(s => s.completions.find(x => x.i === wanted).ms - s.enteredAt)),
      longestTaskMs: median(samples.map(s => s.maxLongMs)), maxWheelDelayMs: median(samples.map(s => s.maxWheelHandlerDelayMs)),
      cacheMs: median(samples.map(s => s.cacheMs)) });
  }
} finally { await browser.close(); await new Promise(r => server.close(r)); }
