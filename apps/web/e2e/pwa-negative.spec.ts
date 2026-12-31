import { createHash } from "node:crypto";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { strToU8, zipSync } from "fflate";

const DATABASE = "chat-reader-offline-library";
const SHELL_META_CACHE = "chat-reader-library-meta-v1";
const ATTACHMENT_ID = "11111111-1111-4111-8111-111111111111";
const ATTACHMENT_URL = `https://offline.chat-reader.local/assets/${ATTACHMENT_ID}`;

test.describe("Release E PWA negative matrix", () => {
  test("PWA-NEG-014 isolates Dexie, attachment caches, and service-worker purge by account", async ({ page }) => {
    await page.goto("/library");
    await expect.poll(() => page.evaluate(() => Boolean(window.__chatReaderPwaNegativeTest))).toBe(true);

    const evidence = await page.evaluate(async () => {
      const bridge = window.__chatReaderPwaNegativeTest;
      if (!bridge) throw new Error("The account-isolation test bridge is unavailable.");

      const writeSetting = (databaseName: string, value: string) => new Promise<void>((resolve, reject) => {
        const request = indexedDB.open(databaseName);
        request.onerror = () => reject(request.error);
        request.onsuccess = () => {
          const database = request.result;
          const transaction = database.transaction("settings", "readwrite");
          transaction.objectStore("settings").put({ key: "account-isolation-probe", value });
          transaction.oncomplete = () => { database.close(); resolve(); };
          transaction.onerror = () => { database.close(); reject(transaction.error); };
        };
      });
      const readSetting = (databaseName: string) => new Promise<string | null>((resolve, reject) => {
        const request = indexedDB.open(databaseName);
        request.onerror = () => reject(request.error);
        request.onsuccess = () => {
          const database = request.result;
          const transaction = database.transaction("settings", "readonly");
          const getRequest = transaction.objectStore("settings").get("account-isolation-probe");
          getRequest.onsuccess = () => resolve(typeof getRequest.result?.value === "string" ? getRequest.result.value : null);
          getRequest.onerror = () => reject(getRequest.error);
          transaction.oncomplete = () => database.close();
        };
      });

      const accountA = await bridge.activateProtectedOfflineData("00000000-0000-4000-8000-00000000000a");
      await writeSetting(accountA.databaseName, "account-a");
      await (await caches.open(accountA.assetCacheName)).put("https://offline.chat-reader.local/assets/account-a", new Response("a"));

      const accountB = await bridge.activateProtectedOfflineData("00000000-0000-4000-8000-00000000000b");
      const accountAVisibleFromB = await readSetting(accountB.databaseName);
      await writeSetting(accountB.databaseName, "account-b");
      await (await caches.open(accountB.assetCacheName)).put("https://offline.chat-reader.local/assets/account-b", new Response("b"));

      const accountAAgain = await bridge.activateProtectedOfflineData("00000000-0000-4000-8000-00000000000a");
      const restoredA = await readSetting(accountAAgain.databaseName);
      await bridge.clearProtectedOfflineData(accountAAgain.userId);

      const accountBAgain = await bridge.activateProtectedOfflineData("00000000-0000-4000-8000-00000000000b");
      const restoredB = await readSetting(accountBAgain.databaseName);
      const cacheNames = await caches.keys();
      const databases = await indexedDB.databases();
      return {
        accountA,
        accountB,
        accountBAgain,
        accountAVisibleFromB,
        restoredA,
        restoredB,
        accountADatabaseRemoved: !databases.some((database) => database.name === accountA.databaseName),
        accountACacheRemoved: !cacheNames.includes(accountA.assetCacheName),
        accountBCachePreserved: cacheNames.includes(accountB.assetCacheName),
      };
    });

    expect(evidence.accountA.databaseName).not.toBe(evidence.accountB.databaseName);
    expect(evidence.accountA.assetCacheName).not.toBe(evidence.accountB.assetCacheName);
    expect(evidence.accountAVisibleFromB).toBeNull();
    expect(evidence.restoredA).toBe("account-a");
    expect(evidence.restoredB).toBe("account-b");
    expect(evidence.accountADatabaseRemoved).toBe(true);
    expect(evidence.accountACacheRemoved).toBe(true);
    expect(evidence.accountBCachePreserved).toBe(true);

    await expect.poll(() => page.evaluate(async () => Boolean((await navigator.serviceWorker.getRegistration("/library"))?.active))).toBe(true);
    const identity = await sendShellMessage(page, {
      type: "SET_LIBRARY_IDENTITY",
      namespace: evidence.accountBAgain.namespace,
    });
    expect(identity.ok).toBe(true);
    expect(identity.protocolVersion).toBe(2);

    const otherCacheName = "chat-reader-offline-assets-v1--user-6f74686572";
    await page.evaluate(async ({ accountBCacheName, otherCacheName }) => {
      await (await caches.open(otherCacheName)).put("https://offline.chat-reader.local/assets/other", new Response("other"));
      const registration = await navigator.serviceWorker.getRegistration("/library");
      registration?.active?.postMessage({ type: "PURGE_PROTECTED_CONTENT", namespace: accountBCacheName.slice("chat-reader-offline-assets-v1--".length) });
    }, { accountBCacheName: evidence.accountBAgain.assetCacheName, otherCacheName });
    await expect.poll(() => page.evaluate(async (cacheName) => (await caches.keys()).includes(cacheName), evidence.accountBAgain.assetCacheName)).toBe(false);
    expect(await page.evaluate(async (cacheName) => (await caches.keys()).includes(cacheName), otherCacheName)).toBe(true);
  });

  test("PWA-NEG-001..005 critical and optional shell misses are explicit and recoverable", async ({ page, context }) => {
    await page.goto("/library");
    const active = await waitForActiveRecord(page);
    const criticalChunk = active.assets.find((asset) => asset.includes("/_next/static/") && asset.endsWith(".js"));
    if (!criticalChunk) throw new Error("The production shell has no JavaScript runtime chunk.");
    const optionalSkill = "/skills/context-acquisition.zip";
    expect(active.assets).toContain(optionalSkill);
    await context.setOffline(true);
    const deleted = await page.evaluate(async ({ cacheName, criticalChunk, optionalSkill }) => {
      const cache = await caches.open(cacheName);
      await cache.delete(criticalChunk);
      await cache.delete(optionalSkill);
      return !(await cache.match(criticalChunk));
    }, { cacheName: active.cacheName, criticalChunk, optionalSkill });
    expect(deleted).toBe(true);
    const cdp = await context.newCDPSession(page);
    await cdp.send("Network.enable");
    await cdp.send("Network.clearBrowserCache");
    await page.close();
    const offlinePage = await context.newPage();
    const response = await offlinePage.goto("/library", { waitUntil: "domcontentloaded" });
    expect(response?.status()).toBe(503);
    expect(response?.headers()["content-security-policy"]).toBe(
      "default-src 'none'; style-src 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    );
    await expect(offlinePage.locator("main")).toContainText(/Offline|离线/);
    await expect(offlinePage.locator("main")).toContainText(/not ready|尚未就绪|incomplete|不完整/);
    await expect(offlinePage.getByRole("link", { name: /Retry when online|重新联网后重试/ })).toBeVisible();
    for (const viewport of [{ width: 360, height: 800 }, { width: 390, height: 844 }, { width: 768, height: 1_024 }]) {
      await offlinePage.setViewportSize(viewport);
      expect(await offlinePage.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    }

    await context.setOffline(false);
    await offlinePage.reload({ waitUntil: "domcontentloaded" });
    await expect(offlinePage.locator("main")).toContainText(/Offline ready|可离线启动/);

    // A non-critical Skill asset may be absent without making Library unusable.
    const repaired = await waitForCachedShellAssets(offlinePage, [criticalChunk, optionalSkill]);
    const originalCriticalAssets = active.criticalAssets ?? active.assets.filter((asset) => !asset.startsWith("/skills/"));
    const repairedCriticalAssets = new Set(repaired.criticalAssets ?? repaired.assets.filter((asset) => !asset.startsWith("/skills/")));
    expect(originalCriticalAssets.filter((asset) => asset.endsWith(".js") && !repairedCriticalAssets.has(asset))).toEqual([]);
    await expect.poll(() => offlinePage.evaluate(async ({ cacheName, assets }) => {
      const cache = await caches.open(cacheName);
      const matches = await Promise.all(assets.map((asset) => cache.match(asset)));
      return matches.every(Boolean);
    }, { cacheName: repaired.cacheName, assets: Array.from(repairedCriticalAssets) })).toBe(true);
    await expect.poll(() => offlinePage.evaluate(() => Boolean(navigator.serviceWorker.controller))).toBe(true);
    await context.setOffline(true);
    expect(await offlinePage.evaluate(async ({ cacheName, optionalSkill }) => {
      const cache = await caches.open(cacheName);
      return cache.delete(optionalSkill);
    }, { cacheName: repaired.cacheName, optionalSkill })).toBe(true);
    const optionalPage = await context.newPage();
    await optionalPage.goto("/library", { waitUntil: "domcontentloaded" });
    await expect(optionalPage.locator("main")).toContainText(/Offline library|离线资料库/);
    await expect(optionalPage.locator("main")).toContainText(/Offline ready|可离线启动|Existing offline version is available|现有离线版本仍可用/);
    await expect(optionalPage.locator("main")).not.toContainText(/Offline access is not ready|离线启动尚未就绪/);
  });

  test("PWA-NEG-026 an optional-only miss is repaired on online reload of the same revision", async ({ page }) => {
    await page.goto("/library");
    const active = await waitForActiveRecord(page);
    const optionalSkill = "/skills/context-acquisition.zip";
    await waitForCachedShellAssets(page, active.assets);
    expect(await page.evaluate(async ({ cacheName, optionalSkill }) => {
      return (await caches.open(cacheName)).delete(optionalSkill);
    }, { cacheName: active.cacheName, optionalSkill })).toBe(true);
    const degraded = await sendShellMessage(page, { type: "GET_LIBRARY_SHELL_STATUS" });
    expect(degraded.status?.ready).toBe(true);
    expect(degraded.status?.missing).toContain(optionalSkill);

    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(page.locator("main")).toContainText(/Offline ready|可离线启动/);
    const repaired = await waitForCachedShellAssets(page, active.assets);
    expect(repaired.revision).toBe(active.revision);
    expect(repaired.cacheName).toBe(active.cacheName);
    expect(repaired.criticalAssets).toEqual(active.criticalAssets);
    expect((await sendShellMessage(page, { type: "GET_LIBRARY_SHELL_STATUS" })).status?.missing).toEqual([]);
  });

  test("PWA-NEG-008 shell cache quota keeps the active shell and supports retry", async ({ page, context }) => {
    await page.goto("/library");
    const active = await waitForActiveRecord(page);
    const cdp = await context.newCDPSession(page);
    await cdp.send("Storage.overrideQuotaForOrigin", { origin: "http://127.0.0.1:3107", quotaSize: 1_024 });
    try {
      const failed = await sendShellMessage(page, {
        type: "PREPARE_LIBRARY_SHELL",
        revision: `${active.revision}-quota-failure`,
        assets: active.assets,
        criticalAssets: active.criticalAssets ?? active.assets,
        workerUrl: active.workerUrl,
      });
      expect(failed.ok).toBe(false);
      const preserved = await readActiveRecord(page);
      expect(preserved.revision).toBe(active.revision);
      const status = await sendShellMessage(page, { type: "GET_LIBRARY_SHELL_STATUS" });
      expect(status.ok).toBe(true);
      expect(status.status?.ready).toBe(true);
    } finally {
      await cdp.send("Storage.overrideQuotaForOrigin", { origin: "http://127.0.0.1:3107" });
    }

    const retried = await sendShellMessage(page, {
      type: "PREPARE_LIBRARY_SHELL",
      revision: `${active.revision}-quota-retry`,
      assets: active.assets,
      criticalAssets: active.criticalAssets ?? active.assets,
      workerUrl: active.workerUrl,
    });
    expect(retried.ok).toBe(true);
    expect(retried.status?.ready).toBe(true);
  });

  test("PDF worker is version-matched shell inventory and a missing offline worker is explicit", async ({ page, context }) => {
    await page.goto("/library");
    const active = await waitForActiveRecord(page);
    const workerAsset = active.assets.find((asset) => /pdf\.worker\.min\..*\.mjs$/.test(asset));
    expect(workerAsset, "PDF.js worker must be part of the active shell inventory").toBeTruthy();
    expect(active.criticalAssets ?? active.assets).toContain(workerAsset);
    const workerEvidence = await page.evaluate(async ({ cacheName, workerAsset }) => {
      const response = await (await caches.open(cacheName)).match(workerAsset!);
      return response ? { status: response.status, url: response.url, body: await response.text() } : null;
    }, { cacheName: active.cacheName, workerAsset });
    expect(workerEvidence?.status).toBe(200);
    expect(new URL(workerEvidence!.url).origin).toBe("http://127.0.0.1:3107");
    expect(workerEvidence!.body).toContain('"6.2.108"');

    await context.setOffline(true);
    expect(await page.evaluate(async ({ cacheName, workerAsset }) => {
      const cache = await caches.open(cacheName);
      await cache.delete(workerAsset!);
      return !(await cache.match(workerAsset!));
    }, { cacheName: active.cacheName, workerAsset })).toBe(true);
    const cdp = await context.newCDPSession(page);
    await cdp.send("Network.enable");
    await cdp.send("Network.clearBrowserCache");
    await page.close();
    const offlinePage = await context.newPage();
    const response = await offlinePage.goto("/library", { waitUntil: "domcontentloaded" });
    expect(response?.status()).toBe(503);
    await expect(offlinePage.locator("main")).toContainText(/not ready|尚未就绪|incomplete|不完整/i);

    await context.setOffline(false);
    await offlinePage.reload({ waitUntil: "domcontentloaded" });
    await expect(offlinePage.locator("main")).toContainText(/Offline ready|可离线启动/);
    const repaired = await waitForActiveRecord(offlinePage);
    const repairedWorkerAsset = repaired.assets.find((asset) => /pdf\.worker\.min\..*\.mjs$/.test(asset));
    expect(repairedWorkerAsset).toBeTruthy();
    expect(await offlinePage.evaluate(async ({ cacheName, workerAsset }) => Boolean(await (await caches.open(cacheName)).match(workerAsset!)), {
      cacheName: repaired.cacheName,
      workerAsset: repairedWorkerAsset,
    })).toBe(true);
  });

  test("PWA-NEG-006..007..020 missing and corrupted attachment resources become unavailable", async ({ page }) => {
    await seedMinimalOfflineFixture(page);
    await page.evaluate(async () => {
      const cache = await caches.open("chat-reader-offline-assets-v1");
      await cache.put("https://offline.chat-reader.local/assets/11111111-1111-4111-8111-111111111111", new Response("corrupted bytes", { headers: { "Content-Type": "text/plain" } }));
    });
    await openOfflineFiles(page);
    const panel = page.getByTestId("offline-conversation-files-panel");
    await expect(panel).toBeVisible();
    await expect(panel).toContainText(/cached-note\.txt/);
    await expect(panel).toContainText(/missing-image\.png/);
    await expect(panel).toContainText(/missing-document\.pdf/);
    await expect(panel).toContainText(/Unavailable offline|离线不可用/);
    await expect(panel).not.toContainText(/loading|正在加载/i);
  });

  for (const locale of ["en-US", "zh-CN"] as const) {
    test(`PWA-NEG-007 Viewer cache miss is explicit, closable, and restores focus (${locale})`, async ({ page }) => {
      const zh = locale === "zh-CN";
      // The PWA gate also runs after the authenticated API has been restarted.
      // Drive the SSR locale fallback through the browser request language
      // instead of requiring a private preference session.
      await page.context().setExtraHTTPHeaders({ "Accept-Language": locale });
      // Keep this offline-only fixture independent of a previous browser
      // suite's server preference. An explicit account locale correctly wins
      // over Accept-Language when the API is running with auth disabled.
      await page.route("**/api/preferences", route => route.fulfill({
        status: 401, json: { detail: "Synthetic fixture has no online preference session." },
      }));
      await seedMinimalOfflineFixture(page);
      await openOfflineFiles(page);
      await expect(page.locator("html")).toHaveAttribute("lang", locale);
      const panel = page.getByTestId("offline-conversation-files-panel");
      const view = panel.getByRole("button", { name: zh ? "查看 cached-note.txt" : "View cached-note.txt", exact: true });
      await expect(view).toBeVisible();
      expect(await page.evaluate(async (attachmentUrl) => {
        const cache = await caches.open("chat-reader-offline-assets-v1");
        return cache.delete(attachmentUrl);
      }, ATTACHMENT_URL)).toBe(true);
      await view.click();
      const viewer = page.getByTestId("attachment-viewer-shell");
      await expect(viewer).toBeVisible();
      await expect(viewer.getByText(zh
        ? "离线资源未缓存。重新联网或更新离线副本后重试。"
        : "This attachment is not cached offline. Reconnect or update the offline copy, then retry.",
      { exact: true })).toBeVisible();
      const retry = viewer.getByRole("button", { name: zh ? "重试" : "Retry", exact: true });
      await expect(retry).toBeVisible();
      await expect(retry).toBeEnabled();
      await expect(viewer.getByRole("button", { name: zh ? "关闭附件查看器" : "Close attachment viewer", exact: true })).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(viewer).toBeHidden();
      await expect(view).toBeFocused();
    });
  }

  test("PWA-NEG-008..009..015 quota/cache failure preserves A and retry commits B idempotently", async ({ page }) => {
    await seedMinimalOfflineFixture(page, { waitForShell: false });
    const before = await readFixtureState(page);
    const packageBytes = createReplacementPackage();
    const failed = await importWithFault(page, packageBytes, "package-b-quota", "cache-put-after-first");
    expect(failed.ok).toBe(false);
    expect(failed.code).toBe("QUOTA");
    const preserved = await readFixtureState(page);
    expect(preserved.revision).toBe(before.revision);
    expect(preserved.assetText).toBe(before.assetText);

    expect((await importWithFault(page, packageBytes, "package-b-quota", null)).ok).toBe(true);
    expect((await importWithFault(page, packageBytes, "package-b-quota", null)).ok).toBe(true);
    const retried = await readFixtureState(page);
    expect(retried.revision).toBe(2);
    expect(retried.packageCount).toBe(1);
  });

  test("PWA-NEG-008 quota preflight accounts for IndexedDB and index overhead before writing", async ({ page }) => {
    await seedMinimalOfflineFixture(page, { waitForShell: false });
    const before = await readFixtureState(page);
    const failed = await importWithFault(page, createReplacementPackage(), "package-preflight-quota", "quota-preflight");
    expect(failed.ok).toBe(false);
    expect(failed.code).toBe("QUOTA");
    expect(failed.idbWrites).toBe(0);
    const preserved = await readFixtureState(page);
    expect(preserved.revision).toBe(before.revision);
    expect(preserved.assetText).toBe(before.assetText);
    expect(preserved.packageCount).toBe(before.packageCount);
  });

  test("PWA-NEG-023 large IndexedDB writes stay within bounded request batches", async ({ page }) => {
    await page.goto("/library");
    const batchSizes = await page.evaluate(async () => {
      const hook = window.__chatReaderPwaNegativeTest;
      if (!hook) throw new Error("PWA negative test bridge is not enabled.");
      return hook.inspectOfflineBulkPutChunking(15_448);
    });
    expect(batchSizes.reduce((sum, size) => sum + size, 0)).toBe(15_448);
    expect(Math.max(...batchSizes)).toBe(100);
    expect(batchSizes).toHaveLength(155);
    expect(batchSizes.at(-1)).toBe(48);
  });

  test.describe("bounded offline package refresh", () => {
  // These cases mock API responses through page routes; bypass the previously
  // registered Library worker so its fetch handler cannot swallow fixtures.
  test.use({ serviceWorkers: "block" });

  for (const networkFailure of [false, true]) {
  test(`PWA-NEG-027 all-scope updates download and commit one conversation package at a time (${networkFailure ? "resume" : "normal"})`, async ({ page }) => {
    test.setTimeout(120_000);
    await prepareAuthenticatedOfflinePage(page);
    const conversations = Array.from({ length: 47 }, (_, index) => {
      const suffix = String(index + 1).padStart(12, "0");
      return {
        id: `00000000-0000-4000-8000-${suffix}`,
        display_title: `Synthetic conversation ${index + 1}`,
        project_id: null,
        project_name: null,
        revision: 1,
        estimated_bytes: 1024,
        updated_at: "2026-08-15T00:00:00.000Z",
      };
    });
    const packages = new Map<string, Buffer>();
    const jobs = new Map<string, string>();
    const admissions: Array<{ body: Record<string, unknown>; idempotencyKey: string | undefined }> = [];
    let failDownloadOnce = networkFailure;
    for (const conversation of conversations) {
      packages.set(conversation.id, Buffer.from(createConversationPackage(conversation.id)));
    }

    await page.route("**/api/offline/catalog", route => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ revision: "synthetic-catalog", generated_at: "2026-08-15T00:00:00.000Z",
        estimated_bytes: conversations.length * 1024, conversations, projects: [] }),
    }));
    await page.route("**/api/offline/packages", async route => {
      const body = JSON.parse(route.request().postData() ?? "{}") as Record<string, unknown>;
      const conversationId = String(body.conversation_id ?? "");
      const conversation = conversations.find(item => item.id === conversationId);
      if (body.scope !== "conversation" || !conversation) {
        await route.fulfill({ status: 400, contentType: "application/json", body: JSON.stringify({ detail: "Expected one selected conversation." }) });
        return;
      }
      const jobId = `10000000-0000-4000-8000-${conversationId.slice(-12)}`;
      const packageId = `20000000-0000-4000-8000-${conversationId.slice(-12)}`;
      jobs.set(jobId, packageId);
      admissions.push({ body, idempotencyKey: route.request().headers()["idempotency-key"] });
      await route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({
        package_id: packageId, job_id: jobId, status: "queued", scope: "conversation",
        estimated_bytes: 1024, catalog_revision: "synthetic-catalog",
      }) });
    });
    await page.route("**/api/tasks/*", async route => {
      const jobId = new URL(route.request().url()).pathname.split("/").at(-1) ?? "";
      const packageId = jobs.get(jobId);
      if (!packageId) {
        await route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "Synthetic task not found." }) });
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({
        job_id: jobId, job_type: "offline_package", status: "committed", phase: "completed",
        progress: 100, processed_items: 1, total_items: 1, label: null,
        result: { package_id: packageId }, error_message: null,
      }) });
    });
    await page.route("**/api/offline/packages/*/download", async route => {
      const packageId = new URL(route.request().url()).pathname.split("/").at(-2) ?? "";
      const conversation = conversations.find(item => `20000000-0000-4000-8000-${item.id.slice(-12)}` === packageId);
      if (conversation?.id === conversations[20].id && failDownloadOnce) {
        failDownloadOnce = false;
        await route.fulfill({ status: 503, body: "Synthetic mid-batch network interruption" });
        return;
      }
      const archive = conversation ? packages.get(conversation.id) : undefined;
      if (!archive) {
        await route.fulfill({ status: 404, body: "missing synthetic package" });
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/zip", body: archive });
    });

    await page.goto("/library");
    await expect.poll(() => page.evaluate(() => Boolean(
      window.__chatReaderPwaNegativeTest?.enqueueOfflineDownload
      && window.__chatReaderPwaNegativeTest.resumeOfflineDownloads,
    ))).toBe(true);
    await expect.poll(() => page.evaluate(() => window.__chatReaderPwaNegativeTest?.offlineAccessReady() ?? false)).toBe(true);
    const result = await page.evaluate(async (networkFailure) => {
      const bridge = window.__chatReaderPwaNegativeTest;
      if (!bridge?.enqueueOfflineDownload || !bridge.retryOfflineDownload || !bridge.resumeOfflineDownloads) throw new Error("Offline download test bridge unavailable.");
      const record = await bridge.enqueueOfflineDownload({ scope: "all", assetMode: "none" }) as { id: string };
      const databaseName = bridge.getActiveOfflineStorageContext().databaseName;
      let beforeRetry: { conversations: number; cursor: unknown } | null = null;
      const deadline = Date.now() + 90_000;
      while (Date.now() < deadline) {
        await bridge.resumeOfflineDownloads(new AbortController().signal);
        const database = await new Promise<IDBDatabase>((resolve, reject) => {
          const request = indexedDB.open(databaseName);
          request.onerror = () => reject(request.error);
          request.onsuccess = () => resolve(request.result);
        });
        const state = await new Promise<{ conversations: number; messages: number; packages: number; download: Record<string, unknown> | null }>((resolve, reject) => {
          const transaction = database.transaction(["conversations", "messages", "packages", "settings"], "readonly");
          const conversationsRequest = transaction.objectStore("conversations").count();
          const messagesRequest = transaction.objectStore("messages").count();
          const packagesRequest = transaction.objectStore("packages").count();
          const settingsRequest = transaction.objectStore("settings").getAll();
          transaction.onerror = () => { database.close(); reject(transaction.error); };
          transaction.oncomplete = () => {
            const download = (settingsRequest.result as Array<{ key: string; value: Record<string, unknown> }>)
              .find(row => row.key === `offline-download:${record.id}`)?.value ?? null;
            database.close();
            resolve({ conversations: conversationsRequest.result, messages: messagesRequest.result,
              packages: packagesRequest.result, download });
          };
        });
        if (state.download?.state === "failed") {
          if (!networkFailure || beforeRetry) throw new Error(`Synthetic batch failed: ${String(state.download.error)}`);
          beforeRetry = { conversations: state.conversations, cursor: state.download.conversationCursor };
          await bridge.retryOfflineDownload(record.id);
        }
        if (state.download?.state === "completed") return { ...state, beforeRetry };
        await new Promise(resolve => setTimeout(resolve, 50));
      }
      throw new Error("Synthetic 47-conversation update did not complete.");
    }, networkFailure);

    expect(admissions).toHaveLength(47);
    expect(admissions.every(item => item.body.scope === "conversation")).toBe(true);
    expect(new Set(admissions.map(item => item.idempotencyKey)).size).toBe(47);
    expect(result.conversations).toBe(47);
    expect(result.messages).toBe(47);
    expect(result.packages).toBe(47);
    expect(result.download).toMatchObject({ state: "completed", progress: 100, conversationCursor: 47 });
    expect(result.beforeRetry).toEqual(networkFailure ? { conversations: 20, cursor: 20 } : null);
  });
  }

  test("PWA-NEG-028 oversized archives fail before buffering and retain existing data", async ({ page }) => {
    await prepareAuthenticatedOfflinePage(page);
    const storage = await seedMinimalOfflineFixture(page, { waitForShell: false, useActiveStorageContext: true });
    const before = await readFixtureState(page, storage);
    const result = await page.evaluate(async () => {
      const bridge = window.__chatReaderPwaNegativeTest;
      if (!bridge) throw new Error("PWA negative test bridge is not enabled.");
      let bodyRead = false;
      const body = new ReadableStream<Uint8Array>({ pull(controller) {
        bodyRead = true;
        controller.enqueue(new Uint8Array([0]));
        controller.close();
      } }, { highWaterMark: 0 });
      try {
        await bridge.importOfflinePackage("oversized-package", new Response(body, {
          headers: { "Content-Length": String(512 * 1024 * 1024 + 1) },
        }));
        return { ok: true, bodyRead };
      } catch (error) {
        return {
          ok: false,
          code: error instanceof Error && "code" in error ? String(error.code) : null,
          bodyRead,
        };
      }
    });
    expect(result).toEqual({ ok: false, code: "CAPACITY", bodyRead: false });
    expect(await readFixtureState(page, storage)).toEqual(before);
  });

  for (const recovery of ["enqueue", "retry", "resume"] as const) {
  test(`PWA-NEG-029 retrying a legacy failed batch migrates it to resumable conversation jobs (${recovery})`, async ({ page }) => {
    await prepareAuthenticatedOfflinePage(page);
    const conversations = Array.from({ length: 2 }, (_, index) => ({
      id: `00000000-0000-4000-8000-${String(index + 101).padStart(12, "0")}`,
      display_title: `Legacy retry ${index + 1}`,
      project_id: null,
      project_name: null,
      revision: 1,
      estimated_bytes: 1024,
      updated_at: "2026-08-15T00:00:00.000Z",
    }));
    await page.route("**/api/offline/catalog", route => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ revision: "legacy-retry-catalog", generated_at: "2026-08-15T00:00:00.000Z",
        estimated_bytes: 2048, conversations, projects: [] }),
    }));
    await page.route("**/api/offline/packages", route => route.fulfill({ status: 503, body: "Synthetic admission pause" }));
    // This case inspects retained cancellation intent. A real background
    // cancel of the synthetic non-existent task would receive 404 and correctly
    // acknowledge it before the assertion, making the fixture timing-dependent.
    await page.route("**/api/tasks/30000000-0000-4000-8000-000000000001/cancel",
      route => route.fulfill({ status: 503, body: "Synthetic cancellation pause" }));
    await page.goto("/library");
    await expect.poll(() => page.evaluate(() => Boolean(window.__chatReaderPwaNegativeTest?.enqueueOfflineDownload))).toBe(true);
    await expect.poll(() => page.evaluate(() => window.__chatReaderPwaNegativeTest?.offlineAccessReady() ?? false)).toBe(true);

    const result = await page.evaluate(async (recovery) => {
      const bridge = window.__chatReaderPwaNegativeTest;
      if (!bridge?.enqueueOfflineDownload || !bridge.retryOfflineDownload || !bridge.resumeOfflineDownloads) throw new Error("Offline download test bridge unavailable.");
      const databaseName = bridge.getActiveOfflineStorageContext().databaseName;
      Object.defineProperty(navigator, "onLine", { configurable: true, get: () => false });
      const id = "legacy-failed-all-scope";
      const oldIdempotencyKey = "legacy-full-package-key";
      const now = "2026-08-15T00:00:00.000Z";
      const database = await new Promise<IDBDatabase>((resolve, reject) => {
        const request = indexedDB.open(databaseName);
        request.onerror = () => reject(request.error);
        request.onsuccess = () => resolve(request.result);
      });
      await new Promise<void>((resolve, reject) => {
        const transaction = database.transaction("settings", "readwrite");
        transaction.objectStore("settings").put({
          key: `offline-download:${id}`,
          value: {
            id, scope: "all", label: "All", assetMode: "none", state: recovery === "resume" ? "queued" : "failed", progress: 0,
            jobId: "30000000-0000-4000-8000-000000000001", packageId: "40000000-0000-4000-8000-000000000001",
            idempotencyKey: oldIdempotencyKey, knownRevisions: {}, cancelRequested: false, error: recovery === "retry" ? "MALFORMED" : "DOWNLOAD",
            createdAt: now, updatedAt: now, admissionStarted: true,
          },
        });
        transaction.oncomplete = () => { database.close(); resolve(); };
        transaction.onerror = () => reject(transaction.error);
      });

      if (recovery === "enqueue") await bridge.enqueueOfflineDownload({ scope: "all", assetMode: "none" });
      else if (recovery === "retry") await bridge.retryOfflineDownload(id);
      else {
        Object.defineProperty(navigator, "onLine", { configurable: true, get: () => true });
        await bridge.resumeOfflineDownloads(new AbortController().signal);
      }
      const checkDb = await new Promise<IDBDatabase>((resolve, reject) => {
        const request = indexedDB.open(databaseName);
        request.onerror = () => reject(request.error);
        request.onsuccess = () => resolve(request.result);
      });
      const rows = await new Promise<Array<{ key: string; value: Record<string, unknown> }>>((resolve, reject) => {
        const transaction = checkDb.transaction("settings", "readonly");
        const request = transaction.objectStore("settings").getAll();
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
        transaction.oncomplete = () => checkDb.close();
      });
      const retried = rows.find(row => row.key === `offline-download:${id}`)?.value as {
        id: string; state: string; jobId: string | null; progress: number; idempotencyKey: string;
        targetConversationIds?: string[]; conversationIdempotencyKeys?: Record<string, string>;
        conversationCursor?: number; serverCancellation?: string;
      };
      const cancellation = rows.find(row => row.key === `offline-cancellation:${oldIdempotencyKey}`)?.value as { download?: { jobId?: string } } | undefined;
      return { retried, cancellationJobId: cancellation?.download?.jobId ?? null };
    }, recovery);

    expect(result.retried).toMatchObject({
      id: "legacy-failed-all-scope", state: recovery === "resume" ? "failed" : "queued", jobId: null, progress: 0,
      targetConversationIds: conversations.map(item => item.id), conversationCursor: 0,
      serverCancellation: "pending",
    });
    expect(result.retried.idempotencyKey).not.toBe("legacy-full-package-key");
    expect(new Set(Object.values(result.retried.conversationIdempotencyKeys ?? {})).size).toBe(2);
    expect(result.cancellationJobId).toBe("30000000-0000-4000-8000-000000000001");
  });
  }

  test("PWA-NEG-030 a single conversation larger than the production maximum imports completely", async ({ page }, testInfo) => {
    test.setTimeout(180_000);
    await prepareAuthenticatedOfflinePage(page);
    const fixture = createLargeConversationPackage();
    expect(fixture.jsonBytes).toBeGreaterThan(215_581_606);
    expect(fixture.jsonBytes).toBeLessThan(256 * 1024 * 1024);
    await page.route("**/offline-regression-large-package", route => route.fulfill({
      status: 200,
      contentType: "application/zip",
      body: Buffer.from(fixture.archive),
    }));
    await page.goto("/library");
    await expect.poll(() => page.evaluate(() => window.__chatReaderPwaNegativeTest?.offlineAccessReady() ?? false)).toBe(true);
    const importStarted = Date.now();
    const imported = await page.evaluate(async () => {
      const bridge = window.__chatReaderPwaNegativeTest;
      if (!bridge) throw new Error("Offline import test bridge unavailable.");
      const response = await fetch("/offline-regression-large-package");
      await bridge.importOfflinePackage("large-conversation-package", response);
      const database = await new Promise<IDBDatabase>((resolve, reject) => {
        const request = indexedDB.open(bridge.getActiveOfflineStorageContext().databaseName);
        request.onerror = () => reject(request.error);
        request.onsuccess = () => resolve(request.result);
      });
      return new Promise<{ messages: number; blocks: number; conversationCount: number; packageCount: number; textChars: number }>((resolve, reject) => {
        const transaction = database.transaction(["conversations", "messages", "blocks", "packages"], "readonly");
        const conversations = transaction.objectStore("conversations").count();
        const messages = transaction.objectStore("messages").count();
        const blocks = transaction.objectStore("blocks").count();
        const packages = transaction.objectStore("packages").count();
        const first = transaction.objectStore("messages").get("large-message-0");
        transaction.onerror = () => { database.close(); reject(transaction.error); };
        transaction.oncomplete = () => {
          database.close();
          resolve({ messages: messages.result, blocks: blocks.result,
            conversationCount: conversations.result, packageCount: packages.result,
            textChars: first.result.current_version.plain_text.length });
        };
      });
    });
    expect(imported).toEqual({
      messages: 18, blocks: 18, conversationCount: 1, packageCount: 1, textChars: 3 * 1024 * 1024,
    });
    await testInfo.attach("large-offline-import-metrics.json", {
      contentType: "application/json",
      body: JSON.stringify({
        json_bytes: fixture.jsonBytes,
        archive_bytes: fixture.archive.byteLength,
        import_elapsed_ms: Date.now() - importStarted,
        stored_messages: imported.messages,
        stored_blocks: imported.blocks,
        synthetic: true,
      }),
    });
  });

  test("PWA-NEG-031 an oversized ZIP entry is rejected before decompression and leaves old data intact", async ({ page }) => {
    await prepareAuthenticatedOfflinePage(page);
    const storage = await seedMinimalOfflineFixture(page, { waitForShell: false, useActiveStorageContext: true });
    const before = await readFixtureState(page, storage);
    const archive = Buffer.from(createConversationPackage("oversized-entry"));
    const centralDirectory = archive.lastIndexOf(Buffer.from([0x50, 0x4b, 0x01, 0x02]));
    expect(centralDirectory).toBeGreaterThan(0);
    // The central directory advertises a ZIP bomb without allocating its
    // uncompressed body. The production unzip filter must reject its budget.
    archive.writeUInt32LE(256 * 1024 * 1024 + 1, centralDirectory + 24);
    const result = await importWithFault(page, Array.from(archive), "oversized-zip-entry", null);
    expect(result.ok).toBe(false);
    expect(result.code).toBe("CAPACITY");
    expect(await readFixtureState(page, storage)).toEqual(before);
  });

  test("PWA-NEG-032 a child package cannot replace an unrelated conversation", async ({ page }) => {
    await prepareAuthenticatedOfflinePage(page);
    const storage = await seedMinimalOfflineFixture(page, { waitForShell: false, useActiveStorageContext: true });
    const before = await readFixtureState(page, storage);
    const result = await page.evaluate(async bytes => {
      const bridge = window.__chatReaderPwaNegativeTest;
      if (!bridge) throw new Error("Offline import test bridge unavailable.");
      try {
        await bridge.importOfflinePackage("wrong-conversation-package", new Response(new Uint8Array(bytes)), {
          expectedConversationId: "offline-negative",
        });
        return { ok: true, code: null };
      } catch (error) {
        return { ok: false, code: error instanceof Error && "code" in error ? String(error.code) : null };
      }
    }, Array.from(createConversationPackage("unrelated-conversation")));
    expect(result).toEqual({ ok: false, code: "MALFORMED" });
    expect(await readFixtureState(page, storage)).toEqual(before);
  });
  });

  test("PWA-NEG-024 legacy v1 package imports into a readable Reader", async ({ page, context }) => {
    await context.addCookies([
      { name: "chat_reader_session", value: "offline-v1-test-session", domain: "127.0.0.1", path: "/" },
      { name: "chat_reader_session_present", value: "1", domain: "127.0.0.1", path: "/" },
    ]);
    await page.route("**/api/auth/session", async (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        authenticated: true,
        principal_id: "owner",
        inactivity_expires_at: "2099-01-01T00:00:00Z",
        auth_mode: "single_password",
      }),
    }));
    await page.goto("/library");
    await expect(page.getByRole("heading", { name: /Offline library|离线资料库/ }).first()).toBeVisible();
    await waitForActiveRecord(page);
    if (!await page.evaluate(() => Boolean(navigator.serviceWorker.controller))) {
      await page.reload({ waitUntil: "domcontentloaded" });
    }
    await expect.poll(() => page.evaluate(() => Boolean(navigator.serviceWorker.controller))).toBe(true);
    const imported = await importWithFault(page, createLegacyPackage(1), "package-legacy-v1", null);
    expect(imported.ok).toBe(true);
    const stored = await readConversationContent(page, "offline-legacy-v1");
    expect(stored).toEqual({ messageCount: 1, storedMessages: 1, text: "legacy v1 message" });

    await page.goto("/library?conversationId=offline-legacy-v1", { waitUntil: "domcontentloaded" });
    await expect(page.getByTestId("reader-scroll-root")).toContainText("legacy v1 message");
  });

  test("PWA-NEG-025 v2 zero-message mismatch preserves the readable package", async ({ page }) => {
    await page.goto("/library");
    expect((await importWithFault(page, createLegacyPackage(2), "package-v2-readable", null)).ok).toBe(true);
    const before = await readConversationContent(page, "offline-legacy-v1");

    const rejected = await importWithFault(page, createLegacyPackage(2, true), "package-v2-empty", null);
    expect(rejected.ok).toBe(false);
    expect(rejected.code).toBe("MALFORMED");
    expect(rejected.error).toContain("message count does not match");
    expect(await readConversationContent(page, "offline-legacy-v1")).toEqual(before);
  });

  test("v2 store shape mismatch is diagnosed before replacing the readable package", async ({ page }) => {
    await page.goto("/library");
    expect((await importWithFault(page, createLegacyPackage(2), "package-v2-shape-readable", null)).ok).toBe(true);
    const before = await readConversationContent(page, "offline-legacy-v1");
    const rejected = await importWithFault(page, createMalformedV2StorePackage(), "package-v2-shape-invalid", null);
    expect(rejected.ok).toBe(false);
    expect(rejected.code).toBe("MALFORMED");
    expect(rejected.error).toContain("schema mismatch");
    expect(rejected.error).toContain("search_documents");
    expect(await readConversationContent(page, "offline-legacy-v1")).toEqual(before);
  });

  test("PWA-NEG-012..021 failed Dexie transaction restores the old cache and package", async ({ page }) => {
    await seedMinimalOfflineFixture(page, { waitForShell: false });
    const before = await readFixtureState(page);
    const failed = await importWithFault(page, createReplacementPackage(), "package-b-abort", "idb-put");
    expect(failed.ok).toBe(false);
    const afterAbort = await readFixtureState(page);
    expect(afterAbort.revision).toBe(before.revision);
    expect(afterAbort.assetText).toBe(before.assetText);
    expect((await importWithFault(page, createReplacementPackage(), "package-b-abort", null)).ok).toBe(true);
    expect((await readFixtureState(page)).revision).toBe(2);
  });

  test("PWA-NEG-022 package count mismatch preserves the last readable copy", async ({ page }) => {
    await seedMinimalOfflineFixture(page, { waitForShell: false });
    const before = await readFixtureState(page);
    const failed = await importWithFault(page, createReplacementPackage(2), "package-b-count-mismatch", null);
    expect(failed.ok).toBe(false);
    expect(failed.code).toBe("MALFORMED");
    expect(failed.error).toContain("message count does not match");
    const preserved = await readFixtureState(page);
    expect(preserved.revision).toBe(before.revision);
    expect(preserved.assetText).toBe(before.assetText);
    expect(preserved.packageCount).toBe(before.packageCount);
  });

  test("PWA-NEG-011..013..014..016 partial package and reload never expose false-ready state", async ({ page, context }) => {
    await seedMinimalOfflineFixture(page);
    const before = await readFixtureState(page);
    const full = createReplacementPackage();
    const truncated = full.slice(0, Math.max(8, Math.floor(full.length / 3)));
    const failed = await importWithFault(page, truncated, "package-b-interrupted", null);
    expect(failed.ok).toBe(false);
    await context.setOffline(true);
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(page.locator("main")).toContainText(/Offline|离线/);
    expect((await readFixtureState(page)).revision).toBe(before.revision);
  });

  test("PWA-NEG-013..014 browser and Service Worker restart preserve the committed package", async ({ playwright }, testInfo) => {
    const profileParent = path.resolve(process.env.RELEASE_E_PROFILE_ROOT ?? path.join(tmpdir(), "chat-reader-release-e"));
    await mkdir(profileParent, { recursive: true });
    const profile = await mkdtemp(path.join(profileParent, "profile-"));
    const profileOptions = {
      ...testInfo.project.use.launchOptions,
      channel: testInfo.project.use.channel,
      baseURL: testInfo.project.use.baseURL,
      headless: true,
      serviceWorkers: "allow" as const,
    };
    let persistent: BrowserContext | null = null;
    try {
      persistent = await playwright.chromium.launchPersistentContext(profile, profileOptions);
      let profilePage = persistent.pages()[0] ?? await persistent.newPage();
      await seedMinimalOfflineFixture(profilePage);
      const before = await readFixtureState(profilePage);
      const failed = await importWithFault(profilePage, createReplacementPackage().slice(0, 24), "package-b-restart", null);
      expect(failed.ok).toBe(false);
      await persistent.close();
      persistent = null;

      persistent = await playwright.chromium.launchPersistentContext(profile, profileOptions);
      await persistent.setOffline(true);
      profilePage = persistent.pages()[0] ?? await persistent.newPage();
      await profilePage.goto("/library?conversationId=offline-negative", { waitUntil: "domcontentloaded" });
      await expect(profilePage.locator("main").first()).toContainText(/Offline|离线/);
      expect((await readFixtureState(profilePage)).revision).toBe(before.revision);
    } finally {
      await persistent?.close().catch(() => undefined);
      const resolvedProfile = path.resolve(profile);
      if (resolvedProfile.startsWith(`${profileParent}${path.sep}`)) {
        await rm(resolvedProfile, { recursive: true, force: true });
      }
    }
  });

  for (const version of [1, 2, 3]) test(`v${version} copy in an existing library survives offline restart and v3 replacement`, async ({ playwright }, testInfo) => {
    const parent = path.resolve(process.env.RELEASE_E_PROFILE_ROOT ?? path.join(tmpdir(), "chat-reader-release-e"));
    await mkdir(parent, { recursive: true });
    const profile = await mkdtemp(path.join(parent, "compat-"));
    const open = () => playwright.chromium.launchPersistentContext(profile, {
      ...testInfo.project.use.launchOptions, channel: testInfo.project.use.channel,
      baseURL: testInfo.project.use.baseURL, headless: true, serviceWorkers: "allow",
    });
    let context: BrowserContext | undefined;
    try {
      context = await open();
      let page = context.pages()[0] ?? await context.newPage();
      await seedMinimalOfflineFixture(page);
      const original = await readFixtureState(page);
      const before = await page.evaluate(async () => (await indexedDB.databases()).find(db => db.name === "chat-reader-offline-library")!.version);
      expect(before).toBe(20); // IndexedDB stores Dexie versions multiplied by ten.
      expect(await importWithFault(page, historyPackage(version, 1), "history-1", null)).toMatchObject({ ok: true });
      await context.setOffline(true);
      await page.evaluate(async name => {
        const db = await new Promise<IDBDatabase>((resolve, reject) => {
          const req = indexedDB.open(name);
          req.onsuccess = () => resolve(req.result);
          req.onerror = () => reject(req.error);
        });
        const tx = db.transaction("settings", "readwrite");
        tx.objectStore("settings").put({ key: "notebook-draft:history", value: { conversation_id: "history", text: "Pending note" } });
        await new Promise<void>((resolve, reject) => { tx.oncomplete = () => resolve(); tx.onabort = () => reject(tx.error); });
        db.close();
      }, DATABASE);
      for (const revision of [1, 2]) {
        await context.close();
        context = await open();
        await context.setOffline(true);
        page = context.pages()[0] ?? await context.newPage();
        const onlineSearches: string[] = [];
        page.on("request", request => {
          if (new URL(request.url()).pathname === "/api/search") onlineSearches.push(request.method());
        });
        await page.goto("/library?conversationId=history", { waitUntil: "domcontentloaded" });
        await expect(page.locator("#block-history-m20-0")).toBeVisible();
        await expect.poll(() => page.evaluate(() => {
          const block = document.getElementById("block-history-m20-0"), root = document.querySelector("[data-navigation-stage]");
          return block && root ? Math.abs(block.getBoundingClientRect().top - root.getBoundingClientRect().top - 120) : Infinity;
        })).toBeLessThan(36);
        await expect(page.getByTestId("reader-scroll-root")).toContainText(`History ${revision} paragraph 20`);
        const saved = await page.evaluate(async name => {
          const db = await new Promise<IDBDatabase>((resolve, reject) => {
            const req = indexedDB.open(name);
            req.onsuccess = () => resolve(req.result);
            req.onerror = () => reject(req.error);
          });
          const fields = [["conversations", "history"], ["notebooks", "history-note"], ["annotations", "history-mark"],
            ["readingPositions", "history"], ["settings", "conversation-tags:history"], ["settings", "notebook-draft:history"],
            ["attachments", "history-file"]];
          const tx = db.transaction([...new Set(fields.map(([table]) => table))]);
          const [copy, note, mark, position, tags, draft, file] = await Promise.all(fields.map(([table, id]) =>
            new Promise((resolve, reject) => {
              const req = tx.objectStore(table).get(id);
              req.onsuccess = () => resolve(req.result);
              req.onerror = () => reject(req.error);
            }))) as IDBHistoryRows;
          db.close();
          const cache = await caches.open("chat-reader-offline-assets-v1");
          const bytes = file && await (await cache.match(`https://offline.chat-reader.local/assets/history-file/${file.sha256}`))?.text();
          return { version: db.version, project: copy.project_name, revision: copy.offline_revision, note: note.blocks[0].markdown,
            mark: mark.comment_markdown, position: position.message_id, tags: tags.value, draft: draft.value.text,
            order: file?.occurrences.map(item => item.message_id) ?? [], bytes: bytes ?? null };
        }, DATABASE);
        const withFiles = version === 3 || revision === 2;
        expect(saved).toEqual({ version: before, project: "History project", revision, note: `Note ${revision}`,
          mark: `Mark ${revision}`, position: "history-m20", tags: ["归档", "history"], draft: "Pending note",
          order: withFiles ? ["history-m3", "history-m18"] : [], bytes: withFiles ? "History attachment" : null });
        expect(await readFixtureState(page)).toMatchObject({ revision: original.revision, assetText: original.assetText });
        const sidebar = page.locator("[data-reader-primary-sidebar]:visible");
        await sidebar.locator('input[placeholder*="Search offline"],input[placeholder*="搜索本地"]').fill("historyneedle");
        await sidebar.getByRole("button", { name: /historyneedle/i }).click();
        await expect(page.locator("#block-history-m34-0")).toContainText("historyneedle");
        await expect.poll(() => new URL(page.url()).searchParams.get("messageId")).toBe("history-m34");
        expect(onlineSearches).toEqual([]);
        if (revision === 1) {
          expect(await importWithFault(page, historyPackage(3, 2), "history-2", null)).toMatchObject({ ok: true });
        }
      }
    } finally {
      await context?.close();
      if (path.dirname(path.resolve(profile)) === parent && path.basename(profile).startsWith("compat-")) {
        await rm(profile, { recursive: true, force: true });
      }
    }
  });

  test("PWA-NEG-018..019 offline to online recovery remains bounded", async ({ page, context }) => {
    await seedMinimalOfflineFixture(page);
    const packageRequests: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes("/api/offline/packages")) packageRequests.push(request.url());
    });
    await context.setOffline(true);
    await page.goto("/library?conversationId=offline-negative", { waitUntil: "domcontentloaded" });
    await expect(page.locator("main")).toContainText(/Offline|离线/);
    await context.setOffline(false);
    await page.goto("/library", { waitUntil: "domcontentloaded" });
    await expect(page.locator("main").first()).toContainText(/Offline ready|可离线启动/);
    expect(packageRequests.length).toBeLessThanOrEqual(1);
  });
});

type IDBHistoryRows = [
  { project_name: string; offline_revision: number }, { blocks: { markdown: string }[] }, { comment_markdown: string },
  { message_id: string }, { value: string[] }, { value: { text: string } },
  { sha256: string; occurrences: { message_id: string }[] } | undefined,
];

function historyPackage(version: number, revision: number) {
  const common = { conversation_id: "history", created_at: "2026-08-15T00:00:00Z", updated_at: "2026-08-15T00:00:00Z" };
  const messages = Array.from({ length: 48 }, (_, i) => {
    const n = i + 1, text = `History ${revision} paragraph ${n}${n === 34 ? " historyneedle" : ""}`;
    return { ...common, id: `history-m${n}`, ordinal: n, role: n % 2 ? "user" : "assistant", turn_index: Math.ceil(n / 2),
      order_key: String(n).padStart(6, "0"), block_count: 1, char_count: text.length, is_heavy: false,
      current_version: { id: `history-v${n}`, version_number: revision, display_text: text, plain_text: text },
      render_blocks: [{ id: `history-b${n}`, block_type: "paragraph", block_index: 0, data: { text }, plain_text: text }] };
  });
  const file = strToU8("History attachment"), content_path = "assets/history.txt";
  const copy = {
    id: "history", title: "History", display_title: "History", project_id: "history-project", project_name: "History project",
    tags: ["归档", "history"], offline_revision: revision, message_count: 48, turn_count: 24, messages, headings: [],
    annotations: [{ ...common, id: "history-mark", message_id: "history-m10", message_version_id: "history-v10", revision,
      quote: "History", start_block_index: 0, end_block_index: 0, start_offset: 0, end_offset: 7, color: "yellow",
      annotation_type: "highlight", anchor_status: "valid", is_deleted: false, comment_markdown: `Mark ${revision}`, metadata: {} }],
    notebook: { ...common, id: "history-note", title: "Notes", blocks: [{ id: "n", type: "markdown", markdown: `Note ${revision}` }], revision },
    reading_position: { ...common, id: "history-position", message_id: "history-m20", block_index: 0, scroll_offset: 0, revision,
      anchor_data: { position_mode: "block-relative-v1", order_key: "000020", ordinal: 20, current_version_id: "history-v20" } },
    search_documents: [{ id: "history-doc", message_id: "history-m34", message_version_id: "history-v34", document_type: "message",
      role: "assistant", title: "History", plain_text: messages[33].current_version.plain_text, order_key: "000034", turn_index: 17,
      metadata: { block_index: 0 } }],
    ...(version === 3 ? { attachments: [{ ...common, id: "history-file", display_name: "history.txt", original_filename: "history.txt",
      detected_mime_type: "text/plain", byte_size: file.length, content_path, sha256: createHash("sha256").update(file).digest("hex"),
      resolution_status: "resolved", downloadable: true, occurrences: [3, 18].map((n, index) => ({
        message_id: `history-m${n}`, message_version_id: `history-v${n}`, occurrence_key: `history-${index}`,
        placement: "block", relation_type: "attachment", block_index: 0, display_order: index, display_mode: "auto",
      })) }] } : {}),
  };
  return Array.from(zipSync({ "package.json": strToU8(JSON.stringify({
    format: "chat-reader-offline-package", version, catalog_revision: `history-${revision}`,
    scope: "conversation", scope_id: "history", conversations: [copy],
  })), ...(version === 3 ? { [content_path]: file } : {}) }));
}

type ActiveRecord = { revision: string; cacheName: string; assets: string[]; criticalAssets?: string[]; workerUrl: string };
type ShellResult = { ok: boolean; protocolVersion?: number; status?: { ready: boolean; revision: string | null; missing: string[] }; error?: string };

async function readActiveRecord(page: Page): Promise<ActiveRecord> {
  return page.evaluate(async (metaCache) => {
    const cache = await caches.open(metaCache);
    const response = await cache.match("/__chat_reader_library_active__");
    if (!response) throw new Error("Active shell record missing.");
    return response.json();
  }, SHELL_META_CACHE);
}

async function waitForActiveRecord(page: Page): Promise<ActiveRecord> {
  let record: ActiveRecord | null = null;
  await expect.poll(async () => {
    record = await page.evaluate(async (metaCache) => {
      const cache = await caches.open(metaCache);
      const response = await cache.match("/__chat_reader_library_active__");
      return response ? await response.json() : null;
    }, SHELL_META_CACHE);
    return Boolean(record);
  }, { timeout: 60_000 }).toBe(true);
  if (!record) throw new Error("Active shell record missing after reconciliation.");
  return record;
}

async function waitForCachedShellAssets(page: Page, assets: string[]): Promise<ActiveRecord> {
  let record: ActiveRecord | null = null;
  await expect.poll(async () => {
    record = await page.evaluate(async ({ metaCache, assetPaths }) => {
      const metadata = await caches.open(metaCache);
      const response = await metadata.match("/__chat_reader_library_active__");
      if (!response) return null;
      const active = await response.json() as ActiveRecord;
      const shell = await caches.open(active.cacheName);
      const cached = await Promise.all(assetPaths.map((assetPath) => shell.match(assetPath)));
      return cached.every(Boolean) ? active : null;
    }, { metaCache: SHELL_META_CACHE, assetPaths: assets });
    return Boolean(record);
  }, { timeout: 60_000 }).toBe(true);
  if (!record) throw new Error(`Active shell assets ${assets.join(", ")} missing after reconciliation.`);
  return record;
}

async function sendShellMessage(page: Page, message: Record<string, unknown>): Promise<ShellResult> {
  return page.evaluate(async (payload) => {
    const registration = await navigator.serviceWorker.getRegistration("/library");
    const worker = registration?.active;
    if (!worker) throw new Error("Active Library Service Worker missing.");
    return new Promise<ShellResult>((resolve, reject) => {
      const channel = new MessageChannel();
      const timer = window.setTimeout(() => reject(new Error("Service Worker response timed out.")), 30_000);
      channel.port1.onmessage = (event: MessageEvent<ShellResult>) => {
        if (event.data && event.data.ok !== undefined) {
          window.clearTimeout(timer);
          resolve(event.data);
        }
      };
      worker.postMessage(payload, [channel.port2]);
    });
  }, message);
}

async function seedMinimalOfflineFixture(
  page: Page,
  options: { waitForShell?: boolean; useActiveStorageContext?: boolean } = {},
): Promise<{ databaseName: string; assetCacheName: string }> {
  await page.goto("/library");
  if (options.waitForShell !== false) await waitForActiveRecord(page);
  if (options.useActiveStorageContext) {
    await expect.poll(() => page.evaluate(() => window.__chatReaderPwaNegativeTest?.offlineAccessReady() ?? false)).toBe(true);
  }
  const storage = options.useActiveStorageContext
    ? await page.evaluate(() => window.__chatReaderPwaNegativeTest?.getActiveOfflineStorageContext())
    : undefined;
  const names = {
    databaseName: storage?.databaseName ?? DATABASE,
    assetCacheName: storage?.assetCacheName ?? "chat-reader-offline-assets-v1",
  };
  await expect.poll(() => page.evaluate(async (databaseName) => {
    const databases = await indexedDB.databases();
    return databases.some((database) => database.name === databaseName);
  }, names.databaseName)).toBe(true);
  await page.evaluate(({ databaseName, attachmentId, attachmentUrl, assetCacheName }) => new Promise<void>((resolve, reject) => {
    const request = indexedDB.open(databaseName);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const database = request.result;
      const bytes = new TextEncoder().encode("cached attachment");
      crypto.subtle.digest("SHA-256", bytes).then((digest) => {
        const sha256 = Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
        const transaction = database.transaction(["conversations", "messages", "blocks", "headings", "searchDocuments", "annotations", "notebooks", "readingPositions", "packages", "attachments"], "readwrite");
        transaction.objectStore("conversations").put({ id: "offline-negative", title: "Offline negative fixture", display_title: "Offline negative fixture", description_markdown: null, source_type: "offline", source_profile: "test", message_count: 1, turn_count: 1, created_at: "2026-08-15T00:00:00.000Z", updated_at: "2026-08-15T00:00:00.000Z", imported_at: "2026-08-15T00:00:00.000Z", first_user_message: "offline fixture", status: "active", is_global_pinned: false, global_pinned_at: null, last_read_at: null, manual_sort_order: 0, project_id: null, project_name: null, offline_revision: 1, external_source_id: null, parser_version: "test", render_version: 1, content_hash: "offline-negative", sort_time: "2026-08-15T00:00:00.000Z", downloaded_at: "2026-08-15T00:00:00.000Z" });
        transaction.objectStore("messages").put({ id: "offline-negative-message", conversation_id: "offline-negative", role: "user", order_key: "000001", turn_index: 1, created_at: "2026-08-15T00:00:00.000Z", current_version: { id: "offline-negative-version", version_number: 1, plain_text: "offline fixture", display_text: "offline fixture" }, block_count: 1, char_count: 16, is_heavy: false, ordinal: 1, content_preview: "offline fixture" });
        transaction.objectStore("blocks").put({ key: "offline-negative-message:0", id: "offline-negative-block", conversation_id: "offline-negative", message_id: "offline-negative-message", block_index: 0, block_type: "paragraph", plain_text: "offline fixture", data: { text: "offline fixture" } });
        transaction.objectStore("headings").put({ id: "offline-negative-heading", conversation_id: "offline-negative", heading_index: 0, level: 2, text: "Offline fixture", slug: "offline-fixture", message_id: "offline-negative-message", message_order_key: "000001", block_index: 0 });
        transaction.objectStore("searchDocuments").put({ id: "document:offline-negative", conversation_id: "offline-negative", message_id: "offline-negative-message", document_type: "message", role: "user", title: "Offline negative fixture", plain_text: "offline fixture", search_text: "offline fixture", order_key: "000001", turn_index: 1, metadata: {} });
        transaction.objectStore("attachments").put({ id: attachmentId, conversation_id: "offline-negative", message_id: "offline-negative-message", message_version_id: "offline-negative-version", display_name: "cached-note.txt", original_filename: "cached-note.txt", declared_mime_type: "text/plain", detected_mime_type: "text/plain", byte_size: bytes.byteLength, sha256, content_path: "assets/cached-note.txt", status: "available", scan_status: "unscanned", resolution_status: "resolved", occurrences: [] });
        transaction.objectStore("attachments").put({ id: "22222222-2222-4222-8222-222222222222", conversation_id: "offline-negative", message_id: null, message_version_id: null, display_name: "missing-image.png", original_filename: "missing-image.png", declared_mime_type: "image/png", detected_mime_type: "image/png", byte_size: 9, sha256: "b".repeat(64), content_path: "assets/missing-image.png", status: "available", scan_status: "unscanned", resolution_status: "resolved", occurrences: [] });
        transaction.objectStore("attachments").put({ id: "33333333-3333-4333-8333-333333333333", conversation_id: "offline-negative", message_id: null, message_version_id: null, display_name: "missing-document.pdf", original_filename: "missing-document.pdf", declared_mime_type: "application/pdf", detected_mime_type: "application/pdf", byte_size: 16, sha256: "c".repeat(64), content_path: "assets/missing-document.pdf", status: "available", scan_status: "unscanned", resolution_status: "resolved", occurrences: [] });
        transaction.oncomplete = async () => {
          const cache = await caches.open(assetCacheName);
          await cache.put(attachmentUrl, new Response(bytes, { headers: { "Content-Type": "text/plain" } }));
          database.close();
          resolve();
        };
        transaction.onerror = () => reject(transaction.error);
        transaction.onabort = () => reject(transaction.error);
      }).catch(reject);
    };
    request.onerror = () => reject(request.error);
  }), { databaseName: names.databaseName, attachmentId: ATTACHMENT_ID, attachmentUrl: ATTACHMENT_URL, assetCacheName: names.assetCacheName });
  return names;
}

async function prepareAuthenticatedOfflinePage(page: Page): Promise<void> {
  await page.context().addCookies([
    { name: "chat_reader_session", value: "offline-download-regression-session", url: "http://127.0.0.1:3107", httpOnly: true },
    { name: "chat_reader_session_present", value: "1", url: "http://127.0.0.1:3107" },
  ]);
  await page.route("**/api/auth/session", route => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      authenticated: true,
      principal_id: "offline-download-regression-owner",
      user_id: "00000000-0000-4000-8000-0000000000aa",
      inactivity_expires_at: "2099-01-01T00:00:00Z",
      auth_mode: "multi_account",
      registration_mode: "CLOSED",
      password_reset_available: false,
    }),
  }));
  await page.route("**/api/auth/setup/status", route => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({ setup_required: false, registration_mode: "CLOSED" }),
  }));
  await page.route("**/api/preferences", route => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      theme_mode: "light",
      locale_mode: "en-US",
      reader_width_mode: "standard",
      reader_density_mode: "comfortable",
      reader_font_size_px: 17,
      section_toc_mode: "visible",
      conversation_sort_mode: "recent_read",
      conversation_sort_direction: "desc",
      project_sort_mode: "custom",
      project_sort_direction: "asc",
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    }),
  }));
  await page.route("**/api/offline/catalog", route => route.fulfill({
    json: { revision: "empty-offline-regression-catalog", generated_at: "2026-08-15T00:00:00.000Z",
      estimated_bytes: 0, conversations: [], projects: [] },
  }));
  await page.route("**/api/conversations/*/reading-position", route => route.fulfill({ status: 404, json: { detail: "No remote fixture position" } }));
}

async function openOfflineFiles(page: Page): Promise<void> {
  await page.goto("/library?conversationId=offline-negative");
  const action = page.locator('[data-reader-header-action="conversation-files"]').filter({ visible: true });
  const overflow = page.getByRole("button", { name: /^(More|Message actions|更多|消息操作)$/ }).first();
  await expect(action.or(overflow).first()).toBeVisible();
  if (!await action.isVisible()) await overflow.click();
  await action.click();
}

function createReplacementPackage(messageCount = 1): number[] {
  const binary = new TextEncoder().encode("replacement attachment");
  const secondBinary = new TextEncoder().encode("second replacement attachment");
  const sha256 = createHash("sha256").update(binary).digest("hex");
  const secondSha256 = createHash("sha256").update(secondBinary).digest("hex");
  const payload = {
    format: "chat-reader-offline-package",
    version: 3,
    update_mode: "conversation-delta",
    catalog_revision: "revision-b",
    scope: "conversation",
    scope_id: "offline-negative",
    conversations: [{
      id: "offline-negative",
      title: "Offline negative fixture",
      display_title: "Offline negative fixture",
      message_count: messageCount,
      turn_count: 1,
      offline_revision: 2,
      updated_at: "2026-08-15T01:00:00.000Z",
      messages: [{
        id: "offline-negative-message-v2",
        conversation_id: "offline-negative",
        role: "user",
        order_key: "000001",
        turn_index: 1,
        created_at: "2026-08-15T01:00:00.000Z",
        current_version: { id: "offline-negative-version-v2", version_number: 1, plain_text: "replacement message", display_text: "replacement message" },
        render_blocks: [],
        block_count: 0,
        char_count: 19,
        is_heavy: false,
      }],
      headings: [],
      search_documents: [],
      annotations: [],
      notebook: null,
      reading_position: null,
      attachments: [
        { id: ATTACHMENT_ID, display_name: "cached-note.txt", original_filename: "cached-note.txt", declared_mime_type: "text/plain", detected_mime_type: "text/plain", byte_size: binary.byteLength, sha256, content_path: "assets/replacement.txt", status: "available", scan_status: "unscanned", resolution_status: "resolved", occurrences: [] },
        { id: "44444444-4444-4444-8444-444444444444", display_name: "second-note.txt", original_filename: "second-note.txt", declared_mime_type: "text/plain", detected_mime_type: "text/plain", byte_size: secondBinary.byteLength, sha256: secondSha256, content_path: "assets/second-replacement.txt", status: "available", scan_status: "unscanned", resolution_status: "resolved", occurrences: [] },
      ],
    }],
  };
  const entries = zipSync({ "package.json": strToU8(JSON.stringify(payload)), "assets/replacement.txt": binary, "assets/second-replacement.txt": secondBinary });
  return Array.from(entries);
}

function createLegacyPackage(version: 1 | 2, emptyMessages = false): number[] {
  const text = version === 1 ? "legacy v1 message" : "compatible v2 message";
  const messages = emptyMessages ? [] : [{
    id: "offline-legacy-message",
    conversation_id: "offline-legacy-v1",
    role: "user",
    order_key: "000001",
    turn_index: 1,
    created_at: "2026-08-15T00:00:00.000Z",
    current_version: {
      id: "offline-legacy-version",
      version_number: 1,
      plain_text: text,
      display_text: text,
    },
    render_blocks: [{
      id: "offline-legacy-block",
      block_index: 0,
      block_type: "paragraph",
      plain_text: text,
      data: { text },
    }],
    block_count: 1,
    char_count: text.length,
    is_heavy: false,
  }];
  const payload = {
    format: "chat-reader-offline-package",
    version,
    catalog_revision: `legacy-${version}`,
    scope: "conversation",
    scope_id: "offline-legacy-v1",
    conversations: [{
      id: "offline-legacy-v1",
      title: `Legacy v${version}`,
      display_title: `Legacy v${version}`,
      message_count: 1,
      turn_count: 1,
      offline_revision: version,
      updated_at: "2026-08-15T00:00:00.000Z",
      messages,
      headings: [],
      search_documents: [],
      annotations: [],
      notebook: null,
      reading_position: null,
    }],
  };
  return Array.from(zipSync({ "package.json": strToU8(JSON.stringify(payload)) }));
}

function createConversationPackage(conversationId: string): Uint8Array {
  const messageId = `message-${conversationId}`;
  const text = `Synthetic offline message for ${conversationId}`;
  const payload = {
    format: "chat-reader-offline-package",
    version: 3,
    update_mode: "conversation-delta",
    catalog_revision: `catalog-${conversationId}`,
    scope: "conversation",
    scope_id: conversationId,
    asset_mode: "none",
    conversations: [{
      id: conversationId,
      title: `Synthetic conversation ${conversationId.slice(-4)}`,
      display_title: `Synthetic conversation ${conversationId.slice(-4)}`,
      message_count: 1,
      turn_count: 1,
      offline_revision: 1,
      updated_at: "2026-08-15T00:00:00.000Z",
      messages: [{
        id: messageId,
        conversation_id: conversationId,
        role: "user",
        order_key: "000001",
        turn_index: 1,
        created_at: "2026-08-15T00:00:00.000Z",
        current_version: { id: `version-${conversationId}`, version_number: 1, plain_text: text, display_text: text },
        render_blocks: [],
        block_count: 0,
        char_count: text.length,
        is_heavy: false,
      }],
      headings: [],
      search_documents: [],
      annotations: [],
      notebook: null,
      reading_position: null,
      attachments: [],
    }],
  };
  return zipSync({ "package.json": strToU8(JSON.stringify(payload)) });
}

function createLargeConversationPackage(): { archive: Uint8Array; jsonBytes: number } {
  const text = "x".repeat(3 * 1024 * 1024);
  const payload = {
    format: "chat-reader-offline-package",
    version: 3,
    update_mode: "conversation-delta",
    catalog_revision: "synthetic-large-catalog",
    scope: "conversation",
    scope_id: "large-conversation",
    asset_mode: "none",
    conversations: [{
      id: "large-conversation",
      title: "Synthetic large conversation",
      display_title: "Synthetic large conversation",
      message_count: 18,
      turn_count: 18,
      offline_revision: 1,
      updated_at: "2026-08-15T00:00:00.000Z",
      messages: Array.from({ length: 18 }, (_, index) => ({
        id: `large-message-${index}`,
        conversation_id: "large-conversation",
        role: "user",
        order_key: String(index + 1).padStart(6, "0"),
        turn_index: index + 1,
        created_at: "2026-08-15T00:00:00.000Z",
        current_version: { id: `large-version-${index}`, version_number: 1, plain_text: text, display_text: text },
        render_blocks: [{ id: `large-block-${index}`, block_index: 0, block_type: "paragraph", plain_text: text, data: { text } }],
        block_count: 1,
        char_count: text.length,
        is_heavy: true,
      })),
      headings: [],
      search_documents: [],
      annotations: [],
      notebook: null,
      reading_position: null,
      attachments: [],
    }],
  };
  const bytes = strToU8(JSON.stringify(payload));
  return { archive: zipSync({ "package.json": bytes }, { level: 1 }), jsonBytes: bytes.byteLength };
}

function createMalformedV2StorePackage(): number[] {
  const payload = {
    format: "chat-reader-offline-package",
    version: 2,
    catalog_revision: "malformed-v2",
    scope: "conversation",
    scope_id: "offline-legacy-v1",
    conversations: [{
      id: "offline-legacy-v1",
      title: "Malformed v2",
      display_title: "Malformed v2",
      message_count: 0,
      turn_count: 0,
      messages: [],
      headings: [],
      search_documents: {},
      annotations: [],
      notebook: null,
      reading_position: null,
    }],
  };
  return Array.from(zipSync({ "package.json": strToU8(JSON.stringify(payload)) }));
}

async function importWithFault(page: Page, bytes: number[], packageId: string, fault: "cache-put-after-first" | "idb-put" | "quota-preflight" | null): Promise<{ ok: boolean; error?: string; code?: string; idbWrites: number }> {
  return page.evaluate(async ({ bytes, packageId, fault }) => {
    const hook = window.__chatReaderPwaNegativeTest;
    if (!hook) throw new Error("PWA negative test bridge is not enabled.");
    const originalCachePut = Cache.prototype.put;
    const originalStorePut = IDBObjectStore.prototype.put;
    const originalEstimate = StorageManager.prototype.estimate;
    let attachmentCachePuts = 0;
    let idbWrites = 0;
    if (fault === "cache-put-after-first") {
      Cache.prototype.put = async function(request, response) {
        const url = request instanceof Request ? request.url : String(request);
        if (url.includes("/assets/") && ++attachmentCachePuts >= 2) throw new DOMException("Synthetic quota", "QuotaExceededError");
        return originalCachePut.call(this, request, response);
      };
    }
    if (fault === "idb-put") {
      IDBObjectStore.prototype.put = function(value, key) {
        if (this.name === "conversations" && value && (value as { id?: string; offline_revision?: number }).id === "offline-negative" && (value as { offline_revision?: number }).offline_revision === 2) {
          throw new DOMException("Synthetic transaction abort", "AbortError");
        }
        return key === undefined ? originalStorePut.call(this, value) : originalStorePut.call(this, value, key);
      };
    }
    if (fault === "quota-preflight") {
      StorageManager.prototype.estimate = async () => ({ quota: 64 * 1024, usage: 0 });
      IDBObjectStore.prototype.put = function(value, key) {
        idbWrites += 1;
        return key === undefined ? originalStorePut.call(this, value) : originalStorePut.call(this, value, key);
      };
    }
    try {
      await hook.importOfflinePackage(packageId, new Response(new Uint8Array(bytes), { headers: { "Content-Type": "application/zip", "Content-Length": String(bytes.length) } }));
      return { ok: true, idbWrites };
    } catch (error) {
      const code = typeof error === "object" && error !== null && "code" in error && typeof error.code === "string" ? error.code : undefined;
      return { ok: false, error: error instanceof Error ? error.message : String(error), code, idbWrites };
    } finally {
      Cache.prototype.put = originalCachePut;
      IDBObjectStore.prototype.put = originalStorePut;
      StorageManager.prototype.estimate = originalEstimate;
    }
  }, { bytes, packageId, fault });
}

async function readFixtureState(
  page: Page,
  storage: { databaseName: string; assetCacheName: string } = {
    databaseName: DATABASE,
    assetCacheName: "chat-reader-offline-assets-v1",
  },
): Promise<{ revision: number; assetText: string | null; packageCount: number }> {
  return page.evaluate(async ({ databaseName, attachmentUrl, assetCacheName }) => new Promise((resolve, reject) => {
    const request = indexedDB.open(databaseName);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const database = request.result;
      const transaction = database.transaction(["conversations", "packages", "attachments"], "readonly");
      const conversationRequest = transaction.objectStore("conversations").get("offline-negative");
      const packageRequest = transaction.objectStore("packages").count();
      const attachmentRequest = transaction.objectStore("attachments").get("11111111-1111-4111-8111-111111111111");
      Promise.all([
        new Promise<Record<string, unknown> | undefined>((done) => { conversationRequest.onsuccess = () => done(conversationRequest.result); conversationRequest.onerror = () => done(undefined); }),
        new Promise<number>((done) => { packageRequest.onsuccess = () => done(packageRequest.result); packageRequest.onerror = () => done(0); }),
        new Promise<Record<string, unknown> | undefined>((done) => { attachmentRequest.onsuccess = () => done(attachmentRequest.result); attachmentRequest.onerror = () => done(undefined); }),
      ]).then(async ([conversation, packageCount, attachment]) => {
        const cache = await caches.open(assetCacheName);
        const sha256 = typeof attachment?.sha256 === "string" ? attachment.sha256.toLowerCase() : null;
        const response = (sha256 ? await cache.match(`${attachmentUrl}/${encodeURIComponent(sha256)}`) : undefined)
          ?? await cache.match(attachmentUrl);
        const assetText = response ? await response.text() : null;
        database.close();
        resolve({ revision: Number(conversation?.offline_revision ?? 0), assetText, packageCount });
      }).catch(reject);
    };
  }), { databaseName: storage.databaseName, assetCacheName: storage.assetCacheName, attachmentUrl: ATTACHMENT_URL });
}

async function readConversationContent(page: Page, conversationId: string): Promise<{ messageCount: number; storedMessages: number; text: string | null }> {
  return page.evaluate(async (id) => {
    const database = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open("chat-reader-offline-library");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    return new Promise((resolve, reject) => {
      const transaction = database.transaction(["conversations", "messages"], "readonly");
      const conversationRequest = transaction.objectStore("conversations").get(id);
      const messageRequest = transaction.objectStore("messages").index("conversation_id").getAll(id);
      transaction.oncomplete = () => {
        const messages = messageRequest.result as Array<{ current_version?: { display_text?: string } }>;
        resolve({
          messageCount: Number(conversationRequest.result?.message_count ?? 0),
          storedMessages: messages.length,
          text: messages[0]?.current_version?.display_text ?? null,
        });
        database.close();
      };
      transaction.onerror = () => reject(transaction.error);
      transaction.onabort = () => reject(transaction.error);
    });
  }, conversationId);
}
