// Interaction checks use the same real Markdown pipeline. Do not persist doc text or asset names.
export async function exercise({
  page,
  input,
  blocks,
  theme,
  path,
  out,
  width,
}) {
  const tasks = {};
  async function check(k, cb) {
    try {
      tasks[k] = { ok: true, ...(await cb()) };
    } catch (e) {
      tasks[k] = {
        ok: false,
        error: e.name + ": " + String(e.message).split("\n")[0].slice(0, 180),
      };
    }
  }
  const assert = (v, m) => {
    if (!v) throw Error(m);
  };
  async function linkJump(l, expected) {
    const requested = await l.first().getAttribute("href", { timeout: 3300 });
    await l.first().click({ timeout: 5000 });
    const s = await page
      .waitForFunction(
        (expected) => {
          const el = document.activeElement,
            root = document.querySelector("main");
          if (!el?.hasAttribute("data-reader-fragment-focus")) return false;
          const { top, bottom } = el.getBoundingClientRect(),
            rt = root.getBoundingClientRect();
          if (expected && !el.textContent?.includes(expected)) return false;
          return {
            tag: el.tagName,
            inside: bottom >= rt.top && top < rt.bottom,
            delta: Math.round(top - rt.top),
            hash: location.hash,
          };
        },
        expected,
        { timeout: 4000 },
      )
      .catch(async () => {
        const detail = await page.evaluate(() => ({
          active: document.activeElement?.tagName,
          notes: [...document.querySelectorAll("li[data-reader-note]")]
            .slice(0, 6)
            .map((e) => [
              e.dataset.readerNote,
              e.closest("[data-block-index]")?.getAttribute("data-block-index"),
            ]),
          refs: document.querySelectorAll("a[data-footnote-ref]").length,
        }));
        throw Error(
          "Anchor " + requested + " not focused: " + JSON.stringify(detail),
        );
      });
    const record = await s.jsonValue();
    assert(record.inside, "Target out of view");
    return record;
  }
  await page.evaluate(({ s, t }) => window.draw(s, t), { s: input, t: theme });
  await page
    .getByRole("heading", { name: /^T00 ·/ })
    .first()
    .waitFor({ timeout: 25000 });
  for (const k of ["T00", "T02", "T09", "T10", "T12", "T13", "T15", "T16"])
    await check("section" + k, async () => {
      const l = page
        .getByRole("heading", { name: new RegExp("^" + k + " ·") })
        .first();
      await l.scrollIntoViewIfNeeded();
      assert(await l.isVisible(), "Missing heading");
      return { located: true };
    });
  await check("T00_explicit", () =>
    linkJump(page.locator('a[href="#t02"]'), "T02 ·"),
  );
  await check("T12_auto", () =>
    linkJump(page.locator('a[href="#anchor-test"]'), "Anchor Test"),
  );
  await check("T12_equation", () =>
    linkJump(page.locator('a[href="#eq-objective"]'), null),
  );
  await check("T12_footnote", async () => {
    const ref = page.locator("a[data-footnote-ref]").first();
    const href = await ref.getAttribute("href", { timeout: 2000 });
    assert(href, "No footnote link");
    const there = await linkJump(ref, null);
    assert(there.tag === "LI", "Did not land on definition");
    const back = page
      .locator("[data-reader-fragment-focus] a[data-footnote-backref]")
      .first();
    const from = await linkJump(back, null);
    assert(from.tag === "A", "Did not return to reference");
    return { there, from };
  });
  await check("T13_figure", async () => {
    const f = page
      .locator("figure")
      .filter({ has: page.locator("figcaption") })
      .last();
    assert(await f.count(), "Missing figure");
    const img = f.locator('img,[role="img"]');
    return {
      caption: !!(await f.locator("figcaption").innerText()),
      safeImageOrAlt: (await img.count()) > 0,
    };
  });
  await check("T16_failure_isolated", async () => {
    const x = page.getByRole("heading", { name: /^T16\.4/ }).first(),
      img = page.locator('[data-testid="mermaid-diagram"]').last();
    await x.scrollIntoViewIfNeeded();
    const err = x.locator(
      'xpath=following::*[@data-testid="mermaid-diagram"][1]',
    );
    await err.waitFor({ timeout: 6000 });
    const src = err.getByRole("region");
    assert(await src.isVisible(), "Failure source missing");
    await err.getByRole("button", { name: /重新渲染|Retry/i }).click();
    await err.waitFor({ timeout: 5000 });
    await img.scrollIntoViewIfNeeded();
    await img.locator("img").waitFor({ timeout: 5000 });
    return {
      source: true,
      retry: true,
      laterImageDecoded: await img
        .locator("img")
        .evaluate((i) => i.complete && i.naturalWidth > 0),
    };
  });
  await check("T09_T10_all", async () => {
    const diagrams = {};
    for (const group of ["T09", "T10"])
      for (let i = 1; i <= (group === "T09" ? 9 : 8); i++) {
        const id = `${group}.${i}`,
          h = page
            .getByRole("heading", {
              name: new RegExp("^" + id.replace(".", "\\.") + " ·"),
            })
            .first();
        const d = h.locator(
          'xpath=following::*[@data-testid="mermaid-diagram"][1]',
        );
        await d.scrollIntoViewIfNeeded();
        await d
          .locator('img,details pre[role="region"]:visible')
          .first()
          .waitFor({ timeout: 14000 });
        const a = await d
          .locator("img")
          .evaluateAll((els) =>
            els.map((n) => [n.naturalWidth, n.naturalHeight]),
          );
        diagrams[id] = a[0]?.every((n) => n > 0)
          ? "decoded"
          : "local-source-fallback";
      }
    assert(diagrams["T09.3"] === "decoded", "T09.3 decode");
    return { diagrams };
  });
  await check("T15_log", async () => {
    const h = page.getByRole("heading", { name: /^T15\.1 ·/ }).first();
    const log = h.locator("xpath=following::pre[1]");
    await log.scrollIntoViewIfNeeded();
    const content = await log.textContent();
    assert(
      content.includes("trial=0001") && content.includes("trial=0120"),
      "Incomplete long code",
    );
    return { firstAndLast: true };
  });
  // Alone so other diagrams coming into range cannot inflate the interaction's layout counter.
  await check("T09_canvas", async () => {
    const section = input.slice(
      input.indexOf("### T09.8 ·"),
      input.indexOf("### T09.9 ·"),
    );
    await page.evaluate(({ s, t }) => window.draw(s, t), {
      s: section,
      t: theme,
    });
    const d = page.getByTestId("mermaid-diagram").first();
    await d.scrollIntoViewIfNeeded();
    await d.locator("img").waitFor({ timeout: 15000 });
    const trigger = d.getByRole("button").first(),
      n = await page.evaluate(() => window.calls.length);
    await trigger.click();
    const modal = page.getByRole("dialog");
    await modal.waitFor({ timeout: 3000 });
    const buttons = modal.getByRole("button");
    const sizes = {};
    for (const label of [
      "适应宽度",
      "适应画布",
      "100%",
      "放大",
      "缩小",
      "重置",
    ]) {
      await buttons.filter({ hasText: label }).first().click();
      sizes[label] = await modal
        .locator("img")
        .evaluate((e) => Math.round(e.getBoundingClientRect().width));
    }
    const fsButton = modal.getByRole("button", { name: "全屏", exact: true });
    let fs = false;
    if (await fsButton.count()) {
      await fsButton.click();
      await page.waitForFunction(() => !!document.fullscreenElement, null, {
        timeout: 3000,
      });
      fs = await page.evaluate(() => !!document.fullscreenElement);
      if (fs) await modal.getByRole("button", { name: "退出全屏" }).click();
    }
    await modal.getByRole("button", { name: "100%" }).click();
    const cvs = modal.getByRole("region");
    const box = await cvs.boundingBox();
    await page.mouse.move(box.x + box.width * 0.8, box.y + box.height * 0.65);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.3, {
      steps: 5,
    });
    await page.mouse.up();
    const pan = await cvs.evaluate((e) => e.scrollLeft > 0 || e.scrollTop > 0);
    await page.screenshot({
      path: path.join(out, `canvas-${width}-${theme}.png`),
    });
    await page.keyboard.press("Escape");
    assert(!(await modal.count()), "Escape did not dismiss");
    const layouts = (await page.evaluate(() => window.calls.length)) - n;
    assert(layouts === 0, "Interaction caused Mermaid layout");
    assert(pan, "Canvas pan failed");
    return { sizes, pan, fullscreen: fs, extraLayouts: layouts };
  });
  const chinese = "中文-标题",
    pad = "\n\n" + "Padded line.\n\n".repeat(48),
    comp = `[重复](#${encodeURIComponent(chinese)}-1) [special](#a%3Ab)\n\n## 中文 标题${pad}## 中文 标题${pad}<a name="a:b"></a>\n\n### Special landing${pad}`;
  await page.evaluate(({ s, t }) => window.draw(s, t), { s: comp, t: theme });
  await check("duplicateEncoded", async () => {
    const l = page.locator("a").filter({ hasText: "重复" });
    const a = await linkJump(l, "中文 标题");
    assert(
      (await page
        .locator("[data-reader-fragment-focus]")
        .getAttribute("data-reader-fragment")) ===
        chinese + "-1",
      "Matched duplicate wrong",
    );
    return a;
  });
  await check("specialNamed", () =>
    linkJump(
      page.getByRole("link", { name: "special", exact: true }),
      "Special landing",
    ),
  );
  await check("canonical_virtual", async () => {
    await page.evaluate(
      ({ s, b }) => {
        document.querySelector("main").scrollTop = 0;
        window.canonical(s, b);
      },
      { s: input, b: blocks },
    );
    const head = page.getByRole("heading", { name: /^T00 ·/ }).first();
    await head.waitFor({ timeout: 5000 });
    const link = page.locator('a[href="#t12"]').first();
    const far = page.getByRole("heading", { name: /^T12 ·/ });
    const wasUnmounted = (await far.count()) === 0;
    assert(wasUnmounted, "Far row unexpectedly mounted");
    const landed = await linkJump(link, "T12 ·");
    const mounted = await page
      .locator("[data-block-type][data-block-index]")
      .count();
    assert(mounted < blocks.length / 2, "Expected virtual window");
    const auto = await linkJump(
      page.locator('a[href="#anchor-test"]'),
      "Anchor Test",
    );
    const later = page.locator('a[href^="#cr-document-note-"]').first();
    const returnId = await later.getAttribute("id", { timeout: 4500 });
    const note = await linkJump(later, null);
    assert(note.tag === "LI", "Repeated reference missed definition");
    const primary = page.locator("li[data-reader-fragment-focus]");
    assert(
      (await page.locator('li[data-reader-note="chain"]').count()) === 1,
      "Duplicate definition rendered",
    );
    const again = await linkJump(
      primary.locator("a[data-footnote-backref]"),
      null,
    );
    assert(
      (await page.evaluate(() => document.activeElement.id)) === returnId,
      "Backlink returned to first, not initiating reference",
    );
    return {
      blocks: blocks.length,
      mounted,
      wasUnmounted,
      landed,
      auto,
      note,
      again,
    };
  });
  return tasks;
}
