import { expect, test, type Page } from "@playwright/test";
import type { ArchivePreferenceAdoptionRead } from "../lib/types";
import { removeSyntheticAccount, settingsAdmin, settingsAppearance } from "./settings-test-helper";
test.use({ trace: "off", actionTimeout: 20_000 });
test.skip(process.env.E2E_SETTINGS_MAILBOX !== "1", "Requires isolated authenticated PostgreSQL settings fixture");

async function openSettings(page: Page, name: RegExp) {
  const menu = page.getByRole("region", { name: /^(Settings|设置)$/ }).and(page.locator("div"));
  if (!await menu.isVisible()) {
    const settings = page.getByRole("button", { name: /^(Settings|设置)$/ });
    const sidebar = page.getByRole("button", { name: /^(Open sidebar|打开侧栏)$/ });
    await expect(settings.or(sidebar).first()).toBeVisible();
    if (!await settings.isVisible()) await sidebar.click();
    await settings.click();
  }
  await menu.getByRole("button", { name }).click();
  return page.getByRole("dialog");
}

for (const width of [375, 768, 1440]) for (const locale of ["zh-CN", "en-US"]) {
  test(`settings disclosure, identity persistence and archive routing ${width} ${locale}`, async ({ browser, playwright, baseURL }) => {
    test.setTimeout(180_000);
    const base = baseURL!, headers = { Origin: base }, admin = await settingsAdmin(playwright.request, base);
    const context = await browser.newContext({ viewport: { width, height: 900 }, locale, hasTouch: width === 375 });
    let userId: string | undefined;
    try {
      const password = "Synthetic presentation test password";
      const registered = await context.request.post(`${base}/api/auth/register`, { headers, data: { email: `presentation-${crypto.randomUUID()}@example.test`, password, confirm_password: password } });
      expect(registered.status()).toBe(201); userId = (await registered.json()).user_id;
      await settingsAppearance(context.request, base, locale);
      const source = await context.request.post(`${base}/api/conversations`, { headers, data: { title: "Synthetic source", messages: [{ role: "user", content_markdown: "Synthetic question" }, { role: "assistant", content_markdown: "Synthetic answer" }] } });
      expect(source.status()).toBe(201);
      const conversationId = (await source.json()).conversation.id;
      expect((await context.request.post(`${base}/api/conversations/${conversationId}/shares`, { headers, data: { title: "Synthetic shared reading" } })).status()).toBe(200);
      const preferences = await (await context.request.get(`${base}/api/preferences`)).json();
      const pendingChoices: ArchivePreferenceAdoptionRead[] = [
        { id: crypto.randomUUID(), created_at: "2026-12-18T10:00:00Z" },
        { id: crypto.randomUUID(), created_at: "2026-12-18T11:00:00Z" },
      ];
      let remainingChoices = [...pendingChoices];
      const decisions: string[] = [];
      const page = await context.newPage();
      await page.route("**/api/preferences", async route => {
        if (route.request().method() !== "GET") return route.continue();
        await route.fulfill({
          status: 200,
          json: { ...preferences, archive_preference_adoptions: remainingChoices },
        });
      });
      await page.route("**/api/preferences/archive-adoptions/**", async route => {
        const decision = route.request().postDataJSON().decision;
        decisions.push(decision);
        remainingChoices = remainingChoices.slice(1);
        await route.fulfill({
          status: 200,
          json: { ...preferences, archive_preference_adoptions: remainingChoices },
        });
      });
      await page.goto(base);
      const archiveNotice = page.getByRole("complementary", { name: /Archive preference choice|归档偏好选择/ });
      await expect(archiveNotice).toBeVisible();
      await expect(page.getByText(
        locale === "zh-CN" ? "正在加载对话" : "Loading conversations",
        { exact: true },
      )).toHaveCount(0);
      await expect(archiveNotice).toContainText(locale === "zh-CN" ? "待确认 2 份" : "2 decisions pending");
      await expect(archiveNotice).toContainText(locale === "zh-CN" ? "当前设置未被覆盖" : "Your settings are unchanged");
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      if (process.env.E2E_SETTINGS_SCREENSHOTS) {
        await page.screenshot({ path: `${process.env.E2E_SETTINGS_SCREENSHOTS}/archive-preferences-${width}-${locale}.png` });
      }
      await archiveNotice.getByRole("button", { name: locale === "zh-CN" ? "保留当前设置" : "Keep current settings" }).click();
      await expect(archiveNotice).toContainText(locale === "zh-CN" ? "待确认 1 份" : "1 decision pending");
      await expect(archiveNotice).toBeFocused();
      // The test account is authenticated; the ordinary login route redirects
      // back home as soon as its session check finishes. Explicit reauth keeps
      // this public route stable while verifying the private banner is hidden.
      await page.goto(`${base}/login?reauth=1`);
      await expect(page).toHaveURL(`${base}/login?reauth=1`);
      await expect(archiveNotice).toHaveCount(0);
      await page.goto(base);
      await expect(archiveNotice).toBeVisible();
      await archiveNotice.getByRole("button", { name: locale === "zh-CN" ? "应用归档偏好" : "Apply archived preferences" }).click();
      await expect(archiveNotice.getByRole("status")).toContainText(locale === "zh-CN" ? "已应用归档偏好" : "Archived preferences applied");
      await expect(archiveNotice).toHaveCount(1);
      expect(decisions).toEqual(["keep", "adopt"]);
      const skillName = `本机导出 ${"long-name".repeat(12)}`;
      remainingChoices = [{
        id: crypto.randomUUID(), created_at: "2026-12-18T12:00:00Z",
        skill_category: "EXPORT_CONTEXT", skill_names: { en: skillName, "zh-CN": skillName },
      }];
      await page.reload();
      await expect(archiveNotice).toContainText(skillName);
      await expect(archiveNotice).toContainText(locale === "zh-CN" ? "接续上下文" : "Continue context");
      await expect(archiveNotice.getByRole("button", { name: /应用归档偏好|Apply archived preferences/ })).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      if (process.env.E2E_SETTINGS_SCREENSHOTS) {
        await page.screenshot({ path: `${process.env.E2E_SETTINGS_SCREENSHOTS}/archive-skill-${width}-${locale}.png` });
      }
      const applySkill = archiveNotice.getByRole("button", { name: /使用归档 Skill|Use archived Skill/ });
      await applySkill.focus();
      await applySkill.press("Enter");
      await expect(archiveNotice.getByRole("status")).toContainText(locale === "zh-CN" ? "已应用归档中的 Skill" : "Archived Skill selection applied");
      await expect(archiveNotice).toBeFocused();
      expect(decisions).toEqual(["keep", "adopt", "adopt_skill"]);
      const shares = await openSettings(page, /^(My shares|我的分享)$/);
      const row = shares.getByRole("article", { name: "Synthetic shared reading" });
      await expect(row).toBeVisible();
      await expect(row.getByText(/Public link|公开链接/, { exact: true })).toHaveCount(0);
      const status = row.getByRole("button", { name: /^(Active|有效)$/ });
      await status.hover();
      await expect(row.getByRole("tooltip")).toContainText(/Entire conversation|整个对话/);
      await row.getByRole("tooltip").hover();
      await expect(row.getByRole("tooltip")).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(row.getByRole("tooltip")).toHaveCount(0);
      await expect(shares).toBeVisible();
      await page.mouse.move(1, 1);
      await expect(row.getByRole("tooltip")).toHaveCount(0);
      await status.focus();
      await expect(row.getByRole("tooltip")).toContainText(/No expiry|永久有效/);
      await page.keyboard.press("Escape");
      await expect(row.getByRole("tooltip")).toHaveCount(0);
      await expect(shares).toBeVisible();
      if (width === 375) await status.tap(); else await status.click();
      await expect(row.getByRole("tooltip")).toBeVisible();
      const rect = await row.getByRole("tooltip").boundingBox();
      expect(rect!.x).toBeGreaterThanOrEqual(0); expect(rect!.x + rect!.width).toBeLessThanOrEqual(width);
      await shares.getByRole("heading", { name: /My shares|我的分享/, exact: true }).click();
      await expect(row.getByRole("tooltip")).toHaveCount(0);
      if (process.env.E2E_SETTINGS_SCREENSHOTS) await page.screenshot({ path: `${process.env.E2E_SETTINGS_SCREENSHOTS}/shares-${width}-${locale}.png` });
      await page.keyboard.press("Escape");

      const account = await openSettings(page, /^(Account & security|账户与安全)$/);
      const name = account.getByRole("textbox", { name: /Display name|显示名称/ });
      await name.fill("Synthetic Reader");
      await account.getByRole("button", { name: /Save account details|保存账户信息/ }).click();
      await expect(account.getByRole("status").filter({ hasText: /Account details saved|账户信息已保存/ })).toContainText(/saved|已保存/);
      expect((await (await context.request.get(`${base}/api/auth/me`)).json()).display_name).toBe("Synthetic Reader");
      const emailRect = await account.getByLabel(/^(Email|邮箱)$/).boundingBox(), nameRect = await name.boundingBox();
      if (width >= 768) expect(Math.abs(emailRect!.y - nameRect!.y)).toBeLessThan(2);
      else expect(nameRect!.y).toBeGreaterThan(emailRect!.y);
      await expect(account.getByText(/Account status|账户状态/, { exact: true })).toHaveCount(0);
      if (process.env.E2E_SETTINGS_SCREENSHOTS) await page.screenshot({ path: `${process.env.E2E_SETTINGS_SCREENSHOTS}/account-${width}-${locale}.png` });
      await page.keyboard.press("Escape");

      const help = await openSettings(page, /^(Help & diagnostics|帮助与诊断)$/);
      await expect(help.getByText(/Connected to server|已连接服务器/, { exact: true })).toBeVisible();
      const footer = help.locator("footer");
      await expect(footer.getByRole("button", { name: /^(Check again|重新检查)$/ })).toBeVisible();
      await expect(footer).toContainText(/Offline startup:|离线启动：/);
      await expect(footer).toContainText(/Offline access until:|离线授权至：/);
      await expect(help.getByText(/Web build|网页构建|\bAPI\b|Version updates|版本更新/)).toHaveCount(0);
      await expect(help.getByText(/Check your environment|查看当前环境/)).toHaveCount(0);
      if (process.env.E2E_SETTINGS_SCREENSHOTS) await page.screenshot({ path: `${process.env.E2E_SETTINGS_SCREENSHOTS}/help-${width}-${locale}.png` });
      await page.keyboard.press("Escape");

      const backup = await openSettings(page, /Data.*backup|数据与备份|Data archive|数据归档/);
      await backup.getByRole("button", { name: /^(Restore archive|恢复归档)$/ }).click();
      await expect(backup.getByRole("button", { name: /Restore a conversation archive|恢复单个对话归档/ })).toHaveCount(0);
      await expect(backup.getByLabel(/Personal archive file|个人归档文件/)).toHaveAttribute("accept", ".cr");
      if (process.env.E2E_SETTINGS_SCREENSHOTS) await page.screenshot({ path: `${process.env.E2E_SETTINGS_SCREENSHOTS}/personal-restore-${width}-${locale}.png` });
      await page.goto(base);
      if (width < 768) await page.getByRole("button", { name: /^(Open sidebar|打开侧栏)$/ }).click();
      await page.getByRole("button", { name: /^(Import data|导入数据)$/ }).click();
      const importer = page.getByRole("dialog", { name: /^(Import data|导入数据)$/ });
      await expect(importer.getByRole("button", { name: /\.cr/ })).toHaveCount(0);
      await importer.getByTestId("import-file-input").setInputFiles({ name: "wrong.cr", mimeType: "application/octet-stream", buffer: Buffer.from("synthetic") });
      await expect(importer.getByRole("alert")).toContainText(/\.cr/);
      await expect(importer.getByTestId("preview-import-button")).toBeDisabled();
      await importer.getByTestId("import-selected-files").getByRole("button", { name: /^(?:Remove file: wrong\.cr|移除文件：wrong\.cr)$/ }).click();
      // Context is a portable conversation. Personal and system .cr archives
      // use their dedicated backup restore flows, not ordinary import.
      // Exercise the real exporter, upload, analysis and worker commit, not a
      // forged preview or a file-extension-only acceptance assertion.
      const queuedContext = await context.request.post(`${base}/api/conversations/${conversationId}/exports?background=true`, {
        headers, data: { format: "context_package", context_scope: "full_conversation",
          context_attachment_policy: "include", continuation_policy: "raw_only" },
      });
      expect(queuedContext.status()).toBe(202);
      const contextJob = (await queuedContext.json()).job_id;
      await expect.poll(async () => (await (await context.request.get(`${base}/api/tasks/${contextJob}`)).json()).status).toBe("committed");
      const contextDone = await (await context.request.get(`${base}/api/tasks/${contextJob}`)).json();
      const contextFile = await context.request.get(`${base}${contextDone.result.download_url}`);
      expect(contextFile.ok()).toBe(true);
      await importer.getByTestId("import-file-input").setInputFiles({ name: "synthetic.context.zip", mimeType: "application/zip", buffer: await contextFile.body() });
      await importer.getByTestId("preview-import-button").click();
      await expect(importer.getByTestId("commit-import-button")).toBeEnabled();
      await importer.getByTestId("commit-import-button").click();
      await expect(importer.getByTestId("import-completion-summary")).toBeVisible();
      const restored = await (await context.request.get(`${base}/api/conversations?scope=all&include_archived=true`)).json();
      // Backend conversation count is independent of viewport and locale: one
      // original plus one imported copy.
      expect(restored).toHaveLength(2);
      expect(restored.every((item: { message_count: number }) => item.message_count === 2)).toBe(true);
      if (width === 375 && locale === "zh-CN") {
        await page.goto(`${base}/conversations/${conversationId}`);
        await page.locator('[data-reader-more-actions="true"]').filter({ visible: true }).first().click();
        await page.getByRole("button", { name: "追加内容", exact: true }).click();
        const append = page.getByRole("dialog", { name: "追加内容", exact: true });
        await expect(append).toContainText("追加到末尾：");
        await expect(append.getByRole("combobox")).toHaveCount(0);
        await append.getByRole("radio").first().check();
        await append.getByRole("button", { name: "预览追加内容", exact: true }).click();
        await append.getByRole("button", { name: "追加 2 条消息", exact: true }).click();
        const consent = append.getByRole("checkbox", { name: "我了解这些新增消息会出现在实时分享中。", exact: true });
        await expect(consent).toBeVisible();
        const unchanged = await (await context.request.get(`${base}/api/conversations/${conversationId}`)).json();
        expect(unchanged.message_count).toBe(2);
        await consent.check();
        await append.getByRole("button", { name: "确认追加 2 条消息", exact: true }).click();
        await expect(append.getByText("已追加 2 条消息，跳过 0 条重复消息。", { exact: true })).toBeVisible();
        await append.getByRole("button", { name: "完成，返回阅读", exact: true }).click();
        await expect(append).toHaveCount(0);
        await expect(page).toHaveURL(`${base}/conversations/${conversationId}`);
        const after = await (await context.request.get(`${base}/api/conversations?scope=all&include_archived=true`)).json();
        expect(after.find((item: { id: string }) => item.id === conversationId).message_count).toBe(4);
        expect(after.filter((item: { id: string }) => item.id !== conversationId).every((item: { message_count: number }) => item.message_count === 2)).toBe(true);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    } finally {
      await context.close();
      if (userId) await removeSyntheticAccount(admin, userId);
      await admin.dispose();
    }
  });
}
