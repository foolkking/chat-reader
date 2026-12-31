import { expect, test, type Page } from "@playwright/test";
import { createHash } from "node:crypto";
import { strToU8, zipSync } from "fflate";

async function openCopies(page: Page, betaAvailable = true) {
  const conversations = ["Alpha", "Beta", "Gamma"].map(id => ({
    id, display_title: id, project_id: null, project_name: null,
    revision: 2, estimated_bytes: 1024, updated_at: "2026-12-12T00:00:00Z",
  }));
  await page.route("**/api/offline/catalog", route => route.fulfill({ json: {
    revision: "synthetic", generated_at: "2026-12-12T00:00:00Z", estimated_bytes: 3072, projects: [],
    conversations: conversations.filter(row => betaAvailable || row.id !== "Beta"),
  } }));
  const requests: string[] = [];
  await page.route("**/api/offline/packages", route => {
    requests.push(route.request().postDataJSON().conversation_id);
    return route.fulfill({ status: 404, json: { detail: "synthetic" } });
  });
  await page.goto("/library");
  await expect.poll(() => page.evaluate(async () =>
    (await indexedDB.databases()).some(db => db.name === "chat-reader-offline-library"))).toBe(true);
  await page.evaluate(async rows => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const open = indexedDB.open("chat-reader-offline-library");
      open.onsuccess = () => resolve(open.result);
      open.onerror = () => reject(open.error);
    });
    const tx = db.transaction("conversations", "readwrite");
    for (const row of rows) tx.objectStore("conversations").put({
      ...row, title: row.display_title, offline_revision: 1, downloaded_at: row.updated_at,
      message_count: 0, turn_count: 0, last_read_at: null, status: "active",
    });
    await new Promise<void>((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onabort = () => reject(tx.error);
    });
    db.close();
  }, conversations.slice(0, 2));
  await page.reload();
  await page.locator("aside:visible").first().getByRole("button", { name: /^(已下载|Downloaded) \(2\)$/ }).click();
  const manager = page.getByRole("dialog", { name: /^(离线资料库|Offline library)$/ });
  await expect(manager.getByRole("checkbox", { name: /Beta/ })).toBeVisible();
  return { manager, requests };
}

for (const width of [360, 1440]) test(`${width}px: storage recovery protects pending copies and retries the accepted package`, async ({ page }, info) => {
  await page.setViewportSize({ width, height: width === 360 ? 720 : 900 });
  const { manager, requests } = await openCopies(page);
  await page.keyboard.press("Escape");
  await expect(manager).toHaveCount(0);
  const bytes = Buffer.alloc(8192, 97);
  const hash = createHash("sha256").update(bytes).digest("hex");
  const cacheSize = () => page.evaluate(async () => (await (await caches.open("chat-reader-offline-assets-v1")).keys()).length);
  await page.evaluate(async ({ hash, size }) => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open("chat-reader-offline-library");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const tx = db.transaction(["attachments", "settings"], "readwrite");
    for (const id of ["Alpha", "Beta"]) tx.objectStore("attachments").put({
      id, conversation_id: id, sha256: hash, byte_size: size, display_name: `${id}.txt`,
      content_path: `assets/${id}.txt`, detected_mime_type: "text/plain", resolution_status: "ready",
    });
    tx.objectStore("settings").put({ key: "notebook-draft:Beta", value: { conversation_id: "Beta", text: "Local changes" } });
    await new Promise<void>((resolve, reject) => { tx.oncomplete = () => resolve(); tx.onabort = () => reject(tx.error); });
    db.close();
    const cache = await caches.open("chat-reader-offline-assets-v1");
    for (const id of ["Alpha", "Beta"]) await cache.put(`https://offline.chat-reader.local/assets/${id}/${hash}`, new Response(new Uint8Array(size).fill(97)));
  }, { hash, size: bytes.length });
  await page.goto("/library?manage=storage");
  await expect(manager).toBeVisible();
  await expect(manager.getByRole("button", { name: /空间管理|Storage/ })).toHaveAttribute("aria-pressed", "true");
  await expect(page).toHaveURL(/\/library$/);
  await expect(manager.getByText(/^(可清理附件约|Removable files ≈) 8\.0 KiB$/)).toBeVisible();
  expect(await cacheSize()).toBe(2);
  await page.keyboard.press("Escape");
  await expect(manager).toHaveCount(0);
  const admissions: string[] = [], downloads: string[] = [];
  const body = Buffer.from(zipSync({ "package.json": strToU8(JSON.stringify({
    format: "chat-reader-offline-package", version: 3, scope: "conversation", scope_id: "Gamma", asset_mode: "none",
    catalog_revision: "synthetic", update_mode: "conversation-delta",
    conversations: [{ id: "Gamma", title: "Gamma installed", display_title: "Gamma installed", offline_revision: 2,
      messages: [], headings: [], annotations: [], search_documents: [], attachments: [], message_count: 0, turn_count: 0 }],
  })) }));
  await page.route("**/api/offline/packages", route => {
    admissions.push(route.request().postDataJSON().conversation_id);
    return route.fulfill({ json: { job_id: "gamma-job", package_id: "gamma-package" } });
  });
  await page.route("**/api/tasks/gamma-job", route => route.fulfill({ json: {
    status: "committed", result: { package_id: "gamma-package", sha256: createHash("sha256").update(body).digest("hex") },
  } }));
  await page.route("**/api/offline/packages/gamma-package/download", route => {
    downloads.push("Gamma");
    return route.fulfill({ contentType: "application/zip", body });
  });
  await page.evaluate(() => {
    navigator.storage.estimate = async () => ({
      quota: 2 * 1024 ** 2,
      usage: (await (await caches.open("chat-reader-offline-assets-v1")).keys()).length === 2 ? 1024 ** 2 : 1024 ** 2 - 8192,
    });
  });
  const shelf = page.locator("aside:visible").first();
  await shelf.getByRole("button", { name: /^(下载对话|Download)$/ }).click();
  await manager.getByRole("checkbox", { name: /Gamma/ }).check();
  await manager.getByRole("button", { name: /下载所选|Download selected/ }).click();
  const confirm = page.locator('[aria-labelledby="interaction-dialog-title"]');
  await confirm.getByRole("button", { name: /^(下载|Download)$/ }).click();
  await expect(manager.getByRole("alert")).toContainText(/浏览器空间不足|Browser storage is full/);
  await manager.getByRole("button", { name: /管理本机空间|Manage device storage/ }).press("Enter");
  await expect(manager.getByRole("searchbox")).toBeFocused();
  await expect(manager.getByText(/^(可清理附件约|Removable files ≈) 8\.0 KiB$/)).toBeVisible();
  expect(await cacheSize()).toBe(2);
  await page.keyboard.press("Escape");
  const manage = shelf.getByRole("button", { name: /管理本机空间|Manage device storage/ });
  await expect(manage).toBeVisible();
  await expect(shelf.getByText(/已完成 0\/1|0\/1 completed/)).toHaveCount(1);
  await expect(shelf.getByText(/还差约|Short by about/)).toBeVisible();
  await page.screenshot({ path: info.outputPath("quota-shortfall.png") });
  await manage.press("Enter");
  await expect(manager.getByText(/^(可清理附件约|Removable files ≈) 8\.0 KiB$/)).toBeVisible();
  const beta = manager.getByRole("checkbox", { name: /Beta/ });
  await beta.check();
  const clear = manager.getByRole("button", { name: /^(仅清附件|Clear files only)$/ });
  await expect(clear).toBeDisabled();
  await expect(manager.getByRole("button", { name: /移除本机副本|Remove copies/ })).toBeDisabled();
  await expect(manager.locator("footer")).toContainText(/先同步或取消选择|Sync or deselect/);
  await page.screenshot({ path: info.outputPath("quota-protected.png") });
  await beta.uncheck();
  await manager.getByRole("checkbox", { name: /Alpha/ }).check();
  await expect(clear).toBeEnabled();
  expect(await manager.evaluate(el => el.scrollWidth <= el.clientWidth && Array.from(el.querySelectorAll("button,select,input"))
    .every(node => node.getBoundingClientRect().right <= innerWidth + 1))).toBe(true);
  await clear.press("Enter");
  await expect(confirm).toContainText("8.0 KiB");
  await page.keyboard.press("Escape");
  await expect(confirm).toHaveCount(0);
  expect(await cacheSize()).toBe(2);
  await clear.click();
  await confirm.getByRole("button", { name: /^(仅清附件|Clear files)$/ }).click();
  await expect(manager.getByText(/^(可清理附件约|Removable files ≈) 0 B$/)).toBeVisible();
  expect(await cacheSize()).toBe(1);
  await page.keyboard.press("Escape");
  await expect(manage).toBeFocused();
  await shelf.getByRole("button", { name: /重试离线下载|Retry offline download/ }).click();
  await expect(shelf.getByRole("button", { name: /^(已下载|Downloaded) \(3\)$/ })).toBeVisible();
  await expect(manage).toHaveCount(0);
  expect(admissions).toEqual(["Gamma"]);
  expect(downloads).toEqual(["Gamma", "Gamma"]);
  expect(requests).toEqual([]);
  expect(await cacheSize()).toBe(1);
});

for (const width of [320, 360, 1440]) test(`${width}px: filtered removal and single-copy actions preserve other selections`, async ({ page }, info) => {
  await page.setViewportSize({ width, height: width === 320 ? 568 : width === 360 ? 680 : 850 });
  const { manager, requests } = await openCopies(page);
  const alpha = manager.getByRole("checkbox", { name: /Alpha/ });
  const beta = manager.getByRole("checkbox", { name: /Beta/ });
  const search = manager.getByRole("searchbox");
  const reset = manager.getByRole("button", { name: /清除筛选|Clear filters/ });
  const remove = manager.getByRole("button", { name: /移除本机副本|Remove copies/ });
  await alpha.check();
  await beta.check();
  await search.fill("Alpha");
  await expect(beta).toHaveCount(0);
  await expect(manager.getByText(/筛选外 1|1 hidden/)).toBeVisible();
  await expect(remove).toBeDisabled();
  await expect(manager.getByRole("button", { name: /更新所选|Update selected/ })).toBeEnabled();
  await expect(manager.locator("footer")).toBeInViewport();
  expect(await manager.locator("footer").evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  const deselect = manager.getByRole("button", { name: /取消选择|Deselect/ });
  await expect(reset).toBeInViewport();
  await expect(deselect).toBeInViewport();
  expect((await reset.boundingBox())?.y).toBe((await deselect.boundingBox())?.y);
  await page.screenshot({ path: info.outputPath("filtered-selection.png") });
  await search.fill("no matches");
  await expect(remove).toBeDisabled();
  await expect(reset).toHaveCount(1);
  await reset.click();
  await expect(remove).toBeEnabled();
  await expect(beta).toBeChecked();
  const update = manager.getByRole("listitem").filter({ hasText: "Alpha" }).getByRole("button", { name: /^(更新|Update)$/ });
  const confirm = page.locator('[aria-labelledby="interaction-dialog-title"]');
  await update.click();
  await expect(confirm.getByRole("heading")).toContainText("Alpha");
  await page.keyboard.press("Escape");
  await expect(confirm).toHaveCount(0);
  await expect(alpha).toBeChecked();
  await expect(beta).toBeChecked();
  expect(requests).toEqual([]);
  await update.click();
  await confirm.getByRole("button", { name: /^(更新|Update)$/ }).click();
  await expect(manager.getByRole("alert")).toContainText("Alpha");
  await expect(alpha).not.toBeChecked();
  await expect(beta).toBeChecked();
  await remove.click();
  await expect(confirm.getByRole("heading")).toContainText("Beta");
  await page.keyboard.press("Escape");
  await expect(confirm).toHaveCount(0);
  await manager.getByRole("button", { name: /^(下载对话|Download)$/ }).click();
  await search.fill("no matches");
  await reset.press("Enter");
  await expect(search).toBeFocused();
  await manager.getByRole("checkbox", { name: /Gamma/ }).check();
  await deselect.press("Enter");
  await expect(search).toBeFocused();
  expect(requests).toEqual(["Alpha"]);
});

test("a batch update leaves the unavailable local copy selected for review", async ({ page }) => {
  const { manager, requests } = await openCopies(page, false);
  await manager.getByRole("checkbox", { name: /全选筛选结果|Select all results/ }).check();
  await manager.getByRole("button", { name: /更新所选|Update selected/ }).click();
  const confirm = page.locator('[aria-labelledby="interaction-dialog-title"]');
  await expect(confirm.getByRole("heading")).toContainText("Alpha");
  await expect(confirm).toContainText(/跳过 1|Skipping 1/);
  await confirm.getByRole("button", { name: /^(更新|Update)$/ }).click();
  await expect(manager.getByRole("alert")).toContainText("Alpha");
  await expect(manager.getByRole("checkbox", { name: /Alpha/ })).not.toBeChecked();
  await expect(manager.getByRole("checkbox", { name: /Beta/ })).toBeChecked();
  expect(requests).toEqual(["Alpha"]);
});

test("retrying the status read in the copy manager keeps filters and never submits a download", async ({ page }, info) => {
  await page.setViewportSize({ width: 360, height: 640 });
  await page.addInitScript(() => {
    const original = IDBObjectStore.prototype.getAll;
    IDBObjectStore.prototype.getAll = function (...args: Parameters<IDBObjectStore["getAll"]>) {
      const query = args[0] as { query?: IDBKeyRange } | undefined;
      const range = query?.query ?? args[0];
      if (this.name === "settings" && range instanceof IDBKeyRange && range.lower === "offline-download:"
        && !sessionStorage.getItem("allow-download-status")) {
        sessionStorage.setItem("status-failures", String(Number(sessionStorage.getItem("status-failures")) + 1));
        throw new DOMException("Synthetic queue read failure", "UnknownError");
      }
      return original.apply(this, args);
    };
  });
  const { manager, requests } = await openCopies(page);
  const retry = manager.getByRole("button", { name: /重试状态读取|Retry status read/ });
  const search = manager.getByRole("searchbox");
  const alpha = manager.getByRole("checkbox", { name: /Alpha/ });
  await alpha.check();
  await search.fill("Alpha");
  await expect(retry).toBeVisible();
  const failures = () => page.evaluate(() => Number(sessionStorage.getItem("status-failures")));
  const before = await failures();
  await retry.press("Enter");
  await expect.poll(failures).toBeGreaterThan(before);
  await expect(retry).toBeFocused();
  await page.screenshot({ path: info.outputPath("retry-download-status.png") });
  await page.evaluate(() => sessionStorage.setItem("allow-download-status", "yes"));
  await retry.press("Enter");
  await expect(manager.getByRole("alert")).toHaveCount(0);
  await expect(search).toBeFocused();
  await expect(search).toHaveValue("Alpha");
  await expect(alpha).toBeChecked();
  expect(requests).toEqual([]);
});
