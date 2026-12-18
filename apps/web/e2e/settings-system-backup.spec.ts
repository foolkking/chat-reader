import { createHash, randomUUID } from "node:crypto";
import { expect, test, type APIRequest, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { strFromU8, strToU8, unzipSync, zipSync } from "fflate";
import { removeSyntheticAccount, settingsAdmin, settingsAppearance } from "./settings-test-helper";

test.use({ trace: "off", actionTimeout: 20_000 });
test.skip(process.env.E2E_SETTINGS_MAILBOX !== "1", "Requires isolated authenticated PostgreSQL settings fixture");

type ArchiveAccount = {
  source_key: string;
  role: string;
  email: string | null;
  decision: string;
  target: { id: string; email: string | null } | null;
};

type ArchiveAccounts = {
  total: number;
  unresolved: number;
  revision: string;
  items: ArchiveAccount[];
};

type SyntheticArchive = {
  bytes: Buffer;
  sourceEmail: string;
  targetEmail: string;
  targetUserId: string;
};

async function openSystem(page: Page) {
  const settings = page.getByRole("button", { name: /^(Settings|设置)$/ });
  const sidebar = page.getByRole("button", { name: /^(Open sidebar|打开侧栏)$/ });
  const entry = page.locator('[aria-labelledby="settings-administration-heading"]').getByRole("button", { name: /^(System|系统)$/ });
  if (!await entry.isVisible()) {
    await expect(settings.or(sidebar).first()).toBeVisible();
    if (!await settings.isVisible()) await sidebar.click();
    if (!await entry.isVisible()) await settings.click();
  }
  await entry.click();
  return page.getByRole("dialog", { name: /^(System|系统)$/ });
}

function requiredZipEntry(files: Record<string, Uint8Array>, path: string): Uint8Array {
  const bytes = files[path];
  if (!bytes) throw new Error(`Generated system archive is missing ${path}`);
  return bytes;
}

function parseJsonl(bytes: Uint8Array): Array<Record<string, unknown>> {
  return strFromU8(bytes).split(/\r?\n/).filter(Boolean).map((line) => JSON.parse(line));
}

function writeJsonl(rows: Array<Record<string, unknown>>): Uint8Array {
  return strToU8(rows.map((row) => `${JSON.stringify(row)}\n`).join(""));
}

/**
 * Build a valid v6 system archive from the real exporter, then add enough
 * synthetic account-owned projects to exercise the paged ownership review.
 * This keeps the UI gate aligned with the current archive contract instead of
 * maintaining a hand-written, obsolete archive format.
 */
async function createSyntheticArchive(
  request: APIRequest,
  admin: APIRequestContext,
  base: string,
): Promise<SyntheticArchive> {
  const targetEmail = `system-archive-target-${randomUUID()}@example.test`;
  const targetPassword = "Synthetic system archive target passphrase 2026";
  const registration = await request.newContext({
    baseURL: base,
    extraHTTPHeaders: { Origin: base },
  });
  let targetUserId = "";
  try {
    const registered = await registration.post("/api/auth/register", {
      data: { email: targetEmail, password: targetPassword, confirm_password: targetPassword },
    });
    expect(registered.status(), "Create a disposable account to map archive ownership to").toBe(201);
    targetUserId = (await registered.json() as { user_id: string }).user_id;
  } finally {
    await registration.dispose();
  }

  const queued = await admin.post("/api/system/archive/exports", { data: { include_archived: true } });
  expect(queued.status(), "Create the v6 fixture through the production archive exporter").toBe(202);
  const { job_id: exportJobId } = await queued.json();
  let exportTask: { status: string; result?: { download_url?: string | null } } | undefined;
  await expect.poll(async () => {
    const response = await admin.get(`/api/tasks/${exportJobId}`);
    exportTask = await response.json();
    return exportTask?.status ?? "pending";
  }, { timeout: 90_000, message: "The system archive fixture export must complete" }).toBe("committed");
  const completedTask = exportTask;
  if (!completedTask) throw new Error("The completed system archive export task could not be read");
  const downloadUrl = completedTask.result?.download_url;
  if (typeof downloadUrl !== "string") throw new Error("The completed system archive export has no download URL");
  const downloaded = await admin.get(new URL(downloadUrl, base).toString());
  expect(downloaded.status(), "Download the generated system archive fixture").toBe(200);

  const files = unzipSync(new Uint8Array(await downloaded.body()));
  const manifest = JSON.parse(strFromU8(requiredZipEntry(files, "manifest.json"))) as {
    format: string;
    version: number;
    restore_mode: string;
    canonical_entries: Array<{ path: string; byte_size: number; record_count: number; sha256: string }>;
  };
  expect(manifest).toMatchObject({ format: "chat-reader-system-archive", version: 6, restore_mode: "additive" });
  const usersPath = "data/users.jsonl";
  const projectsPath = "data/projects.jsonl";
  const users = parseJsonl(requiredZipEntry(files, usersPath));
  const targetUser = users.find((user) => user.id === targetUserId && user.role === "USER");
  expect(targetUser, "The disposable target account must be present in the exported identity list").toBeTruthy();
  const sourceEmail = `archive-source-${randomUUID()}@example.test`;

  // No synthetic source email should accidentally auto-match an account on the
  // target instance; only the target Root Admin is resolved by role.
  for (const user of users) {
    if (user.role === "USER") {
      user.normalized_email = user.id === targetUserId ? sourceEmail : `archive-source-${user.id}@example.test`;
    }
  }

  const now = new Date().toISOString();
  while (users.length < 21) {
    const id = randomUUID();
    users.push({
      id,
      normalized_email: `archive-source-${id}@example.test`,
      display_name: `Synthetic archive source ${users.length + 1}`,
      role: "USER",
      status: "ACTIVE",
      approval_status: "APPROVED",
      email_verified_at: null,
      email_verification_required: false,
      created_at: now,
      updated_at: now,
    });
  }

  const projects = parseJsonl(requiredZipEntry(files, projectsPath));
  const ownersWithProjects = new Set(projects.map((project) => project.owner_user_id).filter(Boolean));
  for (const user of users) {
    if (ownersWithProjects.has(user.id)) continue;
    projects.push({
      id: randomUUID(),
      owner_user_id: user.id,
      name: `Synthetic ownership source ${user.id}`,
      description: null,
      color: null,
      icon: null,
      sort_order: 0,
      conversation_sort: null,
      sort_revision: 1,
      is_default: false,
      is_archived: false,
      archived_at: null,
      created_at: now,
      updated_at: now,
      last_read_at: null,
    });
    ownersWithProjects.add(user.id);
  }

  const replaceEntry = (path: string, rows: Array<Record<string, unknown>>) => {
    const bytes = writeJsonl(rows);
    files[path] = Uint8Array.from(bytes);
    const entry = manifest.canonical_entries.find((item) => item.path === path);
    if (!entry) throw new Error(`The v6 archive manifest must declare ${path}`);
    Object.assign(entry, {
      byte_size: bytes.byteLength,
      record_count: rows.length,
      sha256: createHash("sha256").update(bytes).digest("hex"),
    });
  };
  replaceEntry(usersPath, users);
  replaceEntry(projectsPath, projects);
  files["manifest.json"] = strToU8(JSON.stringify(manifest));

  return {
    bytes: Buffer.from(zipSync(files, { level: 0 })),
    sourceEmail,
    targetEmail,
    targetUserId,
  };
}

async function uploadAndPreview(page: Page, panel: Locator, archive: Buffer, name: string) {
  await panel.getByLabel(/System archive file|系统归档文件/).setInputFiles({
    name,
    mimeType: "application/octet-stream",
    buffer: archive,
  });
  const responsePromise = page.waitForResponse((response) =>
    response.url().includes("/api/system/archive/previews") && response.request().method() === "POST",
  );
  await panel.getByRole("button", { name: /Upload & preview|上传并预检/ }).click();
  const response = await responsePromise;
  expect(response.status(), "Upload and preflight the v6 archive fixture").toBe(202);
  return (await response.json()).job_id as string;
}

async function readAccounts(admin: APIRequestContext, base: string, previewId: string): Promise<ArchiveAccounts> {
  const items: ArchiveAccount[] = [];
  let total = 0, unresolved = 0, revision = "";
  for (let offset = 0; ; offset += 100) {
    const response = await admin.get(`${base}/api/system/archive/previews/${previewId}/accounts?offset=${offset}&limit=100`);
    expect(response.status(), "Read the current archive ownership review").toBe(200);
    const page = await response.json();
    total = page.total;
    unresolved = page.unresolved;
    revision = page.revision;
    items.push(...page.items);
    if (items.length >= total) break;
  }
  return { total, unresolved, revision, items };
}

async function expectOwnershipSummary(
  panel: Locator,
  total: number,
  unresolved: number,
  locale: string,
) {
  const summary = locale.startsWith("zh")
    ? `${total} 个来源 · ${unresolved} 个待确认`
    : `${total} sources · ${unresolved} need a choice`;
  await expect(panel.getByText(summary, { exact: true })).toBeVisible();
}

async function openSourceChoice(
  panel: Locator,
  sourceEmail: string,
  sourceIndex: number,
) {
  const targetPage = Math.floor(sourceIndex / 20);
  for (let currentPage = 0; currentPage < targetPage; currentPage++) {
    await panel.getByRole("button", { name: /Next sources|下一页来源/ }).click();
  }
  const source = panel.getByText(sourceEmail, { exact: true });
  await expect(source).toBeVisible();
  const row = source.locator("xpath=../..");
  await row.getByRole("button", { name: /Choose account|选择账户/, exact: true }).click();
}

async function chooseExistingTarget(panel: Locator, targetEmail: string) {
  await panel.getByLabel(/Search target accounts|搜索目标账户/).fill(targetEmail);
  await panel.getByRole("button", { name: /Search|搜索/, exact: true }).click();
  const targetName = new RegExp(`${targetEmail.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}.*(?:User account|普通账户)`);
  await panel.getByRole("button", { name: targetName }).click();
}

async function discardPreview(admin: APIRequestContext, base: string, previewId: string) {
  const taskUrl = `${base}/api/tasks/${previewId}`;
  let task = await (await admin.get(taskUrl)).json();
  if (task.result?.artifact_available) {
    const response = await admin.delete(`${base}/api/system/archive/previews/${previewId}`);
    expect(response.status()).toBe(204);
  }
  await expect.poll(async () => {
    task = await (await admin.get(taskUrl)).json();
    return task.result?.artifact_available;
  }, { timeout: 15_000, message: "Remove the uploaded synthetic archive after the test" }).toBe(false);
}

for (const [width, locale] of [[375, "zh-CN"], [768, "en-US"], [1440, "en-US"]] as const) {
  test(`system archive review persists ownership across pages and reload ${width}`, async ({ browser, playwright, baseURL }) => {
    const base = baseURL!, admin = await settingsAdmin(playwright.request, base);
    const context = await browser.newContext({ viewport: { width, height: 900 }, locale, storageState: await admin.storageState() });
    let archive: SyntheticArchive | undefined;
    let previewId: string | undefined;
    try {
      await settingsAppearance(context.request, base, locale);
      archive = await createSyntheticArchive(playwright.request, admin, base);
      const page = await context.newPage(); await page.goto(base);
      let panel = await openSystem(page);
      await panel.getByRole("button", { name: /Restore archive|恢复归档/, exact: true }).click();
      previewId = await uploadAndPreview(page, panel, archive.bytes, "synthetic-system-v6.cr");

      await expect(panel.getByRole("heading", { name: /Review account ownership|确认账户归属/ })).toBeVisible();
      const ownership = await readAccounts(admin, base, previewId);
      expect(ownership.total).toBeGreaterThan(20);
      expect(ownership.unresolved).toBeGreaterThan(0);
      expect(ownership.items.find((item) => item.role === "ADMIN")?.decision).toBe("ROOT");
      await expectOwnershipSummary(panel, ownership.total, ownership.unresolved, locale);
      await expect(panel.getByRole("button", { name: /Restore system archive|确认恢复系统归档/, exact: true })).toBeDisabled();
      await expect(panel.getByRole("radio", { name: /Do not import system Skills|不导入系统 Skill/ })).toBeChecked();
      await expect(panel.getByRole("radio", { name: /Add only non-conflicting system Skills|只添加不冲突的系统 Skill/ })).toBeEnabled();
      await expect(panel.getByText(/The archive contains \d+ system Skills; preview found \d+ matches|归档包含 \d+ 个系统 Skill；预检发现 \d+ 个与目标匹配/)).toBeVisible();
      await panel.getByRole("radio", { name: /Add only non-conflicting system Skills|只添加不冲突的系统 Skill/ }).check();
      await expect(panel.getByRole("radio", { name: /Add only non-conflicting system Skills|只添加不冲突的系统 Skill/ })).toBeChecked();

      const sourceIndex = ownership.items.findIndex((item) => item.email === archive!.sourceEmail);
      expect(sourceIndex, "The fixture account must appear in the paged ownership list").toBeGreaterThanOrEqual(0);
      await openSourceChoice(panel, archive.sourceEmail, sourceIndex);
      await chooseExistingTarget(panel, archive.targetEmail);
      await expectOwnershipSummary(panel, ownership.total, ownership.unresolved - 1, locale);
      await expect(panel.getByText(
        locale === "zh-CN"
          ? "归属选择已保存，确认恢复前不会创建或修改账户。"
          : "Ownership choice saved. Accounts remain unchanged until you confirm restoration.",
      )).toBeVisible();
      const saved = await readAccounts(admin, base, previewId);
      expect(saved.items.find((item) => item.email === archive!.sourceEmail)).toMatchObject({
        decision: "EXISTING",
        target: { id: archive.targetUserId, email: archive.targetEmail },
      });

      if (process.env.E2E_SETTINGS_SCREENSHOTS) {
        await panel.screenshot({ path: `${process.env.E2E_SETTINGS_SCREENSHOTS}/system-ownership-${width}.png` });
      }
      const listBox = await panel.getByTestId("system-archive-ownership-list").boundingBox();
      const actionsBox = await panel.getByTestId("system-archive-ownership-actions").boundingBox();
      expect(listBox).toBeTruthy();
      expect(actionsBox).toBeTruthy();
      expect(listBox!.y + listBox!.height).toBeLessThanOrEqual(actionsBox!.y + 1);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await page.reload({ waitUntil: "domcontentloaded" }); panel = await openSystem(page);
      await panel.getByRole("region", { name: /Archive and restore records|归档与恢复记录/ }).getByRole("button", { name: /Archive preview|归档内容预检/ }).first().click();
      await expectOwnershipSummary(panel, saved.total, saved.unresolved, locale);
      for (let count = 0; count < 12; count++) {
        await page.keyboard.press("Tab");
        expect(await panel.evaluate((element) => element.contains(document.activeElement))).toBe(true);
      }
      await context.setOffline(true);
      await expect(panel.getByText(/System .cr archive export and restore need a connection|系统 .cr 归档导出与恢复需要联网/)).toBeVisible();
      await context.setOffline(false);
    } finally {
      await context.close();
      if (previewId) await discardPreview(admin, base, previewId);
      if (archive) await removeSyntheticAccount(admin, archive.targetUserId);
      await admin.dispose();
    }
  });
}

test("system archive lost upload response, ownership conflict and task-center reentry", async ({ browser, playwright, baseURL }) => {
  const base = baseURL!, admin = await settingsAdmin(playwright.request, base);
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, storageState: await admin.storageState() });
  let archive: SyntheticArchive | undefined;
  let previewId: string | undefined;
  let previewRemovedByUi = false;
  try {
    await settingsAppearance(context.request, base, "en-US");
    archive = await createSyntheticArchive(playwright.request, admin, base);
    const page = await context.newPage(); await page.goto(base);
    let panel = await openSystem(page);
    await panel.getByRole("button", { name: "Restore archive", exact: true }).click();
    await panel.getByLabel("System archive file (.cr)").setInputFiles({
      name: "synthetic-system-v6-retry.cr",
      mimeType: "application/octet-stream",
      buffer: archive.bytes,
    });
    let lost = true;
    await page.route("**/api/system/archive/previews", async (route) => {
      if (lost) { lost = false; await route.fetch(); await route.abort(); }
      else await route.continue();
    });
    await panel.getByRole("button", { name: "Upload & preview" }).click();
    await expect(panel.getByRole("alert")).toBeVisible();
    await expect(panel.getByLabel("System archive file (.cr)")).not.toHaveValue("");

    const responsePromise = page.waitForResponse((response) =>
      response.url().includes("/api/system/archive/previews") && response.request().method() === "POST",
    );
    await panel.getByRole("button", { name: "Upload & preview" }).click();
    const response = await responsePromise;
    expect(response.status()).toBe(202);
    previewId = (await response.json()).job_id as string;
    await expect(panel.getByRole("heading", { name: "Review account ownership" })).toBeVisible();

    const endpoint = `${base}/api/system/archive/previews/${previewId}/accounts`;
    const ownership = await readAccounts(admin, base, previewId);
    expect(ownership.total).toBeGreaterThan(20);
    await expectOwnershipSummary(panel, ownership.total, ownership.unresolved, "en-US");
    const sourceIndex = ownership.items.findIndex((item) => item.email === archive!.sourceEmail);
    expect(sourceIndex).toBeGreaterThanOrEqual(0);
    const source = ownership.items[sourceIndex];
    const targetsResponse = await admin.get(`${base}/api/system/archive/account-targets?q=${encodeURIComponent(archive.targetEmail)}`);
    expect(targetsResponse.status()).toBe(200);
    const target = (await targetsResponse.json()).items.find((item: { id: string }) => item.id === archive!.targetUserId);
    expect(target).toBeTruthy();

    await openSourceChoice(panel, archive.sourceEmail, sourceIndex);
    const changed = await context.request.patch(`${endpoint}/${source.source_key}`, {
      headers: { Origin: base },
      data: { base_revision: ownership.revision, decision: "EXISTING", target_user_id: archive.targetUserId },
    });
    expect(changed.status(), "A concurrent valid ownership edit should advance the review revision").toBe(200);

    await chooseExistingTarget(panel, archive.targetEmail);
    await expect(panel.getByRole("alert")).toContainText("Ownership choices changed");
    await chooseExistingTarget(panel, archive.targetEmail);
    await expectOwnershipSummary(panel, ownership.total, ownership.unresolved - 1, "en-US");
    await expect(panel.getByText("Ownership choice saved. Accounts remain unchanged until you confirm restoration.")).toBeVisible();

    await panel.getByRole("button", { name: "Close", exact: true }).click();
    await page.getByRole("button", { name: "Tasks", exact: true }).click();
    const center = page.getByRole("dialog", { name: "Background tasks", exact: true });
    await center.getByTestId("task-result-system_archive_preflight").getByRole("button", { name: "Review preview & restore" }).first().click();
    panel = page.getByRole("dialog", { name: "System", exact: true });
    await expect(panel.getByRole("heading", { name: "Review account ownership" })).toBeVisible();
    await panel.getByRole("button", { name: "Remove uploaded file" }).click();
    await page.getByRole("dialog", { name: "Remove this uploaded archive?" }).getByRole("button", { name: "Remove upload", exact: true }).click();
    await expect.poll(async () => (await (await admin.get(`${base}/api/tasks/${previewId}`)).json()).result.artifact_available).toBe(false);
    previewRemovedByUi = true;
  } finally {
    await context.close();
    if (previewId && !previewRemovedByUi) await discardPreview(admin, base, previewId);
    if (archive) await removeSyntheticAccount(admin, archive.targetUserId);
    await admin.dispose();
  }
});
