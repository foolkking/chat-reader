// Synthetic cookies are received in process memory, never a storage-state file.
const path = require("node:path");
const root = path.resolve(__dirname, "../..");
const base = require(path.join(root, "apps/web/playwright.config.ts")).default;
module.exports = {
  ...base,
  testDir: path.join(root, "apps/web/e2e"),
  reporter: [["list"]],
  outputDir: path.join(process.env.TEMP, "protected-reading-results"),
  use: {
    ...base.use,
    extraHTTPHeaders: { Origin: process.env.PLAYWRIGHT_BASE_URL },
    storageState: JSON.parse(process.env.READER_SYNTH_SESSION),
    trace: "off", screenshot: "off", video: "off",
  },
};
