// Installed PDF.js and its real browser Worker/canvas, synthetic PDF and local
// range server. Controlled 45ms RTT is a comparison, not production latency.
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { deflateSync } from "node:zlib";
const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const pdfRoot = dirname(require.resolve("pdfjs-dist/package.json"));
const { chromium } = require("@playwright/test");
const startup = process.argv.includes("--startup");
function makePdf(image) {
  const objects = [null, "<< /Type /Catalog /Pages 2 0 R >>", ""];
  const stream = (bytes, meta = "") => Buffer.concat([Buffer.from(`<< /Length ${bytes.length} ${meta} >>\nstream\n`), bytes, Buffer.from("\nendstream")]);
  if (image) {
    let seed = 917;
    const pixels = Buffer.alloc(800 * 600 * 3);
    for (let i = 0; i < pixels.length; i++) { seed ^= seed << 13; seed ^= seed >>> 17; seed ^= seed << 5; pixels[i] = seed & 255; }
    objects.push(stream(deflateSync(pixels), "/Type /XObject /Subtype /Image /Width 800 /Height 600 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode"));
  }
  const pageIds = [];
  for (let i = 0; i < 30; i++) {
    const page = objects.length, content = page + 1;
    pageIds.push(page);
    objects.push(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << ${image ? "/XObject << /Im0 3 0 R >>" : ""} >> /Contents ${content} 0 R >>`);
    const drawing = image ? "q 500 0 0 375 30 390 cm /Im0 Do Q\n" : "0.2 0.4 0.6 rg 50 50 480 640 re f\n";
    objects.push(stream(Buffer.from(drawing + ("% synthetic producer comment\n".repeat(8000)))));
  }
  objects[2] = `<< /Type /Pages /Count 30 /Kids [${pageIds.map(i => `${i} 0 R`).join(" ")}] >>`;
  const chunks = [Buffer.from("%PDF-1.7\n")], offsets = [0];
  let size = chunks[0].length;
  for (let i = 1; i < objects.length; i++) {
    offsets.push(size);
    const body = Buffer.concat([Buffer.from(`${i} 0 obj\n`), Buffer.from(objects[i]), Buffer.from("\nendobj\n")]);
    chunks.push(body); size += body.length;
  }
  chunks.push(Buffer.from(`xref\n0 ${objects.length}\n0000000000 65535 f \n${offsets.slice(1).map(n => `${String(n).padStart(10, "0")} 00000 n \n`).join("")}trailer\n<< /Size ${objects.length} /Root 1 0 R >>\nstartxref\n${size}\n%%EOF`));
  return Buffer.concat(chunks);
}
const fixtures = { vector: makePdf(false), raster: makePdf(true) }, traces = new Map();
const server = createServer((req, res) => {
  const url = new URL(req.url, "http://localhost");
  if (url.pathname.endsWith(".mjs")) {
    const file = url.pathname === "/pdf.mjs" ? "pdf.mjs" : "pdf.worker.mjs";
    const send = () => { res.writeHead(200, { "Content-Type": "text/javascript", "Cache-Control": "no-store" }); res.end(readFileSync(join(pdfRoot, "build", file))); };
    if (startup && file === "pdf.mjs") setTimeout(send, 180); else send();
    return;
  }
  if (url.pathname === "/metadata") { setTimeout(() => res.end("{}"), 300); return; }
  if (url.pathname === "/fixture.pdf") {
    const bytes = fixtures[url.searchParams.get("kind")], id = url.searchParams.get("id");
    const trace = traces.get(id) ?? []; traces.set(id, trace);
    const entry = { range: req.headers.range ?? null, written: 0 }; trace.push(entry);
    const range = /^bytes=(\d+)-(\d+)$/.exec(req.headers.range ?? "");
    const start = range ? +range[1] : 0, end = range ? Math.min(+range[2], bytes.length - 1) : bytes.length - 1;
    const headers = { "Content-Type": "application/pdf", "Accept-Ranges": "bytes", "Cache-Control": "no-store",
      "Content-Length": String(end - start + 1), ...(range ? { "Content-Range": `bytes ${start}-${end}/${bytes.length}` } : {}) };
    const timer = setTimeout(() => {
      res.writeHead(range ? 206 : 200, headers); res.flushHeaders();
      if (range) { entry.written = end - start + 1; res.end(bytes.subarray(start, end + 1)); }
      else {
        // Slow complete response permits PDF.js to stop it after range admission.
        let offset = 0;
        const chunk = setInterval(() => {
          const next = Math.min(bytes.length, offset + 16384);
          entry.written += next - offset; res.write(bytes.subarray(offset, next)); offset = next;
          if (offset === bytes.length) { clearInterval(chunk); res.end(); }
        }, 10);
        res.on("close", () => clearInterval(chunk));
      }
    }, 45);
    res.on("close", () => clearTimeout(timer)); return;
  }
  res.end('<!doctype html><canvas id="pdf"></canvas>');
});
await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
const browser = await chromium.launch({ channel: "chrome", headless: true });
const results = [];
try {
  let page = await browser.newPage();
  await page.goto(origin);
  if (!startup) await page.evaluate(async () => { window.pdfjs = await import("/pdf.mjs"); window.pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.mjs"; });
  let iteration = 0;
  for (const kind of startup ? ["vector"] : Object.keys(fixtures)) {
    let expected;
    for (let round = 0; round < 5; round++) for (const variant of round % 2
      ? startup ? [true, false] : [256, 128, 64] : startup ? [false, true] : [64, 128, 256]) {
      const chunk = startup ? 64 : variant;
      if (startup) { await page.close(); page = await browser.newPage(); await page.goto(origin); }
      const id = String(++iteration);
      const timing = await page.evaluate(async ({ id, kind, chunk, startup, early }) => {
        const start = performance.now();
        if (startup) {
          let pending = early ? import("/pdf.mjs?id=" + id) : null;
          await fetch("/metadata");
          window.pdfjs = await (pending ?? import("/pdf.mjs?id=" + id));
          window.pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.mjs";
        }
        const task = window.pdfjs.getDocument({ url: `/fixture.pdf?id=${id}&kind=${kind}`, disableStream: true, disableAutoFetch: true,
          rangeChunkSize: chunk * 1024, useWasm: false });
        try {
          const doc = await task.promise, loaded = performance.now();
          const page = await doc.getPage(1), canvas = document.querySelector("canvas");
          const viewport = page.getViewport({ scale: 0.5 }); canvas.width = viewport.width; canvas.height = viewport.height;
          await page.render({ canvas, viewport }).promise;
          const rendered = performance.now();
          const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
          const hash = [...new Uint8Array(await crypto.subtle.digest("SHA-256", pixels))].map(v => v.toString(16).padStart(2, "0")).join("");
          return { loadMs: loaded - start, firstPageMs: rendered - start, hash, pages: doc.numPages };
        } finally { await task.destroy(); }
      }, { id, kind, chunk, startup, early: variant === true });
      expected ??= timing.hash; assert.equal(timing.hash, expected); assert.equal(timing.pages, 30);
      const trace = traces.get(id);
      results.push({ kind, round, early: startup ? variant : undefined, chunkKiB: chunk, ...timing, requests: trace.length, bytes: trace.reduce((sum, r) => sum + r.written, 0), trace });
    }
  }
  writeFileSync(join(process.env.TEMP, startup ? "pdf-startup-compare.json" : "pdf-range-compare.json"), JSON.stringify({ browser: browser.version(), rttMs: 45, startup, moduleDelayMs: startup ? 180 : 0, metadataDelayMs: startup ? 300 : 0, results }, null, 2));
  for (const kind of startup ? ["vector"] : Object.keys(fixtures)) for (const variant of startup ? [false, true] : [64, 128, 256]) {
    const rows = results.filter(r => r.kind === kind && (startup ? r.early === variant : r.chunkKiB === variant)), median = key => rows.map(r => r[key]).sort((a, b) => a - b)[2];
    console.log({ kind, variant, firstPageMs: median("firstPageMs"), bytes: median("bytes"), requests: median("requests") });
  }
} finally { await browser.close(); await new Promise(resolve => server.close(resolve)); }
