import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { strFromU8, strToU8, unzipSync, zipSync } from "fflate";

test.use({ serviceWorkers: "block" });
test.skip(process.env.AUTH_ENABLED !== "true", "Run with an auth-enabled Web build.");

const client = "gihbiofiiflkckcmomddkkjkoifkddfi";
const challenge = "A".repeat(43);
const state = "B".repeat(43);
const userId = "00000000-0000-4000-8000-00000000000a";
const session = {
  authenticated: true,
  principal_id: `user:${userId}`,
  user_id: userId,
  inactivity_expires_at: "2099-01-01T00:00:00Z",
  auth_mode: "multi_account" as const,
  email: "extension-test@example.test",
  display_name: "Synthetic reader",
  role: "USER" as const,
  registration_mode: "CLOSED" as const,
  password_reset_available: false,
};

const neutral = "https://reader.example.test";
const sha = (b: Uint8Array) => createHash("sha256").update(b).digest("hex");
const canonicalZip = (members: Record<string, Uint8Array>) => zipSync(members, { level: 6, mtime: new Date(2000, 0, 1) });
async function neutralArchive() {
  // CI uses a non-executable fixture; local cross-repo acceptance can also
  // exercise the exact packaged extension, without running any of its code.
  if (process.env.READER_TEST_NEUTRAL_ZIP) return readFile(process.env.READER_TEST_NEUTRAL_ZIP);
  const m = JSON.parse(await readFile(path.resolve("../api/tests/fixtures/extension_distribution_manifest.json"), "utf8"));
  return Buffer.from(canonicalZip({
    "background.js": strToU8("// synthetic"), "config.js": strToU8(`globalThis.READER_ORIGIN="${neutral}";\n`),
    "frame.html": strToU8("<p>Fixture</p>"), "manifest.json": strToU8(JSON.stringify(m, null, 2)),
    "native-scroll-main.js": strToU8("// synthetic"), "source.js": strToU8("// synthetic"),
    "static-sandbox.html": strToU8("<p>Fixture</p>"),
  }));
}

for (const lang of ["zh-CN", "en-US"] as const) {
  test(`${lang}: the download from this Reader binds only this site and preserves every other member`, async ({ page, context, baseURL }, info) => {
    const url = new URL(baseURL!);
    if (lang === "en-US" && url.hostname === "127.0.0.1") url.hostname = "localhost";
    const origin = url.origin, zh = lang === "zh-CN", packet = await neutralArchive();
    const before = unzipSync(packet), m = JSON.parse(strFromU8(before["manifest.json"])), pin = sha(packet);
    const network: string[] = [];
    page.on("request", r => network.push(r.url()));
    await openConsent(page, context, origin, lang, 403);
    if (!zh) await page.setViewportSize({ width: 1152, height: 768 });
    const calls: string[] = [];
    await page.route("**/api/extension-devices", route => route.fulfill({ json: { enabled: true, distribution_enabled: true, items: [] } }));
    await page.route("**/api/extension-distribution/*", async route => {
      const req = route.request(), name = new URL(req.url()).pathname.split("/").pop()!;
      expect(req.method()).toBe("POST"); expect((await req.allHeaders()).origin).toBe(origin);
      calls.push(name);
      if (name === "status") return route.fulfill({ json: { version: m.version, origin, sha256: pin, stale: false } });
      expect(req.postDataJSON()).toEqual({ version: m.version, sha256: pin });
      return route.fulfill({ body: packet, headers: { "Content-Type": "application/octet-stream", "X-Reader-Install-Origin": origin } });
    });
    await page.goto(origin + "/extension/devices#install");
    const action = page.getByRole("button", { name: zh ? "下载安装包" : "Download ZIP" });
    await expect(action).toBeEnabled(); expect(calls).toEqual(["status"]);
    // The address remains an installation/security constraint, not permanent UI copy.
    await expect(page.locator("#install")).not.toContainText(new URL(origin).host);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath("installer-ready.png") });
    const ready = page.waitForEvent("download"); await action.focus(); await page.keyboard.press("Enter");
    const download = await ready;
    const file = info.outputPath(download.suggestedFilename()); await download.saveAs(file);
    const bytes = await readFile(file), members = unzipSync(bytes), rebased = JSON.parse(strFromU8(members["manifest.json"]));
    expect(rebased.key).toBe(m.key); expect(rebased.host_permissions).toEqual([origin + "/*", ...m.host_permissions.slice(1)]);
    expect(rebased.content_security_policy.extension_pages).toBe(m.content_security_policy.extension_pages.replace(neutral, origin));
    expect(strFromU8(members["config.js"])).toBe(`globalThis.READER_ORIGIN="${origin}";\n`);
    // Independently reverse only the three permitted changes. Compare the entire canonical ZIP.
    rebased.content_security_policy.extension_pages = m.content_security_policy.extension_pages;
    rebased.host_permissions[0] = m.host_permissions[0];
    members["manifest.json"] = strToU8(JSON.stringify(rebased, null, 2)); members["config.js"] = before["config.js"];
    expect(sha(canonicalZip(members))).toBe(pin); expect(sha(bytes)).not.toBe(pin);
    await page.getByText(zh ? "如何安装或更新" : "Installation and updates", { exact: true }).click();
    await expect(page.getByText(sha(bytes), { exact: true })).toBeVisible();
    await expect(page.getByLabel(zh ? "插件配对短码" : "Extension pairing code")).toBeEnabled();
    expect(calls).toEqual(["status", "template"]);
    expect(network.some(u => /https?:\/\/[^/]*(?:github\.com|githubusercontent\.com)/.test(u))).toBe(false);
  });
}

test("installer recovers in place from unavailable, changed and corrupt releases without approving a device", async ({ page, context, baseURL }) => {
  const origin = new URL(baseURL!).origin, packet = await neutralArchive(), hash = sha(packet);
  await openConsent(page, context, origin, "en-US", 403);
  await page.route("**/api/extension-devices", route => route.fulfill({ json: { enabled: true, distribution_enabled: true, items: [] } }));
  let checks = 0, attempts = 0, downloads = 0;
  page.on("download", () => { downloads++; });
  await page.route("**/api/extension-distribution/status", route =>
    ++checks === 1 ? route.fulfill({ status: 503 }) : route.fulfill({ json: { version: checks === 2 ? "0.3.24" : "0.3.25", origin, sha256: hash, stale: true } }));
  await page.route("**/api/extension-distribution/template", route =>
    ++attempts === 1 ? route.fulfill({ status: 409 }) : route.fulfill({ body: "corrupt", headers: { "X-Reader-Install-Origin": origin } }));
  await page.goto(origin + "/extension/devices");
  await page.getByRole("button", { name: "Check again" }).click();
  const action = page.getByRole("button", { name: "Download ZIP" });
  await expect(page.getByText(/Last verified release/)).toBeVisible(); await action.click();
  await expect(page.getByText(/The release changed/)).toBeVisible(); expect(attempts).toBe(1);
  await action.click(); await expect(page.getByText(/No installer was created/)).toBeVisible();
  expect(downloads).toBe(0); expect(checks).toBe(3); expect(attempts).toBe(2);
  await expect(page.getByLabel("Extension pairing code")).toBeEnabled();
});

async function openConsent(
  page: Page,
  context: BrowserContext,
  baseURL: string,
  locale: "en-US" | "zh-CN",
  authorizeStatus: number,
) {
  await context.addCookies([
    { name: "chat_reader_session", value: "synthetic-extension-session", url: baseURL, httpOnly: true },
    { name: "chat_reader_session_present", value: "1", url: baseURL },
  ]);
  await page.setExtraHTTPHeaders({ "Accept-Language": locale });
  await page.setViewportSize({ width: 375, height: 820 });
  await page.route("**/api/**", async (route) => {
    const pathname = new URL(route.request().url()).pathname;
    if (pathname === "/api/auth/session") return route.fulfill({ json: session });
    if (pathname === "/api/auth/setup/status") {
      return route.fulfill({ json: { setup_required: false, registration_mode: "CLOSED" } });
    }
    if (pathname === "/api/preferences") {
      return route.fulfill({ json: {
        theme_mode: "light",
        locale_mode: locale,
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
      } });
    }
    if (pathname === "/api/extension-devices/authorize") {
      return route.fulfill({ status: authorizeStatus, json: { detail: "Disconnect an older browser first." } });
    }
    if (pathname === "/api/offline/catalog" || pathname === "/api/tasks/active"
      || pathname === "/api/content-cleanup/scans/pending" || pathname === "/api/conversations"
      || pathname === "/api/projects" || pathname === "/api/recent-items") {
      return route.fulfill({ json: [] });
    }
    return route.fulfill({ json: {} });
  });
  await page.goto(`${baseURL}/extension/connect/${client}/${challenge}/${state}`);
}

for (const locale of ["en-US", "zh-CN"] as const) {
  test(`${locale}: a device-limit 409 gives the user an actionable recovery path`, async ({ page, context, baseURL }) => {
    await openConsent(page, context, baseURL!, locale, 409);
    const zh = locale === "zh-CN";
    await page.getByRole("button", { name: zh ? "授权此设备" : "Authorize this device" }).click();
    const alert = page.locator("main p[role='alert']");
    await expect(alert).toContainText(zh ? "浏览器插件授权已达上限" : "The browser extension limit has been reached");
    await expect(alert).not.toContainText("Disconnect an older browser first.");

    const recovery = page.getByRole("link", { name: zh ? "打开 Reader" : "Open Reader" });
    await expect(recovery).toHaveAttribute("href", "/");
    await expect(recovery).toHaveAttribute("target", "_blank");
    const layout = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
      recoveryHeight: document.querySelector<HTMLAnchorElement>('a[href="/"]')?.getBoundingClientRect().height ?? 0,
    }));
    expect(layout.scrollWidth).toBeLessThanOrEqual(layout.clientWidth);
    expect(layout.recoveryHeight).toBeGreaterThanOrEqual(44);
  });
}

for (const locale of ["en-US", "zh-CN"] as const) {
  test(`${locale}: optional project permission requires a matching account and explicit approval`, async ({ page, context, baseURL }) => {
    const zh = locale === "zh-CN", device = "00000000-0000-4000-8000-00000000000d", attempt = "00000000-0000-4000-8000-0000000000aa";
    await openConsent(page, context, baseURL!, locale, 403);
    let requests = 0, matching = false;
    await page.route("**/api/auth/session", route => route.fulfill({ json: matching ? session : { ...session, user_id: device } }));
    await page.route("**/api/extension-devices", route => route.fulfill({ json: { enabled: true, items: [{ id: device, name: "Synthetic browser", project_management: false }] } }));
    await page.route(`**/api/extension-devices/${device}/project-access`, async route => {
      requests++;
      expect(route.request().method()).toBe("PUT");
      expect(route.request().postDataJSON()).toEqual({ expected_user_id: userId, allowed: true });
      await route.fulfill({ json: { client, device, allowed: true } });
    });
    await page.route(`https://${client}.chromiumapp.org/reader-project-access**`, route => route.fulfill({ contentType: "text/html", body: "<p>Synthetic callback</p>" }));
    await page.goto(`${baseURL}/extension/project-access/${device}/${userId}/${attempt}`);
    const action = page.getByRole("button", { name: zh ? "授权并返回插件" : "Allow and return to extension" });
    await expect(action).toBeDisabled();expect(requests).toBe(0);
    matching = true;await page.reload();await expect(action).toBeEnabled();
    await expect(page.getByText(zh ? /不能永久删除项目或对话/ : /cannot permanently delete projects or conversations/)).toBeVisible();
    const size = await page.evaluate(() => ({ page: document.documentElement.scrollWidth, viewport: innerWidth }));
    expect(size.page).toBeLessThanOrEqual(size.viewport);expect(requests).toBe(0);
    await action.click();await expect(page).toHaveURL(`https://${client}.chromiumapp.org/reader-project-access#state=${attempt}&device=${device}`);
    expect(requests).toBe(1);
  });
}

test("an unrelated authorization error keeps the existing generic message", async ({ page, context, baseURL }) => {
  await openConsent(page, context, baseURL!, "en-US", 403);
  await page.getByRole("button", { name: "Authorize this device" }).click();
  const alert = page.locator("main p[role='alert']");
  await expect(alert).toContainText("Not authorized. Verify this extension is registered");
  await expect(alert).not.toContainText(/limit|Disconnect an older browser/i);
  await expect(page.getByRole("link", { name: "Open Reader" })).toHaveCount(0);
});

for (const locale of ["en-US", "zh-CN"] as const) {
  test(`${locale}: short code requires explicit review and approval; a changed account cannot approve`, async ({ page, context, baseURL }) => {
    await openConsent(page, context, baseURL!, locale, 403);
    const zh = locale === "zh-CN";
    let approvals = 0, previews = 0, changedAccount = false;
    await page.route("**/api/auth/session", route => route.fulfill({ json: changedAccount
      ? { ...session, user_id: "00000000-0000-4000-8000-00000000000b" } : session }));
    await page.route("**/api/extension-devices", route => route.fulfill({ json: { enabled: true, items: [] } }));
    await page.route("**/api/extension-devices/pair/preview", async route => {
      previews++;
      expect(route.request().postDataJSON()).toEqual({ code: "ABCD-EFGH", expected_user_id: userId });
      await route.fulfill({ json: { device_name: "Synthetic Edge" } });
    });
    await page.route("**/api/extension-devices/pair/approve", async route => {
      approvals++;
      await route.fulfill({ json: { approved: true } });
    });
    await page.goto(`${baseURL}/extension/devices`);
    const input = page.getByLabel(zh ? "插件配对短码" : "Extension pairing code");
    await input.fill("ABCD-EFGH");
    await page.getByRole("button", { name: zh ? "核对设备" : "Review device" }).click();
    await expect(page.getByText(/Synthetic Edge/)).toBeVisible();
    await expect(page.getByText(/Synthetic reader/)).toBeVisible();
    expect(approvals).toBe(0);
    changedAccount = true;
    await page.getByRole("button", { name: zh ? "批准此设备" : "Approve this device" }).click();
    await expect(page.getByRole("status")).toContainText(zh ? "未确认授权" : "Authorization unconfirmed");
    expect(approvals).toBe(0);
    expect(previews).toBe(1);
    const dimensions = await page.evaluate(() => ({
      width: document.documentElement.scrollWidth,
      viewport: innerWidth,
      inputHeight: document.querySelector<HTMLInputElement>("#reader-device-code")!.getBoundingClientRect().height,
    }));
    expect(dimensions.width).toBeLessThanOrEqual(dimensions.viewport);
    expect(dimensions.inputHeight).toBeGreaterThanOrEqual(44);
  });
}

test("short-code approval refreshes the device list and revocation has an explicit recovery", async ({ page, context, baseURL }) => {
  await openConsent(page, context, baseURL!, "en-US", 403);
  let granted = false, revoked = false;
  const deviceId = "00000000-0000-4000-8000-0000000000cd";
  await page.route("**/api/extension-devices", route => route.fulfill({ json: { enabled: true, items: granted && !revoked
    ? [{ id: deviceId, name: "Synthetic Edge", created_at: "2026-11-25T00:00:00Z", expires_at: "2026-12-25T00:00:00Z" }] : [] } }));
  await page.route("**/api/extension-devices/pair/preview", route => route.fulfill({ json: { device_name: "Synthetic Edge" } }));
  await page.route("**/api/extension-devices/pair/approve", async route => {
    granted = true;
    await route.fulfill({ json: { approved: true } });
  });
  await page.route(`**/api/extension-devices/${deviceId}`, async route => {
    expect(route.request().method()).toBe("DELETE");
    revoked = true;
    await route.fulfill({ status: 204 });
  });
  await page.goto(`${baseURL}/extension/devices`);
  await page.getByLabel("Extension pairing code").fill("ABCD-EFGH");
  await page.getByRole("button", { name: "Review device" }).click();
  await page.getByRole("button", { name: "Approve this device" }).click();
  await expect(page.getByRole("status")).toContainText("Approved");
  await expect(page.getByText("Synthetic Edge", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Revoke access" }).click();
  await expect(page.getByText("No authorized extensions.")).toBeVisible();
  expect(revoked).toBe(true);
});

for (const locale of ["en-US", "zh-CN"] as const) {
  test(`${locale}: creating a mapped project needs explicit same-account confirmation and returns the project to that request`, async ({ page, context, baseURL }) => {
    const zh = locale === "zh-CN";
    await openConsent(page, context, baseURL!, locale, 403);
    const device = "00000000-0000-4000-8000-00000000000d", attempt = "00000000-0000-4000-8000-0000000000aa";
    const project = "00000000-0000-4000-8000-00000000000c", name = "海洋 / Ocean & Ice";
    const path = `${baseURL}/extension/import-project#` + new URLSearchParams({ device, owner: userId, name, state: attempt });
    let requests = 0, replyStatus = 409, correctAccount = false;
    await page.route("**/api/auth/session", route => route.fulfill({ json: correctAccount ? session : { ...session, user_id: device } }));
    await page.route("**/api/extension-devices/import-project", async route => {
      requests++;
      expect(route.request().method()).toBe("POST");
      expect(route.request().postDataJSON()).toEqual({ name, device_id: device, expected_user_id: userId });
      await route.fulfill({ status: replyStatus, json: replyStatus === 200 ? { id: project, client } : {} });
    });
    // Don't contact the real browser identity redirect host from this synthetic Web test.
    await page.route(`https://${client}.chromiumapp.org/reader-project**`, route => route.fulfill({ contentType: "text/html", body: "<p>Callback</p>" }));
    await page.goto(path);
    await expect(page.getByText(zh ? /请在 Reader 登录插件连接的账号/ : /Sign in to Reader with the account connected/)).toBeVisible();
    const action = page.getByRole("button", { name: zh ? "确认并返回导入" : "Confirm and return to import" });
    await expect(action).toHaveCount(0);
    await expect(page.getByText(name, { exact: true })).toHaveCount(0);
    correctAccount = true;
    await page.reload(); await expect(action).toBeEnabled();
    await expect(page.getByText(name, { exact: true })).toBeVisible();
    expect(requests).toBe(0);
    await action.click(); await expect(page.getByText(zh ? /名称已用于归档项目/ : /archived or default project uses this name/)).toBeVisible();
    expect(requests).toBe(1);
    replyStatus = 503; await page.reload(); await action.click();
    await expect(page.getByText(zh ? /项目可能已创建/ : /project may already exist/)).toBeVisible();
    await expect(action).toHaveCount(0);
    await expect(page.getByRole("button", { name: zh ? "关闭窗口" : "Close window" })).toBeEnabled();
    expect(requests).toBe(2);
    replyStatus = 200; await page.reload(); await action.click();
    await expect(page).toHaveURL(`https://${client}.chromiumapp.org/reader-project#state=${attempt}&project=${project}`);
    expect(requests).toBe(3);
  });
}

test("installer upgrades in one click, then serves the same local version on an unavailable check", async ({ page, context, baseURL }, info) => {
  const origin = new URL(baseURL!).origin, packet = await neutralArchive(), hash = sha(packet);
  const version = JSON.parse(strFromU8(unzipSync(packet)["manifest.json"])).version;
  await openConsent(page, context, origin, "zh-CN", 403);
  await page.route("**/api/extension-devices", route => route.fulfill({ json: { enabled: true, distribution_enabled: true, items: [] } }));
  const calls: string[] = [];
  await page.route("**/api/extension-distribution/*", async route => {
    const req = route.request(), name = new URL(req.url()).pathname.split("/").pop()!;
    expect((await req.allHeaders())["x-reader-extension-update"]).toBe("1");
    calls.push(name);
    if (name === "status") return route.fulfill({ headers: { "X-Reader-Extension-Status": "local" },
      json: { version: "0.3.9", origin, sha256: "a".repeat(64), stale: true } });
    expect(req.postDataJSON()).toEqual(calls.length === 2 ? { version: "0.3.9", sha256: "a".repeat(64) } : { version, sha256: hash });
    return route.fulfill({ body: packet, headers: { "X-Reader-Install-Origin": origin, "X-Reader-Extension-Version": version,
      "X-Reader-Extension-SHA256": hash, "X-Reader-Extension-Stale": calls.length === 2 ? "0" : "1" } });
  });
  await page.goto(origin + "/extension/devices#install");
  const action = page.getByRole("button", { name: "下载安装包" }), installer = page.locator("#install");
  await expect(installer).toContainText("缓存 0.3.9");
  await expect(installer).toContainText("点击下载会检查更新并打包最新已核验版本");
  await expect(installer).not.toContainText("暂时无法确认");
  await page.screenshot({ path: info.outputPath("installer-cached-version.png") });
  for (let i = 0; i < 2; i++) {
    const event = page.waitForEvent("download");
    await action.click();
    const download = await event;
    expect(download.suggestedFilename()).toContain(`chat-reader-${version}-`);
    const file = info.outputPath(`download-${i}.zip`); await download.saveAs(file);
    const members = unzipSync(await readFile(file));
    expect(JSON.parse(strFromU8(members["manifest.json"])).version).toBe(version);
    expect(strFromU8(members["config.js"])).toBe(`globalThis.READER_ORIGIN="${origin}";\n`);
    await expect(installer).toContainText(version);
    await expect(installer).not.toContainText("缓存");
    await expect(installer).not.toContainText("点击下载会检查更新");
    await expect(installer.getByText(/暂时无法确认/)).toHaveCount(i);
  }
  expect(calls).toEqual(["status", "template", "template"]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: info.outputPath("installer-local-fallback.png") });
});

test("installer refuses downgraded, conflicting, partial or corrupt response snapshots", async ({ page, context, baseURL }) => {
  const origin = new URL(baseURL!).origin, packet = await neutralArchive(), hash = sha(packet);
  const version = JSON.parse(strFromU8(unzipSync(packet)["manifest.json"])).version;
  await openConsent(page, context, origin, "en-US", 403);
  await page.route("**/api/extension-devices", route => route.fulfill({ json: { enabled: true, distribution_enabled: true, items: [] } }));
  let count = 0, downloads = 0;
  page.on("download", () => { downloads++; });
  await page.route("**/api/extension-distribution/status", route => route.fulfill({
    json: { origin, version: ["0.4.0", version, version, "0.3.9"][count], sha256: count === 1 ? "b".repeat(64) : hash, stale: false },
  }));
  await page.route("**/api/extension-distribution/template", route => {
    const headers: Record<string, string> = { "X-Reader-Install-Origin": origin, "X-Reader-Extension-Version": version,
      "X-Reader-Extension-SHA256": hash, "X-Reader-Extension-Stale": "0" };
    if (count === 2) delete headers["X-Reader-Extension-SHA256"];
    if (count === 3) headers["X-Reader-Extension-SHA256"] = "c".repeat(64);
    count++;
    return route.fulfill({ body: packet, headers });
  });
  await page.goto(origin + "/extension/devices#install");
  for (let i = 0; i < 4; i++) {
    if (i) await page.getByRole("button", { name: "Check again" }).click();
    await page.getByRole("button", { name: "Download ZIP" }).click();
    await expect(page.getByText(/No installer was created/)).toBeVisible();
    expect(count).toBe(i + 1); expect(downloads).toBe(0);
  }
});
