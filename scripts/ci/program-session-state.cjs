"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createRequire } = require("node:module");

const { chromium } = createRequire(path.resolve(__dirname, "../../apps/web/package.json"))("@playwright/test");
const { rehearsalLogin } = require("./rehearsal-login.cjs");
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function main() {
  const output = process.env.UPDATE_LAB_SESSION_STATE;
  const runnerTemp = process.env.RUNNER_TEMP;
  const loginFile = process.env.UPDATE_LAB_LOGIN;
  assert.ok(output && runnerTemp && loginFile, "private runner session paths are required");
  const sessionPath = path.resolve(output);
  assert.equal(path.dirname(sessionPath), path.resolve(runnerTemp), "session state must stay directly under RUNNER_TEMP");
  assert.equal(fs.existsSync(sessionPath), false, "session state path must be fresh");

  const port = process.env.UPDATE_LAB_ALTERNATE_PORT === "32482" ? "32482" : "32481";
  const origin = `https://localhost:${port}`;
  const credential = JSON.parse(fs.readFileSync(loginFile, "utf8"));
  const browser = await chromium.launch(
    process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH
      ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH }
      : { channel: "chromium" },
  );
  try {
    const context = await browser.newContext({
      ignoreHTTPSErrors: true,
      viewport: { width: 1440, height: 900 },
      locale: "en-US",
      serviceWorkers: "block",
    });
    try {
      const page = await context.newPage();
      page.setDefaultTimeout(20000);
      await page.goto(`${origin}/login`);
      await rehearsalLogin({
        submit: async () => {
          await page.locator("#login-email").fill(credential.email);
          await page.locator("#login-password").fill(credential.password);
          const [response] = await Promise.all([
            page.waitForResponse(
              (candidate) =>
                candidate.url() === `${origin}/api/auth/login` &&
                candidate.request().method() === "POST",
            ),
            page.getByRole("button", { name: /^(Sign in|登录)$/ }).click(),
          ]);
          return response;
        },
        wait: delay,
        record: (value) => console.log("root session admission: " + JSON.stringify(value)),
      });
      await page.waitForURL((url) => url.pathname === "/");
      assert.equal((await context.request.get(`${origin}/api/admin/updates`)).status(), 200);

      const state = await context.storageState();
      assert.ok(state.cookies.length > 0 || state.origins.length > 0, "authenticated browser state is empty");
      fs.writeFileSync(sessionPath, JSON.stringify(state), { flag: "wx", mode: 0o600 });
      fs.chmodSync(sessionPath, 0o600);
      assert.equal(fs.statSync(sessionPath).mode & 0o077, 0, "root-session state must be private");
      console.log("PASS: one private root session is ready for the program acceptance samples");
    } finally {
      await context.close();
    }
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
