// Actual modal, append picker, focus hook, React Query and application CSS.
// Synthetic API adapters only; canonical writes are tested by the API suite.
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {dirname,join,resolve} from "node:path";
import {fileURLToPath} from "node:url";
import {mkdirSync,readFileSync,writeFileSync} from "node:fs";
import {execFileSync} from "node:child_process";
const repo=resolve(dirname(fileURLToPath(import.meta.url)),"../.."),web=join(repo,"apps/web");
const require=createRequire(join(web,"package.json")),temp=process.env.RUNNER_TEMP??process.env.TEMP;
assert.ok(temp);if(process.platform==="win32")assert.match(temp.replaceAll("\\","/"),/^(E:\/chat-reader-temp|C:\/Users\/86182\/Desktop\/wkkk)\//i);
const out=join(temp,process.env.MERMAID_ONLY==="1"?"mermaid-late-error-browser":"append-dialog-browser");mkdirSync(out,{recursive:true});
const path=p=>p.replaceAll("\\","/"),modulePath=p=>JSON.stringify(path(join(web,p)));
writeFileSync(join(out,"loader.cjs"),`const ts=require(${JSON.stringify(require.resolve("typescript"))});module.exports=s=>ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext,jsx:ts.JsxEmit.ReactJSX}}).outputText;`);
writeFileSync(join(out,"adapters.tsx"),`
import React from "react";
export const usePreferences=()=>({resolvedLocale:window.locale,resolvedTheme:window.theme});
export const getCurrentOfflineRuntimeUserId=()=>"00000000-0000-4000-8000-000000000001";
export const authenticationGeneration=()=>1;
export const AUTH_GENERATION_CHANGED_EVENT="synthetic-auth",OFFLINE_ACCESS_LOCKED_EVENT="synthetic-lock";
export const useRouter=()=>({replace:()=>{throw Error("Modal navigated away")},push:()=>{throw Error("Modal navigated away")}});
export default function dynamic(){return()=>null;}
`);
writeFileSync(join(out,"link.tsx"),`import React from "react";export default function Link(p){return <a {...p}/>;}`);
writeFileSync(join(out,"mermaid-layout.ts"),`export const requestDiagram=(code,theme,callback)=>{window.resolveDiagram=callback;return()=>{window.resolveDiagram=null;};};`);
const mermaidSource=process.env.MERMAID_BASELINE_SHA?join(out,"mermaid-reader.tsx"):join(web,"features/conversations/mermaid-reader.tsx");
if(process.env.MERMAID_BASELINE_SHA)writeFileSync(mermaidSource,execFileSync("git",["show",`${process.env.MERMAID_BASELINE_SHA}:apps/web/features/conversations/mermaid-reader.tsx`],{cwd:repo}));
writeFileSync(join(out,"api.ts"),`
import {ApiRequestError,uploadWriteIssue} from ${modulePath("lib/api.ts")};
export {ApiRequestError,uploadWriteIssue};
const call=(op,args={})=>window.mockApi(op,args);
export const getConversations=(q)=>call("list",q),getConversation=id=>call("target",{id});
export const getAdaptiveUploadReceipt=key=>call("receipt",{key}),getTask=id=>call("task",{id});
export const readConversationExportRequest=(source,key)=>call("exportReceipt",{source,key});
export const submitConversationExport=(source,options,key)=>call("export",{source,options,key});
export const appendImportApi={
stage:async(target,files,key)=>{
 const result=await call("stage",{target,files:files.map(f=>f.name),key});
 if(window.scenario==="lost-after-write"){
  window.scenario="normal";
  throw new ApiRequestError("Synthetic incomplete write",503,"/api/conversations/"+target+"/append-imports","UPLOAD_WRITE_INCOMPLETE");
 }
 return result;
},
fromConversation:(target,source,key)=>call("from",{target,source,key}),
status:id=>call("status",{id}),
choices:async(id,edition,volume,page)=>{
 const result=await call("choices",{id,edition,volume,page});
 if(window.scenario==="fail-first-page"){
  window.scenario="normal";
  await new Promise(resolve=>{window.releaseChoices=resolve;});
  throw new ApiRequestError("private synthetic failure",503,"/api/append-imports/"+id+"/choices");
 }
 return result;
},
targets:()=>{throw Error("Fixed subject offered target selection")},
review:(id,body)=>call("review",{id,body}),
confirm:(id,body,receipt,checks)=>call("confirm",{id,body,receipt,checks}),
};`);
writeFileSync(join(out,"entry.tsx"),`
import React,{useState} from "react";import {createRoot} from "react-dom/client";import {QueryClient,QueryClientProvider} from "@tanstack/react-query";
import {AppendImportDialog} from ${modulePath("features/import/append-import-dialog.tsx")};
import {DiagramReader} from ${JSON.stringify(path(mermaidSource))};
const target="11111111-1111-4111-8111-111111111111";
function App(){const [open,setOpen]=useState(false);return <><button id="opener" onClick={()=>setOpen(true)}>Append</button><p>Existing conversation remains mounted.</p><AppendImportDialog open={open} target={target} title={window.locale==="zh-CN"?"主体对话 · 恢复科研实验上下文与结果记录":"Subject conversation · Research context and results"} onClose={()=>setOpen(false)}/></>}
createRoot(document.getElementById("root")).render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}>{window.mermaidOnly?<div className="reader-frame" data-reader-density={window.density}><div className="reader-content-inner"><div className="reader-prose" style={{padding:12}}><div data-reader-virtual-slot="true"><div data-index="3"><DiagramReader code={"flowchart LR\\n A[Start]-->B[Finish]"} /><p id="after-diagram">Reading position below diagram.</p></div></div></div></div></div>:<App/>}</QueryClientProvider>);
`);
const webpack=require("next/dist/compiled/webpack/webpack").webpack;
const adapter=join(out,"adapters.tsx");
await new Promise((yes,no)=>webpack({
 mode:"production",context:repo,entry:join(out,"entry.tsx"),output:{path:out,filename:"bundle.js"},optimization:{minimize:false},
 resolve:{extensions:[".tsx",".ts",".js"],modules:["node_modules",join(web,"node_modules"),join(repo,"node_modules")],alias:{
 "react$":require.resolve("react"),"react/jsx-runtime$":require.resolve("react/jsx-runtime"),"react-dom$":require.resolve("react-dom"),"react-dom/client$":require.resolve("react-dom/client"),
 "next/dynamic$":adapter,"next/navigation$":adapter,"next/link$":join(out,"link.tsx")}},
 plugins:[new webpack.NormalModuleReplacementPlugin(/(?:preferences-provider|auth-client|offline-access|append-prepare-source)$/,r=>{r.request=adapter;}),
 new webpack.NormalModuleReplacementPlugin(/mermaid-layout$/,r=>{r.request=join(out,"mermaid-layout.ts");}),
 new webpack.NormalModuleReplacementPlugin(/\/lib\/api$/,r=>{r.request=join(out,"api.ts");})],
 module:{rules:[{test:/\.tsx?$/,exclude:/node_modules/,use:join(out,"loader.cjs")}]},
},(e,s)=>e||s.hasErrors()?no(e??Error(s.toString({all:false,errors:true}))):yes()));
const styles=await require("postcss")([require("tailwindcss")({content:[path(join(web,"features/import/append*.tsx")),path(mermaidSource)]})])
 .process(readFileSync(join(web,"app/globals.css"),"utf8"),{from:join(web,"app/globals.css")});
const {chromium,expect}=require("@playwright/test"),browser=await chromium.launch({channel:process.env.PLAYWRIGHT_USE_BUNDLED_CHROMIUM==="1"?"chromium":"chrome"});
const results=[],errors=[];
try{
 if(process.env.MERMAID_ONLY==="1"){
  for(const width of [375,768,1440])for(const density of ["compact","comfortable","large"]){
   const page=await browser.newPage({viewport:{width,height:900}});
   await page.addInitScript(density=>{window.mermaidOnly=true;window.locale="en-US";window.theme="light";window.density=density;},density);
   await page.route("https://append.synthetic/**",route=>{
    const p=new URL(route.request().url()).pathname;
    return route.fulfill({contentType:p==="/bundle.js"?"text/javascript":"text/html",body:p==="/bundle.js"?readFileSync(join(out,"bundle.js")):
      `<meta name="viewport" content="width=device-width,initial-scale=1"><style>${styles.css}</style><div id="root"></div><script src="/bundle.js"></script>`});
   });
   await page.goto("https://append.synthetic");await expect.poll(()=>page.evaluate(()=>!!window.resolveDiagram)).toBe(true);
   const before=await page.locator("#after-diagram").boundingBox();
   const inspectDiagram=()=>page.locator('[data-testid="mermaid-diagram"]').evaluate(el=>{
    const box=n=>{const r=n.getBoundingClientRect(),s=getComputedStyle(n);return{tag:n.tagName,class:n.className,top:r.top,height:r.height,marginBlockStart:s.marginBlockStart,marginBlockEnd:s.marginBlockEnd,display:s.display,lineHeight:s.lineHeight};};
    return [box(el),...Array.from(el.children,box),box(el.parentElement),box(el.parentElement.parentElement)];
   });
   const diagramBefore=await inspectDiagram();
   await page.screenshot({path:join(out,`${width}-${density}-diagram-before.png`)});
   await page.evaluate(()=>window.resolveDiagram({error:"Synthetic offline chunk unavailable"}));
   await expect(page.getByText("The diagram could not be rendered; the source is preserved.")).toBeVisible();
   const after=await page.locator("#after-diagram").boundingBox();
   const diagramAfter=await inspectDiagram();
   await page.screenshot({path:join(out,`${width}-${density}-diagram-error.png`)});
   results.push({width,density,delta:after.y-before.y,before,after,diagramBefore,diagramAfter});
   await page.close();
  }
  writeFileSync(join(out,"diagram-result.json"),JSON.stringify(results,null,2));
  for(const r of results)assert.ok(Math.abs(r.delta)<=2,`${r.width}px ${r.density} density failed diagram shifted ${r.delta}px`);
 }else{
 async function openAppendPage(width,zh,theme,height=900,count=80){
  const page=await browser.newPage({viewport:{width,height}});
  page.on("pageerror",e=>errors.push(e.message));
  await page.addInitScript(({zh,theme,count})=>{
   window.locale=zh?"zh-CN":"en-US";window.theme=theme;window.calls=[];window.scenario="normal";
   const target="11111111-1111-4111-8111-111111111111",source="22222222-2222-4222-8222-222222222222",iid="33333333-3333-4333-8333-333333333333",jid="44444444-4444-4444-8444-444444444444";
   const otherId="66666666-6666-4666-8666-666666666666";
   let staged=false,committed=false;
   const status=id=>({id,target,edition:(id===otherId?"c":"a").repeat(64),state:"READY",status:committed?"committed":"previewed",excerpt:false,sources:[{ordinal:0,title:id===otherId?"Synthetic archive 1":"Synthetic source · 合成来源",count}],pending_receipt:null,
     selection_capabilities:{ranges:true,max_ranges:window.scenario==="sparse"?1:4096,legacy_max_indexes:250},result:committed?{target,added:80,skipped:0,partial:window.scenario==="partial"}:null});
   const task=()=>({job_id:jid,status:"committed",processed_items:80,total_items:80,result:{artifact_id:"55555555-5555-4555-8555-555555555555"}});
   window.mockApi=async(op,args)=>{
    window.calls.push({op,args});
    if(op==="list")return Array.from({length:12},(_,i)=>({id:i===0?source:`00000000-0000-4000-8000-${String(i+10).padStart(12,"0")}`,title:`Research notes ${i+1}`,display_title:i===0?"来源对话 · Long experimental discussion with equations and attachments":"Synthetic archive "+i,message_count:80}))
      .filter(row=>!args.q||row.display_title.includes(args.q));
    if(op==="target")return{id:target,status:"active",display_title:"Subject conversation"};
    if(op==="receipt")return{receipt:staged?{import_id:iid}:null};
    if(op==="exportReceipt")return{task:null};
    if(op==="export"||op==="task")return task();
    if(op==="from"||op==="stage"){staged=true;return{id:op==="from"&&args.source!==source?otherId:iid};}
    if(op==="status")return status(args.id);
    if(op==="choices")return{page_size:40,items:Array.from({length:Math.min(40,count-args.page*40)},(_,i)=>({index:i+args.page*40,role:i%2?"assistant":"user",text:("Synthetic message 内容 "+i+" · ").repeat(3),assets:i===1?1:0}))};
    if(op==="review")return{title:"Subject conversation",tail:{role:"assistant",text:"Existing tail remains unchanged."},receipt:"b".repeat(64),add:args.body.selected_count??args.body.indexes.length,skip:0,changed:0,partial:window.scenario==="partial",missing:window.scenario==="partial"?2:0,live_share:window.scenario==="share"};
    if(op==="confirm"){committed=true;return status(args.id);}
    throw Error("Unexpected API "+op);
   };
   document.addEventListener("DOMContentLoaded",()=>{document.documentElement.dataset.theme=theme;});
  },{zh,theme,count});
  await page.route("https://append.synthetic/**",route=>{
   const p=new URL(route.request().url()).pathname;
   return route.fulfill({contentType:p==="/bundle.js"?"text/javascript":p==="/style.css"?"text/css":"text/html",
    body:p==="/bundle.js"?readFileSync(join(out,"bundle.js")):p==="/style.css"?styles.css:'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/style.css"><div id="root"></div><script src="/bundle.js"></script>'});
  });
  await page.goto("https://append.synthetic");await page.locator("#opener").click();
  return page;
 }
 for(const width of [375,768,1440])for(const zh of [true,false])for(const theme of ["light","dark"]){
  const page=await openAppendPage(width,zh,theme);
  const dialog=page.getByRole("dialog");await expect(dialog).toBeVisible();
  await expect(page.getByRole("radio").first()).toBeVisible();
  assert.equal(await page.getByRole("combobox").count(),0,"The current subject cannot be changed.");
  await page.screenshot({path:join(out,`${width}-${zh?"zh":"en"}-${theme}-source.png`)});
  await page.getByRole("radio").first().check();
  await page.getByRole("button",{name:zh?"预览追加内容":"Preview content",exact:true}).click();
  const append=page.getByRole("button",{name:zh?"追加 80 条消息":"Append 80 messages",exact:true});
  await expect(append).toBeVisible({timeout:15000});
  await expect(page.getByRole("checkbox").first()).toBeChecked();
  assert.equal((await page.evaluate(()=>window.calls.filter(c=>c.op==="confirm"))).length,0);
  await page.keyboard.press("Escape");await expect(dialog).not.toBeVisible();
  await expect(page.locator("#opener")).toBeFocused();
  await page.locator("#opener").click();await expect(append).toBeVisible();
  const pane=dialog.locator(".overflow-y-auto").first();await pane.evaluate(e=>{e.scrollTop=e.scrollHeight;});
  await expect(append).toBeInViewport();
  await page.screenshot({path:join(out,`${width}-${zh?"zh":"en"}-${theme}-preview.png`)});
  const bounds=await dialog.locator("section").first().boundingBox();
  assert.ok(bounds.x>=-1&&bounds.x+bounds.width<=width+1);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await append.click();
  await expect(page.getByRole("button",{name:zh?"完成，返回阅读":"Done · return to reading"})).toBeVisible();
  const calls=await page.evaluate(()=>window.calls);assert.equal(calls.filter(c=>c.op==="confirm").length,1);
  assert.ok(calls.filter(c=>c.op==="from"||c.op==="review"||c.op==="confirm").every(c=>(c.args.target??c.args.body.target)==="11111111-1111-4111-8111-111111111111"));
  results.push({width,zh,theme,fixedSubject:true,confirmations:1,bounds});
  await page.getByRole("button",{name:zh?"完成，返回阅读":"Done · return to reading"}).click();await expect(dialog).not.toBeVisible();
  // File input uses the same in-modal picker and no route navigation.
  await page.locator("#opener").click();await page.getByRole("button",{name:zh?"上传文件":"Upload files",exact:true}).click();
  await page.locator('input[type="file"]').setInputFiles({name:"synthetic.context.zip",mimeType:"application/zip",buffer:Buffer.from("synthetic API adapter only")});
  await page.getByRole("button",{name:zh?"解析并选择内容":"Review file contents",exact:true}).click();
  await expect(page.getByRole("button",{name:zh?"完成，返回阅读":"Done · return to reading"})).toBeVisible();
  await page.close();
 }

 // Separate sessions keep the original twelve layout records and their one-confirm counts intact.
 async function recoveryPage(count=80){
  const page=await openAppendPage(375,true,"light",667,count);
  const dialog=page.getByRole("dialog"),radios=dialog.getByRole("radio");
  const button=name=>dialog.getByRole("button",{name,exact:true});
  const calls=()=>page.evaluate(()=>window.calls.filter(c=>["from","stage","review","confirm"].includes(c.op)));
  const focusInside=async()=>assert.ok(await dialog.evaluate(el=>el.contains(document.activeElement)
    &&!document.activeElement.closest("[data-dialog-backdrop]")),"Focus escaped the append controls");
  await expect(radios.first()).toBeVisible();
  return {page,dialog,radios,button,calls,focusInside,preview:button("预览追加内容"),append:button("追加 80 条消息")};
 }

 // A late write error may hide an accepted upload. Check the same receipt
 // before considering another upload or asking for permission to append.
 {
  const {page,dialog,button,append}=await recoveryPage();
  await button("上传文件").click();
  await page.evaluate(()=>{window.scenario="lost-after-write";});
  const input=dialog.locator('input[type="file"]');
  await input.setInputFiles({name:"retry.context.zip",mimeType:"application/zip",buffer:Buffer.from("synthetic")});
  await button("解析并选择内容").click();
  await expect(dialog.getByRole("alert")).toContainText("服务器未能写完文件");
  await expect(input).toBeDisabled();
  await button("核对并重试").click();
  await expect(append).toBeEnabled();
  const attempts=await page.evaluate(()=>window.calls.filter(c=>["stage","receipt","confirm"].includes(c.op)));
  assert.deepEqual(attempts.map(c=>c.op),["stage","receipt"]);
  assert.ok(attempts[0].args.key);
  assert.equal(attempts[0].args.key,attempts[1].args.key);
  await page.close();
 }

 // A reload must never turn an edited selection into consent to append everything.
 {
  const {page,dialog,radios,button,calls,preview}=await recoveryPage(1002);
  const reopen=async()=>{await page.reload();await page.locator("#opener").click();};
  await radios.first().check();
  await preview.click();
  await button("清空").click();
  await reopen();
  await expect(button("追加 0 条消息")).toBeDisabled();
  const checks=dialog.getByRole("checkbox");
  await checks.first().check();
  await button("下一页").click();
  await expect(dialog.getByText("2 / 26")).toBeVisible();
  await checks.nth(1).check();
  await page.evaluate(()=>{window.scenario="share";});
  await button("追加 2 条消息").click();
  const consent=dialog.getByRole("checkbox",{name:/实时分享/});
  await consent.check();
  const saved=await page.evaluate(()=>Object.entries(sessionStorage).find(([k])=>k.startsWith("chat-reader:append-selection:"))?.[1]);
  const coords=JSON.parse(saved);
  assert.deepEqual(Object.keys(coords).sort(),["count","edition","page","ranges","target","volume"]);
  assert.deepEqual(coords.ranges,[[0,1],[41,42]]);
  assert.equal(coords.page,1);
  await reopen();
  await expect(button("追加 2 条消息")).toBeEnabled();
  await expect(dialog.getByText("2 / 26")).toBeVisible();
  await expect(checks.nth(1)).toBeChecked();
  await expect(dialog.getByRole("checkbox",{checked:true})).toHaveCount(1);
  assert.deepEqual(await calls(),[]);
  await page.evaluate(()=>{window.scenario="share";});
  await button("追加 2 条消息").click();
  await expect(consent).not.toBeChecked();
  await expect(button("确认追加 2 条消息")).toBeDisabled();
  await consent.check();
  await button("确认追加 2 条消息").click();
  await expect(button("完成，返回阅读")).toBeVisible();
  const writes=await calls();
  assert.deepEqual(writes.map(c=>c.op),["review","confirm"]);
  assert.deepEqual(writes.map(c=>c.args.body.indexes),[[0,41],[0,41]]);
  assert.equal(writes[1].args.checks.allow_share,true);
  await expect.poll(()=>page.evaluate(()=>Object.keys(sessionStorage).some(k=>k.startsWith("chat-reader:append-selection:")))).toBe(false);
  await page.close();
 }
 {
  const {page,dialog,radios,button,calls,preview}=await recoveryPage();
  await radios.first().check();
  await preview.click();
  await button("清空").click();
  await page.evaluate(()=>{
   const key=Object.keys(sessionStorage).find(k=>k.startsWith("chat-reader:append-selection:"));
   sessionStorage.setItem(key,"{");
  });
  await page.reload();await page.locator("#opener").click();
  await expect(dialog.getByText(/无法核对上次的勾选/)).toBeVisible();
  await expect(button("追加 0 条消息")).toBeDisabled();
  await expect(dialog.getByRole("checkbox",{checked:true})).toHaveCount(0);
  assert.deepEqual(await calls(),[]);
  await dialog.getByRole("checkbox").first().check();
  await expect(button("追加 1 条消息")).toBeEnabled();
  await button("重新选择来源").click();
  assert.equal(await page.evaluate(()=>Object.keys(sessionStorage).some(k=>k.startsWith("chat-reader:append-selection:"))),false);
  await page.close();
 }

 // A temporary storage error must not permanently disable preview or replay a write.
 {
  const {page,dialog,radios,button,calls,preview}=await recoveryPage();
  await page.keyboard.press("Escape");
  await page.evaluate(()=>{
   const read=Storage.prototype.getItem;
   Storage.prototype.getItem=function(key){
    if(key.startsWith("chat-reader:append-dialog:"))throw new DOMException("Synthetic blocked storage","SecurityError");
    return read.call(this,key);
   };
   window.restoreRead=()=>{Storage.prototype.getItem=read;};
  });
  await page.locator("#opener").click();
  const retry=button("重试读取本机进度");
  await expect(retry).toBeVisible();
  await radios.first().check();
  await expect(preview).toBeEnabled();
  await page.evaluate(()=>{window.restoreRead();window.scenario="sparse";});
  await retry.click();
  await expect(retry).toHaveCount(0);
  assert.deepEqual(await calls(),[]);
  await preview.click();
  await button("清空").click();
  const checks=dialog.getByRole("checkbox");
  await checks.nth(0).check();await checks.nth(2).check();
  await button("追加 2 条消息").click();
  await expect.poll(async()=> (await calls()).filter(c=>c.op==="confirm").length).toBe(1);
  const writes=(await calls()).filter(c=>["review","confirm"].includes(c.op));
  assert.deepEqual(writes.map(c=>c.args.body.indexes),[[0,2],[0,2]]);
  await page.close();
 }

 // FLOW-01. Hold the first read until the loading guard has actually been exercised.
 {
  const {page,dialog,radios,button,calls,focusInside,preview,append}=await recoveryPage();
  await page.evaluate(()=>{window.scenario="fail-first-page";});
  await radios.first().check();
  await preview.click();
  const assertBlocked=async()=>{
   await expect(append).toBeDisabled();
   await append.evaluate(el=>el.click());
   assert.deepEqual((await calls()).map(c=>c.op),["from"]);
   await focusInside();
  };
  await expect(dialog.getByText("读取消息…")).toBeVisible();
  await assertBlocked();
  await page.evaluate(()=>window.releaseChoices());
  const retry=button("重试读取消息");
  await expect(retry).toBeEnabled();
  await assertBlocked();
  await page.screenshot({path:join(out,"recovery-first-page-503.png")});
  await retry.click();
  await expect(dialog.getByRole("checkbox").first()).toBeChecked();
  await expect(append).toBeEnabled();
  await focusInside();
  const reads=await page.evaluate(()=>window.calls.filter(c=>c.op==="choices").map(c=>c.args));
  assert.equal(reads.length,2);
  assert.equal(reads[0].page,0);
  assert.deepEqual(reads[1],reads[0]);
  assert.deepEqual((await calls()).map(c=>c.op),["from"]);
  await append.click();
  await expect(button("完成，返回阅读")).toBeVisible();
  assert.deepEqual((await calls()).map(c=>c.op),["from","review","confirm"]);
  await page.close();
 }

 // KEY-01 and FLOW-02. A filtered-out choice must never become a staged request.
 {
  const {page,dialog,radios,button,calls,focusInside,preview,append}=await recoveryPage();
  const opener=page.locator("#opener"),search=dialog.getByRole("searchbox");
  await expect(button("关闭追加弹窗")).toBeFocused();
  for(const direction of ["Shift+Tab","Tab"]){
   for(let i=0;i<15;i++){
    await page.keyboard.press(direction);
    await focusInside();
   }
  }
  await radios.first().check();
  await expect(preview).toBeEnabled();
  await search.fill("Synthetic archive 9");
  await expect(radios).toHaveCount(1);
  await expect(radios.first()).not.toBeChecked();
  await expect(preview).toBeDisabled();
  await preview.evaluate(el=>el.click());
  assert.deepEqual(await calls(),[]);
  await search.fill("无此来源");
  await expect(dialog.getByText(/没有可追加的其他对话/)).toBeVisible();
  await expect(radios).toHaveCount(0);
  await expect(preview).toBeDisabled();
  await preview.evaluate(el=>el.click());
  await page.keyboard.press("Escape");
  await expect(dialog).not.toBeVisible();
  await expect(opener).toBeFocused();
  await opener.click();
  await search.clear();
  await expect(radios.first()).not.toBeChecked();
  await expect(preview).toBeDisabled();
  assert.deepEqual(await calls(),[]);

  await radios.first().check();
  await preview.click();
  await expect(append).toBeEnabled();
  await button("重新选择来源").click();
  await expect(button("已有对话")).toBeFocused();
  await expect(radios.first()).not.toBeChecked();
  await expect(preview).toBeDisabled();
  await radios.nth(1).check();
  await preview.click();
  await expect(dialog.getByRole("heading",{name:"Synthetic archive 1",exact:true})).toBeVisible();
  await expect(append).toBeEnabled();
  const [first,next]=await calls();
  assert.deepEqual((await calls()).map(c=>c.op),["from","from"]);
  assert.notEqual(first.args.source,next.args.source);
  assert.ok(first.args.key&&next.args.key&&first.args.key!==next.args.key);
  await append.click();
  await expect(button("完成，返回阅读")).toBeVisible();
  await expect(button("重新选择来源")).toHaveCount(0);
  const requests=await calls();
  assert.deepEqual(requests.map(c=>c.op),["from","from","review","confirm"]);
  for(const {args} of requests.slice(2)){
   assert.equal(args.id,"66666666-6666-4666-8666-666666666666");
   assert.equal(args.body.edition,"c".repeat(64));
   assert.equal(args.body.target,"11111111-1111-4111-8111-111111111111");
  }
  await page.close();
 }
 console.log("Append recovery passed: first-page 503/retry, hidden selection, source switch and keyboard focus.");
 }
 assert.deepEqual(errors,[]);writeFileSync(join(out,"result.json"),JSON.stringify({browser:browser.version(),results,errors},null,2));
}finally{await browser.close();}
console.log(process.env.MERMAID_ONLY==="1"?`${results.length} actual DiagramReader late-error geometry checks passed.`:
  `${results.length} actual modal layouts + fixed-target/reopen/one-confirm/file-path checks passed.`);
