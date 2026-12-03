import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";

// Mount the real ConversationReader/Markdown/virtualizer/Return control.
// Only complete-turn data and unrelated HTTP endpoints are synthetic.
export async function fragmentReturnCases({ browser, expect, results, errors, out, bundle, styles, html, katexRoot, setCurrent }) {
  for (const surface of ["reader", "offline", "share"]) for (const width of [375, 1440]) for (const theme of ["light", "dark"]) {
    const offline = surface === "offline", share = surface === "share";
    const page = await browser.newPage({ viewport: { width, height: 900 } });
    setCurrent(page);
    page.on("pageerror", error => errors.push(error.stack ?? error.message));
    await page.addInitScript(({ offline, share, theme }) => {
      window.fixtureKind = "fragment"; window.fixtureOffline = offline; window.fixtureShare = share;
      window.gateLocale = "zh-CN"; window.gateTheme = theme;
      window.fragmentEvents = [];
      document.addEventListener("DOMContentLoaded", () => document.documentElement.dataset.theme = theme);
      document.addEventListener("chat-reader:markdown-fragment-navigation", event => {
        window.fragmentEvents.push({ phase: event.detail.phase, id: event.detail.navigationId });
      });
      // Sample the actual pre-click reading line, not the component's private ref.
      document.addEventListener("click", event => {
        if (event.target.closest?.('a[href="#st39"],a[href^="#%E4"]'))
          window.fragmentClickOrigin = window.fragmentAnchor();
      }, true);
    }, { offline, share, theme });
    await page.route("https://reader.synthetic/**", async route => {
      const url = new URL(route.request().url()), p = url.pathname;
      if (p.startsWith("/api/shared/synthetic-share")) {
        if (p.endsWith("/reader-turn")) return route.fulfill({ json: await page.evaluate(id => window.syntheticTurn(id ?? "m0"), url.searchParams.get("anchor_message_id")) });
        if (p.endsWith("/dialogue-index") || p.endsWith("/toc")) return route.fulfill({ json: await page.evaluate(toc => window.sharedFixture[toc ? "toc" : "index"], p.endsWith("/toc")) });
        if (p.endsWith("/resolve-locator")) {
          const q = route.request().postDataJSON();
          return route.fulfill({ json: { ...q, status: "exact" } });
        }
        if (/\/messages\/[^/]+\/blocks$/.test(p)) return route.fulfill({ json: await page.evaluate(id => window.syntheticMessages.find(m => m.id === id).render_blocks, p.split("/").at(-2)) });
        return route.fulfill({ json: await page.evaluate(() => ({
          conversation: window.sharedFixture.conversation, message_count: 36, turn_count: 18,
          share: { url: "/s/synthetic-share", theme: window.gateTheme, locale: "zh-CN", title: "Synthetic fragment reading" },
          capabilities: { dialogue_index: true, toc: true, blocks: true, export: false },
        })) });
      }
      if (p.startsWith("/api/")) return route.fulfill({ json: p.endsWith("/reading-position") ? { position: null } : [] });
      if (p.startsWith("/katex/")) return route.fulfill({
        body: readFileSync(join(katexRoot, p.slice(7))), contentType: p.endsWith(".css") ? "text/css" : "font/woff2",
      });
      return route.fulfill({ contentType: p === "/bundle.js" ? "text/javascript" : p === "/style.css" ? "text/css" : "text/html",
        body: p === "/bundle.js" ? bundle : p === "/style.css" ? styles : html });
    });
    await page.goto("https://reader.synthetic/");
    const scroller = page.locator(share ? "html" : '[data-reader-scroll-root="true"]');
    const back = share ? page.getByRole("button", { name: "返回跳转前的阅读位置", exact: true }) : page.locator('[data-testid="reader-return-to-toc-origin"]:visible');
    const focusedTarget = page.locator('[data-reader-fragment-focus]:focus');
    const link = page.locator('a[href="#st39"]');
    await expect(link).toBeVisible();
    await page.waitForTimeout(700);
    assert.equal(await back.count(), 0);
    assert.equal(await page.locator('[data-reader-fragment="st39"]').count(), 0, "Remote target must start unmounted.");
    await link.click();
    const origin = await page.evaluate(() => window.fragmentClickOrigin);
    assert.ok(origin?.messageId);
    await expect(back).toBeVisible();
    await expect(focusedTarget).toContainText("ST39 target");
    const target = await focusedTarget.evaluate(el => {
      const root = el.closest("[data-reader-scroll-root]");
      const r = root?.getBoundingClientRect() ?? { top: document.querySelector("header").getBoundingClientRect().bottom, bottom: innerHeight };
      const t = el.getBoundingClientRect();
      return { offset: t.top - r.top, inside: t.top >= r.top && t.bottom < r.bottom };
    });
    assert.equal(target.inside, true);
    assert.equal(new URL(page.url()).hash, "", "Author links must not use the app router or browser hash.");
    await page.screenshot({ path: join(out, `fragment-return-${surface}-${width}-${theme}.png`) });
    // A chain of author links retains the first checkpoint.
    await page.getByRole("link", { name: "ST40", exact: true }).click();
    await expect(focusedTarget).toContainText("ST40 target");
    await back.click();
    await expect(back).toHaveCount(0);
    const restoredDistance = () => scroller.evaluate((root, origin) => {
      const el = document.getElementById(origin.targetId);
      return el ? Math.abs(el.getBoundingClientRect().top - (root.tagName === "HTML" ? 0 : root.getBoundingClientRect().top) - origin.offset) : Infinity;
    }, origin);
    await expect.poll(restoredDistance, { timeout: 10000 }).toBeLessThanOrEqual(1);
    const restoredErrorPx = await restoredDistance();
    // Missing author anchor must not create a phantom Return control.
    await page.getByRole("link", { name: "Missing", exact: true }).click();
    await expect.poll(() => page.evaluate(() => window.fragmentEvents.at(-1)?.phase)).toBe("cancel");
    assert.equal(await back.count(), 0);
    // Encoded automatic heading anchors use the same return mechanism.
    await page.getByRole("link", { name: "Encoded", exact: true }).click();
    const encodedOrigin = await page.evaluate(() => window.fragmentClickOrigin);
    await expect(back).toBeVisible();
    await expect(focusedTarget).toContainText("中文标题");
    await back.click(); await expect(back).toHaveCount(0);
    const encodedError = await scroller.evaluate((root, origin) =>
      Math.abs(document.getElementById(origin.targetId).getBoundingClientRect().top - (root.tagName === "HTML" ? 0 : root.getBoundingClientRect().top) - origin.offset), encodedOrigin);
    assert.ok(encodedError <= 1);
    // Footnotes keep their existing exact backlink rather than adding a second Return.
    const eventCount = await page.evaluate(() => window.fragmentEvents.length);
    await page.locator("a[data-footnote-ref]").first().click();
    await expect(focusedTarget).toContainText("Synthetic footnote.");
    await focusedTarget.locator("a[data-footnote-backref]").click();
    await expect(page.locator("a[data-footnote-ref]:focus")).toHaveCount(1);
    assert.equal(await back.count(), 0);
    assert.equal(await page.evaluate(() => window.fragmentEvents.length), eventCount);
    // Two synchronous DOM activations exercise real click handlers before
    // either virtual lease completes. They are not claimed as trusted input.
    const rapidStart = await page.evaluate(() => {
      const index = window.fragmentEvents.length;
      document.querySelector('a[href="#st39"]').click();
      document.querySelector('a[href^="#%E4"]').click();
      return index;
    });
    await expect(focusedTarget).toContainText("中文标题");
    const rapidEvents = await page.evaluate(start => window.fragmentEvents.slice(start), rapidStart);
    assert.equal(rapidEvents.filter(event => event.phase === "start").length, 2);
    assert.equal(rapidEvents.filter(event => event.phase === "complete").length, 1);
    assert.equal(rapidEvents.filter(event => event.phase === "cancel").length, 1);
    const rapidOrigin = await page.evaluate(() => window.fragmentClickOrigin);
    await back.click(); await expect(back).toHaveCount(0);
    const rapidError = await scroller.evaluate((root, origin) =>
      Math.abs(document.getElementById(origin.targetId).getBoundingClientRect().top - (root.tagName === "HTML" ? 0 : root.getBoundingClientRect().top) - origin.offset), rapidOrigin);
    assert.ok(rapidError <= 1);
    results.push({ fragmentReturn: true, surface, offline, width, theme, target, origin, restoredErrorPx, encodedErrorPx: encodedError,
      rapidErrorPx: rapidError,
      events: await page.evaluate(() => window.fragmentEvents) });
    await page.close();
  }
}
