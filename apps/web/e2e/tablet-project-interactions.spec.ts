import { expect, test, type Locator } from "@playwright/test";
import { mockWorkspace } from "./workspace-fixture";

test.use({ viewport: { width: 820, height: 1180 }, hasTouch: true, locale: "en-US", serviceWorkers: "block" });

const project = { id: "00000000-0000-4000-8000-000000000032", name: "Tablet project", description: "", icon: "folder",
  is_default: false, is_archived: false, conversation_count: 1, pinned_count: 0, order_version: "a".repeat(64) };
const conversation = { id: "00000000-0000-4000-8000-000000000033", title: "Tablet conversation", display_title: "Tablet conversation",
  first_user_message: "Synthetic question", status: "active", message_count: 2, turn_count: 1, offline_revision: 1 };

test.beforeEach(async ({ context, page, baseURL }) => {
  await context.addCookies([{ name: "chat_reader_session", value: "synthetic-tablet", url: baseURL!, httpOnly: true },
    { name: "chat_reader_session_present", value: "1", url: baseURL! }]);
  await mockWorkspace(page);
  await page.route(/\/api\/projects(\?|$)/, route => route.fulfill({ json: [project] }));
  await page.route(/\/api\/conversations(\?|$)/, route => route.fulfill({ json: [conversation] }));
  await page.route(`**/api/projects/${project.id}/conversations?*`, route => route.fulfill({ json: [{ ...conversation,
    project_relation: { is_pinned: false } }] }));
  await page.goto("/");
});

// Exercise the DOM events delivered to React without trying to automate the OS's native menu.
async function holdForLinkMenu(target: Locator) {
  return target.evaluate(async element => {
    const point = new Touch({ identifier: 1, target: element });
    element.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerType: "touch", isPrimary: true, button: 0 }));
    element.dispatchEvent(new TouchEvent("touchstart", { bubbles: true, cancelable: true, touches: [point], changedTouches: [point] }));
    await new Promise(resolve => setTimeout(resolve, 620));
    const menuAllowed = element.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true }));
    const dragged = Boolean(document.querySelector('[data-state="dragging"]'));
    const remained = element.isConnected;
    element.dispatchEvent(new TouchEvent("touchend", { bubbles: true, changedTouches: [point] }));
    element.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, pointerType: "touch", isPrimary: true }));
    return { menuAllowed, dragged, remained };
  });
}

test("tablet project and conversation links retain their native long-press action", async ({ page, context }) => {
  const sidebar = page.locator("[data-reader-primary-sidebar]");
  const projectLink = sidebar.locator(`a[href="/projects/${project.id}"]`);
  const bodyLink = page.getByRole("article").getByRole("link", { name: /Tablet conversation/ });
  for (const link of [projectLink, sidebar.locator(`a[href="/conversations/${conversation.id}"]`), bodyLink]) {
    await expect(link).toBeVisible();
    expect(await holdForLinkMenu(link)).toEqual({ menuAllowed: true, dragged: false, remained: true });
  }
  const opened = context.waitForEvent("page");
  await projectLink.click({ modifiers: ["ControlOrMeta"] });
  const second = await opened;
  await second.waitForURL(`**/projects/${project.id}`);
  await expect(page).toHaveURL(/\/$/);
});

test("the row itself still supports keyboard sorting and mouse dragging from the title", async ({ page }) => {
  const row = page.getByTestId(`project-order-slot-${project.id}`).locator('[aria-roledescription="sortable"]');
  await row.focus();
  await page.keyboard.press("Space");
  await expect(page.getByTestId("sidebar-drag-overlay")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("sidebar-drag-overlay")).toHaveCount(0);
  const title = row.locator("a");
  const box = (await title.boundingBox())!;
  await page.mouse.move(box.x + 12, box.y + 12);
  await page.mouse.down();
  await page.mouse.move(box.x + 30, box.y + 30, { steps: 4 });
  await expect(page.getByTestId("sidebar-drag-overlay")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.mouse.up();
  await expect(page.getByTestId("sidebar-drag-overlay")).toHaveCount(0);
});

test("renaming a project keeps typing, touch selection and IME inside the dialog", async ({ page }) => {
  const writes: unknown[] = [];
  await page.route(`**/api/projects/${project.id}`, route => {
    const patch = route.request().postDataJSON();
    writes.push(patch);
    return route.fulfill({ json: { ...project, ...patch } });
  });
  const opener = page.getByRole("button", { name: "Manage project Tablet project", exact: true });
  await opener.click();
  await page.getByRole("menuitem", { name: "Project settings" }).click();
  const dialog = page.getByRole("dialog", { name: "Project settings" });
  const field = dialog.getByRole("textbox", { name: "Project name" });
  await expect.soft(field).toBeFocused({ timeout: 1500 });
  await field.focus();
  expect(await holdForLinkMenu(field)).toEqual({ menuAllowed: true, dragged: false, remained: true });
  await field.fill("   ");
  await expect(dialog.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
  await field.fill("研究");
  expect(await field.evaluate(element => element.dispatchEvent(new KeyboardEvent("keydown",
    { key: "Process", code: "Space", isComposing: true, bubbles: true, cancelable: true })))).toBe(true);
  await page.keyboard.press("Space");
  await page.keyboard.insertText("A/B #1（修订）");
  await expect(field).toHaveValue("研究 A/B #1（修订）");
  await expect(page.getByTestId("sidebar-drag-overlay")).toHaveCount(0);
  await page.keyboard.press("Enter");
  await expect(dialog).toHaveCount(0);
  await expect(page.getByTestId(`project-order-slot-${project.id}`).locator('button[aria-haspopup="menu"]')).toBeFocused();
  expect(writes).toEqual([{ name: "研究 A/B #1（修订）" }]);
});
