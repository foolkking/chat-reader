// Requires a running disposable API/worker, exact Web build and synthetic account.
const { spawnSync } = require("node:child_process");
const path = require("node:path");
const fs = require("node:fs");
const root = path.resolve(__dirname, "../..");
const requireWeb = require("node:module").createRequire(path.join(root, "apps/web/package.json"));
const allowed = [
  "ai-rich-markdown-attachment.spec.ts", "ai-rich-markdown.spec.ts",
  "message-markdown-copy.spec.ts", "reader-markdown-copy.spec.ts",
];
(async () => {
  const base = process.env.PLAYWRIGHT_BASE_URL;
  if (base !== "http://127.0.0.1:3107" || !process.env.READER_QA_PASSWORD)
    throw Error("Requires the named loopback fixture and synthetic password.");
  const temp = fs.realpathSync(process.env.TEMP);
  if (!/^(E:\\chat-reader-temp\\|C:\\Users\\86182\\Desktop\\wkkk\\)/i.test(temp))
    throw Error("Set TEMP to an existing approved per-task directory.");
  const specs = process.argv.slice(2);
  if (specs.some(spec => !allowed.includes(spec))) throw Error("Unknown fixture selection.");
  const request = await requireWeb("@playwright/test").request.newContext();
  try {
    const response = await request.post(base + "/api/auth/login", {
      headers: { Origin: base },
      data: { email: "reader-qa@example.test", password: process.env.READER_QA_PASSWORD },
    });
    if (!response.ok()) throw Error(`Synthetic sign-in: HTTP ${response.status()}`);
    const result = spawnSync(process.execPath, [
      requireWeb.resolve("@playwright/test/cli"), "test",
      "--config=" + path.join(__dirname, "protected-reading.config.cjs"),
      ...(specs.length ? specs : allowed.slice(0, 3)),
    ], {
      stdio: "inherit", cwd: path.join(root, "apps/web"),
      env: { ...process.env, PLAYWRIGHT_REUSE_EXISTING_SERVER: "1",
        E2E_RICH_MARKDOWN: "1", E2E_RICH_MARKDOWN_ATTACHMENT: "1", E2E_MESSAGE_MARKDOWN_COPY: "1",
        READER_SYNTH_SESSION: JSON.stringify(await request.storageState()) },
    });
    process.exitCode = result.status ?? 1;
  } finally { await request.dispose(); }
})().catch(error => { console.error(error.message); process.exitCode = 1; });
