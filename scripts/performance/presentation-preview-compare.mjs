// Actual Worker handler + fflate; Node delivery is an adapter, not a browser
// first-paint/network benchmark. All inputs are deterministic synthetic files.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { createServer } from "node:http";
const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = require("typescript"), zip = require("fflate");
const file = "apps/web/features/attachments/complex-attachment-worker.ts";
const baseline = execFileSync("git", ["show", "8960a358:" + file], { encoding: "utf8" });
let current = readFileSync(file, "utf8");
if (process.argv.includes("--experiment"))
  current = baseline.replace("unzipSync(source)", `unzipSync(source, kind === "presentation" ? {
    filter: file => filename.toLowerCase().endsWith(".odp") ? file.name === "content.xml"
      : file.name === "ppt/presentation.xml" || file.name === "ppt/_rels/presentation.xml.rels"
        || /^ppt\\/slides\\/[^/]+\\.xml$/i.test(file.name)
  } : undefined)`);
const out = resolve(process.env.TEMP, process.argv.includes("--experiment") ? "presentation-experiment.json" : "presentation-final.json");
function compile(source) {
  const self = {};
  let reply, inflated = 0;
  self.postMessage = value => { reply = value; };
  const imports = name => name === "fflate" ? { ...zip, unzipSync(...args) {
    const files = zip.unzipSync(...args);
    inflated = Object.values(files).reduce((size, bytes) => size + bytes.byteLength, 0);
    return files;
  } } : require(name);
  new Function("require", "exports", "self", ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText)(imports, {}, self);
  return bytes => {
    const start = performance.now();
    self.onmessage({ data: { requestId: "synthetic", kind: "presentation", filename: bytes.name, bytes: bytes.zip.buffer } });
    const ms = performance.now() - start;
    assert.equal(reply?.ok, true, reply?.error);
    return { ms, inflated, result: reply.result };
  };
}
const old = compile(baseline), candidate = compile(current);
const media = new Uint8Array(3 * 1024 * 1024);
for (let i = 0; i < media.length; i++) media[i] = ((i % 16384) * 31 + Math.floor(i / 97)) % 256;
const fixtures = [];
for (const format of ["pptx", "odp"]) {
  const files = {};
  for (let i = 0; i < 16; i++) files[`media/image${i}.bin`] = media;
  if (format === "pptx") {
    const ids = [];
    const relationships = [];
    for (let i = 0; i < 80; i++) {
      ids.unshift(`<p:sldId id="${256+i}" r:id="r${i}"/>`);
      relationships.push(`<Relationship Id="r${i}" Target="slides/slide${i}.xml"/>`);
      files[`ppt/slides/slide${i}.xml`] = zip.strToU8(`<p:sld><a:p><a:r><a:t>标题 ${i} &amp; original</a:t></a:r></a:p></p:sld>`);
    }
    files["ppt/presentation.xml"] = zip.strToU8(`<p:sldIdLst>${ids.join("")}</p:sldIdLst>`);
    files["ppt/_rels/presentation.xml.rels"] = zip.strToU8(`<Relationships>${relationships.join("")}</Relationships>`);
  } else files["content.xml"] = zip.strToU8(Array.from({ length: 80 }, (_, i) => `<draw:page><text:p>标题 ${i} &amp; original</text:p></draw:page>`).join(""));
  fixtures.push({ name: "synthetic." + format, zip: zip.zipSync(files) });
}
const results = [];
if (process.argv.includes("--browser")) {
  const browserZip = readFileSync(resolve(require.resolve("fflate/package.json"), "../esm/browser.js"), "utf8");
  const modules = Object.fromEntries(Object.entries({ old: baseline, candidate: current }).map(([name, input]) =>
    ["/" + name + ".mjs", ts.transpileModule(input, { compilerOptions: {
      target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext,
    } }).outputText.replaceAll('"fflate"', '"/fflate.mjs"')]));
  const server = createServer((req, res) => {
    res.setHeader("Content-Type", "text/javascript");
    if (req.url === "/fflate.mjs") res.end(browserZip);
    else if (modules[req.url]) res.end(modules[req.url]);
    else { res.setHeader("Content-Type", "text/html"); res.end("<!doctype html><p>Isolated presentation Worker benchmark</p>"); }
  });
  await new Promise(r => server.listen(0, "127.0.0.1", r));
  const browser = await require("@playwright/test").chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage(); await page.goto(`http://127.0.0.1:${server.address().port}`);
    for (const fixture of fixtures) {
      const expected = old(fixture).result, samples = { old: [], candidate: [] };
      for (let i = 0; i < 5; i++) for (const key of i % 2 ? ["candidate", "old"] : ["old", "candidate"]) {
        const value = await page.evaluate(({ key, name, bytes }) => new Promise((resolve, reject) => {
          const start = performance.now(), worker = new Worker("/" + key + ".mjs", { type: "module" });
          worker.onmessage = ({ data }) => { worker.terminate(); resolve({ ms: performance.now() - start, ...data }); };
          worker.onerror = e => { worker.terminate(); reject(Error(e.message)); };
          const buffer = new Uint8Array(bytes).buffer;
          worker.postMessage({ requestId: "synthetic", kind: "presentation", filename: name, bytes: buffer }, [buffer]);
        }), { key, name: fixture.name, bytes: [...fixture.zip] });
        assert.equal(value.ok, true, value.error); assert.deepEqual(value.result, expected); samples[key].push(value.ms);
      }
      results.push({ name: fixture.name, samples, outputEqual: true });
    }
    writeFileSync(resolve(process.env.TEMP, "presentation-browser.json"), JSON.stringify({ browser: browser.version(), results }, null, 2));
    console.log(JSON.stringify(results.map(r => ({ name: r.name, medians: Object.fromEntries(Object.entries(r.samples)
      .map(([key, samples]) => [key, [...samples].sort((a, b) => a - b)[2]])) })), null, 2));
  } finally { await browser.close(); await new Promise(r => server.close(r)); }
  process.exit(0);
}
for (const fixture of fixtures) {
  assert.deepEqual(candidate(fixture).result, old(fixture).result);
  const samples = { old: [], candidate: [] };
  for (let i = 0; i < 9; i++) for (const key of i % 2 ? ["candidate", "old"] : ["old", "candidate"]) {
    const { ms, inflated } = (key === "old" ? old : candidate)(fixture);
    samples[key].push({ ms, inflated });
  }
  results.push({ format: fixture.name, compressedBytes: fixture.zip.byteLength, outputEqual: true, samples });
}
writeFileSync(out, JSON.stringify({ at: new Date().toISOString(), node: process.version, baseline: "8960a358", results }, null, 2));
for (const result of results) console.log(result.format, Object.fromEntries(Object.entries(result.samples).map(([k, s]) =>
  [k, { medianMs: s.map(x => x.ms).sort((a, b) => a - b)[4], inflatedBytes: s[0].inflated }])));
console.log(out);
