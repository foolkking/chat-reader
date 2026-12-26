// Actual React/Query disposition controller. Transport is synthetic; this is
// not a worker cancellation or production import acceptance test.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
const root = resolve(dirname(fileURLToPath(import.meta.url)), "../.."), web = join(root, "apps/web");
const require = createRequire(join(web, "package.json"));
const temp = resolve(process.env.RUNNER_TEMP ?? process.env.TEMP ?? "");
if (process.platform === "win32") assert.match(temp.replaceAll("\\", "/").toLowerCase(), /^(?:c:\/users\/86182\/desktop\/wkkk|e:\/chat-reader-temp)\/[^/]+/);
else assert.ok(process.env.RUNNER_TEMP || process.env.TEMP);
const out = join(temp, "import-batch-browser");
mkdirSync(out, { recursive: true });
const modulePath = path => JSON.stringify(join(web, path).replaceAll("\\", "/"));
writeFileSync(join(out, "loader.cjs"), `const ts=require(${JSON.stringify(require.resolve("typescript"))});module.exports=s=>ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext,jsx:ts.JsxEmit.ReactJSX}}).outputText;`);
const adapter = join(out, "adapters.tsx");
writeFileSync(adapter, `
export const usePreferences=()=>({resolvedLocale:window.fixtureLocale});
export const authenticationGeneration=()=>window.fixtureGeneration??1;
export const getCurrentOfflineRuntimeUserId=()=>String(window.fixtureGeneration??1);
export const useInteractionDialog=()=>({confirm:async()=>window.confirmDisposition!==false});
export const useImportDialog=()=>({openImportDialog:options=>window.openedBatch=options});
export class ApiRequestError extends Error{constructor(message,status){super(message);this.status=status}}
async function request(path,method="GET"){
 const r=await fetch(path,{method});if(!r.ok)throw new ApiRequestError("synthetic",r.status);return r.status===204?null:r.json();
}
export const getAdaptiveImportSession=id=>request("/api/sessions/"+id);
export const cancelAdaptiveImportSession=(id,version)=>request("/api/sessions/"+id+"?version="+version,"DELETE");
export const cancelTask=id=>request("/api/tasks/"+id+"/stop","POST");
export const retryTask=id=>request("/api/tasks/"+id+"/cleanup","POST");
export const getUnfinishedImports=()=>request("/api/sessions");
`);
writeFileSync(join(out, "entry.tsx"), `
import React,{useState} from "react";
import {createRoot} from "react-dom/client";
import {QueryClient,QueryClientProvider} from "@tanstack/react-query";
import {ImportBatchManager,ImportDisposition} from ${modulePath("features/import/import-batch-manager.tsx")};
const client=new QueryClient({defaultOptions:{queries:{retry:false},mutations:{retry:false}}});
function Fixture(){const[open,toggle]=useState(true);const[,refresh]=useState(0);
window.refreshFixture=()=>refresh(v=>v+1);
if(window.showBatches)return <main style={{padding:16,maxWidth:720,margin:"auto"}}><ImportBatchManager/></main>;
return <main style={{padding:24,maxWidth:720,margin:"auto"}}>
<h1>来源 B.zip</h1><button className="btn-secondary min-h-11" onClick={()=>toggle(!open)}>Toggle batch</button>
{open&&<section className="flex flex-wrap gap-2"><ImportDisposition importId="batch-B" updatedAt="2026-11-17T00:00:00Z"
title="B.zip" taskId="analysis-B" canStop canDiscard onChanged={s=>window.confirmedSession=s}/></section>}</main>}
createRoot(document.getElementById("root")).render(<QueryClientProvider client={client}><Fixture/></QueryClientProvider>);
`);
const webpack = require("next/dist/compiled/webpack/webpack").webpack;
await new Promise((yes, no) => webpack({
  mode: "production", context: root, entry: join(out, "entry.tsx"), output: { path: out, filename: "bundle.js" },
  optimization: { minimize: false }, resolve: {
    extensions: [".tsx", ".ts", ".js"], modules: ["node_modules", join(web, "node_modules"), join(root, "node_modules")],
    alias: { "react$": require.resolve("react"), "react/jsx-runtime$": require.resolve("react/jsx-runtime"), "react-dom/client$": require.resolve("react-dom/client") },
  }, plugins: [
    new webpack.ProvidePlugin({ process: require.resolve("next/dist/build/polyfills/process") }),
    new webpack.NormalModuleReplacementPlugin(/(?:preferences-provider|interaction-dialog-provider|import-dialog-provider|auth-client|offline-access|\/lib\/api)$/, resource => { resource.request = adapter; }),
  ], module: { rules: [{ test: /\.tsx?$/, exclude: /node_modules/, use: join(out, "loader.cjs") }] },
}, (error, stats) => error || stats.hasErrors() ? no(error ?? Error(stats.toString({ all: false, errors: true }))) : yes()));
const css = await require("postcss")([require("tailwindcss")({ content: [join(web, "features/import/*.tsx"), join(out, "entry.tsx")] })])
  .process(readFileSync(join(web, "app/globals.css"), "utf8"), { from: join(web, "app/globals.css") });
const bundle = readFileSync(join(out, "bundle.js"));
const html = '<!doctype html><html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/style.css"><body><div id="root"></div><script src="/bundle.js"></script></body></html>';
const { chromium, expect } = require("@playwright/test");
const browser = await chromium.launch({ headless: true, channel: process.env.PLAYWRIGHT_USE_BUNDLED_CHROMIUM === "1" ? "chromium" : "chrome" });
const results = [], errors = [];
try {
  for (const width of [375, 1440]) for (const locale of ["zh-CN", "en-US"]) {
    const page = await browser.newPage({ viewport: { width, height: 900 }, hasTouch: true });
    page.on("pageerror", error => errors.push(error.message));
    await page.addInitScript(locale => { window.fixtureLocale = locale; }, locale);
    let state = "READY", cleanup = null, writes = [], reject = false, hold = null;
    const items = [];
    await page.route("https://batch.synthetic/**", async route => {
      const path = new URL(route.request().url()).pathname;
      if (path.startsWith("/api/") && route.request().method() !== "GET") {
        writes.push([path, route.request().method()]);
        if (hold) await hold;
        if (reject) return route.abort("failed");
        return route.fulfill({ status: 204 });
      }
      if (path === "/api/sessions") return route.fulfill({ json: { items, total: items.length, has_more: false } });
      if (path.startsWith("/api/")) return route.fulfill({ json: {
        import_id: "batch-B", state, source_cleanup: cleanup, updated_at: "2026-11-17T00:00:00Z",
      } });
      return route.fulfill({ contentType: path === "/bundle.js" ? "text/javascript" : path === "/style.css" ? "text/css" : "text/html",
        body: path === "/bundle.js" ? bundle : path === "/style.css" ? css.css : html });
    });
    const discard = () => page.getByRole("button", { name: /放弃本次导入|Discard import/, exact: true });
    const check = () => page.getByRole("button", { name: /核对结果|Check result/, exact: true });
    await page.goto("https://batch.synthetic/");
    await page.evaluate(() => { window.confirmDisposition = false; });
    await discard().click();
    assert.equal(writes.length, 0);
    await page.evaluate(() => { window.confirmDisposition = true; });
    state = "CANCELING";
    await discard().click();
    await expect(discard()).toBeDisabled();
    await expect(check()).toBeEnabled();
    assert.equal(await page.evaluate(() => window.confirmedSession?.state), "CANCELING");
    await page.reload();
    await expect(discard()).toBeDisabled(); // reload checks; never resubmits
    assert.equal(writes.length, 1);
    state = "CANCELED"; cleanup = { state: "failed", retryable: true, revision: "synthetic-receipt" };
    await check().click();
    await expect(page.getByRole("button", { name: /仅重试清理|Retry cleanup only/ })).toBeVisible();
    cleanup = { ...cleanup, state: "completed", retryable: false };
    await page.getByRole("button", { name: /仅重试清理|Retry cleanup only/ }).click();
    await expect(page.getByText(/已核对处理结果|Outcome confirmed/)).toBeVisible();
    assert.deepEqual(writes.map(row => row[0]), ["/api/sessions/batch-B", "/api/tasks/batch-B/cleanup"]);
    results.push({ width, locale, case: "confirmation / accepted / reload / cleanup-failed / cleanup-confirmed", pass: true });

    state = "ANALYZING"; cleanup = null; reject = true;
    await page.getByRole("button", { name: /停止并保留|Stop and keep/ }).click();
    await expect(discard()).toBeDisabled();
    await page.getByRole("button", { name: "Toggle batch" }).click();
    await page.getByRole("button", { name: "Toggle batch" }).click();
    await expect(discard()).toBeDisabled();
    assert.equal(writes.length, 3);
    state = "PAUSED";
    await check().click();
    await expect(page.getByText(/已核对处理结果|Outcome confirmed/)).toBeVisible();
    assert.equal(writes.length, 3);
    results.push({ width, locale, case: "lost-retain-response / reopen-read-only / paused", pass: true });
    await page.screenshot({ path: join(out, `retained-${width}-${locale}.png`) });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);

    reject = false; state = "READY";
    let release; hold = new Promise(resolve => { release = resolve; });
    await discard().click();
    await expect(check()).toBeDisabled();
    await page.evaluate(() => { window.fixtureGeneration = 2; window.confirmedSession = null; window.refreshFixture(); });
    release(); hold = null;
    await expect(discard()).toBeEnabled();
    assert.equal(await page.evaluate(() => window.confirmedSession), null);
    results.push({ width, locale, case: "late-write-after-account-switch-rejected", pass: true });

    const batch = { state: "READY", status: "queued", phase: "queued", source_available: true,
      draft_status: "ready", updated_at: "2026-11-17T00:00:00Z", target_project_id: "synthetic-project", allowed_actions: ["resume"] };
    items.push(
      { ...batch, title: "A.zip", import_id: "A" },
      { ...batch, title: "B.zip", import_id: "B", state: "ANALYZING", status: "analyzing", phase: "waiting_resources", draft_status: "missing" },
      { ...batch, title: "C.zip", import_id: "C", state: "FAILED", status: "failed", phase: "failed", draft_status: "expired",
        expires_at: "2025-10-01T00:00:00Z", allowed_actions: ["resume", "rebuild_preview"], error_message: "IMPORT_FAILED" },
      { ...batch, title: "D.zip", import_id: "D", state: "FAILED", status: "failed", phase: "source_expired",
        source_available: false, draft_status: "missing", error_message: "IMPORT_FAILED", allowed_actions: ["resume", "discard"] },
      { ...batch, title: "E.zip", import_id: "E", state: "PAUSED", status: "paused", phase: "paused", draft_status: "missing" },
      { ...batch, title: "F.zip", import_id: "F", status: "previewed", phase: "ready",
        draft_status: "expired", allowed_actions: ["resume", "rebuild_preview"] },
      { ...batch, title: "G.zip", import_id: "G", status: "previewed", phase: "ready", recovery_mode: "selective_append" },
      { ...batch, title: "H.zip", import_id: "H", status: "cancelled", phase: "cancelled", recovery_mode: "selective_append" },
      { ...batch, title: "I.zip", import_id: "I", status: "previewed", phase: "ready", recovery_mode: "extension" },
    );
    const before = writes.length;
    await page.evaluate(() => { window.showBatches = true; window.refreshFixture(); });
    const row = id => page.locator(`[data-import-session-id="${id}"]`);
    const zh = locale === "zh-CN";
    await expect(row("A")).toContainText(zh ? "已排队" : "Queued");
    await expect(row("B")).toContainText(zh ? "等待可用资源" : "Waiting for resources");
    await expect(row("B")).not.toContainText(/预览需重建|Preview needs rebuilding|24 小时|24 hours/);
    await expect(row("C")).toContainText(zh ? "预览需重建" : "Preview needs rebuilding");
    await expect(row("C")).toContainText(zh ? "首次上传起保留 24 小时" : "24 hours from the first upload");
    await expect(row("C")).not.toContainText("IMPORT_FAILED");
    await expect(row("D")).toContainText(zh ? "源文件已过期" : "Source files expired");
    await expect(row("D")).not.toContainText(/保留|retained|重试|Retry|IMPORT_FAILED/);
    await expect(row("D").getByRole("button", { name: /放弃本次导入|Discard import/ })).toHaveCount(0);
    await expect(row("E")).toContainText(zh ? "来源保留" : "sources retained");
    await expect(row("E")).not.toContainText(/预览需重建|Preview needs rebuilding/);
    await expect(row("F")).toContainText(zh ? "预览需重建" : "Preview needs rebuilding");
    await expect(row("F")).not.toContainText(/等待确认导入|Ready for review|源文件已过期|Source files expired/);
    for (const id of ["G", "H"]) {
      await expect(row(id).getByRole("link", { name: /查看并继续追加|Review and continue append/ }))
        .toHaveAttribute("href", `/append-imports/${id}`);
      await expect(row(id).getByRole("button")).toHaveCount(0);
    }
    await expect(row("I")).toContainText(zh ? "最近任务" : "Recent tasks");
    await expect(row("I").locator("button,a")).toHaveCount(0);
    await page.screenshot({ path: join(out, `batches-${width}-${locale}.png`), fullPage: true });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    Object.assign(items[0], { status: "cancelled", phase: "cancelled" });
    await row("A").getByRole("button", { name: /核对状态|Check status/ }).click();
    await expect(row("A")).toContainText(zh ? "已停止导入" : "Import stopped");
    assert.equal(await page.evaluate(() => window.openedBatch), undefined);
    for (const id of ["A", "C", "E"]) {
      await row(id).getByRole("button", { name: /查看并|Review/ }).click();
      assert.deepEqual(await page.evaluate(() => window.openedBatch), { resumeImportId: id });
    }
    await row("D").getByRole("button", { name: /重新选择文件|Choose files again/ }).click();
    assert.deepEqual(await page.evaluate(() => window.openedBatch), { projectId: "synthetic-project" });
    assert.equal(writes.length, before);
    results.push({ width, locale, case: "queue / resource wait / stopped / preview and source expiry", pass: true });
    await page.close();
  }
  assert.deepEqual(errors, []);
  writeFileSync(join(out, "result.json"), JSON.stringify({ transport: "synthetic", production: false, results, errors }, null, 2));
  console.log(`Import batch browser: ${results.length} passed; ${out}`);
} catch (error) {
  writeFileSync(join(out, "failure.json"), JSON.stringify({ results, errors, error: error.stack }, null, 2));
  throw error;
} finally { await browser.close(); }
