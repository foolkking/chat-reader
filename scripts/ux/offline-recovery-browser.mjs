// Real queue/API client, Dexie, package import, Web Locks, recovery UI and
// confirmation/focus. Only HTTP, preference/identity setup and unrelated
// secondary panels are synthetic. No user archives or production services.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
const root = resolve(dirname(fileURLToPath(import.meta.url)), "../.."), web = join(root, "apps/web");
const require = createRequire(join(web, "package.json"));
const temp = resolve(process.env.RUNNER_TEMP ?? process.env.TEMP ?? "");
if (process.platform === "win32") assert.match(temp.replaceAll("\\", "/").toLowerCase(), /^(?:c:\/users\/86182\/desktop\/wkkk|e:\/chat-reader-temp)\/[^/]+/);
else assert.ok(process.env.RUNNER_TEMP || process.env.TEMP);
const out = join(temp, "offline-recovery-browser");
mkdirSync(out, { recursive: true });
const modulePath = file => JSON.stringify(join(web, file).replaceAll("\\", "/"));
writeFileSync(join(out, "loader.cjs"), `const ts=require(${JSON.stringify(require.resolve("typescript"))});
module.exports=s=>ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext,jsx:ts.JsxEmit.ReactJSX}}).outputText;`);
writeFileSync(join(out, "adapters.tsx"), `
export const usePreferences=()=>({resolvedLocale:window.gateLocale,preferenceSync:{changes:{}}});
export const usePathname=()=>"/library";
export const offlineLeaseExpiresAt=()=>Infinity;
export const OfflineConflictReview=()=>null, PendingChangesPanel=()=>null, PreferenceSyncStatus=()=>null,
ReadingPositionSyncStatus=()=>null, OfflineChecklistsPanel=()=>null;
`);
writeFileSync(join(out, "entry.tsx"), `
import React from "react";
import {createRoot} from "react-dom/client";
import {QueryClient,QueryClientProvider} from "@tanstack/react-query";
import {OfflineSyncCenter} from ${modulePath("components/offline-sync-center.tsx")};
import {InteractionDialogProvider} from ${modulePath("components/interaction-dialog-provider.tsx")};
import * as access from ${modulePath("lib/offline-access.ts")};
import {setServerSession} from ${modulePath("lib/server-session.ts")};
import * as storage from ${modulePath("lib/offline-db.ts")};
import * as downloads from ${modulePath("lib/offline-downloads.ts")};
import {saveLocalReadingPosition} from ${modulePath("lib/reading-position-sync.ts")};
async function main(){
 access.configureOfflineAccess(false);
 await storage.activateProtectedOfflineData(window.changeOwner ?? "synthetic-recovery-owner");
 window.gate={...downloads,storage,access,setServerSession,saveLocalReadingPosition,snapshot:async()=>({
   downloads:await downloads.listOfflineDownloads(),messages:await storage.offlineDb.messages.toArray(),
   conversations:await storage.offlineDb.conversations.toArray()
 }),seed:async(id)=>storage.importOfflinePackage("seed-"+id,await fetch("/seed/"+id))};
 if(window.changeOwner)return;
 const client=new QueryClient({defaultOptions:{queries:{retry:false},mutations:{retry:false}}});
 createRoot(document.getElementById("root")).render(<QueryClientProvider client={client}><InteractionDialogProvider>
 <main style={{maxWidth:720,margin:"20px auto",padding:12}}><OfflineSyncCenter/></main>
 </InteractionDialogProvider></QueryClientProvider>);
}
main().catch(error=>{window.gateError=String(error);throw error;});
`);
const webpack = require("next/dist/compiled/webpack/webpack").webpack, adapter = join(out, "adapters.tsx");
await new Promise((yes, no) => webpack({
  mode: "production", context: root, entry: join(out, "entry.tsx"), output: { path: out, filename: "bundle.js" },
  optimization: { minimize: false },
  resolve: { extensions: [".tsx", ".ts", ".mjs", ".js"], modules: ["node_modules", join(web, "node_modules"), join(root, "node_modules")],
    alias: { "react$": require.resolve("react"), "react/jsx-runtime$": require.resolve("react/jsx-runtime"),
      "react-dom/client$": require.resolve("react-dom/client"), "next/navigation$": adapter } },
  plugins: [new webpack.ProvidePlugin({ process: require.resolve("next/dist/build/polyfills/process") }),
    new webpack.NormalModuleReplacementPlugin(/(?:preferences-provider|auth-client|offline-conflict-review|pending-changes-panel|preference-sync-status|reading-position-sync-status|offline-checklists-panel)$/, resource => { resource.request = adapter; })],
  module: { rules: [{ test: /\.tsx?$/, exclude: /node_modules/, use: join(out, "loader.cjs") }] },
}, (error, stats) => error || stats.hasErrors() ? no(error ?? Error(stats.toString({ all: false, errors: true }))) : yes()));
const styles = await require("postcss")([require("tailwindcss")({
  content: [join(web, "components/**/*.tsx"), join(web, "features/**/*.tsx"), join(out, "entry.tsx")],
})]).process(readFileSync(join(web, "app/globals.css"), "utf8"), { from: join(web, "app/globals.css") });
const bundle = readFileSync(join(out, "bundle.js"));
const html = '<!doctype html><html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/style.css"><body><div id="root"></div><script src="/bundle.js"></script></body></html>';
const { zipSync, unzipSync, strToU8, strFromU8 } = require("fflate");
function archive(id, revision = 2, version = 3, assetMode = "all") {
  const text = `Synthetic retained message ${id} revision ${revision}`;
  return Buffer.from(zipSync({ "package.json": strToU8(JSON.stringify({
    format: "chat-reader-offline-package", version, update_mode: "conversation-delta",
    catalog_revision: "synthetic", scope: "conversation", scope_id: id, asset_mode: assetMode,
    conversations: [{ id, title: `Synthetic ${id}`, display_title: `Synthetic ${id}`,
      message_count: 1, turn_count: 1, offline_revision: revision, messages: [{
        id: "message-" + id, conversation_id: id, role: "user", order_key: "000001", turn_index: 1,
        current_version: { id: "version-" + id, version_number: revision, plain_text: text, display_text: text },
        render_blocks: [], block_count: 0, char_count: text.length, is_heavy: false,
      }], headings: [], search_documents: [], annotations: [], notebook: null, reading_position: null, attachments: [] }],
  })) }));
}
const { chromium, expect } = require("@playwright/test");
const browser = await chromium.launch({ headless: true, channel: process.env.PLAYWRIGHT_USE_BUNDLED_CHROMIUM === "1" ? "chromium" : "chrome" });
const results = [], errors = [];
try {
  await exerciseAccountBoundaries();
  await exerciseRecordUpdates();
  await exerciseCompetingWriters();
  for (const width of [375, 800, 1440]) for (const locale of ["zh-CN", "en-US"]) for (const theme of ["light", "dark"]) {
    const context = await browser.newContext({ viewport: { width, height: 900 }, hasTouch: true });
    const page = await context.newPage();
    page.on("pageerror", error => errors.push(error.stack ?? error.message));
    await page.addInitScript(({ locale, theme }) => {
      window.gateLocale = locale;
      document.addEventListener("DOMContentLoaded", () => { document.documentElement.dataset.theme = theme; });
    }, { locale, theme });
    let broken = true, interruption = "busy";
    const admissions = [], jobs = new Map();
    const conversations = Array.from({ length: 6 }, (_, i) => ({
      id: `synthetic-${i + 1}`, display_title: `Synthetic research conversation ${i + 1}`,
      revision: 2, estimated_bytes: 4096, project_id: i < 5 ? "project-synthetic" : null,
    }));
    const catalog = { revision: "synthetic", conversations,
      projects: [{ id: "project-synthetic", name: "Synthetic reading archive", conversation_ids: conversations.slice(0, 5).map(item => item.id) }] };
    await page.route("https://offline-recovery.synthetic/**", async route => {
      const request = route.request(), path = new URL(request.url()).pathname;
      if (path === "/api/offline/catalog") return route.fulfill({ json: catalog });
      if (path === "/api/offline/packages") {
        const body = request.postDataJSON(), key = request.headers()["idempotency-key"];
        admissions.push({ body, key }); jobs.set(key, body);
        assert.equal(body.scope, "conversation");
        return route.fulfill({ status: 202, json: { job_id: key, package_id: key, status: "queued" } });
      }
      if (path.startsWith("/api/tasks/")) {
        const key = path.split("/").at(-1);
        return route.fulfill({ json: { status: "committed", progress: 100, result: { package_id: key } } });
      }
      if (path.endsWith("/download")) {
        const key = path.split("/").at(-2), input = jobs.get(key), id = input.conversation_id;
        if (id === "synthetic-5" && interruption === "busy") return route.fulfill({ status: 503, body: "Synthetic server busy" });
        if (id === "synthetic-5" && interruption === "network") return route.abort("connectionreset");
        if (id === "synthetic-2" && broken) return route.fulfill({ contentType: "application/zip", body: "not a package" });
        if (id === "synthetic-3" && input.include_assets !== "none") {
          return route.fulfill({ headers: { "content-type": "application/zip", "content-length": String(512 * 1024 * 1024 + 1) }, body: "bounded synthetic header" });
        }
        return route.fulfill({ contentType: "application/zip", body: archive(id, 2, 3, input.include_assets) });
      }
      if (path.startsWith("/seed/")) {
        const id = path.split("/").at(-1);
        return route.fulfill({ contentType: "application/zip", body: archive(id, 1, id === "synthetic-2" ? 1 : 2, "none") });
      }
      if (path.startsWith("/api/")) return route.fulfill({ status: 404, json: { detail: "Synthetic unused API" } });
      return route.fulfill({ contentType: path === "/bundle.js" ? "text/javascript" : path === "/style.css" ? "text/css" : "text/html",
        body: path === "/bundle.js" ? bundle : path === "/style.css" ? styles.css : html });
    });
    try {
      await page.goto("https://offline-recovery.synthetic/");
      await page.bringToFront();
      await expect.poll(() => page.evaluate(() => Boolean(window.gate))).toBe(true);
      const all = page.getByRole("button", { name: /^(下载／更新全部|Download \/ update all)$/ });
      await expect(page.getByRole("combobox", { name: /下载附件|Download attachments/ })).toHaveValue("none");
      await expect(all).toBeEnabled();
      assert.equal((await page.evaluate(() => window.gate.snapshot())).downloads.length, 0);
      await all.click();
      const scopeDialog = page.getByRole("dialog");
      await expect(scopeDialog).toContainText(locale === "zh-CN" ? "6 个对话" : "6 conversations");
      await expect(scopeDialog).toContainText(locale === "zh-CN" ? "不下载附件原件" : "without file originals");
      await page.screenshot({ path: join(out, `${width}-${locale}-${theme}-scope.png`), fullPage: true });
      await scopeDialog.getByRole("button", { name: /^(取消|Cancel)$/ }).click();
      assert.equal((await page.evaluate(() => window.gate.snapshot())).downloads.length, 0);
      await all.click();
      await expect(scopeDialog).toBeVisible();
      conversations.push({ ...conversations[0], id: "synthetic-late" });
      await scopeDialog.getByRole("button", { name: /^(开始下载|Start download)$/ }).click();
      await expect(page.getByRole("alert")).toContainText(locale === "zh-CN" ? "范围发生变化" : "scope changed");
      assert.equal((await page.evaluate(() => window.gate.snapshot())).downloads.length, 0);
      conversations.pop();
      await all.click();
      await scopeDialog.getByRole("button", { name: /^(开始下载|Start download)$/ }).click();
      await expect.poll(async () => (await page.evaluate(() => window.gate.snapshot())).downloads.length).toBe(1);
      const reviewed = (await page.evaluate(() => window.gate.snapshot())).downloads[0];
      assert.equal(reviewed.assetMode, "none");
      assert.equal(reviewed.targetConversationIds.length, 6);
      // Stop the not-yet-started test batch through the real cancellation path.
      await page.evaluate(async id => {
        await window.gate.cancelOfflineDownload(id);
        await window.gate.resumeOfflineDownloads(new AbortController().signal);
      }, reviewed.id);
      assert.equal(admissions.length, 0);
      const ids = await page.evaluate(async () => {
        await window.gate.seed("synthetic-2"); await window.gate.seed("synthetic-3");
        const first = await window.gate.enqueueOfflineDownload({ scope: "project", scopeId: "project-synthetic", assetMode: "all" });
        const later = await window.gate.enqueueOfflineDownload({ scope: "conversation", scopeId: "synthetic-6", assetMode: "all" });
        await window.gate.resumeOfflineDownloads(new AbortController().signal);
        await window.gate.resumeOfflineDownloads(new AbortController().signal);
        return { first: first.id, later: later.id };
      });
      const snapshot = () => page.evaluate(() => window.gate.snapshot());
      let state = await snapshot(), row = state.downloads.find(item => item.id === ids.first);
      assert.equal(row.queuePaused, true); assert.equal(row.error, "SERVER_BUSY");
      assert.equal(row.conversationCursor, 4); assert.equal(admissions.length, 5);
      const pausedJob = row.jobId;
      assert.ok(pausedJob);
      assert.equal(state.downloads.find(item => item.id === ids.later).state, "queued");
      // An interrupted connection is distinct from a valid 503 response.
      // Neither failure should resubmit the already accepted package.
      interruption = "network";
      await page.evaluate(async id => {
        await window.gate.retryOfflineDownload(id);
        await window.gate.resumeOfflineDownloads(new AbortController().signal);
      }, ids.first);
      state = await snapshot(); row = state.downloads.find(item => item.id === ids.first);
      assert.equal(row.queuePaused, true); assert.equal(row.error, "NETWORK");
      assert.equal(row.jobId, pausedJob); assert.equal(admissions.length, 5);
      assert.equal(row.conversationCursor, 4); assert.equal(row.conversationResults["synthetic-2"].error, "MALFORMED");
      assert.equal(row.conversationResults["synthetic-3"].error, "CAPACITY");
      assert.equal(state.downloads.find(item => item.id === ids.later).state, "queued");
      for (const id of ["synthetic-2", "synthetic-3"]) assert.equal(state.conversations.find(item => item.id === id).offline_revision, 1);
      // A real navigation reload preserves the receipt and paused queue.
      await page.reload(); await expect.poll(() => page.evaluate(() => Boolean(window.gate))).toBe(true);
      await page.evaluate(() => window.gate.resumeOfflineDownloads(new AbortController().signal));
      assert.equal(admissions.length, 5);
      const attention = page.getByRole("button", { name: /downloads need attention|项下载需要处理/ });
      await expect(attention).toBeVisible();
      if (width === 375) await attention.tap(); else { await attention.focus(); await attention.press("Enter"); }
      const failed = page.locator(`[data-offline-download-id="${ids.first}"]`);
      await expect(failed).toContainText(locale === "zh-CN" ? "已完成 2/5" : "2/5 completed");
      const details = failed.locator("summary");
      await details.focus(); await details.press("Enter");
      await expect(failed).toContainText("Synthetic research conversation 2");
      await expect(failed).toContainText("Synthetic research conversation 3");
      await page.screenshot({ path: join(out, `${width}-${locale}-${theme}-paused.png`), fullPage: true });
      const retry = failed.getByRole("button", { name: /仅重试未完成项|Retry unfinished only/ });
      interruption = null;
      const required = archive("synthetic-5", 2, 3, "all").length;
      await page.evaluate(quota => {
        navigator.storage.estimate = async () => ({ quota, usage: 1 });
      }, required);
      await retry.press("Enter");
      await expect.poll(async () => (await snapshot()).downloads.find(item => item.id === ids.first).state).toBe("queued");
      await page.evaluate(() => window.gate.resumeOfflineDownloads(new AbortController().signal));
      state = await snapshot(); row = state.downloads.find(item => item.id === ids.first);
      assert.equal(row.error, "QUOTA"); assert.equal(row.queuePaused, true);
      assert.deepEqual(row.space, { stage: "transfer", required, available: required - 1 });
      assert.equal(row.jobId, pausedJob); assert.equal(admissions.length, 5);
      assert.equal(state.downloads.find(item => item.id === ids.later).state, "queued");
      await expect(failed).toContainText(locale === "zh-CN" ? "还差约 1 B" : "Short by about 1 B");
      await expect(failed.getByRole("link", { name: /管理本机空间|Manage device storage/ })).toHaveAttribute("href", "/library?manage=storage");
      await page.evaluate(() => { delete navigator.storage.estimate; });
      await retry.focus(); await retry.press("Enter");
      await expect.poll(async () => (await snapshot()).downloads.find(item => item.id === ids.first).state).toBe("queued");
      await page.evaluate(() => window.gate.resumeOfflineDownloads(new AbortController().signal));
      state = await snapshot(); row = state.downloads.find(item => item.id === ids.first);
      assert.equal(row.error, "PARTIAL"); assert.equal(row.queuePaused, false);
      assert.equal(row.space, undefined);
      await page.evaluate(() => window.gate.resumeOfflineDownloads(new AbortController().signal));
      assert.equal((await snapshot()).downloads.find(item => item.id === ids.later).state, "completed");
      // Retry repairs the damaged package, not capacity and not completed rows.
      broken = false;
      await retry.click();
      await expect.poll(async () => (await snapshot()).downloads.find(item => item.id === ids.first).state).toBe("queued");
      await page.evaluate(() => window.gate.resumeOfflineDownloads(new AbortController().signal));
      state = await snapshot(); row = state.downloads.find(item => item.id === ids.first);
      assert.equal(row.error, "CAPACITY"); assert.equal(row.state, "failed");
      assert.equal(admissions.length, 7);
      assert.equal(state.conversations.find(item => item.id === "synthetic-3").offline_revision, 1);
      await expect(retry).toHaveCount(0);
      const reduce = failed.getByRole("button", { name: /改为正文与附件信息|Use text and file metadata/ });
      await reduce.focus(); await reduce.press("Enter");
      const dialog = page.getByRole("dialog");
      await expect(dialog).toContainText(locale === "zh-CN" ? "不下载附件文件" : "without attachment files");
      await expect(reduce).toHaveAttribute("aria-disabled", "true");
      assert.equal(await reduce.getAttribute("disabled"), null, "Confirmation must not natively blur its real opener");
      assert.equal(admissions.length, 7, "Opening a confirmation must not submit a download");
      await page.keyboard.press("Escape"); await expect(reduce).toBeFocused();
      await expect(reduce).not.toHaveAttribute("aria-disabled", "true");
      assert.equal(admissions.length, 7);
      await reduce.click();
      await page.screenshot({ path: join(out, `${width}-${locale}-${theme}-policy.png`), fullPage: true });
      await dialog.getByRole("button", { name: /按此选项继续|Continue with this option/ }).click();
      await expect.poll(async () => (await snapshot()).downloads.find(item => item.id === ids.first).state).toBe("queued");
      await page.evaluate(() => window.gate.resumeOfflineDownloads(new AbortController().signal));
      state = await snapshot(); row = state.downloads.find(item => item.id === ids.first);
      assert.equal(row.state, "completed"); assert.equal(row.error, null);
      assert.equal(admissions.length, 8);
      assert.equal(admissions.at(-1).body.conversation_id, "synthetic-3");
      assert.equal(admissions.at(-1).body.include_assets, "none");
      assert.equal(state.conversations.length, 6); assert.equal(state.messages.length, 6);
      assert.ok(state.conversations.every(item => item.offline_revision === 2));
      assert.equal(row.conversationResults["synthetic-1"].assetMode, "all");
      assert.equal(row.conversationResults["synthetic-3"].assetMode, "none");
      await expect(page.getByRole("tab", { name: /失败与冲突|Failures & conflicts/ })).toBeFocused();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      assert.ok(overflow <= 1, `horizontal overflow: ${overflow}`);
      results.push({ width, locale, theme, admissions: admissions.length, retained_old_v1_v2: true, queue_pause: true,
        busy_then_disconnected: true, scoped_retries: true, actual_dexie_and_package_import: true, focus_return: true,
        default_no_originals: true, explicit_batch_review: true, cancel_admits_nothing: true, changed_scope_rejected: true });
    } catch (error) {
      await page.screenshot({ path: join(out, `${width}-${locale}-${theme}-failure.png`), fullPage: true });
      writeFileSync(join(out, "failure.json"), JSON.stringify({ width, locale, theme, message: error.stack, errors,
        snapshot: await page.evaluate(() => window.gate?.snapshot()).catch(() => null) }, null, 2));
      throw error;
    } finally { await context.close(); }
  }
  assert.deepEqual(errors, []);
  writeFileSync(join(out, "result.json"), JSON.stringify({ passed: results.length, cases: results, limitations:
    "Synthetic HTTP/preferences/identity setup and secondary panes; real API client/queue, package decode, Dexie, Web Locks, UI and focus. Not authenticated server/PWA shell or physical device acceptance." }, null, 2));
  console.log(JSON.stringify({ passed: results.length, output: out }));
} finally { await browser.close(); }

// Independent wire-format producer. The real browser must send exactly the
// digest of each original row, not a stored or blindly trusted inventory.
async function exerciseRecordUpdates() {
  const owner = randomUUID(), id = randomUUID();
  const hash = value => createHash("sha256").update(value).digest("hex");
  const entries = ["messages", "attachments", "headings", "annotations", "search_documents"];
  const compact = value => JSON.stringify(value, (_key, item) =>
    item && typeof item === "object" && !Array.isArray(item)
      ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a < b ? -1 : a === b ? 0 : 1)) : item);
  const file = { alpha: Buffer.from("first synthetic file"), beta: Buffer.from("other synthetic file") };
  const asset = (key, object) => ({
    id: key, conversation_id: id, display_name: "同名.csv", original_filename: "同名.csv",
    detected_mime_type: "text/plain", downloadable: true, resolution_status: "ready",
    content_path: "assets/objects/" + object, byte_size: file[object].length, sha256: hash(file[object]),
    image_display_v1: null, image_geometry_v1: null, occurrences: [],
  });
  const message = n => ({ id: `m${n}`, role: "user", conversation_id: id, order_key: String(n), turn_index: n,
    current_version: { id: `v${n}`, display_text: `数据 ${n} 🌊`, plain_text: `数据 ${n} 🌊` },
    render_blocks: [{ id: `block${n}`, block_index: 0, plain_text: `数据 ${n} 🌊` }], block_count: 1 });
  const annotations = ["queued", "original", "copy"].map(key => ({
    id: key, conversation_id: id, message_id: "m1", message_version_id: "v1", is_deleted: false,
    annotation_type: "comment", comment_markdown: `Local ${key}`, quote: "数据", start_block_index: 0, start_offset: 1,
    conflict_of_id: key === "copy" ? "original" : null, metadata: { message_order_key: "1" },
  }));
  const localSearch = annotations.map(item => ({
    id: `local-annotation:${item.id}`, message_id: "m1", message_version_id: "v1", document_type: "annotation",
    role: null, title: "Synthetic", plain_text: `Local ${item.id} 数据`, search_text: `Local ${item.id} 数据`,
    order_key: "1", turn_index: null, metadata: { annotation_id: item.id, annotation_type: "comment", block_index: 0, character_offset: 1 },
  }));
  const snapshot = revision => {
    const messages = Array.from({ length: revision }, (_, i) => message(i + 1));
    const attachments = [asset("b", "beta")];
    if (revision < 3) attachments.push(asset("a", "alpha"));
    if (revision > 1) attachments.push(asset("c", "alpha"));
    if (revision === 5) attachments.splice(1, 1, asset("c", "gamma"));
    return { id, title: "Synthetic", offline_revision: revision, message_count: revision, turn_count: revision,
      messages, headings: [], annotations: [], attachments,
      reading_position: { id: "point", conversation_id: id, revision, message_id: `m${revision}`, block_index: 0,
        scroll_offset: 42, anchor_data: { source: "remote" } },
      notebook: revision > 1 ? { id: "draft", conversation_id: id, content_markdown: "Remote text" } : null,
      search_documents: messages.map(m => ({ id: "s" + m.id, message_id: m.id, document_type: "message", plain_text: m.current_version.plain_text })) };
  };
  const inventory = copy => entries.flatMap(kind => {
    const rows = kind === "annotations" ? annotations : kind === "search_documents" ? [...copy[kind], ...localSearch] : copy[kind];
    return rows.map(row => hash(kind + "\n" + compact(row)));
  }).sort();
  const pack = (row, objects, changes, mode = "all") => Buffer.from(zipSync({
    "package.json": strToU8(JSON.stringify({ format: "chat-reader-offline-package", version: changes ? 4 : 3,
      update_mode: changes ? "record-delta" : "conversation-delta", changes, catalog_revision: "synthetic",
      scope: "conversation", scope_id: id, asset_mode: mode, conversations: [row] })),
    ...Object.fromEntries(objects.map(name => ["assets/objects/" + name, file[name]])),
  }));
  let target = 2, broken = false, dropReceipt = true, changeGeneration = false, lower;
  const admissions = [], receipts = new Map();
  const context = await browser.newContext(), page = await context.newPage();
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(owner => { window.changeOwner = owner; }, owner);
  await page.route("https://offline-recovery.synthetic/**", async route => {
    const req = route.request(), path = new URL(req.url()).pathname;
    if (path === "/seed/" + id) return route.fulfill({ body: pack(snapshot(1), ["alpha", "beta"]) });
    if (path === "/api/offline/catalog") return route.fulfill({ json: { projects: [], conversations: [
      { id, revision: target, display_title: "Synthetic", estimated_bytes: 4000 },
    ] } });
    if (path === "/api/offline/packages") {
      const key = req.headers()["idempotency-key"], input = req.postDataJSON(), base = input.change_base;
      admissions.push({ key, input });
      const copy = snapshot(target);
      if (!base) {
        receipts.set(key, pack(copy, ["alpha", "beta"]));
      } else {
        const prior = inventory(lower ?? snapshot(base.revision)), files = ["alpha", "beta"].filter(name => !broken || name !== "beta");
        assert.equal(base.account_id, owner);
        assert.equal(base.conversation_id, id);
        assert.equal(Buffer.from(base.rows, "base64").toString("hex"), prior.join(""));
        assert.equal(Buffer.from(base.assets, "base64").toString("hex"), files.map(name => hash(file[name])).sort().join(""));
        const mask = Buffer.alloc(Math.ceil(prior.length / 8));
        const counts = {};
        for (const kind of entries) {
          counts[kind] = copy[kind].length;
          copy[kind] = copy[kind].filter(row => {
            const i = prior.indexOf(hash(kind + "\n" + compact(row)));
            if (i < 0 || broken && kind === "attachments" && row.id === "b") return true;
            mask[i >> 3] |= 1 << (i % 8);
            return false;
          });
        }
        const signature = hash(["reader-offline-1", owner, id, "all", base.revision, base.generation,
          hash(Buffer.from(base.rows, "base64")), hash(Buffer.from(base.assets, "base64"))].join("\n"));
        const changes = { version: 1, account_id: owner, conversation_id: id, target_revision: target, counts,
          kept: mask.toString("base64"), base: { revision: base.revision, generation: base.generation,
            rows: prior.length, assets: files.length, signature } };
        if (!receipts.has(key)) receipts.set(key, pack(copy, broken ? ["beta"] : target === 5 ? ["gamma"] : [], changes));
      }
      if (dropReceipt) { dropReceipt = false; return route.abort("connectionreset"); }
      return route.fulfill({ status: 202, json: { job_id: key, package_id: key } });
    }
    if (path.startsWith("/api/tasks/")) {
      const key = path.split("/").at(-1);
      return route.fulfill({ json: { status: "committed", result: { package_id: key, sha256: hash(receipts.get(key)) } } });
    }
    if (path.endsWith("/download")) {
      if (changeGeneration) {
        changeGeneration = false;
        await page.evaluate(id => gate.storage.offlineDb.conversations.update(id, { offline_generation: crypto.randomUUID() }), id);
      }
      return route.fulfill({ body: receipts.get(path.split("/").at(-2)) });
    }
    return route.fulfill({ contentType: path === "/bundle.js" ? "text/javascript" : path === "/style.css" ? "text/css" : "text/html",
      body: path === "/bundle.js" ? bundle : path === "/style.css" ? styles.css : html });
  });
  try {
    await page.goto("https://offline-recovery.synthetic/");
    await page.waitForFunction(() => Boolean(window.gate));
    await page.evaluate(async ({ id, annotations }) => {
      await gate.seed(id);
      const db = gate.storage.offlineDb;
      const cache = await caches.open(gate.storage.getActiveOfflineStorageContext().assetCacheName);
      const hashed = (await cache.keys()).find(key => key.url.includes("/assets/a/"));
      await cache.put(hashed.url.slice(0, hashed.url.lastIndexOf("/")), await cache.match(hashed));
      await cache.delete(hashed);
      await db.notebooks.put({ id: "draft", conversation_id: id, content_markdown: "Local unsent text" });
      await db.outbox.put({ operation_id: "draft-op", conversation_id: id, entity_type: "notebook", entity_id: "draft" });
      await db.annotations.bulkPut(annotations);
      for (const item of annotations) await gate.storage.syncOfflineAnnotationSearch(item);
      await db.outbox.put({ operation_id: "comment-op", conversation_id: id, entity_type: "annotation",
        entity_id: "queued", payload: { comment_markdown: annotations[0].comment_markdown }, submitted: true });
      await db.settings.put({ key: "sync-conflict:annotation:original", value: {
        entity_type: "annotation", conversation_id: id, entity_id: "original", local_entity_id: "original", conflict_copy_id: "copy",
      } });
      await gate.saveLocalReadingPosition(id, { message_id: "m1", block_index: 0, scroll_offset: 73, anchor_data: { source: "local" } });
      window.writes = [];
      const put = Cache.prototype.put;
      Cache.prototype.put = function(key, response) { writes.push(key); return put.call(this, key, response); };
    }, { id, annotations });
    const workingCopy = () => page.evaluate(async id => {
      const db = gate.storage.offlineDb;
      return {
        notes: await db.notebooks.toArray(), annotations: await db.annotations.toArray(),
        index: await db.searchDocuments.where("document_type").equals("annotation").toArray(),
        conflict: await db.settings.get("sync-conflict:annotation:original"),
        outbox: await db.outbox.toArray(), position: await db.readingPositions.get(id),
      };
    }, id);
    const pending = await workingCopy();
    assert.equal(pending.outbox.length, 3);
    assert.equal(pending.position.scroll_offset, 73);
    assert.deepEqual(pending.annotations, [...annotations].sort((a, b) => a.id.localeCompare(b.id)));
    assert.equal(pending.index.length, 3);
    assert.ok(pending.index.every(item => item.message_version_id === "v1" && item.plain_text.includes(item.metadata.annotation_id)));
    const run = prior => page.evaluate(async ({ id, prior }) => {
      if (prior) await gate.retryOfflineDownload(prior);
      const key = prior ?? (await gate.enqueueOfflineDownload({ scope: "conversation", scopeId: id, label: "Synthetic", assetMode: "all" })).id;
      await gate.resumeOfflineDownloads(new AbortController().signal);
      const db = gate.storage.offlineDb;
      const task = (await gate.listOfflineDownloads()).find(job => job.id === key);
      return { id: key, status: task.state, error: task.error, rows: await db.messages.count(), blocks: await db.blocks.count(),
        updates: writes.length, note: (await db.notebooks.get("draft"))?.content_markdown,
        rev: (await db.conversations.get(id)).offline_revision, pending: Boolean(task.pendingBase) };
    }, { id, prior });
    const lost = await run();
    assert.equal(lost.error, "NETWORK"); assert.equal(lost.rows, 1); assert.ok(lost.pending);
    const first = await run(lost.id);
    assert.deepEqual(admissions[0], admissions[1]);
    assert.equal(first.status, "completed"); assert.equal(first.rows, 2); assert.equal(first.blocks, 2);
    assert.equal(first.updates, 0); assert.equal(first.pending, false); assert.equal(first.note, "Local unsent text");
    assert.deepEqual(await workingCopy(), pending);
    const read = key => page.evaluate(async key => Array.from(await gate.storage.getOfflineAttachmentBytes(key)), key);
    assert.deepEqual(await read("c"), Array.from(file.alpha));
    const space = () => page.evaluate(async id => {
      const measure = await gate.storage.measureOfflineStorage(new AbortController().signal);
      const { available, files, missing } = measure.sizes.get(id);
      const cache = await caches.open(gate.storage.getActiveOfflineStorageContext().assetCacheName);
      const keys = await cache.keys();
      let bytes = 0;
      for (const key of keys) bytes += (await (await cache.match(key)).blob()).size;
      return { available, files, missing, keys: keys.length, bytes };
    }, id);
    const shared = { available: 3, files: file.alpha.length + file.beta.length, missing: 0, keys: 2, bytes: file.alpha.length + file.beta.length };
    assert.deepEqual(await space(), shared);
    // A tab can disappear after the library commit but before advancing
    // the persistent queue cursor. The installed receipt completes recovery.
    const before = admissions.length;
    const resumed = await page.evaluate(async ({ taskId, id, packageId }) => {
      const db = gate.storage.offlineDb, key = "offline-download:" + taskId;
      const entry = await db.settings.get(key);
      await db.settings.put({ key, value: { ...entry.value, state: "writing", conversationResults: {},
        knownRevisions: {}, conversationCursor: 0, currentConversationId: id, packageId, jobId: packageId } });
      await gate.resumeOfflineDownloads(new AbortController().signal);
      return (await db.settings.get(key)).value;
    }, { taskId: first.id, id, packageId: admissions[0].key });
    assert.equal(resumed.state, "completed"); assert.equal(admissions.length, before);
    await page.evaluate(async () => {
      const cache = await caches.open(gate.storage.getActiveOfflineStorageContext().assetCacheName);
      const key = (await cache.keys()).find(k => k.url.includes("/assets/b/"));
      await cache.put(key, new Response(new Uint8Array((await (await cache.match(key)).arrayBuffer()).byteLength)));
      writes.length = 0;
    });
    broken = true;
    const repair = await run();
    assert.equal(repair.status, "completed"); assert.equal(repair.rev, 2); assert.equal(repair.updates, 1);
    assert.deepEqual(await read("b"), Array.from(file.beta));
    broken = false; target = 3;
    const removed = await run();
    assert.equal(removed.status, "completed"); assert.equal(removed.rows, 3); assert.equal(removed.updates, 1);
    assert.deepEqual(await read("c"), Array.from(file.alpha));
    assert.equal(await page.evaluate(() => gate.storage.offlineDb.attachments.count()), 2);
    assert.deepEqual(await space(), { ...shared, available: 2 });
    // Decreasing the tier must not evict an original kept under another
    // attachment's older cache key.
    lower = snapshot(3);
    lower.attachments.forEach(item => { item.content_path = null; });
    await page.route("https://offline-recovery.synthetic/lower", route => route.fulfill({ body: pack(lower, [], undefined, "none") }));
    await page.evaluate(async () => gate.storage.importOfflinePackage("lower", await fetch("/lower")));
    assert.deepEqual(await read("c"), Array.from(file.alpha));
    assert.deepEqual(await space(), { ...shared, available: 2 });
    changeGeneration = true; target = 4;
    const race = await run();
    assert.equal(race.error, "OFFLINE_BASE_CHANGED"); assert.equal(race.rows, 3); assert.equal(race.updates, 1);
    const full = await run(race.id);
    assert.equal(full.status, "completed"); assert.equal(full.rev, 4); assert.equal(full.note, "Local unsent text");
    assert.deepEqual(await workingCopy(), pending);
    assert.ok(!admissions.at(-1).input.change_base);
    assert.deepEqual(admissions.at(-1).input.known_revisions, {});
    lower = undefined; target = 5; file.gamma = Buffer.from("newer synthetic file");
    const beforeUpdate = await page.evaluate(async () => {
      const db = gate.storage.offlineDb;
      const cache = await caches.open(gate.storage.getActiveOfflineStorageContext().assetCacheName);
      const put = Cache.prototype.put;
      Cache.prototype.put = async function (...args) {
        await put.apply(this, args);
        window.oldDuringWrite = {
          messages: await db.messages.count(),
          data: Array.from(await gate.storage.getOfflineAttachmentBytes("c")),
        };
      };
      const original = db.packages.put;
      db.packages.put = async function () {
        db.packages.put = original;
        throw new DOMException("Synthetic last write failed", "QuotaExceededError");
      };
      return (await cache.keys()).map(key => key.url).sort();
    });
    const failed = await run();
    assert.equal(failed.error, "QUOTA"); assert.equal(failed.rev, 4); assert.equal(failed.rows, 4);
    assert.equal(failed.blocks, 4); assert.equal(failed.note, "Local unsent text");
    assert.deepEqual(await workingCopy(), pending);
    assert.deepEqual(await page.evaluate(() => window.oldDuringWrite), { messages: 4, data: Array.from(file.alpha) });
    assert.deepEqual(await read("c"), Array.from(file.alpha));
    const keys = () => page.evaluate(async () => (await (await caches.open(gate.storage.getActiveOfflineStorageContext().assetCacheName)).keys())
      .map(key => key.url).sort());
    assert.deepEqual(await keys(), beforeUpdate);
    // A cancelled stream, forged manifest or failed write cannot become
    // visible, including in the transient interval before the final commit.
    const update = receipts.get(admissions.at(-1).key);
    const rejectUpdate = async (scenario, expected, modify) => {
      const entries = unzipSync(update);
      const payload = JSON.parse(strFromU8(entries["package.json"]));
      modify?.(payload);
      const bytes = modify ? Buffer.from(zipSync({ ...entries, "package.json": strToU8(JSON.stringify(payload)) })) : update;
      const path = `https://offline-recovery.synthetic/fault-${scenario}`;
      await page.route(path, route => route.fulfill({ body: bytes }));
      const result = await page.evaluate(async ({ id, path, sha256, scenario }) => {
        const control = new AbortController(), original = Cache.prototype.put;
        const db = gate.storage.offlineDb;
        let response = await fetch(path);
        if (scenario === "download") {
          const data = new Uint8Array(await response.arrayBuffer());
          response = new Response(new ReadableStream({ pull(controller) {
            controller.enqueue(data.subarray(0, 12));
            control.abort();
            controller.close();
          } }));
        }
        if (scenario === "cache") Cache.prototype.put = async function (...args) {
          await original.apply(this, args);
          control.abort();
        };
        let cause;
        try {
          await gate.storage.importOfflinePackage("broken", response, {
            expectedConversationId: id, expectedChange: { sha256, assetMode: "all" }, signal: control.signal,
          });
        } catch (error) { cause = error.name === "AbortError" ? "AbortError" : error.code ?? error.name; }
        finally { Cache.prototype.put = original; }
        return [cause, (await db.conversations.get(id)).offline_revision, await db.messages.count(),
          await db.blocks.count(), Boolean(await db.packages.get("broken"))];
      }, { id, path, scenario, sha256: scenario === "digest" ? "0".repeat(64) : hash(bytes) });
      assert.deepEqual(result, [expected, 4, 4, 4, false], scenario);
      assert.deepEqual(await keys(), beforeUpdate);
      assert.deepEqual(await workingCopy(), pending);
      assert.deepEqual(await read("c"), Array.from(file.alpha));
    };
    await rejectUpdate("download", "AbortError");
    await rejectUpdate("cache", "STORAGE_WRITE");
    await rejectUpdate("digest", "MALFORMED");
    await rejectUpdate("mask", "MALFORMED", body => { body.changes.kept = ""; });
    await rejectUpdate("signature", "OFFLINE_BASE_CHANGED", body => { body.changes.base.signature = "0".repeat(64); });
    await rejectUpdate("counts", "MALFORMED", body => { body.changes.counts.attachments++; });
    await rejectUpdate("target", "MALFORMED", body => { body.changes.target_revision++; });
    await rejectUpdate("other", "OFFLINE_BASE_CHANGED", body => { body.changes.account_id = randomUUID(); });
    await rejectUpdate("wrong-format", "OFFLINE_BASE_CHANGED", body => {
      body.version = 3; body.update_mode = "conversation-delta"; delete body.changes;
    });
    await page.evaluate(async () => {
      const cache = await caches.open(gate.storage.getActiveOfflineStorageContext().assetCacheName);
      const key = (await cache.keys()).find(k => k.url.includes("/assets/b/"));
      window.evicted = [key, await cache.match(key)];
      await cache.delete(key);
    });
    const repeatPackage = () => page.evaluate(async ({ id, digest }) => {
      try {
        await gate.storage.importOfflinePackage("stale", await fetch("/fault-digest"), {
          expectedConversationId: id, expectedChange: { sha256: digest, assetMode: "all" },
        });
      } catch (error) { return error.code; }
    }, { id, digest: hash(update) });
    assert.equal(await repeatPackage(), "OFFLINE_BASE_CHANGED");
    assert.deepEqual(await read("c"), Array.from(file.alpha));
    assert.deepEqual(await workingCopy(), pending);
    await page.evaluate(async () => {
      const cache = await caches.open(gate.storage.getActiveOfflineStorageContext().assetCacheName);
      await cache.put(...window.evicted);
      delete window.evicted;
    });
    assert.deepEqual(await keys(), beforeUpdate);
    const attemptCount = admissions.length, next = await run(failed.id);
    assert.equal(next.status, "completed"); assert.equal(next.rev, 5); assert.equal(next.rows, 5);
    assert.deepEqual(await workingCopy(), pending);
    assert.equal(await page.evaluate(async id => (await gate.storage.offlineDb.settings.get(`reading-sync:${id}`)).value.server.revision, id), 5);
    assert.equal(admissions.length, attemptCount);
    assert.deepEqual(await read("c"), Array.from(file.gamma));
    const afterUpdate = await keys();
    assert.equal(afterUpdate.length, 2);
    assert.ok(!afterUpdate.some(url => url.includes(hash(file.alpha))));
    assert.ok(afterUpdate.some(url => url.includes(hash(file.gamma))));
    assert.equal(await repeatPackage(), "OFFLINE_BASE_CHANGED");
    assert.deepEqual(await keys(), afterUpdate);
    assert.deepEqual(await workingCopy(), pending);
    // A legacy ID-only key is valid only for the original hash. Lowering the
    // tier cannot make an older file appear as another, same-sized file.
    await page.evaluate(async () => {
      const cache = await caches.open(gate.storage.getActiveOfflineStorageContext().assetCacheName);
      const key = (await cache.keys()).find(k => k.url.includes("/assets/b/"));
      await cache.put(key.url.slice(0, key.url.lastIndexOf("/")), await cache.match(key));
      await cache.delete(key);
    });
    const noFiles = snapshot(5);
    noFiles.attachments = [asset("b", "alpha"), asset("c", "gamma")].map(row => ({ ...row, content_path: null }));
    await page.route("https://offline-recovery.synthetic/replace", route => route.fulfill({ body: pack(noFiles, [], undefined, "none") }));
    await page.evaluate(async () => gate.storage.importOfflinePackage("replace", await fetch("/replace")));
    assert.equal(file.alpha.length, file.beta.length);
    assert.equal(await page.evaluate(() => gate.storage.getOfflineAttachmentBytes("b")), null);
    assert.deepEqual(await read("c"), Array.from(file.gamma));
    assert.equal((await keys()).length, 1);
    assert.deepEqual(await workingCopy(), pending);
    assert.deepEqual(await space(), { available: 1, files: file.gamma.length, missing: 1, keys: 1, bytes: file.gamma.length });
    await assert.rejects(page.evaluate(id => gate.storage.clearOfflineAttachmentCache([id]), id), /Unsynced changes/);
    assert.deepEqual(await read("c"), Array.from(file.gamma));
    assert.deepEqual(await workingCopy(), pending);
    console.log("Offline record updates passed with receipt replay, cache reuse, same-size repair, removal, conflict and full retry.");
  } finally { await context.close(); }
}

// Model two tabs of one browser, a service that remembers idempotency keys,
// and a catalog that can advance while an earlier package is in flight.
async function exerciseCompetingWriters() {
  const context = await browser.newContext(), id = randomUUID(), owner = randomUUID();
  const jobs = new Map(), calls = [], downloads = [], stopped = [];
  let revision = 2, hold = true, expire = false, lose = false;
  const opened = Promise.withResolvers(), release = Promise.withResolvers();
  await context.addInitScript(owner => { window.changeOwner = owner; }, owner);
  await context.route("https://offline-recovery.synthetic/**", async route => {
    const request = route.request(), path = new URL(request.url()).pathname;
    if (path === "/api/offline/catalog") return route.fulfill({ json: { projects: [], conversations: [
      { id, display_title: "Shared tabs", revision, estimated_bytes: 2000 },
    ] } });
    if (path === "/api/offline/packages") {
      const key = request.headers()["idempotency-key"], input = request.postData();
      calls.push({ key, input });
      if (jobs.has(key)) assert.equal(jobs.get(key).input, input);
      else jobs.set(key, { input, bytes: archive(id, revision, 3, request.postDataJSON().include_assets) });
      if (lose) { lose = false; return route.abort("connectionreset"); }
      return route.fulfill({ status: 202, json: { job_id: key, package_id: key } });
    }
    if (path.endsWith("/cancel")) {
      stopped.push(path.split("/").at(-2));
      return route.fulfill({ json: { status: "cancelled" } });
    }
    if (path.startsWith("/api/tasks/")) {
      const key = path.split("/").at(-1);
      return route.fulfill({ json: { status: "committed", result: {
        package_id: key, sha256: createHash("sha256").update(jobs.get(key).bytes).digest("hex"),
      } } });
    }
    if (path.endsWith("/download")) {
      const key = path.split("/").at(-2);
      downloads.push(key);
      if (hold) {
        hold = false; opened.resolve(); await release.promise;
        return route.abort("aborted").catch(() => {});
      }
      if (expire) { expire = false; return route.fulfill({ status: 410, body: "gone" }); }
      return route.fulfill({ body: jobs.get(key).bytes });
    }
    return route.fulfill({ contentType: path === "/bundle.js" ? "text/javascript" : path === "/style.css" ? "text/css" : "text/html",
      body: path === "/bundle.js" ? bundle : path === "/style.css" ? styles.css : html });
  });
  try {
    const open = async () => {
      const page = await context.newPage();
      page.on("pageerror", error => errors.push(error.message));
      await page.goto("https://offline-recovery.synthetic/");
      await page.waitForFunction(() => Boolean(window.gate));
      return page;
    };
    const first = await open(), second = await open();
    const enqueue = page => page.evaluate(async id => (await gate.enqueueOfflineDownload({
      scope: "conversation", scopeId: id, assetMode: "all",
    })).id, id);
    const resume = page => page.evaluate(() => gate.resumeOfflineDownloads(new AbortController().signal));
    const read = task => second.evaluate(async ({ task, id }) => {
      const entry = (await gate.listOfflineDownloads()).find(item => item.id === task);
      return [entry.state, entry.error, (await gate.storage.offlineDb.conversations.get(id))?.offline_revision ?? 0,
        Boolean(entry.pendingBase), entry.serverCancellation ?? null];
    }, { task, id });
    const task = await enqueue(first);
    await first.evaluate(() => {
      window.running = new AbortController();
      window.finished = gate.resumeOfflineDownloads(running.signal);
    });
    await Promise.race([opened.promise, first.waitForTimeout(10000).then(() => { throw Error("writer did not start"); })]);
    assert.equal(await enqueue(second), task);
    await resume(second);
    assert.equal(calls.length, 1);
    assert.equal(downloads.length, 1);
    assert.deepEqual(await read(task), ["downloading", null, 0, false, null]);
    await first.evaluate(async () => { running.abort(); await finished; });
    release.resolve();
    await first.close();
    await second.reload(); await second.waitForFunction(() => Boolean(window.gate));
    revision = 3;
    await resume(second);
    assert.equal(calls.length, 1);
    assert.deepEqual(await read(task), ["failed", "OFFLINE_SOURCE_CHANGED", 0, false, null]);
    const retry = () => second.evaluate(task => gate.retryOfflineDownload(task), task);
    expire = true;
    await retry(); await resume(second);
    assert.deepEqual(await read(task), ["failed", "EXPIRED_ARTIFACT", 0, false, null]);
    await retry(); await resume(second);
    assert.deepEqual(await read(task), ["completed", null, 3, false, null]);
    assert.equal(jobs.size, 3);
    revision = 4; lose = true;
    const lost = await enqueue(second);
    await resume(second);
    assert.deepEqual(await read(lost), ["failed", "NETWORK", 3, true, null]);
    const original = calls.at(-1);
    assert.ok(JSON.parse(original.input).change_base);
    await second.evaluate(task => gate.cancelOfflineDownload(task), lost);
    assert.deepEqual(await read(lost), ["cancelled", "NETWORK", 3, false, "pending"]);
    await second.reload(); await second.waitForFunction(() => Boolean(window.gate));
    await second.evaluate(() => gate.resumeOfflineServerCancellations(new AbortController().signal));
    assert.deepEqual(calls.at(-1), original);
    assert.deepEqual(stopped, [original.key]);
    assert.equal(jobs.size, 4);
    assert.deepEqual(await read(lost), ["cancelled", "NETWORK", 3, false, null]);
    console.log("Offline competing writers, stale snapshot, expiry and cancelled admission replay passed.");
  } finally { release.resolve(); await context.close(); }
}

async function exerciseAccountBoundaries() {
  const context = await browser.newContext(), page = await context.newPage();
  const accounts = [randomUUID(), randomUUID()], id = randomUUID(), other = randomUUID();
  const fixture = (cid, content, attachment, revision = 1) => {
    const files = unzipSync(archive(cid, revision)), meta = JSON.parse(strFromU8(files["package.json"]));
    const body = Buffer.from(content), copy = meta.conversations[0];
    copy.attachments = [{ id: attachment, conversation_id: cid, display_name: "synthetic.txt", original_filename: "synthetic.txt",
      sha256: createHash("sha256").update(body).digest("hex"), byte_size: body.length, detected_mime_type: "text/plain",
      downloadable: true, resolution_status: "ready", content_path: "assets/file", occurrences: [] }];
    return Buffer.from(zipSync({ "package.json": strToU8(JSON.stringify(meta)), "assets/file": body }));
  };
  const files = new Map([["first", fixture(id, "alpha", "shared")], ["second", fixture(id, "bravo", "shared")],
    ["write", fixture(id, "delta", "shared", 2)], ["collision", fixture(other, "gamma", "shared")]]);
  let online = [id, other], revision = 2, busy = false, hold = false;
  const calls = [], cancelled = [], opened = Promise.withResolvers(), release = Promise.withResolvers();
  await page.addInitScript(owner => { window.changeOwner = owner; }, accounts[0]);
  page.on("pageerror", error => errors.push(error.message));
  await page.route("https://offline-recovery.synthetic/**", async route => {
    const request = route.request(), path = new URL(request.url()).pathname;
    if (path.startsWith("/seed/")) return route.fulfill({ body: files.get(path.split("/").at(-1)) });
    if (path === "/api/offline/catalog") return route.fulfill({ json: { projects: [], conversations: online.map(cid =>
      ({ id: cid, display_title: "Current selection", revision, estimated_bytes: 2000 })) } });
    if (path === "/api/offline/packages") {
      calls.push(request.postDataJSON().conversation_id);
      return route.fulfill({ status: 202, json: { job_id: "job", package_id: "job" } });
    }
    if (path.endsWith("/cancel")) { cancelled.push(path); return route.fulfill({ json: { status: "cancelled" } }); }
    if (path.startsWith("/api/tasks/")) return route.fulfill({ json: { status: "committed", result: { package_id: "job" } } });
    if (path.endsWith("/download")) {
      if (hold) { opened.resolve(); await release.promise; }
      return route.fulfill({ status: busy ? 503 : 200, body: archive(other) }).catch(() => {});
    }
    return route.fulfill({ contentType: path === "/bundle.js" ? "text/javascript" : path === "/style.css" ? "text/css" : "text/html",
      body: path === "/bundle.js" ? bundle : path === "/style.css" ? styles.css : html });
  });
  try {
    await page.goto("https://offline-recovery.synthetic/");
    await page.waitForFunction(() => Boolean(window.gate));
    await page.evaluate(owners => {
      gate.access.configureOfflineAccess(true);
      gate.session = index => gate.setServerSession({ userId: owners[index], status: "verified", expiresAt: Date.now() + 60000, checkedAt: Date.now() });
      gate.select = async index => {
        await gate.storage.activateProtectedOfflineData(owners[index]);
        gate.access.authorizeOfflineAccess(owners[index], Date.now() + 60000, () => true);
        gate.session(index);
      };
      gate.file = async () => new TextDecoder().decode(await gate.storage.getOfflineAttachmentBytes("shared"));
    }, accounts);
    const select = index => page.evaluate(index => gate.select(index), index);
    const read = () => page.evaluate(async () => {
      const current = gate.storage.getActiveOfflineStorageContext();
      return [await gate.file(), (await gate.snapshot()).conversations.length, (await (await caches.open(current.assetCacheName)).keys()).length];
    });
    await select(0);
    await page.evaluate(() => gate.seed("first"));
    const old = await page.evaluate(async () => (await gate.storage.getOfflineAttachment("shared")).content_url);
    assert.equal(await page.evaluate(url => fetch(url).then(r => r.text()), old), "alpha");
    await select(1);
    assert.equal(await page.evaluate(url => fetch(url).then(() => true, () => false), old), false, "retire old file URLs on direct account switch");
    assert.equal(await page.evaluate(() => gate.storage.getOfflineAttachmentBytes("shared")), null);
    await page.evaluate(() => gate.seed("second"));
    assert.deepEqual(await read(), ["bravo", 1, 1]);
    await select(0);
    await assert.rejects(page.evaluate(() => gate.seed("collision")), /conflicting record identifiers/);
    assert.deepEqual(await read(), ["alpha", 1, 1]);
    for (const point of ["match", "put"]) {
      const result = await page.evaluate(async ({ point, id }) => {
        const original = Cache.prototype[point]; let triggered = false;
        Cache.prototype[point] = async function (...args) {
          const value = await original.apply(this, args);
          if (!triggered) { triggered = true; await gate.select(1); }
          return value;
        };
        try {
          if (point === "match") await gate.storage.prepareOfflineChanges(id, "all", new AbortController().signal);
          else await gate.seed("write");
          return "unexpected success";
        } catch { return triggered ? "retired" : "too early"; }
        finally { Cache.prototype[point] = original; }
      }, { point, id });
      assert.equal(result, "retired", point);
      assert.deepEqual(await read(), ["bravo", 1, 1]);
      await select(0); assert.deepEqual(await read(), ["alpha", 1, 1]);
    }
    const enqueue = () => page.evaluate(async scopeId => (await gate.enqueueOfflineDownload({ scope: "conversation", scopeId, assetMode: "all" })).id, other);
    const resume = () => page.evaluate(() => gate.resumeOfflineDownloads(new AbortController().signal));
    const task = await enqueue();
    await page.evaluate(() => gate.session(1));
    await resume(); assert.deepEqual(calls, [], "do not send another account's pending receipt");
    await page.evaluate(() => gate.session(0));
    hold = true;
    await page.evaluate(() => { window.finish = gate.resumeOfflineDownloads(new AbortController().signal).then(() => "done", () => "retired"); });
    await Promise.race([opened.promise, page.waitForTimeout(10000).then(() => { throw Error("did not start download"); })]);
    await select(1); release.resolve();
    await page.evaluate(() => window.finish);
    assert.deepEqual(await read(), ["bravo", 1, 1]);
    assert.deepEqual(await page.evaluate(() => gate.listOfflineDownloads()), []);
    await select(0); assert.deepEqual(await read(), ["alpha", 1, 1]);
    hold = false; busy = true; await resume();
    assert.equal(await page.evaluate(async () => (await gate.listOfflineDownloads())[0].error), "SERVER_BUSY");
    await page.evaluate(task => gate.cancelOfflineDownload(task), task);
    const cancel = () => page.evaluate(() => gate.resumeOfflineServerCancellations(new AbortController().signal));
    await page.evaluate(() => gate.session(1)); await cancel(); assert.deepEqual(cancelled, []);
    await select(1); await cancel(); assert.deepEqual(cancelled, []);
    await select(0); await cancel(); assert.deepEqual(cancelled, ["/api/tasks/job/cancel"]);
    await page.evaluate(task => gate.retryOfflineDownload(task), task);
    online = [id]; await resume();
    assert.equal(await page.evaluate(async () => (await gate.listOfflineDownloads())[0].error), "UNAVAILABLE_TARGET");
    online = [id, other];
    await assert.rejects(page.evaluate(task => gate.retryOfflineDownloadWithReview(task, async () => { await gate.select(1); return true; }), task), /locked|account changed/i);
    assert.deepEqual(await page.evaluate(() => gate.listOfflineDownloads()), []);
    await select(0);
    assert.equal(await page.evaluate(async () => (await gate.listOfflineDownloads())[0].error), "UNAVAILABLE_TARGET");
    assert.deepEqual(calls, [other]);
    await page.evaluate(() => gate.storage.lockProtectedOfflineData());
    await assert.rejects(page.evaluate(() => gate.file()), /locked/i);
    await select(1); assert.deepEqual(await read(), ["bravo", 1, 1]);
    // A multi-selection is fixed at confirmation, including results no longer
    // visible on the current page. Do not replace an unavailable row with a
    // different, newly available target or a later revision.
    const missing = randomUUID();
    const review = () => page.evaluate(async ({ id, other, missing }) => {
      const local = await gate.storage.offlineDb.conversations.get(id);
      const chosen = [{ id, downloadedAt: local.downloaded_at, revision: local.offline_revision },
        ...[other, missing].map(id => ({ id, downloadedAt: null, revision: null }))];
      window.selection = await gate.reviewCopySelection(chosen, "all");
      return [selection.targets.map(item => item.remote.id), selection.unavailable];
    }, { id, other, missing });
    const admit = () => page.evaluate(() => gate.enqueueCopySelection(window.selection));
    assert.deepEqual(await review(), [[id, other], 1]);
    online = [id, missing];
    await assert.rejects(admit(), /OFFLINE_TARGET_SCOPE_CHANGED/);
    online = [id, other]; revision++;
    await assert.rejects(admit(), /OFFLINE_TARGET_SCOPE_CHANGED/);
    assert.deepEqual(await page.evaluate(() => gate.listOfflineDownloads()), []);
    assert.deepEqual(await review(), [[id, other], 1]);
    const selected = await admit();
    assert.equal(selected.length, 2);
    await page.evaluate(async ids => {
      for (const task of ids) {
        await gate.cancelOfflineDownload(task);
        await gate.resumeOfflineDownloads(new AbortController().signal);
      }
    }, selected);
    assert.deepEqual(await page.evaluate(async () => (await gate.listOfflineDownloads()).map(row =>
      [row.targetConversationIds[0], row.state]).reverse()), [[id, "cancelled"], [other, "cancelled"]]);
    assert.deepEqual(calls, [other]);
    assert.deepEqual(await read(), ["bravo", 1, 1]);
    await page.evaluate(() => gate.storage.clearProtectedOfflineData());
    await select(0); assert.deepEqual(await read(), ["alpha", 1, 1]);
    console.log("Offline account switch during hashing, download, write and retry, cancellation binding and conflicting IDs passed.");
  } finally { release.resolve(); await context.close(); }
}
