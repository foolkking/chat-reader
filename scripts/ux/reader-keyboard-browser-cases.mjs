import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";

// An article can intersect the scroller while every line is behind the mobile
// toolbar. Check the actual text rectangles and hit targets after settling.
async function checkText(page, scroller, expect) {
  const article = scroller.locator('article[data-message-id="m99"]');
  await expect(scroller).toHaveAttribute("data-navigation-stage", "settled");
  await expect(article).toBeInViewport();
  await page.waitForTimeout(1450);
  const lines = await article.evaluate(node => {
    const header = document.querySelector("[data-reader-toolbar]").getBoundingClientRect();
    const root = node.closest("[data-reader-scroll-root]").getBoundingClientRect();
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    const samples = [];
    while (walker.nextNode()) {
      const text = walker.currentNode;
      if (!/Synthetic capacity response 99\.|Bounded paragraph for tier 100\./.test(text.textContent)) continue;
      const range = document.createRange();
      range.selectNodeContents(text);
      for (const rect of range.getClientRects()) {
        const exposed = [.15, .5, .85].every(fraction => node.contains(document.elementFromPoint(
          rect.left + rect.width * fraction, rect.top + rect.height / 2,
        )));
        samples.push({ top: rect.top, bottom: rect.bottom, header: header.bottom, end: root.bottom, exposed });
      }
    }
    return samples;
  });
  assert.ok(lines.length >= 2 && lines.every(line => line.exposed && line.top >= line.header && line.bottom <= line.end),
    `Both paragraphs must be readable below the toolbar: ${JSON.stringify(lines)}`);
  return lines;
}

export async function keyboardNavigationCases({ browser, expect, results, errors, bundle, styles, html, katexRoot, setCurrent }) {
  for (const [action, width, locale, theme] of [
    ["wheel", 375, "zh-CN", "dark"], ["escape", 320, "en-US", "light"],
    ["direct", 375, "en-US", "light"], ["retry", 320, "zh-CN", "dark"], ["retry", 375, "en-US", "light"],
    ["retry", 320, "en-US", "dark"], ["retry", 375, "zh-CN", "light"], ["direct", 1280, "en-US", "light"],
  ]) {
    const page = await browser.newPage({ viewport: { width, height: width === 320 ? 480 : 720 }, locale, colorScheme: theme });
    setCurrent(page);
    page.on("pageerror", error => errors.push(error.stack ?? error.message));
    await page.addInitScript(({ locale, theme }) => {
      window.fixtureKind = "retention"; window.fixtureCount = 100; window.fixtureRemoteRequests = true;
      window.fixturePaged = true; window.gateLocale = locale; window.gateTheme = theme;
      document.addEventListener("DOMContentLoaded", () => { document.documentElement.dataset.theme = theme; });
    }, { locale, theme });
    const reads = [];
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    await page.route("http://reader.synthetic/**", async route => {
      const url = new URL(route.request().url()), path = url.pathname;
      if (path.endsWith("/reader-turn")) {
        const anchor = url.searchParams.get("anchor_message_id") ?? "m0";
        reads.push(anchor);
        if (anchor === "m99" && reads.filter(id => id === anchor).length === 1) {
          await gate;
          if (action === "retry") return route.fulfill({ status: 503, json: { detail: "Synthetic unavailability" } });
        }
        return route.fulfill({ json: await page.evaluate(id => window.syntheticTurn(id), anchor) });
      }
      if (path.startsWith("/api/")) return route.fulfill({ json: path.endsWith("/reading-position") ? { position: null } : [] });
      if (path.startsWith("/katex/")) return route.fulfill({ body: readFileSync(join(katexRoot, path.slice(7))), contentType: path.endsWith(".css") ? "text/css" : "font/woff2" });
      return route.fulfill({ contentType: path === "/bundle.js" ? "text/javascript" : path === "/style.css" ? "text/css" : "text/html",
        body: path === "/bundle.js" ? bundle : path === "/style.css" ? styles : html });
    });
    const root = page.getByTestId("reader-scroll-root"), feedback = page.getByTestId("reader-keyboard-feedback");
    const original = root.locator('article[data-message-id="m1"]'), zh = locale === "zh-CN";
    const result = { keyboardNavigation: action, width, locale, theme, reads };
    results.push(result);
    try {
      await page.goto("http://reader.synthetic/");
      await expect(root).toHaveAccessibleName(zh ? "对话正文" : "Conversation content");
      await expect(original).toBeVisible();
      await root.hover();
      await page.keyboard.press("End");
      await expect(root).toHaveAttribute("data-navigation-stage", "loading-window");
      await expect(feedback).toContainText(zh ? "正在定位消息" : "Locating message");
      await expect.poll(() => reads.includes("m99")).toBe(true);
      if (action === "wheel" || action === "escape") {
        await original.evaluate(node => {
          window.keyboardFrames = [];
          const sample = () => {
            window.keyboardFrames.push(node.isConnected ? node.getBoundingClientRect().top : null);
            window.keyboardFrame = requestAnimationFrame(sample);
          };
          sample();
        });
        if (action === "wheel") await page.mouse.wheel(0, 120);
        else await page.keyboard.press("Escape");
        // Keep the central response outstanding. Its completion cannot be
        // responsible for dismissing either the shortcut or Reader status.
        await expect(feedback).toHaveCount(0);
        await expect(root).toHaveAttribute("data-navigation-stage", "cancelled", { timeout: 1250 });
        const received = page.waitForResponse(response => new URL(response.url()).searchParams.get("anchor_message_id") === "m99");
        release();
        await received;
        await page.waitForTimeout(540);
        const frames = result.frames = await page.evaluate(() => {
          cancelAnimationFrame(window.keyboardFrame);
          return window.keyboardFrames;
        });
        assert.ok(frames.length > 1 && frames.every(y => y !== null));
        if (action === "wheel") {
          assert.ok(frames.at(-1) <= frames[0] - 100);
          assert.ok(frames.every((y, i) => !i || y <= frames[i - 1] + 2), "No frame may undo the wheel by more than 2px");
        } else assert.ok(frames.every(y => Math.abs(y - frames[0]) <= 2), "Escape must preserve the reading line");
        assert.ok(!reads.includes("m96") && !reads.includes("m94"));
        await expect(root).toHaveAttribute("data-navigation-stage", "cancelled");
      } else {
        release();
        if (action === "retry") {
          await expect(root).toHaveAttribute("data-navigation-stage", "failed:load-failed");
          await expect(original).toBeVisible();
          const retry = feedback.getByRole("button", { name: zh ? "重试" : "Retry", exact: true });
          await expect(retry).toBeEnabled();
          for (let i = 0; i < 55 && !await retry.evaluate(node => node === document.activeElement); i++) await page.keyboard.press("Tab");
          await expect(retry).toBeFocused();
          await expect(retry).toBeInViewport();
          await page.keyboard.press("Enter");
        }
        result.lines = await checkText(page, root, expect);
        assert.equal(reads.filter(id => id === "m99").length, action === "retry" ? 2 : 1);
        await expect(feedback).toHaveCount(0);
        await expect(page.getByRole("alert")).toHaveCount(0);
      }
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    } finally { release(); }
    await page.close();
  }
}
