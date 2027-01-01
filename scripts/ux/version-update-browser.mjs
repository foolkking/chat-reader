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
  let offline = false, stale = false, fenced = false, denied = false, lostBeforeStart = false;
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
        if (lostBeforeStart) return route.abort("failed");
        state.job = { action: op, id: intent.id, phase: op === "apply" ? "program-switch" : "downloading" };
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
    plan: { mode: "full", reason: "mutable_host" }, last_full_ms: 362000,
    previous: "v0.1.47", previous_id: "d".repeat(64), rollback_plan: { mode: "full" } });
  state.job.phase = "prepared";
  await page.clock.fastForward(1100);
  const restart = button(/重启并升级|Restart to upgrade/);
  const rollback = button(/回滚到|Roll back to/);
  const reloadPanel = async () => { await toggle.click(); await toggle.click(); };
  await expect(section.getByText(/网页更新不可用|Web update unavailable/)).toBeVisible();
  await expect(restart).toHaveCount(0);
  await expect(rollback).toHaveCount(0);
  await expect(section.getByText(/验证通过，等待确认重启|Verified. Ready to restart/)).toHaveCount(0);
  await shot("manual-maintenance");
  assert.deepEqual(writes, ["ticket", "prepare"]);
  state.plan = { mode: "program", roles: ["web", "api"] };
  state.rollback_plan = { mode: "program", roles: ["web"] };
  state.preparation = undefined;
  await reloadPanel();
  await expect(rollback).toBeVisible();
  await expect(restart).toHaveCount(0);
  await rollback.click();
  await expect(section.getByText(/仅换程序|Program-only update/)).toBeVisible();
  await button(/取消|Cancel/).click(); await expect(rollback).toBeFocused();
  state.preparation = state.job.id;
  state.plan.roles = ["worker"];
  await reloadPanel();
  await expect(section.getByText(/网页更新不可用|Web update unavailable/)).toBeVisible();
  await expect(restart).toHaveCount(0);
  state.plan.roles = ["api", "web"];
  await reloadPanel();
  await expect(restart).toBeVisible(); await restart.click();
  await expect(section.getByText(/API \+ Web/)).toBeVisible();
  await shot("confirm");
  await button(/取消|Cancel/).click(); await expect(restart).toBeFocused();
  await page.keyboard.press("Enter");
  await button(/确认重启|Confirm restart/).click();
  await expect(step).toHaveText(zh ? "切换" : "Switch"); await shot("program-switch");
  await toggle.click(); await toggle.click(); await expect(step).toBeVisible();
  stale = true; await page.clock.fastForward(1200);
  await expect(section.getByRole("status")).toHaveText(zh ? "正在重新连接" : "Reconnecting");
  await expect(section.getByText(/更新完成|Update complete/)).toHaveCount(0);
  offline = true; stale = false; await page.clock.fastForward(3000); await shot("offline");
  offline = false; state.job.phase = "program-health";
  await page.evaluate(() => dispatchEvent(new Event("online")));
  await expect(step).toHaveText(zh ? "复核" : "Verify");
  state.job.phase = "succeeded"; await page.clock.fastForward(1200);
  await expect(section.getByText(/更新完成|Update complete/)).toHaveCount(0);
  fenced = false; Object.assign(state, { current: state.target, target: undefined, target_id: undefined, prepared: false, notes: undefined });
  await page.clock.fastForward(11000);
  await expect(section.getByRole("status")).toHaveText(zh ? "更新完成" : "Update complete");
  await expect(button(/刷新页面|Reload page/)).toBeVisible(); await shot("success");
  assert.deepEqual(writes, ["ticket", "prepare", "ticket", "apply"]);
  // Existing maintenance remains observable even though a new full switch cannot be requested here.
  await toggle.click(); state.job.phase = "backup"; state.plan = { mode: "full" }; await toggle.click();
  await expect(step).toHaveText(zh ? "备份" : "Backup"); await shot("backup");
  state.job.phase = "health"; await page.clock.fastForward(1200);
  await expect(step).toHaveText(zh ? "复核" : "Verify");
  state.job.phase = "succeeded"; await page.clock.fastForward(1200);
  await expect(button(/刷新页面|Reload page/)).toBeVisible();
  // A lost request can also leave the host on an unrelated, successful job.
  // That old success must never count as this request's acknowledgement.
  state.target = "v0.1.51"; state.target_id = "e".repeat(64); state.plan = undefined;
  lostBeforeStart = true; await reloadPanel();
  await button(/下载并验证|Download and verify/).click();
  await expect(section.getByRole("status")).toHaveText(zh ? "正在重新连接" : "Reconnecting");
  await page.clock.fastForward(3000);
  await expect(section.getByRole("alert")).toContainText(zh ? "未找到本次操作" : "No matching operation");
  await expect(section.getByText(/更新完成|Update complete/)).toHaveCount(0);
  await expect(button(/重新获取状态|Refresh status/)).toBeVisible();
  await shot("unconfirmed");
  await button(/重新获取状态|Refresh status/).click();
  await expect(section.getByText("v0.1.50", { exact: true })).toBeVisible();
  await expect(section.getByText(/更新完成|Update complete/)).toHaveCount(0);
  await expect(button(/刷新页面|Reload page/)).toHaveCount(0);
  await expect(button(/下载并验证|Download and verify/)).toBeEnabled();
  assert.deepEqual(writes, ["ticket", "prepare", "ticket", "apply", "ticket", "prepare"]);
  if (width === 375 && zh) {
    // Reload the entire document after the host switched but before a poll
    // could confirm it. The old tab can no longer provide React state.
    lostBeforeStart = false;
    state.prepared = true;
    state.plan = { mode: "program", roles: ["api", "web"] };
    state.preparation = "f".repeat(32);
    state.job = { action: "prepare", id: state.preparation, phase: "prepared" };
    await reloadPanel();
    await restart.click();
    await button(/确认重启|Confirm restart/).evaluate(el => { el.click(); el.click(); });
    await expect(step).toHaveText("切换");
    const expected = [...writes];
    assert.deepEqual(expected.slice(6), ["ticket", "apply"]);
    const accepted = state.job.id;
    const savedHash = () => page.evaluate(() => sessionStorage.getItem("chat-reader:pending-program-update"));
    assert.equal(await savedHash(), createHash("sha256").update(accepted).digest("hex"));
    assert.equal(await page.evaluate(id => JSON.stringify(sessionStorage).includes(id), accepted), false);
    if (!reduced) state.job.id = "9".repeat(32);
    state.job.phase = "succeeded";
    fenced = false;
    offline = reduced;
    Object.assign(state, { current: state.target, target: undefined, target_id: undefined, prepared: false });
    await page.reload();
    await toggle.click();
    if (reduced) {
      await expect(section.getByRole("alert")).toBeVisible();
      await expect(section.getByText("更新完成")).toHaveCount(0);
      offline = false;
      await button(/重新获取状态/).click();
      await expect(section.getByRole("status")).toHaveText("更新完成");
      await expect(button(/刷新页面/)).toBeVisible();
    } else {
      await expect(section.getByRole("alert")).toContainText("未找到本次操作");
      await expect(section.getByText("更新完成")).toHaveCount(0);
      await button(/重新获取状态/).click();
      await expect(section.getByText("v0.1.51", { exact: true })).toBeVisible();
      await expect(section.getByText("更新完成")).toHaveCount(0);
    }
    assert.deepEqual(writes, expected);
    await expect.poll(savedHash).toBeNull();
  }
  await toggle.click(); state.job.phase = "recovery_required"; await toggle.click();
  await expect(section.getByRole("alert")).toContainText(zh ? "人工恢复" : "Manual recovery");
  await expect(section.getByRole("button")).toHaveCount(0);
  await toggle.click(); denied = true; await toggle.click();
  await expect(section.getByRole("alert")).toContainText(zh ? "无权" : "Administrator access");
  await expect(section.getByText("v0.1.50")).toHaveCount(0);
  await expect(section.getByText("v0.1.51")).toHaveCount(0);
}
