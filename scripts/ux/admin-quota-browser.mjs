// Real quota panels, dialogs and clients; synthetic authenticated HTTP fixture.
// No real account, upload or production service is contacted.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
const root = resolve(dirname(fileURLToPath(import.meta.url)), "../.."), web = join(root, "apps/web");
const require = createRequire(join(web, "package.json"));
const temp = resolve(process.env.RUNNER_TEMP ?? process.env.TEMP ?? "");
if (process.platform === "win32") assert.match(temp.replaceAll("\\", "/").toLowerCase(), /^(?:c:\/users\/86182\/desktop\/wkkk|e:\/chat-reader-temp)\/[^/]+/);
else assert.ok(process.env.RUNNER_TEMP || process.env.TEMP);
const out = join(temp, "admin-quota-browser");
mkdirSync(out, { recursive: true });
const modulePath = file => JSON.stringify(join(web, file).replaceAll("\\", "/"));
writeFileSync(join(out, "loader.cjs"), `const ts=require(${JSON.stringify(require.resolve("typescript"))});
module.exports=s=>ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext,jsx:ts.JsxEmit.ReactJSX}}).outputText;`);
writeFileSync(join(out, "adapters.tsx"), `
export const usePreferences=()=>({resolvedLocale:window.gateLocale});
export const authenticationGeneration=()=>window.authGeneration??1;
export const AUTH_GENERATION_CHANGED_EVENT="chat-reader:auth-generation-changed";
export const notifyAuthenticationFailure=()=>{};
export const captureOfflineAccess=()=>({});
export const assertOfflineAccess=()=>{};
export const ACCOUNT_CAPABILITIES_CHANGED_EVENT="synthetic-capabilities";
export const AUTH_UNAUTHORIZED_EVENT="synthetic-auth";
export const OFFLINE_ACCESS_LOCKED_EVENT="synthetic-lock";
export const usePathname=()=>"/settings";

`);
writeFileSync(join(out, "entry.tsx"), `
import React,{useState} from "react";
import {createRoot} from "react-dom/client";
import {QueryClient,QueryClientProvider} from "@tanstack/react-query";
import {InteractionDialogProvider} from ${modulePath("components/interaction-dialog-provider.tsx")};
import {AdminFeaturesPanel} from ${modulePath("components/admin-feature-settings.tsx")};
const client=new QueryClient({defaultOptions:{queries:{retry:false}}});
function Fixture(){const[open,setOpen]=useState(true);return <main style={{maxWidth:720,margin:"24px auto",padding:12}}>
 <button onClick={()=>setOpen(!open)}>Toggle panel</button>{open&&<AdminFeaturesPanel/>}
</main>;}
createRoot(document.getElementById("root")).render(<QueryClientProvider client={client}><InteractionDialogProvider><Fixture/></InteractionDialogProvider></QueryClientProvider>);
`);
const webpack = require("next/dist/compiled/webpack/webpack").webpack;
await new Promise((yes, no) => webpack({
  mode: "production", context: root, entry: join(out, "entry.tsx"), output: { path: out, filename: "bundle.js" },
  optimization: { minimize: false },
  resolve: { extensions: [".tsx", ".ts", ".js"], modules: ["node_modules", join(web, "node_modules"), join(root, "node_modules")],
    alias: { "react$": require.resolve("react"), "react/jsx-runtime$": require.resolve("react/jsx-runtime"), "react-dom/client$": require.resolve("react-dom/client") } },
  plugins: [
    new webpack.NormalModuleReplacementPlugin(/(?:preferences-provider|offline-access|auth-client|next\/navigation)$/, resource => { resource.request = join(out, "adapters.tsx"); }),
    // Next replaces public build metadata at compile time. Keep this standalone
    // production-runtime harness aligned with the default Next build value.
    new webpack.DefinePlugin({
      "process.env.NEXT_PUBLIC_BUILD_REVISION": JSON.stringify(""),
      "process.env.NEXT_PUBLIC_PWA_NEGATIVE_TESTS": JSON.stringify(""),
    }),
  ],
  module: { rules: [{ test: /\.tsx?$/, exclude: /node_modules/, use: join(out, "loader.cjs") }] },
}, (error, stats) => error || stats.hasErrors() ? no(error ?? Error(stats.toString({ all: false, errors: true }))) : yes()));
const styles = await require("postcss")([require("tailwindcss")({ content: [join(web, "components/**/*.tsx")] })])
  .process(readFileSync(join(web, "app/globals.css"), "utf8"), { from: join(web, "app/globals.css") });
const bundle = readFileSync(join(out, "bundle.js"));
assert.doesNotMatch(bundle.toString("utf8"), /process\.env\./, "standalone production fixture must compile out every Next public env access");
const html = '<!doctype html><html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/style.css"><body><div id="root"></div><script src="/bundle.js"></script></body></html>';

const ts=require("typescript"),vm=await import("node:vm");
const compiled=ts.transpileModule(readFileSync(join(web,"lib/quota-fields.ts"),"utf8"),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText;
const ctx={exports:{}};vm.runInNewContext(compiled,ctx);
const {quotaFields,quotaGroups}=ctx.exports;
assert.equal(new Set(quotaGroups.flatMap(g=>g.keys)).size,quotaFields.length);
const defaults=Object.fromEntries(quotaFields.map(([key,column,,,,,value])=>[column,value]));
let policy={...defaults,storage_quota_enabled:false,maximum_storage_bytes:0,transfer_override_accounts:2,allow_share_links:true,allow_public_share:true,allow_share_password:true,allow_user_skills:true,allow_skill_import:true,allow_user_import:true,maximum_import_size_mb:500,maximum_merge_message_count:1000,export_retention_minutes:30,export_release_on_close:true,revision:"synthetic",updated_at:"2026-12-06T00:00:00Z",deployment_bounds:{}};
let account={revision:1,approved:{import_size_mb:null,merge_message_count:null},effective:{import_size_mb:500,merge_message_count:1000},hard_bounds:{import_size_mb:2147483647,merge_message_count:2147483647},extra_approved:Object.fromEntries(quotaFields.map(([key])=>[key,null])),extra_effective:Object.fromEntries(quotaFields.map(([key,,,,,,value])=>[key,Math.max(0,value)]))};
const writes=[],errors=[];
const { chromium, expect } = require("@playwright/test");
const browser=await chromium.launch({headless:true,channel:"chrome"});
try {
 const page=await browser.newPage({viewport:{width:1100,height:900}});
 page.on("pageerror",e=>errors.push(String(e)));
 await page.addInitScript(()=>{window.gateLocale="zh-CN";window.authGeneration=1});
 await page.route("http://127.0.0.1:43187/**",async route=>{
  const req=route.request(),url=new URL(req.url());let value;
  if(url.pathname==="/api/admin/features"){
   if(req.method()==="PUT"){const patch=req.postDataJSON();writes.push(patch);policy={...policy,...patch,revision:"next"}}
   value=policy;
  }else if(url.pathname==="/api/admin/access/users") value=[{id:"synthetic-user",email:"reader@example.test",display_name:null}];
  else if(url.pathname.endsWith("/limit-overrides")){
   if(req.method()==="PUT"){const p=req.postDataJSON();writes.push(p);account={...account,revision:account.revision+1,approved:{import_size_mb:p.limits.import_size_mb,merge_message_count:p.limits.merge_message_count},extra_approved:{...account.extra_approved,...p.limits}}}
   value=account;
  }else if(url.pathname.endsWith("/extension-devices"))value={items:[]};
  else if(url.pathname==="/bundle.js")return route.fulfill({contentType:"application/javascript",body:bundle});
  else if(url.pathname==="/style.css")return route.fulfill({contentType:"text/css",body:styles.css});
  else if(url.pathname==="/")return route.fulfill({contentType:"text/html",body:html});
  else throw Error("Unexpected fixture URL: "+url.pathname);
  return route.fulfill({contentType:"application/json",body:JSON.stringify(value)});
 });
 await page.goto("http://127.0.0.1:43187/");
 const file=page.getByRole("spinbutton",{name:"普通导入单文件（MiB，0 为不限）",exact:true});
 await expect(file).toHaveValue("500");
 await file.fill("20480");
 await page.getByRole("button",{name:"保存功能策略",exact:true}).click();
 await expect(page.getByText("功能策略已保存。",{exact:true})).toBeVisible();
 assert.equal(writes[0].maximum_import_size_mb,20480);
 await file.fill("0");
 await page.getByRole("button",{name:"保存功能策略",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 assert.equal(writes[1].maximum_import_size_mb,0);
 await page.screenshot({path:join(out,"default.png"),fullPage:true});
 await page.locator("summary").filter({hasText:"归档"}).first().focus();
 await page.keyboard.press("Enter");
 await expect(page.getByRole("spinbutton",{name:/Markdown 导入单条正文/})).toBeVisible();
 await page.screenshot({path:join(out,"desktop.png"),fullPage:true});
 await page.setViewportSize({width:390,height:844});
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 await page.screenshot({path:join(out,"narrow.png"),fullPage:true});
 await page.locator("summary").filter({hasText:"按账户调整限制与插件授权"}).click();
 await page.getByLabel("选择账户").selectOption("synthetic-user");
 await page.locator("summary").filter({hasText:"账户限额调整"}).click();
 const override=page.getByRole("spinbutton",{name:"单文件导入（MiB）",exact:true});
 await expect(override).toHaveValue("");
 await override.fill("0");
 await page.getByLabel("调整原因").fill("Synthetic quota verification");
 await page.getByRole("button",{name:"保存限制",exact:true}).click();
 await page.getByRole("dialog").getByRole("button",{name:"保存限制",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存限制",exact:true})).toBeDisabled();
 await expect.poll(()=>writes.length).toBe(3);
 await expect(page.getByLabel("调整原因")).toHaveValue("");
 assert.equal(writes[2].limits.import_size_mb,0);
 await override.fill("");await page.getByLabel("调整原因").fill("Restore inheritance");
 await page.getByRole("button",{name:"保存限制",exact:true}).click();
 await page.getByRole("dialog").getByRole("button",{name:"保存限制",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存限制",exact:true})).toBeDisabled();
 await expect.poll(()=>writes.length).toBe(4);
 await expect(page.getByLabel("调整原因")).toHaveValue("");
 assert.equal(writes[3].limits.import_size_mb,null);
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 const remove=page.getByRole("button",{name:"取消这四项限制",exact:true});
 const item=page.getByRole("spinbutton",{name:/ZIP 内单个文件/});
 const expanded=page.getByRole("spinbutton",{name:/归档展开总量/});
 await expect(item).toHaveValue("256");
 await remove.click();
 await expect(item).toHaveValue("0");
 await expect(expanded).toHaveValue("2048");
 assert.equal(writes.length,4);
 await page.getByRole("button",{name:"恢复已保存的四项",exact:true}).click();
 await expect(item).toHaveValue("256");
 await remove.click();
 await page.getByRole("button",{name:"保存功能策略",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 assert.deepEqual(writes[4],{base_revision:"next",maximum_bundle_object_mb:0,maximum_bundle_entries:0,maximum_bundle_objects:0,maximum_canonical_messages:0});
 await expect(remove).toBeDisabled();
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 const mode=page.getByRole("combobox",{name:"容量管理"});
 await mode.selectOption("storage");
 await expect(file).toHaveCount(0);
 await page.getByRole("combobox",{name:"每用户存储上限"}).selectOption("limit");
 const capacity=page.getByRole("spinbutton",{name:"容量",exact:true});
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 await page.getByRole("combobox",{name:"容量单位"}).selectOption("0");
 await capacity.fill("1");
 await page.getByRole("button",{name:"保存功能策略",exact:true}).click();
 await expect(page.getByText(/其中 2 个账户有单独设置/)).toBeVisible();
 await page.getByRole("button",{name:"确认切换",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 assert.deepEqual(writes[5],{base_revision:"next",storage_quota_enabled:true,maximum_storage_bytes:1});
 await capacity.fill("0.5");
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 await page.getByRole("combobox",{name:"容量单位"}).selectOption("3");
 await capacity.fill("4.5");
 await page.getByRole("button",{name:"保存功能策略",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 assert.deepEqual(writes[6],{base_revision:"next",maximum_storage_bytes:4.5*1024**3});
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 await mode.evaluate(el=>el.scrollIntoView({block:"center"}));
 await page.screenshot({path:join(out,"capacity.png")});
 assert.deepEqual(errors,[]);
 writeFileSync(join(out,"result.json"),JSON.stringify({at:new Date().toISOString(),fields:quotaFields.length,checks:["all fields grouped once","20 GiB global save","unlimited save","keyboard details","390px no overflow","account zero distinct from inherit","real confirmation dialog","archive-only removal, undo and save","account capacity transition, one byte and 4.5 GiB"],requests:writes.length,errors},null,2));
 console.log("Quota browser checks passed",out);
} finally {await browser.close()}
