import { expect, test } from "@playwright/test";
import { mockWorkspace, tabletSession as session, tabletUserId as userId } from "./workspace-fixture";

test.use({ serviceWorkers: "block", locale: "en-US" });
test.skip(process.env.AUTH_ENABLED !== "true", "Run with an auth-enabled Web build.");

const checking = /Checking your session|正在验证登录状态/;
const unavailable = /Unable to verify your session|暂时无法验证登录状态/;
const ready = /There are no conversations here yet|这里还没有对话/;

test.beforeEach(async ({ page, context, baseURL }) => {
  await context.addCookies([
    { name: "chat_reader_session", value: "synthetic-auth-recovery-session", url: baseURL!, httpOnly: true },
    { name: "chat_reader_session_present", value: "1", url: baseURL! },
  ]);
  await mockWorkspace(page);
});

test("other pages of a signed-in tablet open while one page holds the offline outbox", async ({ page, context }) => {
  await page.setViewportSize({ width: 820, height: 1180 });
  await page.goto("/");
  await expect(page.getByText(ready)).toBeVisible();
  // A background tab can retain an IndexedDB transaction. Only outbox work
  // should have to wait for it, never an authenticated online page.
  await page.evaluate(async id => {
    const namespace = Array.from(new TextEncoder().encode(id), b => b.toString(16).padStart(2, "0")).join("");
    const request = indexedDB.open(`chat-reader-offline-library--user-${namespace}`);
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction("outbox", "readwrite");
      let held = true;
      window.addEventListener("test:release-outbox", () => { held = false; }, { once: true });
      tx.oncomplete = () => db.close();
      tx.onabort = () => { db.close(); reject(tx.error); };
      const keepOpen = () => {
        tx.objectStore("outbox").get("tablet-probe").onsuccess = () => { resolve(); if (held) keepOpen(); };
      };
      keepOpen();
    });
  }, userId);
  try {
    const others = await Promise.all([context.newPage(), context.newPage()]);
    await Promise.all(others.map(async other => {
      await mockWorkspace(other);
      await other.setViewportSize({ width: 820, height: 1180 });
      await other.goto("/");
      await expect(other.getByText(ready)).toBeVisible({ timeout: 12_000 });
    }));
    await expect(page.getByText(ready)).toBeVisible();
  } finally {
    await page.evaluate(() => window.dispatchEvent(new Event("test:release-outbox")));
  }
});

test("trusted Library cold startup survives a missing cookie and an unavailable server", async ({ page, context }) => {
  await page.addInitScript((id) => {
    localStorage.setItem("chat-reader:offline-active-user-v1", id);
    localStorage.setItem("chat-reader:authenticated-offline-user", id);
    localStorage.setItem("chat-reader:authenticated-offline-until", "2020-01-01T00:00:00Z");
    localStorage.setItem("chat-reader:trusted-offline-devices-v1", JSON.stringify([{ userId: id, confirmedAt: "2020-01-01T00:00:00Z" }]));
    Object.defineProperty(navigator, "onLine", { configurable: true, get: () => true });
  }, userId);
  await context.clearCookies();
  await page.route("**/api/auth/session", route => route.fulfill({ status: 503, json: {} }));
  await page.goto("/library");
  await expect(page.getByRole("button", { name: /Lock local|锁定本机/ })).toBeVisible();
  await page.evaluate(async (id) => {
    const namespace = Array.from(new TextEncoder().encode(id), byte => byte.toString(16).padStart(2, "0")).join("");
    const database = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open(`chat-reader-offline-library--user-${namespace}`);
      request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error);
    });
    try {
      await new Promise<void>((resolve, reject) => {
        const tx = database.transaction(["conversations", "messages"], "readwrite");
        tx.objectStore("conversations").put({ id: "synthetic-trusted-copy", title: "Synthetic trusted copy",
          display_title: "Synthetic trusted copy", source_type: "manual", source_profile: "test",
          message_count: 1, turn_count: 1, status: "active", offline_revision: 1,
          downloaded_at: "2020-01-01T00:00:00Z", imported_at: "2020-01-01T00:00:00Z" });
        tx.objectStore("messages").put({ id: "synthetic-trusted-message", conversation_id: "synthetic-trusted-copy",
          role: "assistant", turn_index: 1, order_key: "a", ordinal: 1, block_count: 0, char_count: 35,
          current_version: { id: "synthetic-trusted-version", version_number: 1,
            plain_text: "Synthetic long-term offline content", display_text: "Synthetic long-term offline content" } });
        tx.oncomplete = () => resolve(); tx.onerror = () => reject(tx.error); tx.onabort = () => reject(tx.error);
      });
    } finally { database.close(); }
  }, userId);
  await expect(page.getByRole("heading", { name: /Sign in required|需要重新登录/ })).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("button", { name: /Lock local|锁定本机/ })).toBeVisible();
  await expect(page).toHaveURL(/\/library$/);
  const shelf = page.locator("aside:visible").filter({ has: page.getByRole("heading", { name: "Offline library", exact: true }) });
  await expect(shelf.getByRole("button", { name: "Downloaded (1)", exact: true })).toBeVisible();
  await shelf.getByRole("button", { name: "Synthetic trusted copy No summary", exact: true }).click();
  await expect(page.locator("article").getByText("Synthetic long-term offline content", { exact: true })).toBeVisible();
  // With the shell served by this fixture, an aborted session transport must
  // still retain downloaded content across a cold refresh.
  await page.route("**/api/auth/session", route => route.abort("internetdisconnected"));
  await page.reload();
  await expect(shelf.getByRole("button", { name: "Downloaded (1)", exact: true })).toBeVisible();
  await expect(page.locator("article").getByText("Synthetic long-term offline content", { exact: true })).toBeVisible();
});

test("trusted Library keeps local access on natural expiry but locks on explicit revocation", async ({ page }) => {
  await page.addInitScript((id) => {
    localStorage.setItem("chat-reader:offline-active-user-v1", id);
    localStorage.setItem("chat-reader:authenticated-offline-user", id);
    localStorage.setItem("chat-reader:trusted-offline-devices-v1", JSON.stringify([{ userId: id, confirmedAt: "2020-01-01T00:00:00Z" }]));
  }, userId);
  await page.route("**/api/auth/session", route => route.fulfill({ json: { ...session, authenticated: false, failure_reason: "expired" } }));
  await page.goto("/library");
  await expect(page.getByRole("button", { name: /Lock local|锁定本机/ })).toBeVisible();
  await page.route("**/api/auth/session", route => route.fulfill({ json: { ...session, authenticated: false, failure_reason: "revoked" } }));
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(page.getByRole("heading", { name: /Sign in required|需要重新登录/ })).toBeVisible();
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("chat-reader:trusted-offline-devices-v1") ?? "[]"))).toEqual([]);
});

test("focus and route navigation within the freshness window do not repeat session checks", async ({ page }) => {
  let checks = 0;
  await page.route("**/api/auth/session", route => { checks++; return route.fulfill({ json: session }); });
  await page.goto("/");
  await expect(page.getByText(ready)).toBeVisible();
  await page.evaluate(() => {
    window.dispatchEvent(new Event("focus"));
    window.history.pushState(null, "", "/?synthetic=route");
    window.dispatchEvent(new Event("focus"));
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(page.getByText(ready)).toBeVisible();
  expect(checks).toBe(1);
});

test("durable signout cleanup takes precedence over a retained local lock on cold Library startup", async ({ page }) => {
  let checks = 0;
  await page.route("**/api/auth/session", route => { checks++; return route.fulfill({ json: session }); });
  await page.addInitScript((id) => {
    localStorage.setItem("chat-reader:offline-active-user-v1", id);
    localStorage.setItem("chat-reader:offline-locked-users-v1", JSON.stringify([id]));
    localStorage.setItem(`chat-reader:pending-signout-cleanup:${encodeURIComponent(id)}`,
      JSON.stringify({ legacy: false, cleanupId: "synthetic-retained-cleanup" }));
  }, userId);
  await page.goto("/library");
  await expect(page.getByRole("region", { name: "Signout cleanup", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Retry local cleanup", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Sign in required", exact: true })).toHaveCount(0);
  expect(checks).toBe(0);
});

test("login cleanup offers a native reload without scripts and still checks the marker on reload", async ({ page }) => {
  let blocked = true, checks = 0;
  await page.route("**/*", route => {
    if (blocked && route.request().resourceType() === "script") return route.abort();
    if (new URL(route.request().url()).pathname.startsWith("/api/auth/")) checks++;
    return route.fallback();
  });
  await page.addInitScript(id => {
    localStorage.setItem(`chat-reader:pending-signout-cleanup:${id}`, JSON.stringify({ legacy: false, cleanupId: "one" }));
  }, userId);
  await page.goto("/login?reauth=1&return_to=%2Frecent");
  const reload = page.locator("a").filter({ hasText: "Reload sign-in page" });
  await expect(reload).toBeAttached();
  await expect(reload).toBeVisible({ timeout: 6_000 });
  await expect(page.locator("#login-password")).toHaveCount(0);
  const original = page.url();
  blocked = false;
  await reload.click();
  await expect(page.getByRole("region", { name: "Signout cleanup" })).toBeVisible();
  await expect(page).toHaveURL(original);
  expect(checks).toBe(0);
});

test("login cleanup yields while migrating a slow legacy storage scan", async ({ page }) => {
  await page.addInitScript(() => {
    for (let index = 0; index < 1_200; index += 1) {
      localStorage.setItem(`synthetic-unrelated-storage-${index}`, "fixture");
    }
    const originalKey = Storage.prototype.key;
    Storage.prototype.key = function (index: number): string | null {
      const deadline = performance.now() + 5;
      while (performance.now() < deadline) { /* Simulate a slow browser storage enumeration. */ }
      return originalKey.call(this, index);
    };
  });
  await page.goto("/login?reauth=1");
  await expect(page.getByText("The local cleanup check is taking longer than expected.")).toBeVisible({ timeout: 7_000 });
  await expect(page.getByRole("button", { name: "Retry check", exact: true })).toBeVisible();
  await expect(page.locator("#login-password")).toBeVisible({ timeout: 15_000 });
});

test("login cleanup follows other tabs and waits for the last matching completion", async ({ page, context, baseURL }) => {
  const other = await context.newPage();
  await other.route("**/__cleanup_holder__", route => route.fulfill({ contentType: "text/html", body: "<!doctype html>" }));
  await other.goto(`${baseURL}/__cleanup_holder__`);
  await page.goto("/login?reauth=1");
  const password = page.locator("#login-password");
  await password.fill("synthetic-only");
  await other.evaluate(id => {
    for (const account of [id, "other"]) {
      localStorage.setItem(`chat-reader:pending-signout-cleanup:${account}`, JSON.stringify({ legacy: false, cleanupId: account }));
    }
  }, userId);
  const recovery = page.getByRole("region", { name: "Signout cleanup" });
  await expect(recovery).toBeVisible();
  await expect(page.locator("#signout-cleanup-title")).toBeFocused();
  await expect(password).toHaveCount(0);
  await other.evaluate(id => {
    localStorage.setItem(`chat-reader:completed-signout-cleanup:${id}`, id);
    localStorage.removeItem(`chat-reader:pending-signout-cleanup:${id}`);
    localStorage.setItem("chat-reader:completed-signout-cleanup:other", "earlier");
  }, userId);
  await page.evaluate(() => window.dispatchEvent(new Event("pageshow")));
  await expect(recovery).toBeVisible();
  await other.evaluate(() => {
    localStorage.setItem("chat-reader:completed-signout-cleanup:other", "other");
    localStorage.removeItem("chat-reader:pending-signout-cleanup:other");
  });
  await expect(password).toBeVisible();
  await expect(password).toHaveValue("");
  await expect(recovery).toHaveCount(0);

  // The old tab can still verify its receipt after a fresh download. This
  // action has no authority to clear data belonging to the new session.
  await other.evaluate(async () => {
    const cache = await caches.open("chat-reader-offline-assets-v1--user-6f74686572");
    await cache.put("/fresh", new Response("new copy"));
    localStorage.setItem("chat-reader:authenticated-offline-user", "other");
  });
  const review = page.getByRole("button", { name: "Retry local cleanup", exact: true });
  await review.click();
  await expect(review).toHaveCount(0);
  await expect(password).toBeVisible();
  expect(await other.evaluate(async () => {
    const cache = await caches.open("chat-reader-offline-assets-v1--user-6f74686572");
    return [await (await cache.match("/fresh"))?.text(), localStorage.getItem("chat-reader:authenticated-offline-user")];
  })).toEqual(["new copy", "other"]);
});

for (const missed of [false, true]) test(`login cleanup keeps the new copy after two signouts (missed first receipt: ${missed})`, async ({ page, context, baseURL }) => {
  const holder = await context.newPage();
  await holder.route("**/__cleanup_holder__", route => route.fulfill({ contentType: "text/html", body: "<!doctype html>" }));
  await holder.goto(`${baseURL}/__cleanup_holder__`);
  const key = "chat-reader:pending-signout-cleanup:A";
  const done = "chat-reader:completed-signout-cleanup:A";
  await page.addInitScript(({ key, missed }) => {
    sessionStorage.setItem(key, JSON.stringify({ legacy: false, cleanupId: "first" }));
    if (missed) window.addEventListener("storage", e => e.stopImmediatePropagation(), true);
  }, { key, missed });
  await page.goto("/login?reauth=1");
  const recovery = page.getByRole("region", { name: "Signout cleanup" });
  await expect(recovery).toBeVisible();
  await holder.evaluate(done => localStorage.setItem(done, "first"), done);
  if (!missed) {
    await expect(page.locator("#login-password")).toBeVisible();
    await holder.evaluate(key => localStorage.setItem(key, JSON.stringify({ legacy: false, cleanupId: "second" })), key);
    await expect(recovery).toBeVisible();
  }
  await holder.evaluate(async ({ key, done }) => {
    localStorage.setItem(done, "second");
    localStorage.removeItem(key);
    localStorage.setItem("chat-reader:authenticated-offline-user", "A");
    const cache = await caches.open("chat-reader-offline-assets-v1--user-41");
    await cache.put("/fresh", new Response("latest"));
  }, { key, done });
  await page.evaluate(() => window.dispatchEvent(new Event("pageshow")));
  await expect(page.locator("#login-password")).toBeVisible();
  await expect(recovery).toHaveCount(0);
  expect(await page.evaluate(key => sessionStorage.getItem(key), key)).toBeNull();
  expect(await holder.evaluate(async done => [
    localStorage.getItem(done), localStorage.getItem("chat-reader:authenticated-offline-user"),
    await (await caches.match("/fresh"))?.text(),
  ], done)).toEqual(["second", "A", "latest"]);
});

test("login cleanup does not discard a new fallback that followed an older receipt", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem("chat-reader:completed-signout-cleanup:A", "older");
    sessionStorage.setItem("chat-reader:pending-signout-cleanup:A",
      JSON.stringify({ legacy: false, cleanupId: "latest", previousCompletion: "older" }));
  });
  await page.goto("/login?reauth=1");
  await expect(page.getByRole("region", { name: "Signout cleanup" })).toBeVisible();
  await expect(page.locator("#login-password")).toHaveCount(0);
  await page.getByRole("button", { name: "Retry local cleanup" }).click();
  await expect(page.locator("#login-password")).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:completed-signout-cleanup:A"))).toBe("latest");
});

test("login cleanup keeps an older-format fallback when the only receipt predates it", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem("chat-reader:completed-signout-cleanup:A", "previous");
    sessionStorage.setItem("chat-reader:pending-signout-cleanup:A", JSON.stringify({ legacy: false, cleanupId: "new" }));
  });
  await page.goto("/login?reauth=1");
  await page.getByRole("button", { name: "Retry local cleanup" }).click();
  await expect(page.locator("#login-password")).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:completed-signout-cleanup:A"))).toBe("new");
});

test("login cleanup rechecks a tab fallback after the shared storage getter recovers", async ({ page }) => {
  await page.addInitScript(() => {
    sessionStorage.setItem("chat-reader:pending-signout-cleanup:A", JSON.stringify({ legacy: false, cleanupId: "pending" }));
    const original = Object.getOwnPropertyDescriptor(window, "localStorage")!;
    Object.defineProperty(window, "localStorage", { configurable: true, get() { throw new DOMException("Denied", "SecurityError"); } });
    window.addEventListener("restore-storage", () => Object.defineProperty(window, "localStorage", original));
  });
  await page.goto("/login?reauth=1");
  const check = page.getByRole("button", { name: "Retry check" });
  await expect(check).toBeVisible();
  await expect(page.locator("#login-cleanup-blocked-title")).toBeFocused();
  await expect(page.locator("#login-password")).toHaveCount(0);
  await page.evaluate(() => window.dispatchEvent(new Event("restore-storage")));
  await check.click();
  await expect(page.getByRole("region", { name: "Signout cleanup" })).toBeVisible();
});

test("login cleanup retries an unreadable marker without treating a read failure as permission to delete", async ({ page }) => {
  const key = `chat-reader:pending-signout-cleanup:${userId}`;
  await page.addInitScript(key => {
    localStorage.setItem(key, JSON.stringify({ legacy: false, cleanupId: "pending" }));
    const read = Storage.prototype.getItem;
    Storage.prototype.getItem = function (name) {
      if (name === key) throw new DOMException("Synthetic storage failure", "SecurityError");
      return read.call(this, name);
    };
    window.addEventListener("restore-storage", () => { Storage.prototype.getItem = read; });
  }, key);
  await page.goto("/login?reauth=1");
  const retry = page.getByRole("button", { name: "Retry check" });
  await expect(retry).toBeVisible();
  await expect(page.locator("#login-password")).toHaveCount(0);
  await page.evaluate(() => window.dispatchEvent(new Event("restore-storage")));
  await retry.click();
  await expect(page.getByRole("button", { name: "Retry local cleanup" })).toBeVisible();
  expect(await page.evaluate(key => localStorage.getItem(key), key)).toContain("pending");
});

test("login cleanup catches a missed event before sending credentials", async ({ page }) => {
  let posts = 0;
  await page.route("**/api/auth/login", route => { posts++; return route.fulfill({ status: 401, json: {} }); });
  await page.goto("/login?reauth=1");
  await page.locator("#login-email").fill("synthetic@example.test");
  await page.locator("#login-password").fill("synthetic-only");
  await page.locator("#login-password").evaluate((input, id) => {
    localStorage.setItem(`chat-reader:pending-signout-cleanup:${id}`, JSON.stringify({ legacy: false, cleanupId: "pending" }));
    (input as HTMLInputElement).form!.requestSubmit();
  }, userId);
  await expect(page.getByRole("region", { name: "Signout cleanup" })).toBeVisible();
  expect(posts).toBe(0);
});

test("login cleanup rejects an old authenticated response when the marker arrives during the probe", async ({ page }) => {
  let release: (() => Promise<void>) | undefined;
  await page.route("**/api/auth/session", route => { release = () => route.fulfill({ json: session }); });
  await page.goto("/login?return_to=%2Frecent");
  await expect(page.locator("#login-password")).toBeVisible();
  await expect.poll(() => Boolean(release)).toBe(true);
  await page.evaluate(id => {
    localStorage.setItem(`chat-reader:pending-signout-cleanup:${id}`, JSON.stringify({ legacy: false, cleanupId: "late" }));
  }, userId);
  await release!();
  await expect(page.getByRole("region", { name: "Signout cleanup" })).toBeVisible();
  await expect(page).toHaveURL(/\/login\?return_to=%2Frecent$/);
});

test("login cleanup prevents a late submit from granting a new offline lease", async ({ page }) => {
  let release: (() => Promise<void>) | undefined;
  await page.route("**/api/auth/login", route => { release = () => route.fulfill({ json: session }); });
  await page.goto("/login?reauth=1");
  await page.locator("#login-email").fill("synthetic@example.test");
  await page.locator("#login-password").fill("synthetic-only");
  await page.locator("#login-password").press("Enter");
  await expect.poll(() => Boolean(release)).toBe(true);
  await page.evaluate(id => {
    localStorage.setItem("chat-reader:offline-locked-users-v1", JSON.stringify([id]));
    localStorage.setItem(`chat-reader:pending-signout-cleanup:${id}`, JSON.stringify({ legacy: false, cleanupId: "pending" }));
  }, userId);
  await release!();
  await expect(page.getByRole("region", { name: "Signout cleanup" })).toBeVisible();
  expect(await page.evaluate(() => [
    localStorage.getItem("chat-reader:authenticated-offline-user"),
    localStorage.getItem("chat-reader:offline-locked-users-v1"),
  ])).toEqual([null, JSON.stringify([userId])]);
});

for (const failure of ["SecurityError", "UnknownError"]) test(`login cleanup keeps sign-in locked after ${failure} until retry succeeds`, async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 667 });
  await page.addInitScript(name => {
    localStorage.setItem("chat-reader:pending-signout-cleanup:A", JSON.stringify({ legacy: false, cleanupId: "retry" }));
    const keys = CacheStorage.prototype.keys;
    CacheStorage.prototype.keys = function () {
      return Promise.reject(new DOMException("Synthetic storage failure", name));
    };
    window.addEventListener("restore-storage", () => { CacheStorage.prototype.keys = keys; }, { once: true });
  }, failure);
  await page.goto("/login?reauth=1");
  const recovery = page.getByRole("region", { name: "Signout cleanup" });
  const retry = recovery.getByRole("button", { name: "Retry local cleanup" });
  await retry.click();
  const message = recovery.locator("#signout-cleanup-failure");
  await expect(message).toBeFocused();
  await expect(message).toContainText(failure === "SecurityError" ? "denied storage access" : "Local cleanup failed");
  await expect(recovery).not.toContainText(/clear this site's data|clear site data/i);
  await expect(page.locator("#login-password")).toHaveCount(0);
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:completed-signout-cleanup:A"))).toBeNull();
  await page.evaluate(() => window.dispatchEvent(new Event("restore-storage")));
  await retry.press("Enter");
  await expect(page.locator("#login-password")).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:completed-signout-cleanup:A"))).toBe("retry");
});

test("login cleanup notices a blocked IndexedDB deletion finishing after the retry deadline", async ({ page, context, baseURL }) => {
  const holder = await context.newPage();
  await holder.route("**/__cleanup_holder__", route => route.fulfill({ contentType: "text/html", body: "<!doctype html>" }));
  await holder.goto(`${baseURL}/__cleanup_holder__`);
  await holder.evaluate(async () => {
    await new Promise<void>((resolve, reject) => {
      const open = indexedDB.open("chat-reader-offline-library--user-41");
      open.onerror = () => reject(open.error);
      open.onsuccess = () => {
        const db = open.result;
        db.onversionchange = event => { if (event.newVersion === null) document.title = "blocked"; };
        window.addEventListener("release-database", () => db.close(), { once: true });
        resolve();
      };
    });
    localStorage.setItem("chat-reader:pending-signout-cleanup:A", JSON.stringify({ legacy: false, cleanupId: "blocked" }));
  });
  await page.goto("/login");
  await page.getByRole("button", { name: "Retry local cleanup" }).click();
  await expect(holder).toHaveTitle("blocked");
  await expect(page.getByText(/Cleanup is still incomplete/)).toBeVisible({ timeout: 6_000 });
  await expect(page.locator("#signout-cleanup-waiting")).toBeFocused();
  await expect(page.locator("#signout-cleanup-waiting")).toHaveRole("status");
  await expect(page.locator("#signout-cleanup-failure")).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Signout cleanup" })).not.toContainText(/clear this site's data|allow browser storage/i);
  await expect(page.getByRole("button", { name: "Retry local cleanup" })).toBeEnabled();
  await expect(page.locator("#login-password")).toHaveCount(0);
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:completed-signout-cleanup:A"))).toBeNull();
  await holder.evaluate(() => window.dispatchEvent(new Event("release-database")));
  await expect(page.locator("#login-password")).toBeVisible();
  await expect(page.getByText(/Local cleanup complete/)).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:completed-signout-cleanup:A"))).toBe("blocked");
  expect(await page.evaluate(async () => (await indexedDB.databases()).map(db => db.name))).not.toContain("chat-reader-offline-library--user-41");
});

test("a late successful probe cannot undo an explicit local lock", async ({ page }) => {
  await page.goto("/library");
  await expect(page.getByRole("button", { name: /Enable long-term|启用长期/ })).toBeVisible();
  let release: (() => Promise<void>) | undefined;
  await page.route("**/api/auth/session", route => { release = () => route.fulfill({ json: session }); });
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect.poll(() => Boolean(release)).toBe(true);
  await page.evaluate(() => window.dispatchEvent(new Event("chat-reader:offline-access-locked")));
  await expect(page.getByRole("heading", { name: /Sign in required|需要重新登录/ })).toBeVisible();
  await release!();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByRole("heading", { name: /Sign in required|需要重新登录/ })).toBeVisible();
  await page.route("**/api/auth/session", route => route.fulfill({ json: session }));
  await page.reload();
  await expect(page.getByRole("heading", { name: /Sign in required|需要重新登录/ })).toBeVisible();
});

test("device trust requires confirmation and hidden tabs do not run expiry probes", async ({ page }) => {
  await page.clock.install();
  let checks = 0;
  await page.route("**/api/auth/session", route => {
    checks += 1;
    return route.fulfill({ json: { ...session, inactivity_expires_at: new Date(Date.now() + 60_000).toISOString() } });
  });
  await page.goto("/library");
  const trust = page.getByRole("button", { name: /^Enable long-term offline reading$/ });
  await expect(trust).toBeEnabled();
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:trusted-offline-devices-v1"))).toBeNull();
  await trust.click();
  await page.getByRole("dialog").getByRole("button", { name: /^Trust and enable$/ }).click();
  await expect(page.getByRole("button", { name: /^Lock local copies$/ })).toBeVisible();
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await page.clock.fastForward(6 * 60_000);
  expect(checks).toBe(1);
  await page.route("**/api/auth/session", route => { checks += 1; return route.fulfill({ json: session }); });
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect.poll(() => checks).toBe(2);
  await expect(page.getByRole("button", { name: /^Lock local copies$/ })).toBeVisible();
});

test("a failed post-login check is recoverable without another password submission", async ({ page }) => {
  let loggedIn = false;
  let broken = false;
  let logins = 0;
  await page.route("**/api/auth/session", (route) => broken
    ? route.fulfill({ status: 503, json: { detail: "Unavailable" } })
    : route.fulfill({ json: { ...session, authenticated: loggedIn } }));
  await page.route("**/api/auth/login", (route) => {
    loggedIn = true;
    broken = true;
    logins += 1;
    return route.fulfill({ json: session });
  });
  await page.goto("/login");
  await page.locator("#login-email").fill("reader@example.test");
  await page.locator("#login-password").fill("synthetic test passphrase");
  await page.getByRole("button", { name: /Sign in|登录/, exact: true }).click();
  await expect(page.getByRole("heading", { name: unavailable })).toBeVisible();
  await expect(page.getByText(ready)).toHaveCount(0);
  broken = false;
  await page.getByRole("button", { name: /Try again|重试/ }).click();
  await expect(page.getByText(ready)).toBeVisible();
  expect(logins).toBe(1);
});

test("a stalled session request times out and can be retried", async ({ page }) => {
  await page.route("**/api/auth/session", () => undefined);
  await page.goto("/");
  await expect(page.getByText(checking)).toBeVisible();
  await expect(page.getByRole("heading", { name: unavailable })).toBeVisible({ timeout: 15_000 });
  await page.unroute("**/api/auth/session");
  await page.getByRole("button", { name: /Try again|重试/ }).click();
  await expect(page.getByText(ready)).toBeVisible();
});

test("invalid session JSON fails closed with an explicit recovery state", async ({ page }) => {
  await page.route("**/api/auth/session", (route) => route.fulfill({ json: { authenticated: "yes" } }));
  await page.goto("/");
  await expect(page.getByRole("heading", { name: unavailable })).toBeVisible();
  await expect(page.getByText(ready)).toHaveCount(0);
});

test("a retained locked account stays locked when connectivity is reported online but session transport fails", async ({ page }) => {
  await page.addInitScript((id) => {
    localStorage.setItem("chat-reader:offline-active-user-v1", id);
    localStorage.setItem("chat-reader:offline-locked-users-v1", JSON.stringify([id]));
    Object.defineProperty(navigator, "onLine", { configurable: true, get: () => true });
  }, userId);
  await page.route("**/api/auth/session", (route) => route.abort("internetdisconnected"));
  await page.goto("/library");
  await expect(page.getByRole("heading", { name: /Sign in required|需要重新登录/ })).toBeVisible();
  await expect(page.getByText(ready)).toHaveCount(0);
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:offline-active-user-v1"))).toBe(userId);
});

test("unavailable IndexedDB does not prevent an authenticated online workspace", async ({ page }) => {
  await page.addInitScript(() => {
    IDBFactory.prototype.open = () => { throw new DOMException("Storage disabled", "SecurityError"); };
  });
  await page.goto("/");
  await expect(page.getByText(ready)).toBeVisible();
});

test("a regular account cannot claim the previous owner's legacy offline storage", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem("chat-reader:offline-legacy-owner-v1", "local:default");
    localStorage.setItem("chat-reader:offline-active-user-v1", "local:default");
  });
  await page.goto("/");
  await expect(page.getByText(ready)).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:offline-legacy-owner-v1"))).toBe("local:default");
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:offline-active-user-v1"))).toBe(userId);
  const identity = await page.evaluate(async () => {
    const response = await (await caches.open("chat-reader-library-meta-v1")).match("/__chat_reader_library_identity__");
    return response?.json();
  });
  expect(identity.namespace).toMatch(/^user-/);
});

test("unavailable localStorage preserves online content on expiry and exposes explicit sign-in", async ({ page }) => {
  await page.addInitScript(() => {
    for (const method of ["getItem", "setItem", "removeItem"] as const) {
      Storage.prototype[method] = () => { throw new DOMException("Storage disabled", "SecurityError"); };
    }
  });
  await page.goto("/");
  await expect(page.getByText(ready)).toBeVisible();
  await page.route("**/api/auth/session", (route) => route.fulfill({ json: { ...session, authenticated: false } }));
  await page.evaluate(() => window.dispatchEvent(new Event("chat-reader:auth-unauthorized")));
  await expect(page.getByText(ready)).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: /Sign in again|需要重新登录/ })).toBeVisible();
  await page.getByRole("link", { name: /^Sign in$|^重新登录$/ }).click();
  await expect(page).toHaveURL(/\/login(?:\?|$)/);
});

test("a stuck cache initialization has a bounded error and a working sign-in escape", async ({ page }) => {
  await page.addInitScript(() => {
    CacheStorage.prototype.open = () => new Promise<Cache>(() => undefined);
  });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Unable to open browser storage|无法打开浏览器存储/ })).toBeVisible({ timeout: 20_000 });
  await page.getByRole("link", { name: /Go to sign in|前往登录/ }).click();
  await expect(page).toHaveURL(/\/login\?reauth=1$/);
  await expect(page.locator("#login-password")).toBeVisible();
});

test("an offline lease locks immediately on expiry", async ({ page, context }) => {
  const expiry = Date.now() + 20_000;
  await page.route("**/api/auth/session", (route) => route.fulfill({ json: { ...session, inactivity_expires_at: new Date(expiry).toISOString() } }));
  await page.goto("/");
  await expect(page.getByText(ready)).toBeVisible();
  await context.setOffline(true);
  await expect(page.getByRole("heading", { name: /Sign in required|需要重新登录/ })).toBeVisible({ timeout: 25_000 });
  await expect(page.getByText(ready)).toHaveCount(0);
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:authenticated-offline-until"))).toBeNull();
});

test("logout in another tab hides an offline workspace", async ({ page, context }) => {
  await page.goto("/");
  await expect(page.getByText(ready)).toBeVisible();
  const other = await context.newPage();
  await other.goto("/login?reauth=1");
  await context.setOffline(true);
  await other.evaluate(() => {
    localStorage.removeItem("chat-reader:authenticated-offline-until");
    localStorage.removeItem("chat-reader:authenticated-offline-user");
  });
  await expect(page.getByRole("heading", { name: /Sign in required|需要重新登录/ })).toBeVisible();
  await expect(page.getByText(ready)).toHaveCount(0);
});

test("leaving a pending private check cannot redirect a public page", async ({ page }) => {
  let release: (() => Promise<void>) | undefined;
  await page.route("**/api/auth/session", (route) => { release = () => route.fulfill({ json: { ...session, authenticated: false } }); });
  await page.goto("/");
  await expect(page.getByText(checking)).toBeVisible();
  await expect.poll(() => Boolean(release)).toBe(true);
  await page.evaluate(() => window.history.pushState(null, "", "/share/synthetic-public-share"));
  await release?.().catch(() => undefined);
  await expect(page).toHaveURL(/\/share\/synthetic-public-share$/);
  await expect(page.getByText(checking)).toHaveCount(0);
});

test("a late unauthorized response cannot lock a newly verified account", async ({ page, context }) => {
  let release: (() => Promise<void>) | undefined;
  await page.route("**/api/projects**", (route) => {
    if (release) return route.fallback();
    release = () => route.fulfill({ status: 401, json: {} });
  });
  await page.goto("/");
  await expect.poll(() => Boolean(release)).toBe(true);
  const secondUser = "00000000-0000-4000-8000-00000000000b";
  await page.route("**/api/auth/session", (route) => route.fulfill({ json: { ...session, user_id: secondUser, principal_id: `user:${secondUser}` } }));
  const other = await context.newPage();
  await other.goto("/login?reauth=1");
  await other.evaluate((id) => localStorage.setItem("chat-reader:authenticated-offline-user", id), secondUser);
  await expect.poll(() => page.evaluate(() => localStorage.getItem("chat-reader:offline-active-user-v1"))).toBe(secondUser);
  await page.unroute("**/api/projects**");
  await release!();
  await expect(page.getByText(ready)).toBeVisible();
  await expect(page).toHaveURL(/\/$/);
  expect(await page.evaluate(() => localStorage.getItem("chat-reader:authenticated-offline-user"))).toBe(secondUser);
});

for (const width of [375, 1440]) {
  test(`recovery actions are visible and keyboard accessible at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.route("**/api/auth/session", (route) => route.fulfill({ status: 503, json: {} }));
    await page.goto("/");
    await expect(page.getByRole("heading", { name: unavailable })).toBeVisible();
    const retry = page.getByRole("button", { name: /Try again|重试/ });
    await page.keyboard.press("Tab");
    await expect(retry).toBeFocused();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({ path: `test-results/auth-recovery-${width}.png` });
  });
}

for (const action of ["cancel", "release", "cleanup", "account", "expired", "leave", "poll-abort"] as const) {
  test(`login admission keeps credentials local until ready · ${action}`, async ({ page }, info) => {
    const place = "synthetic_".padEnd(32, "a");
    let cancellations = 0;
    let polls = 0, passwords = 0;
    const width = action === "cancel" || action === "account" ? 375 : 1280;
    await page.setViewportSize({ width, height: 800 });
    await page.route("**/api/auth/setup/status", route => route.fulfill({
      json: { login_admission: true, setup_required: false, registration_mode: "OPEN" },
    }));
    await page.route("**/api/auth/session", route => route.fulfill({
      json: { ...session, authenticated: false, password_reset_available: true },
    }));
    await page.route("**/api/auth/login/admission", async route => {
      const request = route.request();
      if (request.method() === "DELETE") {
        expect(request.postData()).toBeFalsy();
        expect(await request.headerValue("cookie")).toBeNull();
        expect(await request.headerValue("x-login-place")).toBe(place);
        cancellations++;
        if (action === "leave") return route.abort("failed");
        return route.fulfill({ status: 204 });
      }
      expect(request.method()).toBe("POST");
      expect(request.postData()).toBeFalsy();
      expect(await request.headerValue("cookie")).toBeNull();
      expect(await request.headerValue("x-login-place")).toBe(polls ? place : null);
      if (++polls === 1) return route.fulfill({ json: { ready: false, place, wait_ms: 1500 } });
      if (action === "expired") return route.fulfill({ status: 503, json: {} });
      if (action === "poll-abort") return;
      return route.fulfill({ json: { ready: true } });
    });
    await page.route("**/api/auth/login", route => {
      passwords++;
      expect(route.request().postDataJSON()).toEqual({ email: "one@example.test", password: "temporary test value" });
      expect(route.request().headers()["x-login-place"]).toBeUndefined();
      return route.fulfill({ status: 401, json: {} });
    });
    await page.goto("/login?reauth=1");
    await expect(page.getByRole("link", { name: "Forgot password?" })).toBeVisible();
    await page.locator("#login-email").fill("one@example.test");
    const password = page.locator("#login-password");
    await password.fill("temporary test value");
    await password.press("Enter");
    const cancel = page.getByRole("button", { name: "Cancel wait" });
    await expect(cancel).toBeVisible({ timeout: 5000 });
    expect(passwords).toBe(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (action === "cancel") {
      await cancel.focus();
      await page.screenshot({ path: info.outputPath("waiting.png") });
      await cancel.press("Enter");
      await expect(password).toBeFocused();
    } else if (action === "leave") {
      await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pagehide")));
      await expect(password).toBeFocused();
    } else if (action === "poll-abort") {
      await expect.poll(() => polls).toBe(2);
      await cancel.click();
      await expect(password).toBeFocused();
    } else if (action === "cleanup") {
      // Miss the event deliberately. The final check still has to fence the POST.
      await page.evaluate(id => localStorage.setItem(`chat-reader:pending-signout-cleanup:${id}`,
        JSON.stringify({ legacy: false, cleanupId: "queued" })), userId);
      await expect(page.getByRole("region", { name: "Signout cleanup" })).toBeVisible();
    } else if (action === "account") {
      await page.evaluate(() => window.dispatchEvent(new StorageEvent("storage", {
        key: "chat-reader:authenticated-offline-user", newValue: "another",
      })));
    } else {
      await expect(page.locator("form").getByRole("alert")).toContainText(action === "release"
        ? "Email or password is incorrect" : "before your password was sent");
    }
    if (action !== "cleanup") await expect(password).toHaveValue("");
    if (action === "cancel" || action === "account" || action === "leave") {
      await page.waitForTimeout(1600);
      expect(polls).toBe(1);
    } else {
      expect(polls).toBe(2);
    }
    await expect.poll(() => cancellations).toBe(action === "cleanup" || action === "release" ? 0 : 1);
    expect(passwords).toBe(action === "release" ? 1 : 0);
  });
}

for (const action of ["cancel", "timeout"] as const) {
  test(`a slow first admission check before setup completes · ${action}`, async ({ page }) => {
    let checks = 0, passwords = 0;
    await page.route("**/api/auth/setup/status", () => undefined);
    await page.route("**/api/auth/login/admission", route => {
      expect(route.request().postData()).toBeFalsy();
      checks++;
    });
    await page.route("**/api/auth/login", route => {
      passwords++;
      return route.fulfill({ status: 401, json: {} });
    });
    await page.goto("/login?reauth=1");
    await page.locator("#login-email").fill("one@example.test");
    const password = page.locator("#login-password");
    await password.fill("temporary test value");
    await password.press("Enter");
    const cancel = page.getByRole("button", { name: "Cancel wait" });
    await expect(cancel).toBeVisible();
    if (action === "cancel") {
      await cancel.press("Enter");
      await expect(password).toBeFocused();
    } else {
      await expect(page.locator("form").getByRole("alert")).toContainText(
        "before your password was sent", { timeout: 15_000 });
    }
    await expect(password).toBeEnabled();
    await expect(password).toHaveValue("");
    expect(checks).toBe(1);
    expect(passwords).toBe(0);
  });
}
