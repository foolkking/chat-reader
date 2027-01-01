import { expect, test } from "@playwright/test";
import { mockWorkspace, tabletSession } from "./workspace-fixture";

test.use({ serviceWorkers: "block", locale: "en-US" });

test("leaving the login queue restores the enabled password field even when frames stop", async ({ page }) => {
  const place = "synthetic_".padEnd(32, "b");
  const requests: string[] = [];
  await mockWorkspace(page);
  await page.route("**/api/auth/setup/status", route => route.fulfill({
    json: { login_admission: true, setup_required: false, registration_mode: "OPEN" },
  }));
  await page.route("**/api/auth/session", route => route.fulfill({
    json: { ...tabletSession, authenticated: false, password_reset_available: true },
  }));
  await page.route("**/api/auth/login", route => {
    requests.push("password");
    return route.abort();
  });
  await page.route("**/api/auth/login/admission", route => {
    const request = route.request();
    requests.push(request.method());
    expect(request.postData()).toBeNull();
    if (request.method() === "DELETE") {
      expect(request.headers()["x-login-place"]).toBe(place);
      return route.abort();
    }
    return route.fulfill({ json: { ready: false, place, wait_ms: 20_000 } });
  });
  await page.goto("/login?reauth=1");
  await expect(page.getByRole("link", { name: "Forgot password?" })).toBeVisible();
  await page.locator("#login-email").fill("one@example.test");
  const password = page.locator("#login-password");
  await password.fill("synthetic input");
  await password.press("Enter");
  await expect(page.getByRole("button", { name: "Cancel wait" })).toBeVisible();
  await expect(password).toBeDisabled();
  // A background page can stop receiving frames between pagehide and pageshow.
  // Focus must follow the React commit, including replacement of the disabled field.
  await page.evaluate(() => {
    const schedule = window.requestAnimationFrame;
    window.requestAnimationFrame = () => 0;
    window.addEventListener("pageshow", () => { window.requestAnimationFrame = schedule; }, { once: true });
    window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true }));
  });
  await expect(password).toBeEnabled();
  await expect(password).toHaveValue("");
  await expect(password).toBeFocused();
  await expect.poll(() => requests).toEqual(["POST", "DELETE"]);
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await expect(password).toBeFocused();
  expect(requests).toEqual(["POST", "DELETE"]);
});
