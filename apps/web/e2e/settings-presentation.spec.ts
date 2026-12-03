import { expect, test, type Page } from "@playwright/test";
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
      const page = await context.newPage(); await page.goto(base);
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
      await expect(account.getByRole("status")).toContainText(/saved|已保存/);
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
      await backup.getByRole("button", { name: /Restore a conversation archive|恢复单个对话归档/ }).click();
      const archive = page.getByRole("dialog", { name: /Restore conversation archive|恢复对话归档/ });
      await expect(archive.getByTestId("import-file-input")).toHaveAttribute("accept", ".cr");
      // Real legacy archive export -> preview -> worker restore -> canonical messages.
      if (width === 375) {
        const queued = await context.request.post(`${base}/api/conversations/${conversationId}/exports`, { headers });
        expect(queued.status()).toBe(202);
        const job = (await queued.json()).job_id;
        await expect.poll(async () => (await (await context.request.get(`${base}/api/tasks/${job}`)).json()).status).toBe("committed");
        const completed = await (await context.request.get(`${base}/api/tasks/${job}`)).json();
        const file = await context.request.get(`${base}${completed.result.download_url}`);
        expect(file.ok()).toBe(true);
        await archive.getByTestId("import-file-input").setInputFiles({ name: "synthetic.cr", mimeType: "application/octet-stream", buffer: await file.body() });
        await archive.getByTestId("preview-import-button").click();
        await expect(archive.getByTestId("commit-import-button")).toBeEnabled();
        await archive.getByTestId("commit-import-button").click();
        await expect(archive.getByText(/Import complete|导入已完成/, { exact: true })).toBeVisible();
        const conversations = await (await context.request.get(`${base}/api/conversations?scope=all&include_archived=true`)).json();
        expect(conversations).toHaveLength(2);
        expect(conversations.every((item: { message_count: number }) => item.message_count === 2)).toBe(true);
      }
      await page.getByTestId("import-dialog-close").click();
      await page.goto(base);
      if (width < 768) await page.getByRole("button", { name: /^(Open sidebar|打开侧栏)$/ }).click();
      await page.getByRole("button", { name: /^(Import data|导入数据)$/ }).click();
      const importer = page.getByRole("dialog", { name: /^(Import data|导入数据)$/ });
      await expect(importer.getByRole("button", { name: /\.cr/ })).toHaveCount(0);
      await importer.getByTestId("import-file-input").setInputFiles({ name: "wrong.cr", mimeType: "application/octet-stream", buffer: Buffer.from("synthetic") });
      await expect(importer.getByRole("alert")).toContainText(/\.cr/);
      await expect(importer.getByTestId("preview-import-button")).toBeDisabled();
      await importer.getByTestId("import-selected-files").getByRole("button", { name: /^(?:Remove file: wrong\.cr|移除文件：wrong\.cr)$/ }).click();
      // Context is a portable conversation, while .cr still belongs to backup.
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
      expect(restored).toHaveLength(width === 375 ? 3 : 2);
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
