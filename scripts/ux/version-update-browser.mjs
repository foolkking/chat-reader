import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { join } from "node:path";

// Real runtime disclosure, React hook, request deadlines and CSS. Only transport
// and host phases are fixtures. The Linux rehearsal exercises the real fence.
export async function exerciseUpdatePanel({ page, panel, expect, width, locale, theme, out }) {
  const zh = locale === "zh-CN";
  const button = name => section.getByRole("button", { name });
  const toggle = panel.getByRole("button", { name: /^(版本更新|Version updates)$/ });
  const section = panel.getByRole("region", { name: /^(版本更新|Version updates)$/ });
  const original = page.url();
  const reduced = theme === "dark";
  await page.emulateMedia({ reducedMotion: reduced ? "reduce" : "no-preference" });
  const state = { current: "v0.1.48", revision: "a".repeat(64), source: "reader/example", channel: "stable",
    target: "v0.1.50", target_id: "b".repeat(64), archive_bytes: 179142280, notes: "Example release " + "x".repeat(600),
    job: { action: "prepare", id: "c".repeat(32), phase: "refused", reason: "insufficient_space" } };
  const writes = [];
  let offline = false, stale = false, fenced = false, denied = false;
  const read = () => ({ ...state, job: { ...state.job } });
  await page.route("**/api/app-info", route => route.fulfill({ json: { api_version: "0.1.0", revision: "a".repeat(40) } }));
  await page.route("**/api/admin/updates**", route => {
    const r = route.request(), op = new URL(r.url()).pathname.split("/").at(-1);
    assert.equal(r.redirectedFrom(), null);
    if (denied) return route.fulfill({ status: 403, json: { detail: "denied" } });
    if (offline || fenced) return route.fulfill({ status: 503, body: "" });
    if (r.method() === "POST") {
      writes.push(op);
      if (op === "ticket") return route.fulfill({ json: { ready: true } });
      if (op !== "check") {
        const intent = r.postDataJSON();
        assert.equal(intent.expected, state.revision);
        assert.equal(intent.target, state.target_id);
        state.job = { action: op, id: intent.id, phase: op === "apply" ? "backup" : "downloading" };
        if (op === "apply") {
          assert.equal(intent.preparation, state.preparation);
          fenced = true;
          // Drop one acknowledgement. A read must reconcile it without replaying the POST.
          if (reduced) return route.abort("failed");
        }
      }
    }
    return route.fulfill({ json: read() });
  });
  await page.route("**/__updates/status", route => {
    assert.equal(route.request().method(), "GET");
    if (offline) return route.abort("failed");
    return route.fulfill({ json: { phase: stale ? "succeeded" : state.job.phase,
      job_hash: createHash("sha256").update(stale ? "different" : state.job.id).digest("hex") } });
  });
  const shot = async name => {
    assert.equal(page.url(), original);
    assert.equal(await section.locator("a").count(), 0);
    assert.ok(await section.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await section.screenshot({ path: join(out, `update-${name}-${width}-${locale}-${theme}.png`) });
  };
  await toggle.focus(); await page.keyboard.press("Enter");
  await expect(section.getByRole("alert")).toContainText(zh ? "磁盘空间不足" : "disk space");
  await shot("refused");
  await section.locator("summary").first().click(); await shot("long-notes"); await section.locator("summary").first().click();
  await button(/下载并验证|Download and verify/).click();
  const step = section.locator('[aria-current="step"]');
  await expect(step).toHaveText(zh ? "下载" : "Download");
  assert.equal(await section.getByRole("button").count(), 0);
  assert.equal(await step.locator("span").first().evaluate(el => getComputedStyle(el).animationName), reduced ? "none" : "version-stage-pulse");
  await shot("download");
  Object.assign(state, { prepared: true, preparation: state.job.id, download_ms: 1400, ready_ms: 4200,
    plan: { mode: "full", reason: "mutable_host" }, last_full_ms: 362000 });
  state.job.phase = "prepared";
  await page.clock.fastForward(1100);
  const restart = button(/重启并升级|Restart to upgrade/);
  await expect(restart).toBeVisible(); await restart.click();
  await shot("confirm");
  await button(/取消|Cancel/).click(); await expect(restart).toBeFocused();
  await page.keyboard.press("Enter");
  await button(/确认重启|Confirm restart/).click();
  await expect(step).toHaveText(zh ? "备份" : "Backup"); await shot("backup");
  await toggle.click(); await toggle.click(); await expect(step).toBeVisible();
  stale = true; await page.clock.fastForward(1200);
  await expect(section.getByRole("status")).toHaveText(zh ? "正在重新连接" : "Reconnecting");
  await expect(section.getByText(/更新完成|Update complete/)).toHaveCount(0);
  offline = true; stale = false; await page.clock.fastForward(3000); await shot("offline");
  offline = false; state.job.phase = "health";
  await page.evaluate(() => dispatchEvent(new Event("online")));
  await expect(step).toHaveText(zh ? "复核" : "Verify");
  state.job.phase = "succeeded"; await page.clock.fastForward(1200);
  await expect(section.getByText(/更新完成|Update complete/)).toHaveCount(0);
  fenced = false; Object.assign(state, { current: state.target, target: undefined, target_id: undefined, prepared: false, notes: undefined });
  await page.clock.fastForward(11000);
  await expect(section.getByRole("status")).toHaveText(zh ? "更新完成" : "Update complete");
  await expect(button(/刷新页面|Reload page/)).toBeVisible(); await shot("success");
  assert.deepEqual(writes, ["ticket", "prepare", "ticket", "apply"]);
  await toggle.click(); state.job.phase = "recovery_required"; await toggle.click();
  await expect(section.getByRole("alert")).toContainText(zh ? "人工恢复" : "Manual recovery");
  await expect(section.getByRole("button")).toHaveCount(0);
  await toggle.click(); denied = true; await toggle.click();
  await expect(section.getByRole("alert")).toContainText(zh ? "无权" : "Administrator access");
  await expect(section.getByText("v0.1.50")).toHaveCount(0);
}
