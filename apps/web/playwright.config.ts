import { defineConfig } from "@playwright/test";
import path from "node:path";

const reuseExistingServer = process.env.PLAYWRIGHT_REUSE_EXISTING_SERVER === "1";
const useBundledChromium = process.env.PLAYWRIGHT_USE_BUNDLED_CHROMIUM === "1";
const chromiumExecutablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH;
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:3107";
const runPwaNegativeMatrix = process.env.E2E_PWA_NEGATIVE === "1";
const pnpmCommand = process.env.PNPM_HOME ? "pnpm" : "corepack pnpm";
const gateId = (process.env.PLAYWRIGHT_GATE_ID ?? "local")
  .trim()
  .replace(/[^a-zA-Z0-9_-]+/g, "-")
  .replace(/^-+|-+$/g, "") || "local";
const testIgnore = runPwaNegativeMatrix
  ? []
  : [
      "**/pwa-negative.spec.ts",
      // The release workflow runs this destructive browser probe in its own
      // required gate. Repeating it inside the long baseline can crash the
      // bundled Chromium process after the assertions have already passed.
      ...(gateId === "default-pwa" ? ["**/csp-enforcement.spec.ts"] : []),
    ];
const gateEvidenceReporter = process.env.PLAYWRIGHT_GATE_ID
  ? [["./e2e/gate-evidence-reporter.ts", {
      gateId,
      outputFile: path.join(
        process.env.PLAYWRIGHT_OUTPUT_DIR
          ? path.resolve(process.env.PLAYWRIGHT_OUTPUT_DIR)
          : `test-results/${gateId}`,
        "gate-evidence.json",
      ),
    }]] as const
  : [];
// Only isolated Settings shards enable these genuine Playwright reporters.
// Their native blob/JSON results are independently merged and compared with
// the full --list inventory; a count-only gate cannot prove shard coverage.
const blobReporter = process.env.PLAYWRIGHT_BLOB_OUTPUT_DIR
  ? [["blob", { outputDir: process.env.PLAYWRIGHT_BLOB_OUTPUT_DIR }]] as const
  : [];
const jsonReporter = process.env.PLAYWRIGHT_JSON_OUTPUT_NAME
  ? [["json"]] as const
  : [];

export default defineConfig({
  testDir: "./e2e",
  testIgnore,
  outputDir: process.env.PLAYWRIGHT_OUTPUT_DIR
    ? path.resolve(process.env.PLAYWRIGHT_OUTPUT_DIR)
    : `test-results/${gateId}`,
  timeout: 90_000,
  expect: { timeout: 60_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"], ...gateEvidenceReporter, ...blobReporter, ...jsonReporter],
  use: {
    baseURL,
    // Use Playwright's pinned full Chromium/new headless mode. The separate
    // headless-shell binary can crash during context teardown (SIGSEGV on CI).
    ...(useBundledChromium ? { channel: "chromium" } : chromiumExecutablePath ? { launchOptions: { executablePath: chromiumExecutablePath } } : { channel: "chrome" }),
    serviceWorkers: "allow",
    trace: "retain-on-failure",
  },
  webServer: {
    command: `${pnpmCommand} exec next start --hostname 127.0.0.1 -p 3107`,
    url: `${baseURL}/library`,
    timeout: 180_000,
    reuseExistingServer,
  },
});
