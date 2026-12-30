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
function Fixture(){const[open,setOpen]=useState(true),[dirty,setDirty]=useState(false);return <main data-dirty={dirty} style={{maxWidth:720,margin:"24px auto",padding:12}}>
 <button onClick={()=>setOpen(!open)}>Toggle panel</button>{open&&<AdminFeaturesPanel onDirtyChange={setDirty}/>}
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
const accounts = [
  {id:"synthetic-user",email:"reader@example.test",display_name:null},
  ...Array.from({length:40},(_,i)=>({id:`account-${i}`,email:`person-${i}@example.test`,display_name:`Reader ${i}`})),
];
accounts[40].display_name = "Synthetic reader with a long account name ".repeat(4);
const accountReads = [];
let failDirectory = false;
policy.maximum_append_size_mb = policy.maximum_plugin_size_mb = 64;
let nextSave = "success";
const { chromium, expect } = require("@playwright/test");
const browser=await chromium.launch({headless:true,channel:"chrome"});
try {
 const page=await browser.newPage({viewport:{width:1100,height:900}});
 page.on("pageerror",e=>errors.push(String(e)));
 await page.addInitScript(()=>{window.gateLocale="zh-CN";window.authGeneration=1});
 await page.route("http://127.0.0.1:43187/**",async route=>{
  const req=route.request(),url=new URL(req.url());let value;
  if(url.pathname==="/api/admin/features"){
   if(req.method()==="PUT"){
    const patch=req.postDataJSON();writes.push(patch);
    const outcome=nextSave;nextSave="success";
    if(outcome==="modeConflict"){
     policy={...policy,revision:"mode-changed",storage_quota_enabled:false};
     return route.fulfill({status:409,json:{}});
    }
    if(outcome==="conflict"){
     policy={...policy,revision:"other",maximum_plugin_size_mb:32};
     return route.fulfill({status:409,json:{}});
    }
    policy={...policy,...patch,revision:"next"};
    if(outcome==="lost")return route.abort("failed");
   }
   value=policy;
  }else if(url.pathname==="/api/admin/access/users/page"){
   const params=url.searchParams, q=params.get("q"), offset=Number(params.get("offset")), limit=Number(params.get("limit"));
   assert.equal(params.get("view"),"identity");
   assert.equal(limit,20);
   accountReads.push({q,offset});
   if(failDirectory){failDirectory=false;return route.fulfill({status:503,json:{}});}
   const found=accounts.filter(u=>`${u.email} ${u.display_name??""}`.includes(q));
   value={offset,limit,total:found.length,items:found.slice(offset,offset+limit)};
  }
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
 const system=page.locator('section[aria-label="功能与默认值"] > fieldset');
 const file=system.getByRole("spinbutton",{name:/^普通导入单文件上限（MiB）\s*0 为不限/});
 await expect(file).toHaveAttribute("type","text");
 const save=page.getByRole("button",{name:"保存功能策略",exact:true});
 const mode=page.getByRole("combobox",{name:"容量管理"});
 const dirty=value=>expect(page.locator("main")).toHaveAttribute("data-dirty",String(value));
 async function invalid(field){
  await expect(field).toHaveAttribute("aria-invalid","true");
  await expect(field).toHaveAccessibleDescription(/请输入 .* 到 .* 之间的整数/);
  await expect(save).toBeDisabled();
  await dirty(true);
 }
 await page.context().grantPermissions(["clipboard-read","clipboard-write"],{origin:"http://127.0.0.1:43187"});
 async function paste(field,text){
  await field.selectText();
  await page.evaluate(value=>navigator.clipboard.writeText(value),text);
  await field.press("Control+v");
 }
 await expect(file).toHaveValue("500");
 await file.clear();
 await expect(file).toHaveValue("");
 await invalid(file);
 await file.fill("00500");
 await dirty(false);
 await expect(save).toBeDisabled();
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
 assert.equal(accountReads.length,0);
 await page.locator("summary").filter({hasText:"按账户调整限制与插件授权"}).click();
 const picker=page.getByLabel("选择账户"), searchAccounts=page.getByRole("searchbox",{name:"搜索账户"});
 await expect(searchAccounts).toBeVisible();
 await expect(picker.locator("option")).toHaveCount(21);
 await page.getByRole("button",{name:"下一页",exact:true}).press("Enter");
 await expect(page.getByText("21–40 / 41",{exact:true})).toBeVisible();
 await searchAccounts.fill("person-39@");
 await expect(picker.locator("option")).toHaveCount(2);
 await expect(picker.locator("option[value='account-39']")).toHaveCount(1);
 await searchAccounts.clear();
 await expect(searchAccounts).toBeFocused();
 await picker.selectOption("synthetic-user");
 await page.locator("summary").filter({hasText:"账户限额调整"}).click();
 const override=page.getByRole("spinbutton",{name:"单文件导入（MiB）",exact:true});
 await expect(override).toHaveValue("");
 const individual=override.locator("xpath=ancestor::form");
 await individual.locator("summary").filter({hasText:"后台任务"}).click();
 const accountTasks=individual.getByRole("combobox",{name:"此账户后台并发",exact:true});
 await expect(accountTasks).toHaveValue("");
 await expect(accountTasks.locator("option")).toHaveCount(4);
 await expect(individual.getByText(/不能超过全站并发/)).toBeVisible();
 await accountTasks.selectOption("0");
 await individual.locator("summary").filter({hasText:"插件、追加与附件下载"}).click();
 const personalPlugin=individual.getByRole("spinbutton",{name:/插件分块上传/});
 await personalPlugin.fill("-");
 await expect(personalPlugin).toHaveAttribute("aria-invalid","true");
 await personalPlugin.fill("0");
 await override.fill("0");
 await page.getByLabel("调整原因").fill("Synthetic quota verification");
 await searchAccounts.fill("missing@");
 await expect(page.getByText("没有匹配的账户",{exact:true})).toBeVisible();
 await expect(picker).toHaveValue("synthetic-user");
 failDirectory=true;
 await searchAccounts.fill("person-39@");
 await page.getByRole("button",{name:"重新读取账户"}).click();
 await expect(picker).toBeEnabled();
 await picker.selectOption("account-39");
 await page.getByRole("dialog").getByRole("button",{name:"取消",exact:true}).click();
 await expect(picker).toHaveValue("synthetic-user");
 await expect(override).toHaveValue("0");
 await expect(page.getByLabel("调整原因")).toHaveValue("Synthetic quota verification");
 assert.deepEqual(accountReads.slice(-2),[{q:"person-39@",offset:0},{q:"person-39@",offset:0}]);
 assert.equal(writes.length,2);
 await picker.evaluate(el=>el.scrollIntoView({block:"center"}));
 await page.screenshot({path:join(out,"account-search.png")});
 await page.getByRole("button",{name:"保存限制",exact:true}).click();
 await page.getByRole("dialog").getByRole("button",{name:"保存限制",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存限制",exact:true})).toBeDisabled();
 await expect.poll(()=>writes.length).toBe(3);
 await expect(page.getByLabel("调整原因")).toHaveValue("");
 assert.equal(writes[2].limits.import_size_mb,0);
 assert.equal(writes[2].limits.background_tasks,0);
 assert.equal(writes[2].limits.plugin_size_mb,0);
 await accountTasks.selectOption("");
 await personalPlugin.clear();
 await override.fill("");await page.getByLabel("调整原因").fill("Restore inheritance");
 await page.getByRole("button",{name:"保存限制",exact:true}).click();
 await page.getByRole("dialog").getByRole("button",{name:"保存限制",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存限制",exact:true})).toBeDisabled();
 await expect.poll(()=>writes.length).toBe(4);
 await expect(page.getByLabel("调整原因")).toHaveValue("");
 assert.equal(writes[3].limits.import_size_mb,null);
 assert.equal(writes[3].limits.background_tasks,null);
 assert.equal(writes[3].limits.plugin_size_mb,null);
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 const remove=system.getByRole("button",{name:"取消归档大小与数量上限",exact:true});
 const restore=system.getByRole("button",{name:"恢复已保存的上限",exact:true});
 const item=system.getByRole("spinbutton",{name:/ZIP 内单个文件/});
 const expanded=system.getByRole("spinbutton",{name:/归档解压后总量/});
 await expect(item).toHaveValue("256");
 await expect(expanded).toHaveValue("2048");
 await item.clear();
 await expect(item).toHaveValue("");
 await invalid(item);
 await restore.click();
 await expect(item).toHaveValue("256");
 await dirty(false);
 await remove.click();
 await expect(item).toHaveValue("0");
 await expect(expanded).toHaveValue("0");
 assert.equal(writes.length,4);
 await restore.click();
 await expect(item).toHaveValue("256");
 await expect(expanded).toHaveValue("2048");
 await remove.click();
 await page.getByRole("button",{name:"保存功能策略",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 assert.deepEqual(writes[4],{base_revision:"next",maximum_bundle_compressed_mb:0,maximum_bundle_expanded_mb:0,maximum_bundle_object_mb:0,maximum_bundle_entries:0,maximum_bundle_objects:0,maximum_canonical_messages:0});
 await expect(remove).toBeDisabled();
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);

 await system.locator("summary").filter({hasText:"插件、追加与附件下载"}).click();
 const append=system.getByRole("spinbutton",{name:/网页固定目标追加/});
 const plugin=system.getByRole("spinbutton",{name:/插件分块上传/});
 const merge=system.getByRole("spinbutton",{name:/合并消息上限/});
 const minutes=system.getByRole("spinbutton",{name:/保留时间/});
 const ranges=system.getByRole("spinbutton",{name:/追加不连续区间数/});
 for(const field of [append,plugin]){
  await expect(field).toHaveValue("64");
  await field.selectText();
  await field.press("-");
  await invalid(field);
  await expect(field).toBeFocused();
  await field.press("1");
  await expect(field).toHaveValue("-1");
 }
 await expect(save).toBeEnabled();
 await save.click();
 await dirty(false);
 assert.deepEqual(writes[5],{base_revision:"next",maximum_append_size_mb:-1,maximum_plugin_size_mb:-1});
 await append.selectText();
 await append.press("0");
 await paste(plugin,"0");
 await save.click();
 await dirty(false);
 assert.deepEqual(writes[6],{base_revision:"next",maximum_append_size_mb:0,maximum_plugin_size_mb:0});

 for (const [field,bad,original] of [[merge,["","-1","1.5","2147483648"],"1000"],[minutes,["","0","61","1.1"],"30"],
  [file,["","-1","2147483648"],"0"],[ranges,["","0","-1"],"4096"],[append,["","-2","1e3","-0","2147483648"],"0"]]){
  for(const value of bad){
   await field.fill(value);
   await invalid(field);
   if(!value)await expect(field).toHaveValue("");
  }
  await field.fill(original);
  await dirty(false);
 }
 await merge.fill("1");
 for(const bad of ["abc","12abc3","1.5","3.00000000000000000001","1e3"]){
  await paste(plugin,bad);
  await invalid(plugin);
 }
 await paste(plugin,"−1");
 await expect(plugin).toHaveValue("-1");
 await paste(append,"-1");
 await expect(append).toHaveValue("-1");
 await file.fill("2147483647");
 await minutes.fill("60");
 assert.equal(writes.length,7);
 nextSave="conflict";
 await save.click();
 const patch={maximum_import_size_mb:2147483647,maximum_merge_message_count:1,export_retention_minutes:60,maximum_append_size_mb:-1,maximum_plugin_size_mb:-1};
 await page.getByRole("button",{name:"读取最新策略"}).click();
 await expect(page.getByRole("region",{name:"比较功能策略"})).toContainText("服务器：32");
 await expect(plugin).toHaveValue("-1");
 assert.deepEqual(writes[7],{base_revision:"next",...patch});
 assert.equal(writes.length,8);
 nextSave="lost";
 await save.click();
 await page.getByRole("button",{name:"检查保存结果"}).click();
 await expect(page.getByText("当前策略与本次提交一致。")).toBeVisible();
 await dirty(false);
 assert.deepEqual(writes[8],{base_revision:"other",...patch});
 assert.equal(writes.length,9);

 await plugin.clear();
 await invalid(plugin);
 await mode.selectOption("storage");
 await expect(save).toBeEnabled();
 await mode.selectOption("legacy");
 await expect(plugin).toHaveValue("");
 await invalid(plugin);
 await mode.selectOption("storage");
 await expect(file).toHaveCount(0);
 await page.getByRole("combobox",{name:"每用户存储上限"}).selectOption("limit");
 const capacity=page.getByRole("spinbutton",{name:"容量",exact:true});
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 await page.getByRole("combobox",{name:"容量单位"}).selectOption("0");
 await capacity.fill("1");
 await page.getByRole("button",{name:"保存功能策略",exact:true}).click();
 await expect(page.getByText(/其中 2 个账户有单独设置/)).toBeVisible();
 await expect(page.getByRole("dialog")).toContainText("插件分块上传");
 await expect(page.getByRole("dialog")).toContainText("未保存");
 await expect(page.getByRole("dialog")).toContainText("8 项");
 await page.getByRole("dialog").getByRole("button",{name:"取消",exact:true}).click();
 assert.equal(writes.length,9);
 await mode.selectOption("legacy");
 await expect(plugin).toHaveValue("");
 await mode.selectOption("storage");
 await expect(capacity).toHaveValue("1");
 await save.click();
 await page.getByRole("button",{name:"确认切换",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 assert.deepEqual(writes[9],{base_revision:"next",storage_quota_enabled:true,maximum_storage_bytes:1});
 const operations = system.locator("summary").filter({hasText:"对话操作上限"});
 await expect(operations).toContainText("8 项");
 await operations.press("Enter");
 const daily = operations.locator("..");
 const limits = daily.getByRole("spinbutton");
 await expect(limits).toHaveCount(8);
 const readLimits = () => limits.evaluateAll(nodes => nodes.map(node => node.value));
 const previous = await readLimits();
 await daily.getByRole("button",{name:"全部设为不限",exact:true}).press("Enter");
 assert.deepEqual(await readLimits(),Array(8).fill("0"));
 await expect(operations).toContainText("不限");
 await dirty(true);
 await daily.getByRole("button",{name:"恢复已保存值",exact:true}).click();
 assert.deepEqual(await readLimits(),previous);
 await dirty(false);
 assert.equal(writes.length,10);
 await merge.clear();
 await invalid(merge);
 await merge.fill("1");
 await dirty(false);
 await capacity.clear();
 await expect(save).toBeDisabled();
 await capacity.fill("0.5");
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 await page.getByRole("combobox",{name:"容量单位"}).selectOption("3");
 await capacity.fill("4.5");
 await page.getByRole("button",{name:"保存功能策略",exact:true}).click();
 await expect(page.getByRole("button",{name:"保存功能策略",exact:true})).toBeDisabled();
 assert.deepEqual(writes[10],{base_revision:"next",maximum_storage_bytes:4.5*1024**3});
 await operations.press("Enter");
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 await mode.evaluate(el=>el.scrollIntoView({block:"center"}));
 await page.screenshot({path:join(out,"capacity.png")});
 await mode.selectOption("legacy");
 await expect(plugin).toHaveValue("-1");
 await expect(file).toHaveValue("2147483647");
 await save.click();
 await page.getByRole("dialog").getByRole("button",{name:"取消",exact:true}).click();
 await dirty(true);
 assert.equal(writes.length,11);
 await save.click();
 await page.getByRole("button",{name:"确认切换",exact:true}).click();
 await dirty(false);
 assert.deepEqual(writes[11],{base_revision:"next",storage_quota_enabled:false});
 assert.equal(writes.length,12);
 for(const [locale,width] of [["en",375],["en",1280],["zh-CN",375],["zh-CN",1280]]){
  const zh=locale==="zh-CN";
  await page.setViewportSize({width,height:860});
  await page.getByRole("button",{name:"Toggle panel"}).click();
  await page.evaluate(value=>{window.gateLocale=value;},locale);
  await page.getByRole("button",{name:"Toggle panel"}).click();
  const heading=page.locator("summary").filter({hasText:zh?"按账户调整限制与插件授权":"Account limits and browser grants"});
  await heading.press("Enter");
  const field=page.getByRole("searchbox",{name:zh?"搜索账户":"Search accounts"});
  const choice=page.getByRole("combobox",{name:zh?"选择账户":"Select account",exact:true});
  await field.fill("person-39@");
  await expect(choice.locator("option[value='account-39']")).toHaveCount(1);
  await expect(choice).toHaveValue("");
  await choice.selectOption("account-39");
  await expect(page.getByText("person-39@example.test",{exact:true})).toBeVisible();
  await field.clear();
  await expect(choice.locator("option")).toHaveCount(22);
  await expect(choice).toHaveValue("account-39");
  await expect(field).toBeFocused();
  await field.evaluate(el=>el.scrollIntoView({block:"center"}));
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await page.screenshot({path:join(out,`account-${locale}-${width}.png`)});
 }
 assert.equal(writes.length,12);
 // Keep the original request counts above. Now exercise an explicit migration,
 // followed by a conflict in which a second admin changes mode mid-edit.
 const dailyKeys=["merge_message_count","message_edit_chars","content_request_mb","batch_action_count",
   "share_selected_count","annotation_chars","notebook_blocks","notebook_block_chars"].map(key=>`maximum_${key}`);
 for(const [locale,width] of [["en",375],["en",1280],["zh-CN",375],["zh-CN",1280]]){
  const zh=locale==="zh-CN";
  await page.setViewportSize({width,height:860});
  await page.getByRole("button",{name:"Toggle panel"}).click();
  await page.evaluate(value=>{window.gateLocale=value;},locale);
  await page.getByRole("button",{name:"Toggle panel"}).click();
  const select=page.getByRole("combobox",{name:zh?"容量管理":"Storage policy",exact:true});
  await select.selectOption("storage");
  await page.evaluate(()=>window.scrollTo(0,0));
  const host=page.getByRole("combobox",{name:zh?/全站同时运行/:/Concurrent background tasks/});
  await expect(host).toBeInViewport();
  await expect(select).toBeInViewport();
  const amount=page.getByRole("spinbutton",{name:zh?"容量":"Capacity",exact:true});
  await expect(amount).toBeInViewport();
  await expect(amount).toHaveValue("4.5");
  await expect(page.getByRole("combobox",{name:zh?"容量单位":"Capacity unit",exact:true})).toHaveValue("3");
  await expect(page.locator("summary").filter({hasText:zh?"对话操作上限":"Conversation limits"})).toBeInViewport();
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await page.screenshot({path:join(out,`policy-${locale}-${width}.png`)});
 }
 await operations.press("Enter");
 await daily.getByRole("button",{name:"全部设为不限",exact:true}).click();
 await system.getByRole("combobox",{name:/全站同时运行/}).selectOption("1");
 await save.click();
 await page.getByRole("button",{name:"确认切换",exact:true}).click();
 await dirty(false);
 assert.deepEqual(writes[12],{base_revision:"next",storage_quota_enabled:true,maximum_background_tasks:1,
   ...Object.fromEntries(dailyKeys.map(k=>[k,0]))});
 assert.equal(policy.maximum_import_size_mb,2147483647);
 assert.equal(policy.maximum_plugin_size_mb,-1);
 assert.equal(policy.maximum_bundle_ratio,defaults.maximum_bundle_ratio);
 assert.equal(policy.maximum_bundle_depth,defaults.maximum_bundle_depth);
 assert.equal(policy.transfer_override_accounts,2);
 await page.getByRole("combobox",{name:"容量单位"}).selectOption("3");
 await capacity.fill("6");
 nextSave="modeConflict";
 await save.click();
 await page.getByRole("button",{name:"读取最新策略"}).click();
 await expect(page.getByRole("region",{name:"比较功能策略"})).toContainText("每用户存储上限");
 await expect(mode).toHaveValue("legacy");
 await expect(save).toBeDisabled();
 await mode.selectOption("storage");
 await expect(capacity).toHaveValue("6");
 await page.getByRole("button",{name:"使用服务器策略"}).click();
 await expect(mode).toHaveValue("legacy");
 await dirty(false);
 assert.equal(writes.length,14);
 // A confirmation allows discarding the inactive draft only on success.
 // Reading a conflict must preserve even a half-typed signed value.
 await system.locator("summary").filter({hasText:"插件、追加与附件下载"}).click();
 await plugin.fill("-");
 await mode.selectOption("storage");
 await system.getByRole("combobox",{name:/全站同时运行/}).selectOption("2");
 nextSave="conflict";
 await save.click();
 await page.getByRole("button",{name:"确认切换",exact:true}).click();
 await page.getByRole("button",{name:"读取最新策略"}).click();
 await expect(mode).toHaveValue("storage");
 await mode.selectOption("legacy");
 await expect(plugin).toHaveValue("-");
 await expect(save).toBeDisabled();
 const comparison=page.getByRole("region",{name:"比较功能策略"});
 await expect(comparison).toContainText("全站同时运行的后台任务");
 await expect(comparison).toContainText("服务器：32");
 await mode.selectOption("storage");
 nextSave="lost";
 await save.click();
 await expect(page.getByRole("dialog")).toContainText("插件分块上传");
 await page.getByRole("button",{name:"确认切换",exact:true}).click();
 await page.getByRole("button",{name:"检查保存结果"}).click();
 await expect(page.getByText("当前策略与本次提交一致。")).toBeVisible();
 await dirty(false);
 await mode.selectOption("legacy");
 await expect(plugin).toHaveValue("32");
 assert.deepEqual(writes.slice(14),["mode-changed","other"].map(base_revision=>({
    base_revision, storage_quota_enabled:true, maximum_background_tasks:2,
 })));
 assert.deepEqual(errors,[]);
 writeFileSync(join(out,"result.json"),JSON.stringify({at:new Date().toISOString(),fields:quotaFields.length,checks:["all fields grouped once","20 GiB global save","unlimited save","keyboard details","390px no overflow","account zero distinct from inherit","real confirmation dialog","archive-only removal, undo and save","typed and pasted signed limits","empty, malformed and out-of-range drafts blocked","conflict and lost response reconciliation","hidden drafts excluded","account capacity transition, one byte and 4.5 GiB","opt-in migration and undo of eight conversation limits","first screen in two locales at 375/1280","mode conflict preserves incomplete and inactive edits"],requests:writes.length,errors},null,2));
 console.log("Quota browser checks passed",out);
} finally {await browser.close()}
