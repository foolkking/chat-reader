// Four independent pipelines, exact same inputs, five repetitions by default.
// No network or user documents. Baseline dependencies are a frozen install.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, resolve, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import os from "node:os";
const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const baseline = process.env.BASELINE_DEPS;
const output = process.env.PERF_OUTPUT;
assert.ok(baseline && output, "Set BASELINE_DEPS (frozen baseline install) and PERF_OUTPUT");
const baseSha = "2c4fc515e1726735a51c7d171a5475672243fbb3";
const mathPath = "apps/web/features/rich-markdown/remark-ai-math-compatibility.ts";
const oldMath = execFileSync("git", ["show", `${baseSha}:${mathPath}`], { cwd: root, encoding: "utf8" });
const newMath = readFileSync(join(root, mathPath), "utf8");
const digest = value => createHash("sha256").update(typeof value === "string" ? value : JSON.stringify(value)).digest("hex");
const stats = values => {
  const sorted = [...values].sort((a, b) => a - b);
  return { median: sorted[Math.floor(sorted.length / 2)], min: sorted[0], max: sorted.at(-1) };
};
function table(rows, kind) {
  const cell = (r, c) => kind === "math" ? `$\\frac{x_{${r}}}{y_{${c}}}$`
    : kind === "rich" ? `**格 ${r}** [资料](https://example.test/${c}) \`code\`` : `R${r}C${c} 数据文本`;
  return `| ${Array.from({ length: 8 }, (_, c) => `字段${c + 1}`).join(" | ")} |\n| ${Array(8).fill("---").join(" | ")} |\n`
    + Array.from({ length: rows }, (_, r) => `| ${Array.from({ length: 8 }, (_, c) => cell(r + 1, c + 1)).join(" | ")} |`).join("\n");
}
async function pipeline(deps, mathText) {
  const require = createRequire(join(deps, "apps/web/package.json"));
  const ts = require("typescript");
  const rr = createRequire(require.resolve("react-markdown"));
  const load = async name => import(pathToFileURL(rr.resolve(name)).href);
  const { unified } = await load("unified");
  const parse = (await load("remark-parse")).default;
  const rehype = (await load("remark-rehype")).default;
  const modules = new Map();
  async function module(path) {
    if (modules.has(path)) return modules.get(path);
    let text = path === join(root, mathPath) ? mathText : readFileSync(path, "utf8");
    let code = ts.transpileModule(text, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText;
    for (const match of code.matchAll(/from ["']([^"']+)["']/g)) {
      const spec = match[1];
      const href = spec.startsWith(".") ? await module(resolve(dirname(path), spec + ".ts")) : pathToFileURL(require.resolve(spec)).href;
      code = code.replace(match[0], `from ${JSON.stringify(href)}`);
    }
    const href = "data:text/javascript;base64," + Buffer.from(code).toString("base64");
    modules.set(path, href);
    return href;
  }
  const config = await import(await module(join(root, "apps/web/features/rich-markdown/rich-markdown-config.ts")));
  const math = await import(await module(join(root, mathPath)));
  const p = unified().use(parse).use(config.richMarkdownRemarkPlugins());
  const h = unified().use(parse).use(config.richMarkdownRemarkPlugins()).use(rehype, config.richMarkdownRehypeOptions("comparison")).use(config.scopedRichMarkdownRehypePlugins("comparison"));
  const counts = { escaped: 0, bare: 0 };
  const code = ts.transpileModule(mathText.replaceAll("source.matchAll(ESCAPED_DISPLAY_MATH)", 'counted(source,ESCAPED_DISPLAY_MATH,"escaped")')
    .replaceAll("source.matchAll(BARE_BRACKET_DISPLAY)", 'counted(source,BARE_BRACKET_DISPLAY,"bare")'),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
  const mod = {};
  new Function("exports", "counted", code)(mod, (s, regex, k) => { counts[k]++; return s.matchAll(regex); });
  return { p, h, math: math.remarkAiMathCompatibility(), counted: mod.remarkAiMathCompatibility(), counts };
}
const variants = { A: await pipeline(baseline, oldMath), B: await pipeline(root, oldMath), C: await pipeline(baseline, newMath), D: await pipeline(root, newMath) };
const boundaries = [
  "", "普通段落 **文字** (2026-12-03) `\\(x\\)`",
  String.raw`\[
\frac{a}{b}
\]

[
x
===
# \sum_i y_i
]

\[
z^2
\]`,
  "> \\[\n> x^2\n> \\]\n\n- first\n\n  [\n  \\frac{x}{y}\n  ]",
  "\\[\r\nx^2\r\n\\]\r\n\r\n[\r\n\\alpha\r\n]\r\n",
  "```\n[\n\\alpha\n]\n```\n\n`\\(x\\)`\n\n<div>\n[\n\\alpha\n]\n</div>",
  "It costs $ 5 or $5 and more. \\(a^2\\), (1/3), $5 and $10, [x](https://example.test).",
  "| 空 | 尾 | |\n| :--- | ---: | --- |\n| a\\|b | `c\\|d` | |\n\n> | a | b |\n> |---|---|\n> | $x^2$ | \\(y\\) |",
  "| a | b |\n|---|---|\n| [a][r] | [^1] |\n\n[r]: https://example.test\n[^1]: footnote\n\n> [!note] 标题\n> ==**高亮**==",
];
const result = {
  startedAt: new Date().toISOString(), baselineSha: baseSha, sourceHashes: { oldMath: digest(oldMath), newMath: digest(newMath) },
  runtime: { node: process.version, os: os.release(), cpu: os.cpus()[0]?.model, logicalCores: os.cpus().length },
  boundary: "Node parse / math-transform / full sanitized HAST; not browser layout or paint",
  variants: { A: "2.1.1/old-math", B: "2.1.2/old-math", C: "2.1.1/new-math", D: "2.1.2/new-math" },
  equivalent: [], runs: [],
};
function save() { writeFileSync(output, JSON.stringify(result, null, 2)); }
save();
for (const [index, text] of boundaries.entries()) {
  const expected = variants.A.p.runSync(variants.A.p.parse(text), { value: text });
  const expectedH = variants.A.h.runSync(variants.A.h.parse(text), { value: text });
  for (const [key, v] of Object.entries(variants)) {
    assert.deepEqual(v.p.runSync(v.p.parse(text), { value: text }), expected, `${index}/${key}/AST with positions`);
    assert.deepEqual(v.h.runSync(v.h.parse(text), { value: text }), expectedH, `${index}/${key}/HAST`);
    const withoutPositions = tree => {
      delete tree.position; tree.children?.forEach(withoutPositions); return tree;
    };
    const t = withoutPositions(v.p.parse(text)), old = structuredClone(t);
    v.math(t, { value: text }); variants.A.math(old, { value: text });
    assert.deepEqual(t, old, `${index}/${key}/missing offsets`);
  }
  result.equivalent.push({ kind: "boundary", index, ast: digest(expected), hast: digest(expectedH) }); save();
}
for (const rows of [100, 300, 1000]) for (const kind of ["plain", "rich", "math"]) {
  const text = table(rows, kind);
  const trees = {};
  for (const [key, v] of Object.entries(variants)) {
    const tree = v.p.parse(text);
    if (trees.A) assert.deepEqual(tree, trees.A, `${rows}/${kind}/${key}/parsed positions`);
    trees[key] = tree;
  }
  const expected = variants.A.p.runSync(structuredClone(trees.A), { value: text });
  const expectedHash = digest(expected);
  const expectedHHash = digest(variants.A.h.runSync(structuredClone(trees.A), { value: text }));
  for (const [key, v] of Object.entries(variants)) {
    assert.equal(digest(v.p.runSync(structuredClone(trees[key]), { value: text })), expectedHash, `${key}/AST`);
    assert.equal(digest(v.h.runSync(structuredClone(trees[key]), { value: text })), expectedHHash, `${key}/HAST`);
    v.counts.bare = v.counts.escaped = 0;
    v.counted(structuredClone(trees[key]), { value: text });
    if (key === "C" || key === "D") assert.deepEqual(v.counts, { escaped: 1, bare: 1 });
  }
  const samples = Object.fromEntries(Object.keys(variants).map(k => [k, []]));
  // Interleave and rotate order rather than measuring one variant while cold.
  for (let repeat = 0; repeat < 5; repeat++) {
    const keys = Object.keys(variants);
    const order = [...keys.slice(repeat % 4), ...keys.slice(0, repeat % 4)];
    for (const key of order) {
      global.gc?.();
      const v = variants[key], a = performance.now(), tree = v.p.parse(text), b = performance.now();
      v.math(tree, { value: text }); const c = performance.now();
      samples[key].push({ parseMs: b - a, mathMs: c - b, totalMs: c - a });
    }
  }
  const runs = Object.fromEntries(Object.entries(samples).map(([key, s]) => [key, {
    scans: { ...variants[key].counts }, samples: s,
    parse: stats(s.map(x => x.parseMs)), math: stats(s.map(x => x.mathMs)), total: stats(s.map(x => x.totalMs)),
  }]));
  result.runs.push({ rows, columns: 8, kind, inputSha256: digest(text), astSha256: expectedHash, hastSha256: expectedHHash, runs }); save();
  console.log(rows, kind, Object.fromEntries(Object.entries(runs).map(([k, v]) => [k, Math.round(v.total.median)])));
}
result.finishedAt = new Date().toISOString();
result.status = "passed";
save();
