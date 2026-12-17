// Actual login adapter, isolated HTML/API fixture; never opens a real account.
const fs = require("node:fs"), path = require("node:path"), assert = require("node:assert/strict");
const { createRequire } = require("node:module");
const { chromium } = createRequire(path.resolve(__dirname, "../../apps/web/package.json"))("@playwright/test");
const { rehearsalLogin } = require("./rehearsal-login.cjs");
const source = process.env.REHEARSAL_LOGIN_SOURCE
  ? fs.readFileSync(process.env.REHEARSAL_LOGIN_SOURCE, "utf8")
  : fs.readFileSync(path.join(__dirname, "update-lab-browser.cjs"), "utf8");
const begin = source.indexOf('  await rehearsalLogin({');
const end = source.indexOf('  const noOrigin=', begin);
assert.ok(begin > 0 && end > begin);
const loginFlow = source.slice(begin, end);
const enclosingBranch = /\n[ \t]*}\s*$/.exec(loginFlow);
assert.ok(enclosingBranch, "login flow must end before its enclosing branch closes");
const execute = new (Object.getPrototypeOf(async function(){}).constructor)(
  "p", "origin", "credential", "rehearsalLogin", "delay", "console",
  loginFlow.slice(0, -enclosingBranch[0].length),
);
const origin = "https://rehearsal.invalid";
const html = `<!doctype html><form><input id="login-email"><input id="login-password" type="password"><button type="submit" disabled>Sign in</button></form><script>
const e=document.querySelector('#login-email'),p=document.querySelector('#login-password'),b=document.querySelector('button');let busy=false;
function render(){e.disabled=p.disabled=busy;b.disabled=busy||!e.value||!p.value;}e.oninput=p.oninput=render;
document.querySelector('form').onsubmit=async event=>{event.preventDefault();busy=true;render();const response=await fetch('/api/auth/login',{method:'POST',body:JSON.stringify({email:e.value,password:p.value})});if(response.ok)location.replace('/');else{p.value='';busy=false;render();}};
</script>`;
async function main() {
  const browser = await chromium.launch(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH
    ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH } : { channel: "chromium" });
  const cases = [];
  try {
    for (const statuses of [[200], [429, 200], [403]]) {
      const context = await browser.newContext({ serviceWorkers: "block" });
      const page = await context.newPage(); page.setDefaultTimeout(1500);
      let calls = 0; const waits = [], logs = [];
      await context.route(origin + "/**", async route => {
        const u = new URL(route.request().url());
        if (u.pathname === "/api/auth/login") {
          const status = statuses[calls++]; assert.ok(status);
          assert.deepEqual(route.request().postDataJSON(), { email: "synthetic@example.test", password: "synthetic-password" });
          await route.fulfill({ status, contentType: "application/json", headers: status === 429 ? { "Retry-After": "32" } : {}, body: "{}" });
        } else await route.fulfill({ contentType: "text/html", body: u.pathname === "/login" ? html : "<main>Authenticated</main>" });
      });
      await page.goto(origin + "/login");
      let error;
      try { await execute(page, origin, { email: "synthetic@example.test", password: "synthetic-password" }, rehearsalLogin,
        async ms => { waits.push(ms); }, { log: message => logs.push(message) }); }
      catch (e) { error = e; }
      if (statuses[0] === 403) { assert.match(String(error), /synthetic login failed/); assert.equal(page.url(), origin + "/login"); }
      else { if (error) throw error; assert.equal(page.url(), origin + "/"); }
      assert.equal(calls, statuses.length); assert.deepEqual(waits, statuses[0] === 429 ? [32000] : []);
      assert.equal(logs.length, statuses.length); cases.push({ statuses, calls, waits, passed: true });
      await context.close();
    }
  } finally { await browser.close(); }
  console.log(JSON.stringify({ fixture: "actual adapter with isolated browser form, not production", cases }, null, 2));
}
if (require.main === module) {
  main().catch(error => { console.error(error.stack); process.exitCode = 1; });
}

module.exports = { execute };
