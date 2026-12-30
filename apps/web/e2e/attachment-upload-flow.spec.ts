import { openReaderAction } from "./reader-actions";
import { expect, test, type APIRequestContext, type APIResponse, type Page } from "@playwright/test";

const runUploadFlow = process.env.E2E_ATTACHMENT_UPLOAD === "1";

test.skip(!runUploadFlow, "E2E_ATTACHMENT_UPLOAD=1 is required");

async function createConversation(request: APIRequestContext): Promise<{ conversationId: string; messageId: string }> {
  const suffix = crypto.randomUUID().slice(0, 8);
  const preview = await request.post("/api/imports/preview", {
    multipart: {
      files: {
        name: `attachment-upload-${suffix}.json`,
        mimeType: "application/json",
        buffer: Buffer.from(JSON.stringify({
          metadata: { title: `Attachment upload ${suffix}`, powered_by: "ChatGPT Exporter" },
          messages: [{ role: "Prompt", say: "Attachment upload browser fixture." }],
        })),
      },
    },
  });
  expect(preview.ok()).toBeTruthy();
  const importId = (await preview.json()).import_id as string;
  const commit = await request.post(`/api/imports/${importId}/commit`);
  expect(commit.ok()).toBeTruthy();
  const commitBody = (await commit.json()) as { conversation_ids: string[] };
  let conversationId = commitBody.conversation_ids[0];
  const deadline = Date.now() + 180_000;
  while (!conversationId && Date.now() < deadline) {
    const statusResponse = await request.get(`/api/imports/${importId}/status`);
    expect(statusResponse.ok()).toBeTruthy();
    const importStatus = (await statusResponse.json()) as {
      status: string;
      conversation_ids: string[];
      error_message?: string;
    };
    if (importStatus.status === "committed") {
      conversationId = importStatus.conversation_ids[0];
      break;
    }
    if (importStatus.status === "failed") {
      throw new Error(importStatus.error_message ?? "Attachment upload fixture import failed");
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  if (!conversationId) {
    throw new Error("Attachment upload fixture import timed out");
  }
  const window = await request.get(`/api/conversations/${conversationId}/message-window?limit=10&include_blocks=true`);
  expect(window.ok()).toBeTruthy();
  return { conversationId, messageId: (await window.json()).items[0].id as string };
}

async function openSourceEditor(page: Page, messageId: string): Promise<void> {
  const message = page.locator(`#message-${messageId}`);
  await expect(message).toBeVisible();
  await message.getByRole("button", { name: /Edit Markdown source|编辑 Markdown 源码/ }).click();
  await expect(page.getByTestId("source-editor-codemirror")).toBeVisible();
}

async function replaceSourceText(page: Page, text: string): Promise<void> {
  const editor = page.getByTestId("source-editor-codemirror").locator(".cm-content");
  await expect(editor).toBeVisible();
  await editor.click();
  await page.keyboard.press("Control+A");
  await page.keyboard.insertText(text);
  await expect(editor).toContainText(text);
  await expect(editor).not.toContainText("cr-asset://");
}

function waitForMessagePatch(page: Page, messageId: string) {
  return page.waitForResponse((response) =>
    response.request().method() === "PATCH"
    && new URL(response.url()).pathname === `/api/messages/${messageId}`,
  );
}

async function expectSaveSettled(page: Page, saved: ReturnType<typeof waitForMessagePatch>): Promise<void> {
  expect((await saved).ok()).toBeTruthy();
  await expect(page.getByTestId("source-editor-create-version")).not.toContainText(/Saving|保存中/);
}

async function saveNewVersion(page: Page, messageId: string): Promise<void> {
  const saveButton = page.getByTestId("source-editor-create-version");
  await expect(saveButton).toBeEnabled();
  const saved = waitForMessagePatch(page, messageId);
  await saveButton.click();
  await expectSaveSettled(page, saved);
}

async function deleteConversation(request: APIRequestContext, conversationId: string): Promise<void> {
  let lastStatus = 0;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    let response: APIResponse;
    try {
      response = await request.delete(`/api/conversations/${conversationId}`);
    } catch (error) {
      if (error instanceof Error && /\bECONNRESET\b/.test(error.message)) {
        // A lost response does not establish the DELETE outcome. Read only the
        // same fixture; uncertain or denied readback must preserve the failure.
        const remaining = await request.get(`/api/conversations/${conversationId}`).catch(() => null);
        if (remaining?.status() === 404) return;
      }
      throw error;
    }
    lastStatus = response.status();
    if (response.ok()) {
      expect((await request.get(`/api/conversations/${conversationId}`)).status()).toBe(404);
      return;
    }
    if (lastStatus !== 500) {
      break;
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`Conversation cleanup failed with HTTP ${lastStatus}`);
}

type LocatorAttachment = {
  id: string;
  display_name: string;
  occurrence_count: number;
  scan_status: string;
  occurrences: Array<{
    occurrence_key: string;
    is_current_version: boolean;
  }>;
};

async function openConversationFiles(page: Page): Promise<void> {
  if ((page.viewportSize()?.width ?? 1280) < 768) {
    await page.getByRole("button", { name: /More|更多/, exact: true }).click();
  } else {
    await page.getByRole("button", { name: /Message actions|消息操作/ }).click();
  }
  await openReaderAction(page, "conversation-files");
  await expect(page.getByTestId("conversation-files-panel")).toBeVisible();
}

for (const surface of ["files", "editor"] as const) {
  test(`storage failure after receiving an attachment reuses the same upload from ${surface}`, async ({ page }) => {
    const { conversationId, messageId } = await createConversation(page.request);
    const attempts: string[][] = [];
    let uploads = 0;
    try {
      page.on("request", request => {
        if (request.method() === "POST" && /\/attachment-upload-sessions\/[^/]+\/items\?/.test(request.url())) uploads++;
      });
      await page.route(`**/api/conversations/${conversationId}/attachments`, async route => {
        if (route.request().method() !== "POST") return route.continue();
        attempts.push(route.request().postDataJSON().upload_item_ids);
        if (attempts.length === 1) {
          return route.fulfill({ status: 507, json: { detail: { code: "IMPORT_STORAGE_FULL" } } });
        }
        return route.continue();
      });
      await page.setViewportSize({ width: 375, height: 850 });
      await page.goto(`/conversations/${conversationId}`);
      if (surface === "files") await openConversationFiles(page);
      else {
        await page.locator(`#message-${messageId}`).getByTestId("mobile-message-actions-trigger").click();
        await openSourceEditor(page, messageId);
      }
      await page.getByTestId(surface === "files" ? "conversation-files-upload-input" : "source-editor-attachment-input")
        .setInputFiles({ name: "checked.txt", mimeType: "text/plain", buffer: Buffer.from("synthetic") });
      await expect(page.getByText(/服务器空间不足|Server storage is full/)).toBeVisible();
      const saved = page.waitForResponse(response => response.request().method() === "POST"
        && response.url().endsWith(`/api/conversations/${conversationId}/attachments`));
      await page.getByRole("button", {
        name: surface === "files" ? /将已上传的 1 个文件加入对话|Add 1 uploaded files/ : /^(重试|Retry)$/,
      }).click();
      expect((await saved).status()).toBe(201);
      expect(uploads).toBe(1);
      expect(attempts[0]).toHaveLength(1);
      expect(attempts).toEqual([attempts[0], attempts[0]]);
      const response = await page.request.get(`/api/conversations/${conversationId}/attachments`);
      expect((await response.json()).items).toHaveLength(1);
    } finally {
      await deleteConversation(page.request, conversationId);
    }
  });

  test(`busy attachment staging retries the same item once from ${surface}`, async ({ page }) => {
    const { conversationId, messageId } = await createConversation(page.request);
    const attempts: string[] = [];
    let checks = 0;
    try {
      await page.route(/\/api\/attachment-upload-sessions\/[^/]+\/items\?request_id=/, async route => {
        attempts.push(route.request().url());
        if (attempts.length === 1) {
          return route.fulfill({ status: 429, json: { detail: {
            code: surface === "files" ? "UPLOAD_STAGING_BUSY" : "UPLOAD_QUEUE_FULL",
          } } });
        }
        await route.continue();
      });
      page.on("request", request => {
        if (request.method() === "GET" && /\/api\/attachment-upload-sessions\/[^/]+$/.test(request.url())) checks++;
      });
      await page.setViewportSize({ width: 375, height: 850 });
      await page.goto(`/conversations/${conversationId}`);
      if (surface === "files") await openConversationFiles(page);
      else {
        await page.locator(`#message-${messageId}`).getByTestId("mobile-message-actions-trigger").click();
        await openSourceEditor(page, messageId);
      }
      await page.getByTestId(surface === "files" ? "conversation-files-upload-input" : "source-editor-attachment-input")
        .setInputFiles({ name: "retry-busy.txt", mimeType: "text/plain", buffer: Buffer.from("synthetic") });
      await expect(page.getByText(/服务器繁忙，文件尚未保存|Server busy\. The file was not saved/)).toBeVisible();
      const retry = page.getByRole("button", {
        name: surface === "files" ? /^(重试此文件|Retry this file)$/ : /^(重试|Retry)$/,
      });
      const saved = page.waitForResponse(response => response.request().method() === "POST"
        && response.url().endsWith(`/api/conversations/${conversationId}/attachments`));
      await retry.click();
      expect((await saved).status()).toBe(201);
      expect(checks).toBe(0);
      expect(attempts).toHaveLength(2);
      expect(attempts[1]).toBe(attempts[0]);
      const response = await page.request.get(`/api/conversations/${conversationId}/attachments`);
      expect(response.status()).toBe(200);
      expect((await response.json()).items).toHaveLength(1);
    } finally {
      await deleteConversation(page.request, conversationId);
    }
  });

  test(`a missing staging receipt releases the original ${surface} retry`, async ({ page }) => {
    const { conversationId, messageId } = await createConversation(page.request);
    const sessions: string[] = [];
    const attempts: string[] = [];
    try {
      page.on("request", request => {
        if (request.method() === "POST" && request.url().endsWith("/attachment-upload-sessions")) {
          sessions.push(request.postDataJSON().request_id);
        }
      });
      await page.route(/\/api\/attachment-upload-sessions\/[^/]+\/items\?request_id=/, async route => {
        attempts.push(route.request().url());
        if (attempts.length === 1) return route.fulfill({ status: 503, body: "Interrupted" });
        await route.continue();
      });
      await page.route(/\/api\/attachment-upload-sessions\/[^/]+$/, route => route.fulfill({
        status: 404, json: { detail: "Upload session not found." },
      }), { times: 1 });
      await page.goto(`/conversations/${conversationId}`);
      if (surface === "files") await openConversationFiles(page);
      else await openSourceEditor(page, messageId);
      await page.getByTestId(surface === "files" ? "conversation-files-upload-input" : "source-editor-attachment-input")
        .setInputFiles({ name: "missing-session.txt", mimeType: "text/plain", buffer: Buffer.from("synthetic") });
      const checked = page.waitForResponse(response => response.request().method() === "GET"
        && /\/api\/attachment-upload-sessions\/[^/]+$/.test(response.url()));
      await page.getByRole("button", {
        name: surface === "files" ? /^(核对提交结果|Check result)$/ : /^(重试|Retry)$/,
      }).click();
      expect((await checked).status()).toBe(404);
      expect(attempts).toHaveLength(1);
      const saved = page.waitForResponse(response => response.request().method() === "POST"
        && response.url().endsWith(`/api/conversations/${conversationId}/attachments`));
      await page.getByRole("button", {
        name: surface === "files" ? /^(重试此文件|Retry this file)$/ : /^(重试|Retry)$/,
      }).press("Enter");
      expect((await saved).status()).toBe(201);
      expect(sessions).toHaveLength(2);
      expect(sessions[0]).toBeTruthy();
      expect(sessions[1]).toBe(sessions[0]);
      expect(attempts).toHaveLength(2);
      expect(attempts[1]).toBe(attempts[0]);
    } finally {
      await deleteConversation(page.request, conversationId);
    }
  });
}

test("a generic 429 after item acceptance still requires reading the original receipt", async ({ page }) => {
  const { conversationId } = await createConversation(page.request);
  let attempts = 0;
  try {
    await page.route(/\/api\/attachment-upload-sessions\/[^/]+\/items\?request_id=/, async route => {
      attempts++;
      const accepted = await route.fetch();
      expect(accepted.status()).toBe(201);
      await route.fulfill({ status: 429, json: { detail: "Proxy busy" } });
    });
    await page.goto(`/conversations/${conversationId}`);
    await openConversationFiles(page);
    await page.getByTestId("conversation-files-upload-input").setInputFiles({
      name: "uncertain.txt", mimeType: "text/plain", buffer: Buffer.from("synthetic acceptance"),
    });
    const panel = page.getByTestId("conversation-files-panel");
    await expect(panel.getByRole("button", { name: /^(重试此文件|Retry this file)$/ })).toHaveCount(0);
    await panel.getByRole("button", { name: /^(核对提交结果|Check result)$/ }).click();
    await panel.getByRole("button", { name: /将已上传的 1 个文件加入对话|Add 1 uploaded files/ }).click();
    await expect(panel.getByTestId("conversation-file-row")).toHaveCount(1);
    expect(attempts).toBe(1);
  } finally {
    await deleteConversation(page.request, conversationId);
  }
});

async function expectExactAttachmentOccurrence(page: Page, attachmentId: string, occurrenceKey: string): Promise<void> {
  await expect(page.getByTestId("conversation-files-panel")).toHaveCount(0);
  await expect(page.getByRole("dialog", { name: /inline-image\.png|later-file\.txt/ })).toHaveCount(0);
  await expect(page.locator(
    `[data-attachment-id="${attachmentId}"][data-occurrence-key="${occurrenceKey}"]`,
  ).first()).toBeInViewport();
}

async function verifyDirectAttachmentLocate(
  page: Page,
  single: LocatorAttachment,
  multiple: LocatorAttachment,
): Promise<void> {
  const singleOccurrence = single.occurrences[0];
  const currentMultipleOccurrence = multiple.occurrences.find((occurrence) => occurrence.is_current_version);
  expect(singleOccurrence).toBeTruthy();
  expect(currentMultipleOccurrence).toBeTruthy();

  await openConversationFiles(page);
  const singleRow = page.getByTestId("conversation-file-row").filter({ hasText: single.display_name });
  await singleRow.getByRole("button", { name: "Locate in conversation" }).click();
  await expectExactAttachmentOccurrence(page, single.id, singleOccurrence.occurrence_key);

  await openConversationFiles(page);
  const multipleRow = page.getByTestId("conversation-file-row").filter({ hasText: multiple.display_name });
  await multipleRow.getByRole("button", { name: "Show references" }).click();
  await expect(multipleRow.getByRole("list", { name: "Message references" })).toBeVisible();
  await multipleRow.getByRole("button").filter({ hasText: /Current|当前/ }).click();
  await expectExactAttachmentOccurrence(page, multiple.id, currentMultipleOccurrence!.occurrence_key);
}

async function verifyFileMenuDismissal(page: Page, attachment: LocatorAttachment): Promise<void> {
  await openConversationFiles(page);
  const panel = page.getByTestId("conversation-files-panel");
  const row = panel.getByTestId("conversation-file-row").filter({ hasText: attachment.display_name });
  const trigger = row.getByRole("button", { name: /More file actions|更多文件操作/ });

  await trigger.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
  await expect(row.getByRole("menu")).toBeVisible();
  await panel.locator("p").first().click();
  await expect(row.getByRole("menu")).toHaveCount(0);
  await expect(trigger).toBeFocused();

  await trigger.click();
  await page.keyboard.press("Escape");
  await expect(row.getByRole("menu")).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await page.getByTestId("conversation-files-workspace").getByRole("button", { name: /Close|关闭/ }).click();
}

test("uploads, inserts, versions, and reuses conversation attachments", async ({ page }) => {
  test.setTimeout(180_000);
  const { conversationId, messageId } = await createConversation(page.request);
  const tinyPng = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=", "base64");

  try {
    await page.goto(`/conversations/${conversationId}`);
    await openSourceEditor(page, messageId);
    await page.getByTestId("source-editor-attachment-input").setInputFiles({
      name: "inline-image.png",
      mimeType: "image/png",
      buffer: tinyPng,
    });
    await expect(page.getByTestId("source-editor-attachment-drafts").getByText(/附件 · 1 个.*已准备保存|Attachments · 1.*Ready to save/)).toBeVisible();
    await saveNewVersion(page, messageId);
    await expect(page.getByTestId("source-editor-create-version")).toContainText(/v3/);
    await page.getByRole("button", { name: /Reading mode|阅读模式/ }).click();

    const message = page.locator(`#message-${messageId}`);
    await expect(message.getByTestId("attachment-block")).toHaveCount(1);

    await page.getByRole("button", { name: /Message actions|消息操作/ }).click();
    await openReaderAction(page, "conversation-files");
    await expect(page.getByTestId("conversation-files-panel")).toBeVisible();
    await page.getByTestId("conversation-files-upload-input").setInputFiles({
      name: "later-file.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Added later and inserted from the conversation file picker.\n"),
    });
    await expect.poll(async () => {
      const response = await page.request.get(`/api/conversations/${conversationId}/attachments`);
      return ((await response.json()) as { items: unknown[] }).items.length;
    }).toBe(2);
    await page.getByTestId("conversation-files-workspace").getByRole("button", { name: /Close|关闭/ }).click();
    await expect(page.getByTestId("conversation-files-workspace")).toHaveCount(0);

    await openSourceEditor(page, messageId);
    // The opening caret can be on the existing image reference. Choosing a
    // file there deliberately replaces that occurrence; move to ordinary
    // source text when this test intends to insert a second attachment.
    await page.getByTestId("source-editor-codemirror").locator(".cm-content").click();
    await page.keyboard.press("Control+End");
    await page.getByRole("button", { name: /Choose conversation file|选择当前对话文件/ }).click();
    await expect(page.getByTestId("source-editor-attachment-picker")).toBeVisible();
    await expect(page.getByLabel(/Replace all references in this message|替换本条消息中全部引用/)).toHaveCount(0);
    await page.getByRole("button", { name: /Insert later-file\.txt at cursor|在光标处插入 later-file\.txt/ }).click();
    await saveNewVersion(page, messageId);
    await expect(page.getByTestId("source-editor-create-version")).toContainText(/v4/);
    await page.getByRole("button", { name: /Reading mode|阅读模式/ }).click();
    await expect(message.getByTestId("attachment-block")).toHaveCount(2);

    const attachmentResponse = await page.request.get(`/api/conversations/${conversationId}/attachments`);
    const attachments = ((await attachmentResponse.json()) as { items: LocatorAttachment[] }).items;
    expect(attachments).toHaveLength(2);
    expect(attachments.reduce((sum, item) => sum + item.occurrence_count, 0)).toBe(3);
    expect(attachments.every((item) => item.scan_status === "scanner_disabled")).toBeTruthy();

    const single = attachments.find((item) => item.display_name === "later-file.txt");
    const multiple = attachments.find((item) => item.display_name === "inline-image.png");
    expect(single?.occurrences).toHaveLength(1);
    expect(multiple?.occurrences).toHaveLength(2);

    await test.step("desktop locates single and repeated references without opening file details", async () => {
      await page.setViewportSize({ width: 1440, height: 900 });
      await verifyDirectAttachmentLocate(page, single!, multiple!);
    });

    await test.step("file More menu dismisses outside and with Escape while restoring its trigger", async () => {
      await verifyFileMenuDismissal(page, single!);
    });

    await test.step("mobile locates single and repeated references through the same contract", async () => {
      await page.setViewportSize({ width: 390, height: 844 });
      await verifyDirectAttachmentLocate(page, single!, multiple!);
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await message.getByRole("button", { name: /Previous version|上一版/ }).click();
    await expect(message.getByTestId("attachment-block")).toHaveCount(1);
    await message.getByRole("button", { name: /Next version|下一版/ }).click();
    await expect(message.getByTestId("attachment-block")).toHaveCount(2);
  } finally {
    await deleteConversation(page.request, conversationId);
  }
});

test("drops and pastes files at the source cursor with independent upload drafts", async ({ page }) => {
  const { conversationId, messageId } = await createConversation(page.request);
  try {
    await page.goto(`/conversations/${conversationId}`);
    await openSourceEditor(page, messageId);
    const editor = page.getByTestId("source-editor-codemirror").locator(".cm-content");
    await editor.click({ position: { x: 48, y: 20 } });

    await page.evaluate(() => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(["dropped attachment\n"], "dropped.txt", { type: "text/plain" }));
      const content = document.querySelector("[data-testid='source-editor-codemirror'] .cm-content");
      if (!content) throw new Error("CodeMirror content not found");
      content.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: transfer, clientX: 48, clientY: 20 }));
    });
    const droppedDraft = page.getByTestId("source-editor-attachment-drafts").getByText("dropped.txt").first();
    await expect(droppedDraft).toBeVisible();
    await expect(page.getByRole("dialog", { name: /Import data|导入数据/ })).toHaveCount(0);
    await expect(page.getByTestId("workspace-file-drop-overlay")).toHaveCount(0);
    await expect(page.getByTestId("source-editor-attachment-drafts").getByText(/附件 · 1 个.*已准备保存|Attachments · 1.*Ready to save/)).toBeVisible();

    await page.evaluate(() => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(["pasted attachment\n"], "pasted.txt", { type: "text/plain" }));
      const content = document.querySelector("[data-testid='source-editor-codemirror'] .cm-content");
      if (!content) throw new Error("CodeMirror content not found");
      content.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData: transfer }));
    });
    await expect(page.getByTestId("source-editor-attachment-drafts").getByText(/附件 · 2 个.*已准备保存|Attachments · 2.*Ready to save/)).toBeVisible();
    await saveNewVersion(page, messageId);
    await expect(page.getByTestId("source-editor-create-version")).toContainText(/v3/);
    const attachments = await page.request.get(`/api/conversations/${conversationId}/attachments`);
    expect((await attachments.json()).items).toHaveLength(2);
    await page.getByRole("button", { name: /Reading mode|阅读模式/ }).click();
    await expect(page.locator(`#message-${messageId}`).getByTestId("attachment-block")).toHaveCount(2);
  } finally {
    await deleteConversation(page.request, conversationId);
  }
});

test("asks before placing a dropped attachment inside a fenced code block", async ({ page }) => {
  const { conversationId, messageId } = await createConversation(page.request);
  try {
    await page.goto(`/conversations/${conversationId}`);
    await openSourceEditor(page, messageId);
    const editor = page.getByTestId("source-editor-codemirror").locator(".cm-content");
    await editor.click();
    await page.keyboard.press("Control+A");
    await page.keyboard.insertText("Before\n\n```ts\nconst value = 1;\n```\n\nAfter");
    const codeLine = page.getByTestId("source-editor-codemirror").locator(".cm-line").filter({ hasText: "const value = 1;" });
    const box = await codeLine.boundingBox();
    expect(box).not.toBeNull();
    await page.evaluate(({ x, y }) => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(["code evidence\n"], "code-evidence.txt", { type: "text/plain" }));
      const content = document.querySelector("[data-testid='source-editor-codemirror'] .cm-content");
      if (!content) throw new Error("CodeMirror content not found");
      content.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: transfer, clientX: x, clientY: y }));
    }, { x: box!.x + 20, y: box!.y + box!.height / 2 });

    await expect(page.getByTestId("source-editor-code-drop-choice")).toBeVisible();
    await page.getByRole("button", { name: /Insert after code block|插入到代码块之后/ }).click();
    await expect(page.getByTestId("source-editor-code-drop-choice")).toHaveCount(0);
    await expect(page.getByTestId("source-editor-attachment-drafts").getByText(/code-evidence\.txt/).first()).toBeVisible();
    await saveNewVersion(page, messageId);
    await page.getByRole("button", { name: /Reading mode|阅读模式/ }).click();
    await expect(page.locator(`#message-${messageId}`).getByTestId("attachment-block")).toHaveCount(1);
  } finally {
    await deleteConversation(page.request, conversationId);
  }
});

test("keeps completed unsaved uploads as unplaced conversation files on close", async ({ page }) => {
  const { conversationId, messageId } = await createConversation(page.request);
  try {
    await page.goto(`/conversations/${conversationId}`);
    await openSourceEditor(page, messageId);
    await page.getByTestId("source-editor-attachment-input").setInputFiles({
      name: "keep-unplaced.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("keep this file in the conversation\n"),
    });
    await expect(page.getByTestId("source-editor-create-version")).toBeEnabled();
    await page.getByRole("button", { name: /Reading mode|阅读模式/ }).click();
    await page.getByRole("button", { name: /Keep files and close|保留文件并关闭/ }).click();
    await expect(page.getByTestId("source-editor-codemirror")).toHaveCount(0);

    await expect.poll(async () => {
      const response = await page.request.get(`/api/conversations/${conversationId}/attachments`);
      const items = (await response.json()).items as Array<{ is_used: boolean }>;
      return { count: items.length, used: items[0]?.is_used };
    }).toEqual({ count: 1, used: false });
    await expect(page.locator(`#message-${messageId}`).getByTestId("attachment-block")).toHaveCount(0);
  } finally {
    await deleteConversation(page.request, conversationId);
  }
});

test("drags an existing conversation file into source, keeps removed references' files, and explicitly detaches", async ({ page }) => {
  const { conversationId, messageId } = await createConversation(page.request);
  try {
    await page.goto(`/conversations/${conversationId}`);
    await page.getByRole("button", { name: /Message actions|消息操作/ }).click();
    await openReaderAction(page, "conversation-files");
    await expect(page.getByTestId("conversation-files-workspace")).toBeVisible();
    await page.getByTestId("conversation-files-upload-input").setInputFiles({
      name: "existing-file.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("existing conversation attachment\n"),
    });
    await expect.poll(async () => {
      const response = await page.request.get(`/api/conversations/${conversationId}/attachments`);
      const items = (await response.json()).items as Array<{ id: string; display_name: string }>;
      return items.find((item) => item.display_name === "existing-file.txt") ?? null;
    }).not.toBeNull();
    const attachmentResponse = await page.request.get(`/api/conversations/${conversationId}/attachments`);
    const attachment = ((await attachmentResponse.json()).items as Array<{ id: string; display_name: string }>).find((item) => item.display_name === "existing-file.txt")!;

    await openSourceEditor(page, messageId);
    await expect(page.getByTestId("conversation-files-workspace")).toBeVisible();
    await expect(page.getByTestId("source-editor-codemirror")).toBeVisible();
    const dragHandle = page.getByRole("button", { name: /Drag into source editor to insert|拖到源码编辑器中插入/ });
    await expect(dragHandle).toHaveAttribute("draggable", "true");
    const editorBox = await page.getByTestId("source-editor-codemirror").locator(".cm-content").boundingBox();
    expect(editorBox).not.toBeNull();
    await page.evaluate(({ attachmentId, x, y }) => {
      const transfer = new DataTransfer();
      transfer.setData("application/x-chat-reader-attachment", JSON.stringify({
        attachmentId,
        displayName: "existing-file.txt",
        mimeType: "text/plain",
      }));
      const content = document.querySelector("[data-testid='source-editor-codemirror'] .cm-content");
      if (!content) throw new Error("CodeMirror content not found");
      content.dispatchEvent(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer: transfer, clientX: x, clientY: y }));
      content.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: transfer, clientX: x, clientY: y }));
    }, { attachmentId: attachment.id, x: editorBox!.x + 48, y: editorBox!.y + 22 });
    await expect(page.getByTestId("source-editor-codemirror")).toContainText("existing-file.txt");
    await saveNewVersion(page, messageId);
    await expect(page.locator(`#message-${messageId}`).getByTestId("attachment-block")).toHaveCount(1);
    const afterInsert = await page.request.get(`/api/conversations/${conversationId}/attachments`);
    expect((await afterInsert.json()).items).toHaveLength(1);
    await page.getByTestId("conversation-files-workspace").getByRole("button", { name: /Close|关闭/ }).click();

    await replaceSourceText(page, "Attachment reference removed but file retained.");
    const removalRequest = page.waitForRequest((request) =>
      request.method() === "PATCH" && new URL(request.url()).pathname === `/api/messages/${messageId}`,
    );
    await saveNewVersion(page, messageId);
    const removalDialog = page.getByRole("dialog", { name: /Attachment references were removed|已从正文移除附件引用/ });
    await expect(removalDialog).toHaveCount(0);
    expect((await removalRequest).postDataJSON().removed_attachment_actions).toEqual([
      { attachment_id: attachment.id, action: "keep_in_conversation" },
    ]);
    await expect.poll(async () => {
      const response = await page.request.get(`/api/conversations/${conversationId}/attachments`);
      return ((await response.json()).items as Array<{ is_used: boolean }>).map((item) => item.is_used);
    }).toEqual([false]);

    await page.getByRole("button", { name: /Choose conversation file|选择当前对话文件/ }).click();
    await page.getByRole("button", { name: /Insert existing-file\.txt at cursor|在光标处插入 existing-file\.txt/ }).click();
    await saveNewVersion(page, messageId);
    await replaceSourceText(page, "Attachment detached from active conversation files.");
    await saveNewVersion(page, messageId);
    await expect.poll(async () => {
      const response = await page.request.get(`/api/conversations/${conversationId}/attachments`);
      return ((await response.json()).items as Array<{ id: string; is_used: boolean }>)
        .map((item) => ({ id: item.id, is_used: item.is_used }));
    }).toEqual([{ id: attachment.id, is_used: false }]);
    // Source removal is not file-deletion authority. Detachment is a separate,
    // explicit Files action after the last current reference has been saved.
    await page.getByRole("button", { name: /Reading mode|阅读模式/ }).click();
    await openConversationFiles(page);
    const filesPanel = page.getByTestId("conversation-files-panel");
    await filesPanel.getByTestId("conversation-file-row").filter({ hasText: "existing-file.txt" })
      .getByRole("checkbox", { name: /Select existing-file\.txt|选择 existing-file\.txt/ }).check();
    await filesPanel.getByRole("button", { name: /Detach selected|移除所选/ }).click();
    const detachDialog = page.getByRole("dialog", {
      name: /Detach 1 files from this conversation|从当前对话文件中移除 1 个文件/,
    });
    await expect(detachDialog).toBeVisible();
    await detachDialog.getByRole("button", { name: /^(Detach|移除)$/ }).click();
    await expect.poll(async () => {
      const response = await page.request.get(`/api/conversations/${conversationId}/attachments`);
      return ((await response.json()).items as unknown[]).length;
    }).toBe(0);
    expect((await page.request.get(`/api/attachments/${attachment.id}/content`)).ok()).toBeTruthy();
  } finally {
    await deleteConversation(page.request, conversationId);
  }
});
