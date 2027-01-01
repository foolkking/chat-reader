// Synthetic, disposable Chrome only. Permission is granted using Chrome's
// own extension details page, with the same manifest as the distribution.
const assert = require("node:assert/strict");
const cp = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const temp = process.env.RUNNER_TEMP;
assert(process.env.GITHUB_ACTIONS === "true" && temp && path.isAbsolute(temp));
const out = fs.mkdtempSync(path.join(temp, "reader-private-"));
const build = path.join(out, "extension");
const report = {revision: process.env.GITHUB_SHA, attempt: process.env.GITHUB_RUN_ATTEMPT,
  started: new Date().toISOString(), checks: []};
let browser;

async function developerMode() {
  // Unpacked extensions must be allowed to reload, including when Chrome
  // changes their permissions. Use only the new profile created below.
  const page = await browser.newPage();
  await page.goto("chrome://extensions/");
  const toggle = await page.waitForFunction(() => document.querySelector("extensions-manager")
    ?.shadowRoot?.querySelector("extensions-toolbar")?.shadowRoot?.querySelector("#devMode"));
  if (!await toggle.evaluate(el => el.checked)) await toggle.asElement().click();
  await page.waitForFunction(el => el.checked, {timeout: 10000}, toggle);
  await page.close();
  report.checks.push("unpacked-reload-enabled");
}

async function enableInSettings(id) {
  const page = await browser.newPage();
  await page.goto(`chrome://extensions/?id=${id}`);
  const toggle = await page.waitForFunction(() => {
    const view = document.querySelector("extensions-manager")?.shadowRoot
      ?.querySelector("extensions-detail-view")?.shadowRoot;
    const row = [...(view?.querySelectorAll("extensions-toggle-row") || [])]
      .find(el => /incognito/i.test(el.id + el.textContent) && el.getClientRects().length);
    return row?.shadowRoot?.querySelector("cr-toggle");
  }, {timeout: 10000});
  assert.equal(await toggle.evaluate(el => el.checked), false);
  await toggle.asElement().click();
  await page.waitForFunction(el => el.checked, {timeout: 10000}, toggle);
  // The checkbox is optimistic. Wait for Chrome's extension registry,
  // not a background worker (MV3 need not start one after a permission change).
  await page.waitForFunction(async id => {
    const info = await new Promise(ok => chrome.developerPrivate.getExtensionInfo(id, ok));
    return info?.state === "ENABLED" && info.incognitoAccess?.isActive;
  }, {timeout: 10000}, id);
  await page.close();
  report.checks.push("incognito-permission-active");
}

async function inspect(page, privacy, expected) {
  await page.waitForFunction(() => !!globalThis.ReaderClient);
  const result = await page.evaluate(async () => {
    await ReaderClient.trust;
    const win = await chrome.windows.getCurrent();
    const root = await navigator.storage.getDirectory();
    const local = await ReaderStore.local.get("fixture");
    const session = await ReaderStore.session.get("fixture");
    let text = null;
    try {
      text = await (await (await root.getFileHandle("fixture")).getFile()).text();
    } catch (e) {
      if (e.name !== "NotFoundError") throw e;
    }
    return {window: win.incognito, extension: chrome.extension.inIncognitoContext,
      values: [local.fixture ?? null, session.fixture ?? null, text],
      quota: (await navigator.storage.estimate()).quota};
  });
  assert.equal(result.window, privacy);
  assert.equal(result.extension, privacy);
  assert.deepEqual(result.values, [expected, expected, expected]);
  return result.quota;
}

async function mark(page, value) {
  await page.evaluate(async fixture => {
    await ReaderStore.local.set({fixture});
    await ReaderStore.session.set({fixture});
    const file = await (await navigator.storage.getDirectory()).getFileHandle("fixture", {create: true});
    const stream = await file.createWritable();
    await stream.write(fixture);
    await stream.close();
  }, value);
}

async function stage(page, blocks, folder = false) {
  return page.evaluate(async ({blocks, folder}) => {
    const root = folder ? await ReaderStaging.root() : await navigator.storage.getDirectory();
    const key = folder ? crypto.randomUUID() : "scratch";
    const dir = await root.getDirectoryHandle(key, {create: true, device:"fixture-device"});
    const meta = {id: "fixture", lineage: "list"};
    const writer = await ReaderArchive.writer(dir, meta);
    const asset = writer.stage(), stream = await asset.createWritable();
    let complete = 0;
    try {
      const chunk = new Uint8Array(ReaderArchive.CHUNK);
      for (let i = 0; i < blocks; i++) {
        await stream.write(chunk.fill(i));
        complete += chunk.length;
      }
      await stream.close();
      const ref = "assets/test.bin";
      await writer.begin({id: "q", role: "user", assets: [ref]});
      await writer.text(`[test](${ref})`);
      await writer.end();
      const file = await writer.finish(new Map([[ref, asset]]));
      const remaining = [];
      for await (const [name] of dir) remaining.push(name);
      const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
      const sha = Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("");
      if (sha !== meta.zipDigest || remaining.join() !== "import.zip" || file.size <= complete)
        throw Error("Archive digest or scratch release failed");
      if (folder) {
        if (!file.encrypted) throw Error("Folder was ignored");
        // Reopen through IndexedDB, as the offscreen uploader does. Changing
        // the preference must not orphan a paused upload or switch its bytes.
        await ReaderStaging.choose("fixture-device", null);
        const fresh = await ReaderStaging.root();
        const again = await fresh.getDirectoryHandle(key, {device:"fixture-device"});
        const sealed = await (await again.getFileHandle("import.zip")).getFile();
        const ref = new Uint8Array(await file.arrayBuffer());
        let sent = 0;
        await ReaderUpload({key, file:sealed, binding:{size:file.size, sha256:sha}, report:()=>{},
          request:async (path,opts) => {
            if (path.startsWith("requests/")) return Response.json({id:null});
            if (path.endsWith("/finish")) return Response.json({id:"fixture"});
            if (path.endsWith("/chunks")) {
              const bytes = new Uint8Array(await opts.body.get("chunk").arrayBuffer());
              if (!bytes.length || +opts.body.get("offset") !== sent || bytes.some((v,i)=>v!==ref[sent+i]))
                throw Error("Reopened upload differs");
              sent += bytes.length;
            }
            return Response.json({size:file.size, offset:sent, chunk_bytes:4*1024*1024-3});
          }});
        if (sent!==ref.length) throw Error("Incomplete folder upload");
      }
      return {complete, zip: file.size, sha};
    } catch (e) {
      await stream.abort();
      await writer.abort();
      if (e.name !== "QuotaExceededError") throw e;
      return {complete, error: e.name};
    } finally {
      await root.removeEntry(key, {recursive: true});
    }
  }, {blocks,folder});
}

(async () => {
  cp.execFileSync(process.execPath, [path.join(__dirname, "package-reader.cjs"), "https://reader.example.test", build]);
  fs.writeFileSync(path.join(build, "probe.html"),
    ["config", "private-storage", "client", "sha256", "staging", "package", "upload"].map(n => `<script src="${n}.js"></script>`).join(""));
  const {default: puppeteer} = await import("puppeteer-core");
  browser = await puppeteer.launch({executablePath: "/usr/bin/google-chrome", headless: true, pipe: true,
    enableExtensions: true, userDataDir: path.join(out, "profile"), env: {...process.env, HOME: out},
    args: ["--no-first-run", "--lang=en-US", "--enable-unsafe-extension-debugging"]});
  report.browser = await browser.version();
  await developerMode();
  const session = await browser.target().createCDPSession();
  const {id} = await session.send("Extensions.loadUnpacked", {path: build});
  const origin = `chrome-extension://${id}`;
  const initial = await browser.newPage();
  await initial.goto(`${origin}/probe.html`);
  const allowed = () => new Promise(resolve => chrome.extension.isAllowedIncognitoAccess(resolve));
  assert.equal(await initial.evaluate(allowed), false);
  report.normalQuota = await inspect(initial, false, null);
  // Chrome reloads the extension and detaches its existing pages on opt-in.
  await initial.close();
  await enableInSettings(id);
  const normal = await browser.newPage();
  await normal.goto(`${origin}/probe.html?regular`);
  assert.equal(await normal.evaluate(allowed), true);
  await mark(normal, "normal");
  await inspect(normal, false, "normal");
  report.checks.push("opted-in-via-Chrome");
  async function open(label) {
    const url = `${origin}/probe.html?${label}`;
    // In split mode a regular page cannot inspect an incognito window,
    // even when it created it. Check the new window from inside that context.
    await normal.evaluate(async url => { await chrome.windows.create({incognito: true, url}); }, url);
    const target = await browser.waitForTarget(t => t.url() === url, {timeout: 10000});
    const page = await target.page();
    const info = await page.evaluate(async () => {
      const win = await chrome.windows.getCurrent({populate: true});
      return {id: win.id, incognito: win.incognito, count: win.tabs.length};
    });
    assert.equal(info.incognito, true);
    assert.equal(info.count, 1);
    return {page, id: info.id, close: () => page.close()};
  }
  const first = await open("first");
  report.privateQuota = await inspect(first.page, true, null);
  await mark(first.page, "private");
  const second = await open("second");
  assert.notEqual(first.id, second.id);
  await inspect(second.page, true, "private");
  await first.close();
  await inspect(second.page, true, "private");
  await inspect(normal, false, "normal");
  report.checks.push("shared-only-within-private-session");
  report.package = await stage(second.page, 97);
  assert.equal(report.package.complete, 97 * 262144);
  assert.ok(report.package.sha);
  report.checks.push("segmented-archive");
  const devtools = await second.page.createCDPSession();
  report.injectedQuota = 16 * 1024 * 1024;
  try {
    await devtools.send("Storage.overrideQuotaForOrigin", {origin, quotaSize: report.injectedQuota});
    report.pressure = await stage(second.page, 97);
    assert.equal(report.pressure.error, "QuotaExceededError");
  } finally {
    await devtools.send("Storage.overrideQuotaForOrigin", {origin});
  }
  report.recovered = await stage(second.page, 97);
  assert.deepEqual(report.recovered, report.package);
  report.checks.push("quota-error-cleanup-and-retry");
  // A separate real directory handle stands in for the OS picker in headless
  // Chrome. It still shares the test profile's quota. Never pick a user folder.
  for (const [page,other] of [[normal,second.page],[second.page,normal]]) {
    await page.evaluate(async () => {
      const dir=await (await navigator.storage.getDirectory()).getDirectoryHandle("fixture-folder",{create:true});
      await ReaderStaging.choose("fixture-device",dir);
    });
    assert.equal(await other.evaluate(async()=>!!await ReaderStaging.chosen("fixture-device")),false);
    assert.deepEqual(await stage(page,97,true),report.package);
    assert.equal(await page.evaluate(async()=>{
      const folder=await (await navigator.storage.getDirectory()).getDirectoryHandle("fixture-folder");
      for await (const _ of folder) return false;
      return true;
    }),true);
  }
  report.checks.push("split-encrypted-folder-reopen-upload-cleanup");
  await second.close();
  const reopened = await open("reopened");
  await inspect(reopened.page, true, null);
  await inspect(normal, false, "normal");
  await reopened.close();
  report.checks.push("last-window-cleanup");
})().catch(error => {
  report.failure = error.message;
  console.error(error);
  process.exitCode = 1;
}).finally(async () => {
  if (browser) await browser.close();
  fs.writeFileSync(path.join(out, "result.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report));
});
